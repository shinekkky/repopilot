# RepoPilot Batch 2.4.0 — Repository Tools 实施前审计

**结论：四个工具可以直接复用现有 `RepositoryService` 入口；`read_file` 没有现成的安全按需读取接口。建议第一版只读取已索引的文本快照，不回退到实时文件系统。** 这样能实现真正的按路径、按行读取，又不把新的文件打开路径和路径竞态引入工具执行层。此方案仍信任本地索引的来源，不代表现有扫描器可以安全处理任意不可信目录。本报告描述的是后续实现计划，不是已经注册或实现的工具。

## 1. 基线、架构与调用链

审计基线：`feature/phase-2-tool-execution`，HEAD `3d4afb287c2927683eee14e5e860d17c82ac2aa8`。开始时工作区已有 Batch 2.3.1 的四处未提交改动：`README.md`、`docs/architecture.md`、`app/tools/executor.py`、`tests/unit/test_tool_executor.py`。以下结论基于工作区（包括返回后的 deadline 检查），不是仅基于 HEAD。审计只新增本报告；没有运行测试，也不把上一批次的测试结果当作本次结果。

| 组件 | 源码与实际行为 |
| --- | --- |
| `BaseTool` | [base.py:25–127](../app/tools/base.py#L25-L127)：ABC；类级 `name` 必须匹配 `^[a-z][a-z0-9_]*$`，`description` 不得为空白，`args_model` 为 Pydantic `BaseModel` 子类；目前 `ToolPermission` 仅有 `READ`，默认也是 `READ`。`timeout_seconds` 为正有限数或 `None`，`max_output_chars` 为正整数或 `None`；`None` 继承全局配置。普通实例属性赋值被拒绝；工具仍须遵守不保留 Session、Service 或请求状态的约定。 |
| 参数/Schema | [base.py:129–189](../app/tools/base.py#L129-L189)：`validate(Mapping) -> BaseModel` 调用具体参数模型的 `model_validate`，Pydantic 校验失败转换成 `ToolValidationError`，不带 Pydantic 的原始 `input` 和 `context` 字段；自定义校验消息仍应使用固定文本，不嵌入输入。是否拒绝额外字段、是否允许类型转换，由具体参数模型决定。`json_schema()` 从同一模型导出 `type=function` 的 schema；保留嵌套 `$defs/$ref`。抽象执行签名是同步的 `run(args: BaseModel, service: RepositoryService) -> object`。 |
| `ToolRegistry` | [registry.py:20–97](../app/tools/registry.py#L20-L97)：注册要求 `BaseTool` 实例；依赖 BaseTool 的定义期校验。重名默认失败，未冻结时可显式 `replace=True`。`get` 精确匹配，未知名称抛 `ToolNotFoundError`；`has_tool` 返回布尔值，列表与 schema 按名称排序。`freeze()` 幂等，冻结后拒绝注册或替换，查询仍可用。冻结保护注册集合，不是对类元数据的深度冻结。 |
| `ToolPolicy` | [policy.py:18–84](../app/tools/policy.py#L18-L84)：已列出五个目标名称，但白名单不是注册。授权要求 `BaseTool` 实例、名称精确在名单内、`permission is ToolPermission.READ`；`context` 不参与授权。不验证仓库归属、用户身份或工具实现是否真的只读；不是 RBAC 或沙箱。 |
| `ToolExecutor`、事务与 deadline | [executor.py:277–331](../app/tools/executor.py#L277-L331)、[database.py:73–85](../app/core/database.py#L73-L85)、[factory.py:18–29](../app/services/factory.py#L18-L29)：查 Registry → 参数校验 → Policy → deadline 前置检查 → 独立 `session_scope` 和工厂构造 `RepositoryService(session, database, settings)` → 同步 `run()` → 立即再次检查 deadline → 恢复 ContextVar → 正常提交或 on exception 回滚 → 关闭 Session。工具可用 `current_deadline()` 在可控循环中协作检查。任一前置步骤拒绝均不会执行工具；后置检查发生在提交前。它不能强制中断同步 SQL、图构建或 Python 计算；也不覆盖提交之后的结果规范化和裁剪。 |
| 结果和异常 | [result.py:21–185](../app/tools/result.py#L21-L185)、[executor.py:215–245](../app/tools/executor.py#L215-L245)、[executor.py:338–468](../app/tools/executor.py#L338-L468)：外层结果含 `tool_name`、`success`、`data`、`error`、`execution_time_ms`、`truncated`、`metadata`；耗时非负且有限，成功不可带 `error`，失败须带 `error` 且 `data=None`。规范化支持 DTO、ISO 日期时间、枚举和 JSON 容器，拒绝原始 ORM、bytes、异常等对象；字符串本身不会被识别为绝对路径或自动脱敏。预期 Tool 异常按枚举映射；仓库领域异常通常为 `tool_execution_error`，原码在 `error.details.error_code`。预期异常的 `message` 直接使用，`details` 按现有规则脱敏，不能把它当成任意路径或秘密的清洗器。普通异常向调用方返回通用错误并在服务端记录异常。 |
| 输出与日志 | [executor.py:129–212](../app/tools/executor.py#L129-L212)、[executor.py:338–468](../app/tools/executor.py#L338-L468)、[config.py:63–85](../app/core/config.py#L63-L85)：对成功结果 `data` 的紧凑 JSON 按**字符数**限额（默认 200,000，工具可覆盖）；可裁字符串、列表或字段，标记外层 `truncated` 并附统计，无法容纳则为 `tool_output_too_large`。不限制整个外层信封、失败详情、字节数或模型 token，也不是内存/运行时间保护。执行事件为 `tool.execution.started/completed/failed`；开始事件记参数键名，工具不要另记查询、代码正文或绝对路径。 |
| 应用接线与导出 | [main.py:24–67](../app/main.py#L24-L67)、[dependencies.py:45–73](../app/api/dependencies.py#L45-L73)、[tools/__init__.py](../app/tools/__init__.py)：`create_app` 接收 Registry（缺省为空），在 `app.state` 挂载前冻结；`get_tool_executor` 用应用依赖构造执行器，无工具执行路由。包已导出基础类型、Registry、Policy、Executor、Deadline 和 `current_deadline`，尚未导出内置工具或内置注册工厂。 |

现有 P1 路径保持独立：仓库 API → `get_repository_service` → 共用工厂 → Service；CLI 直接构造同一 Service。未来工具通过 `ToolExecutor.execute(name, args)` 进入，不转调 HTTP/CLI、不自行开 Session，也不调用会修改索引的 `scan()`。见 [repositories.py:31–72](../app/api/routes/repositories.py#L31-L72)、[cli.py:35–43](../app/cli.py#L35-L43) 和 [cli.py:121–190](../app/cli.py#L121-L190)。

## 2. 五工具与现有服务的映射

| 工具 | 当前接口、参数与行为 | 返回、异常与是否需要 Service 改动 |
| --- | --- | --- |
| `search_code` | [`search(repository_id: str, query: str, *, limit: int \| None = None)`](../app/services/repository_service.py#L159-L175)。`repository_id` 是已索引 ID，`query` 去首尾空白；`limit` 是 Top K，省略用配置（默认 10，默认上限 50）。底层 `HybridSearch` 当前只走关键词：符号 FTS5/LIKE 回退和未解析文本的文件级结果；没有真实语义检索。 | `SearchResponse`（Pydantic，无 ORM）：`repository_id/query/results/total/retrieval_mode/semantic_status`；`total` 是返回数而非全库命中数。缺仓库抛 `RepositoryNotFoundError`，空查询、超配置上限抛 `InvalidInputError`，无结果为成功空列表。无需新增 Service。证据：[hybrid_search.py:27–42](../app/repository/retrieval/hybrid_search.py#L27-L42)、[keyword_search.py:31–126](../app/repository/retrieval/keyword_search.py#L31-L126)、[symbol_index.py:127–202](../app/repository/indexer/symbol_index.py#L127-L202)。 |
| `find_symbol` | [`list_symbols(repository_id: str, *, name: str \| None = None, file_path: str \| None = None, symbol_type: str \| None = None, limit: int = 500, offset: int = 0)`](../app/services/repository_service.py#L91-L123)。`name` 是简名的 `lower/contains` 子串过滤（自动转义 LIKE 元字符，不承诺完整 Unicode 不区分大小写）；路径、类型精确匹配；按路径和起始行分页。 | `tuple[list[Symbol], int]`，**含 ORM**，总数是过滤后的全量行数。保留同名结果，不能选第一条当成唯一匹配。缺仓库抛 `RepositoryNotFoundError`，无匹配返回空页。`qualified_name` 是已有返回字段；精确限定名和 ID 查询只在 [`SymbolIndex`](../app/repository/indexer/symbol_index.py#L32-L95)，不是本工具第一版参数；不新增 Service，不在分页后补过滤。 |
| `get_dependencies` | [`dependency_graph(repository_id: str, *, module: str \| None = None, file_path: str \| None = None, depth: int = 1, direction: Literal['out', 'in', 'both'] = 'out')`](../app/services/repository_service.py#L125-L157)。模块或相对文件定位；`out` 为依赖，`in` 为被依赖，`both` 取两次有界遍历的节点并集，再返回节点诱导子图。无定位参数时返回全图；两者都有时现实现优先非空 `module`。 | `DependencyGraphData`（Pydantic，无 ORM）：节点、边、循环、未解析外部项、内外节点计数。缺仓库、缺模块/路径分别抛 `RepositoryNotFoundError`、`RepositoryModuleNotFoundError`；负深度抛 `ValueError`。仅静态 Python import，不是调用图或依赖包安装验证。无需新增 Service；工具层收紧参数。证据：[graph.py:94–177](../app/repository/dependency/graph.py#L94-L177)、[analyzer.py:116–127](../app/repository/dependency/analyzer.py#L116-L127)、[analyzer.py:220–234](../app/repository/dependency/analyzer.py#L220-L234)。 |
| `build_context` | [`build_context(repository_id: str, *, task: str, token_budget: int \| None = None, limit: int = 10)`](../app/services/repository_service.py#L177-L198)。`task` 为任务描述；`token_budget` 省略用配置（默认 4000，默认上限 50,000）；`limit` 是检索条数。基于索引中的符号、文本和静态图，不读取工作树、不调用模型。 | `RepositoryContext`（Pydantic，无 ORM）：仓库概览、相关文件/符号、依赖信息、片段、预算、警告、语义状态。缺仓库、预算过高、空任务或非正有效预算/检索条数可抛领域异常。估算约四字符/token；极小预算下固定元数据可能超额并有警告。无需新增 Service。证据：[builder.py:46–152](../app/repository/context/builder.py#L46-L152)、[budget.py:11–20](../app/repository/context/budget.py#L11-L20)。 |
| `read_file` | **无对应公开入口。** [`get_repository(repository_id)`](../app/services/repository_service.py#L54-L60) 返回带 `root_path` 的仓库 ORM；[`list_files(...)`](../app/services/repository_service.py#L62-L89) 返回分页文件 ORM，不接受精确路径过滤。扫描器的 [`_read_file`](../app/repository/scanner.py#L282-L420) 是私有扫描入口，不支持按行读取；索引已保存解码后的 `RepositoryFile.content`。 | **新增** `RepositoryService.read_indexed_file(repository_id: str, *, file_path: str, start_line: int = 1, end_line: int | None = None) -> IndexedFileExcerpt`（建议命名与契约），使用现有 Session 查询，不调用 `_read_file` 或磁盘，不返回 ORM。仓库缺失沿用领域错误，文件缺失/不可读取、非法范围和大小错误按 §5 区分。 |

四个既有入口的数据库/底层异常不都在 Service 层转换；适配器不应把这类失败或 deadline 当成空搜索结果。底层 FTS 探测失败或无 FTS 命中时已有 LIKE 路径，不新增 FTS 诊断字段或语义检索声明。

## 3. 输入参数建议（未实施）

五个工具各自使用 Pydantic 参数模型，设定 `ConfigDict(extra="forbid")`，拒绝空白必填字段；对行号、分页、深度等整数使用严格类型和上下界，拒绝布尔值。公共 `repository_id` 为必填、非空、最长 64 的索引标识，不假定它总能按 UUID 格式解析，禁止用本地路径作为替代。下面的上限是**工具层接口提议**，不改变 API/CLI；[现有 HTTP schema](../app/api/schemas/repository.py#L149-L189) 用于对照，不直接作为工具的输入或输出依赖。

| 工具 | 其余输入与推荐默认值 |
| --- | --- |
| `search_code` | `query`: 必填，去首尾空白后 1–2000 字符；`limit`: 可省略，显式值 `1..500`（配置字段允许的最大值），再按有效 Settings 上限校验；省略不硬编码 10，委托 Service 取配置。若配置本身不一致，让现有 Service 拒绝，不悄悄绕过上限。 |
| `find_symbol` | `name` 可选（非空时最多 512 字符），`file_path` 可选（按 §5 校验，精确匹配 POSIX 索引键），`symbol_type` 可选 `module/class/function/method`。至少给一个过滤条件，避免无约束浏览。`limit` 默认 20、范围 `1..100`；`offset` 默认 0、范围 `0..10_000`。不提供模糊限定名/精确模式。 |
| `get_dependencies` | `module` 或 `file_path` **恰好一个**；模块为有界非空索引名（建议最多 2048 字符），不把用户输入当 Python 导入指令。`depth` 默认 1，范围 `0..3`（工具侧比 API 更窄）；`direction` 默认 `out`、仅允许 `out/in/both`。不开放全图。 |
| `build_context` | `task` 必填，去首尾空白后 1–4000 字符；`limit` 默认 10、范围 `1..50`；`token_budget` 可省略，由 Service 取配置，显式范围建议 `128..50_000`，同时遵守运行时配置上限。若部署需更大预算，先评估输出及资源成本，不借工具绕过限制。 |
| `read_file` | `file_path` 必填，是索引中的相对路径；`start_line` 默认 1，`end_line` 可省略（默认从起点最多 200 行）；1-based、闭区间，请求窗口最多 200 行。建议行号上限与受支持的文本大小相匹配，禁止反向区间。无需 `encoding`、`live`、`root`、`absolute_path` 或路径通配符。 |

## 4. 标准输出与字段投影（未实施）

工具 `run()` 返回下表中的 **`ToolResult.data`**（DTO 或显式 JSON 投影），不自行套 `ToolResult`，不返回 `Session`、ORM、`ScannedFile` 或 NetworkX 对象。`find_symbol` 的投影必须在调用 `run()` 时完成，此时 Session 仍打开。复用领域 DTO 或定义工具专用窄 DTO；[HTTP `SymbolResponse`](../app/api/schemas/repository.py#L115-L146) 仅用于对照公开字段，不让工具依赖 API 层。日期用 ISO 字符串，枚举用字符串值。

| 工具 | 建议的成功 `data` |
| --- | --- |
| `search_code` | `repository_id, results, total, retrieval_mode, semantic_status`；可省略重复回显的 `query`。结果项：`file_path, symbol_id?, symbol_name, symbol_type, qualified_name, signature, start_line, end_line, score, match_reason, snippet`。行号是候选条目范围，不保证与 `snippet` 的实际头尾精确对应；`symbol_id` 可空（文件级）。`total` 按实际返回条数。见 [retrieval/models.py:10–50](../app/repository/retrieval/models.py#L10-L50)。 |
| `find_symbol` | `repository_id, total, limit, offset, symbols`；`symbols[]` 显式取 `symbol_id, file_path, symbol_name, symbol_type, qualified_name, start_line, end_line, signature, parent_symbol, language, is_async`。初版不回传整段 `source_code`、全文 docstring、ORM 主/外键、关系或 Session。空页保留 `total`，用 `offset/limit` 分页。见 [models.py:101–143](../app/repository/models.py#L101-L143)。 |
| `get_dependencies` | `repository_id, nodes, edges, cycles, unresolved_external, internal_module_count, external_dependency_count`。节点含 `id/label/node_type/file_path?/is_external/dependency_kind`；边含 `source/target/import_type/dependency_kind/resolved/imported_names/source_lines/relative_levels`。默认不回传 `ImportRecord.raw_statement`；注意部分未解析节点的 ID/label **已经嵌有原始导入语句**，工具边界应将此类 ID/label 投影为安全的引用和说明，并一致映射边端点、循环/未解析引用，不改公共 API 图格式。见 [dependency/models.py:27–66](../app/repository/dependency/models.py#L27-L66)、[analyzer.py:227–234](../app/repository/dependency/analyzer.py#L227-L234)。 |
| `build_context` | `repository_id, repository_summary, relevant_files, relevant_symbols, dependency_context, code_snippets, warnings, estimated_token_usage, token_budget, truncated, retrieval_mode, semantic_status`；`task` 可不回显。片段保留相对路径、限定名、行范围、文本、估算与片段级截断状态。保留领域层截断标志；外层 `ToolResult.truncated` 是序列化后可能再裁剪的独立标志。依赖文字同样可能继承未解析节点标签，警告可能包含扫描/解析文本，工具投影不得盲目透传任意诊断。见 [context/models.py:13–105](../app/repository/context/models.py#L13-L105)、[builder.py:173–191](../app/repository/context/builder.py#L173-L191)、[builder.py:243–274](../app/repository/context/builder.py#L243-L274)。 |
| `read_file` | `repository_id, file_path, source="indexed_snapshot", content, start_line, end_line, total_lines, has_more, next_start_line, indexed_file_mtime`；最后三项区分续读、无后续与来源时间，`next_start_line` 无后续时为 `null`。日期反映扫描记录中的文件修改时间，不是本次磁盘 `stat`。空文件 `content=""`、`total_lines=0`、范围两端 `null`。不返回绝对根路径、底层错误、原始二进制或数据库对象。 |

结构一致性：执行器的通用裁剪可能使返回计数和列表、图的边和节点、文件的行范围和正文不一致。**工具层先按语义限量**：文件按整行分页，搜索/符号按整条记录，图保持引用闭合。对于图或文件，若在有效输出预算内无法保证语义完整，优先用已有 `ToolOutputTooLargeError` 拒绝，提示缩小范围，而不是依赖通用裁剪；实现时用当前执行器同口径的紧凑 JSON 字符数验证边界。对于任意收到的 `ToolResult.truncated=True`，调用方不得把 `data` 当成完整业务结构。代码、签名、片段仍是仓库输入，不是可信指令或经过内容级秘密过滤的文本。

## 5. `read_file` 安全设计

### 5.1 源码现状与信任边界

- [scanner.py:115–130](../app/repository/scanner.py#L115-L130) 以 `Path.resolve(strict=True)` 校验根目录是否存在、是目录且不是盘根；[index_service.py:124–145](../app/repository/indexer/index_service.py#L124-L145) 将解析后的根保存为 `Repository.root_path`（唯一字符串）。相对扫描输入以 `PROJECT_ROOT` 为基准，不以 `workspace_root` 为仓库访问授权边界；元数据 API 不输出根。文件索引键由扫描器用 `relative_to(root).as_posix()` 产生，数据库 `(repository_id, relative_path)` 唯一。见 [repository_service.py:38–60](../app/services/repository_service.py#L38-L60)、[models.py:29–86](../app/repository/models.py#L29-L86)、[scanner.py:422–427](../app/repository/scanner.py#L422-L427)。
- 扫描器跳过识别出的 symlink、按 `follow_symlinks=False` 检查目录/文件类型、应用后缀/敏感文件及目录规则，并用 `resolve(strict=False)` + `relative_to(root)` 检查候选文件；这不是原子打开。根本身会先解析，Windows junction/reparse point 没有单独的安全契约，检查与读取之间存在路径或文件替换/大小变化窗口。`resolve_within_root` 也不负责验证输入是安全相对键，不应被当成完整的实时读取方案。见 [scanner.py:188–280](../app/repository/scanner.py#L188-L280)、[filters.py:17–91](../app/repository/filters.py#L17-L91)。
- 扫描时用 `stat.st_size` 与 `max_file_bytes` 比较，再全量 `read_bytes()`；应用默认 `repository_max_file_bytes=1_000_000`，扫描请求的显式选项可覆盖。扫描器以 NUL 字节启发式判二进制，严格按 UTF-8 解码，不猜编码、不替换坏字符；超限、二进制、解码/读取失败都没有可读取的正文。`RepositoryIndexer` 保存 `content` 及状态，解析失败与解码失败不同：语法错误但成功读取的 UTF-8 文本仍可作为快照读取。见 [config.py:63–69](../app/core/config.py#L63-L69)、[repositories.py:48–59](../app/api/routes/repositories.py#L48-L59)、[scanner.py:282–420](../app/repository/scanner.py#L282-L420)、[index_service.py:213–263](../app/repository/indexer/index_service.py#L213-L263)。

### 5.2 推荐实现：DB 快照读取，不打开磁盘路径

1. **验证索引键。** 只接收规范的相对 POSIX 路径，保持大小写和原字符串语义。验证时检查原始分段，拒绝空段、`.`、`..`、NUL/控制字符、反斜杠、绝对路径、Windows 盘符/UNC/设备或流形式；限制总长度（不超过索引字段的 4096，工具可更严）。不做 URL 解码、路径拼接、`resolve()`、`expanduser()` 或自动纠错；应用现有敏感文件名、后缀和排除目录规则作为读取侧独立防线。敏感路径拒绝与路径不存在均不回显原始输入。
2. **仓库范围内精确定位。** 先沿用仓库存在性检查，再用同一 Session 以绑定参数查询 `(repository_id, relative_path)`，只投影需要的列；不扫描磁盘、不从 `list_files()` 拉满一页再过滤，不查询其他仓库。同一路径可在多个仓库存在，不得跨仓库回退。
3. **提供前限制体积。** 要求 `scan_status == "ok"`、`is_binary=False`、`content IS NOT NULL`；空字符串是合法正文。按当前全局读取预算拒绝大文件，不因扫描时允许更大文件而放宽读取。用保存的 byte size 快速筛选，并在投影大文本前用 SQLite 的实际存储字节长度（例如 `length(CAST(content AS BLOB))`）再设上界；若校验和读取拆成多步，后续查询仍须带相同约束，避免并发改写后加载超大文本。无索引行、不可用正文与被排除路径都不回退读盘。
4. **按完整行分页。** 约定按 LF/CRLF/CR 划分、保留原换行，文件尾的单个终止换行不凭空增加空白行；支持最后一行无终止换行。显式结束行超过 EOF 时夹到 EOF，起点超过 EOF 为参数错误（空文件且起点 `1` 是成功空结果）。仅在能保留元数据和完整行时返回；用 `has_more`、`next_start_line` 指示续读，单行超预算返回 `tool_output_too_large`，不伪造行范围。字节上限（加载）与 JSON 字符上限（交付）分开。
5. **错误与日志。** 参数错误用 `ToolValidationError`；权限/排除拒绝用 `ToolPermissionDeniedError`，或统一成不区分文件是否存在的不可用错误；缺仓库沿用 `repository_not_found`；建议缺索引文件/正文不可用分别用既有异常基类附稳定领域码（例如 `indexed_file_not_found`、`indexed_file_unavailable`），按现行 Executor 规则出现在 `error.details.error_code`；大小拒绝用 `ToolOutputTooLargeError`。只允许固定消息和有限的安全详情（如范围上限）；不要附根路径、ORM、原始异常文本或正文。验收以真实 `ToolResult` 字段为准，不另造 HTTP 状态契约。

**新鲜度和隔离边界：** 读取的是上次成功索引的文本，修改/删除磁盘文件后，到重新扫描前仍可能返回旧数据；用 `source`、时间及文档明示，不假报“当前文件”。启动方只应注册、索引并选择其可信且有权访问的仓库；DB 快照方案避免读取时的文件系统竞态，但不修复历史扫描中可能混入的内容、索引被篡改或支持的源码文件包含秘密的风险。实时读取、工作树未索引文件、链接解析或面向并发不可信文件系统的跨平台安全打开需另立设计；不得将 `resolve()` 后直接 `open()` 作为无声回退。

## 6. 预计变更清单（供下一批使用，本次不创建这些文件）

| 路径 | 计划 |
| --- | --- |
| `app/tools/builtin/` | 新增 `__init__.py` 和 `search_code.py`、`find_symbol.py`、`get_dependencies.py`、`build_context.py`、`read_file.py`。每个工具一套参数模型和薄适配层；在该包提供无副作用的 `build_builtin_registry()`，由显式组合入口调用并交给现有工厂冻结。 |
| `app/services/repository_service.py` | 增加 `read_indexed_file`；不改现有四个方法的公开签名和行为。 |
| `app/repository/file_read.py`（建议） | 放索引读取专用 DTO、路径键验证和行范围逻辑；将四个工具共享的路径验证保留在有实际调用的模块，不复制扫描器。无需 ORM/迁移或新依赖。 |
| `tests/unit/test_repository_builtin_tools.py`、`tests/unit/repository/test_indexed_file_read.py`、`tests/integration/test_repository_builtin_execution.py` | 新增工具 schema/投影、快照读取边界、五工具贯穿 Registry/Executor 的集成验证；文件名与现有 pytest 模块不重名。 |
| `README.md`、`docs/architecture.md` | 只在工具实现并测通后更新状态、显式注册方式、快照语义及边界。 |

**组合建议：** 首次采用显式 `create_app(settings, registry=build_builtin_registry())` 或测试/本地 Python 组合，先保住默认空 Registry 的行为和已冻结的自定义注入语义。不在包导入或请求期间注册，不改 [app/tools 六个基础模块](../app/tools/) 或 HTTP/CLI。若验收要求默认 `create_app()` 就带五个工具，单独确认后仅调整工厂的**默认** Registry 来源与对应测试，不合并或替换用户注入的 Registry，不增加端点。

## 7. 测试计划

**现有模式。** [test_tool_base.py:279–350](../tests/unit/test_tool_base.py#L279-L350) 覆盖 schema 结构；[test_tool_registry.py:239–311](../tests/unit/test_tool_registry.py#L239-L311) 覆盖导出、排序和冻结；[test_tool_executor.py:136–221](../tests/unit/test_tool_executor.py#L136-L221) 中 `FakeDatabase` 记录 commit/rollback/close，`FakeClock` 手动推进，均是该文件私有测试辅助，不是共享 fixture。复用测试思路；若多个文件真正需要同一辅助对象，再提取测试 fixture，不跨测试文件直接导入。既有 deadline 测试见 [test_tool_executor.py:522–629](../tests/unit/test_tool_executor.py#L522-L629)。

[conftest.py:30–95](../tests/conftest.py#L30-L95) 的 `test_settings` 使用临时 SQLite，`make_repo` 写临时文件，`repository_database` 初始化/释放 Manager，`index_repo` 通过真实索引器入库。没有统一 `RepositoryService` fixture；测试可在 `repository_database.session_scope()` 内用真实工厂构造。FastAPI `client` fixture 用 `with TestClient(app)` 跑 lifespan；[test_tool_executor_app.py:140–179](../tests/integration/test_tool_executor_app.py#L140-L179) 另外演示注入 Registry、手动初始化/释放 DB、调用 `get_tool_executor`，未经过工具 HTTP 端点。新的集成测试最好从 `TestClient` lifespan 启动应用并用其 `app.state.db` 索引同一份临时仓库，避免把 fixture 与应用依赖的 DB 是否相同留给隐含假设。

| 层次 | 必须覆盖 |
| --- | --- |
| 参数与投影 | 五个 schema 的 required、数值边界、枚举、额外字段、空白值以及参数互斥；`read_file` 和图缩小范围的错误文本不回显危险输入。ORM 投影不泄露根路径、源字段或关系；结果能够用 `model_dump(mode="json")` 后序列化。 |
| 真实数据 | `search_code`：关键词排序/片段、无命中、配置超限、FTS/LIKE 行为；`find_symbol`：同名、多文件、类型、精确相对路径、分页和无匹配；`get_dependencies`：模块/文件、方向、深度 0、缺模块、循环与输出引用闭合；`build_context`：片段、语义未启用、标记和极小预算行为。 |
| 文件快照 | 两个仓库相同路径、合法空文件、CRLF/中文/emoji、末行无换行、边界与续读、双重限额及单行过长；拒绝非法路径、敏感/排除文件、无索引行、超大、二进制、非法 UTF-8；解析失败但有合法正文可读；工作树内容变化后仍读索引，适配器不进入磁盘读取路径。现有 scanner 的 symlink 用例依赖环境权限；快照语义测试不能因 Windows 跳过。 |
| 执行集成及回归 | 用真实 SQLite + 真实 Settings/Service + Registry（先注册后冻结）运行五个正式 adapter，而不是仅测试同名探针；检查 schema 字典序、无注册仍 `tool_not_found`、注入不被覆盖、失败 `data=None`、超时及 Session 回归、过限不产生语义破坏。保留并复跑原 API/CLI/健康、出错信封、registry 和 executor 回归。 |

## 8. 风险与实施门槛

| 优先级 | 风险 | 处理 |
| --- | --- | --- |
| 阻断 `read_file` | 无公开安全读取入口；复用扫描私有入口、根拼接或 `resolve()` 无法保证并发不可信文件系统隔离。 | 明确并验收“仅已索引文本快照、无磁盘回退”；若要求实时，只能另立任务，不降级为普通路径检查。 |
| 阻断默认发布 | 仅有工具名/READ 白名单，没有仓库授权；索引与源码字段可能包含秘密或不可信文本。 | 保持可信单用户本地调用，不外暴工具端点，不记录内容；DTO 和异常显式投影，文档不承诺内容脱敏或沙箱。 |
| 高 | `get_dependencies`/`build_context` 会先全量加载索引行并建图，`GraphBuilder` 枚举简单环，子图还会再枚举。`depth`、Top K、字符限额和返回后 deadline 都不能约束这些前置成本。 | 内置工具先限制入口与受支持仓库规模，新增代表性稠密图与大索引验证。若不能满足目标资源边界，保持显式/受控启用，另批改成有内部预算和可协作中止的构建/查询，不能将后置检查当作硬超时。证据：[graph.py:179–225](../app/repository/dependency/graph.py#L179-L225)、[builder.py:66–98](../app/repository/context/builder.py#L66-L98)。 |
| 高 | Executor 通用裁剪可造成部分 JSON 结构、无效行号或图引用；内容生成/规范化已经消耗内存。 | 先在业务层约束投影，强一致字段优先安全拒绝；实测确切字符边界和中文多字节，与文件加载字节限制区分。 |
| 中 | 索引不是实时文件；重扫之间可能过期；同名符号与 Unicode 搜索行为不能按直觉推断。 | 声明快照与搜索语义，返回所有匹配的分页/限定名，不更改 P1，补回归。 |
| 中 | 源码位置与 budget 有近似：检索片段不等于精确行窗口，Context 预算非真实 tokenizer。 | 不把排名片段当 `read_file` 替代；消费方用索引快照和明确范围核对。 |
| 中 | `ToolRegistry` 在工厂内即冻结；包导入自动注册会破坏默认和用户注入。 | 显式组合、冻结前注册；接线与默认行为作为独立验收项。 |

## 9. 分批实施顺序与范围

1. **2.4-A：搜索与符号。** 固定输入/DTO 契约，实现 `search_code`、`find_symbol` 薄适配；先验证搜索、非 ORM 输出、分页和旧接口回归。
2. **2.4-B：静态依赖与上下文。** 实现 `get_dependencies`、`build_context`；先通过尺寸、引用、预算、性能和错误边界验证，再进入组合。不要把真实静态图写成运行时依赖或调用图。
3. **2.4-C：索引快照读取。** 新增精确索引 Service 查询和 `read_file`；先通过跨仓库、输入验证、类型/大小和分页测试，再接入。若不能满足快照语义，不开启实时回退。
4. **2.4-D：组合与回归。** 显式构造 Registry，验证五个 schema 和真实执行，锁定依赖、API/CLI、异常语义和 Session/Deadline 回归；最后同步文档，是否更换默认 Registry 由验收决定。

**不在本次审计范围：** 任何上述源码、测试、依赖、数据库、API/CLI、注册行为的修改，不执行 Git 提交、推送、PR。**不在推荐的 2.4 实现范围：** 仓库扫描/写入工具、实时文件读取、Shell/执行任意代码、沙箱、认证/多租户、模型接入/Agent Planner/Agent Loop、向量检索、Trace 持久化与评测系统。现有工具基础模块不需要为了这五个适配器重写。
