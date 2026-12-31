# RepoPilot Final Architecture Review (RP-01)

> ⚠️ 历史快照：本文件基线为 `9f2eb91`（search_code 批次），已过时。
> 当前状态以 [resume-evidence-matrix.md](resume-evidence-matrix.md)（基线 `6e6b1b6`）为准。
>
> 只读架构核验。基线：`feature/phase-2-tool-execution` @ `9f2eb91`。
> 本文件只记录当时源码事实，不修改代码、不提交、不推送。

## 1. 结论摘要

RepoPilot 当前是一个**可运行的 Repository Intelligence + 工具执行基础设施**，不是完整的自主 Agent。

| 能力 | 状态 |
| --- | --- |
| Repository 扫描、Python AST、符号/Import 索引、FTS5 关键词检索、静态依赖图、Context Builder | 已实现并有测试 |
| BaseTool / ToolResult / ToolRegistry / ToolPolicy / ToolExecutor / ToolDeadline | 已实现并有测试 |
| `search_code` 内置工具 | 已实现并有真实 SQLite 端到端测试 |
| `read_file` / `find_symbol` / `get_dependencies` / `build_context` 内置工具 | 未实现 |
| Agent Planner / Agent Loop / LLM Function Calling / Patch / Sandbox / Trace 持久化 / Benchmark | 未实现 |
| 用户认证、RBAC、多租户、沙箱 | 未实现 |

当前验证结果：

```text
pytest -q -p no:cacheprovider
480 passed, 1 skipped

pytest --cov=app --cov-branch
TOTAL 2948 statements, 99 missed, 624 branches, 73 partial, 95%
```

跳过项是 Windows 符号链接权限测试，不视为通过。

## 2. 模块核验表

| 模块 | 源码位置 | 核验内容 | 结论 |
| --- | --- | --- | --- |
| BaseTool | [app/tools/base.py](../app/tools/base.py#L106-L190) | 抽象 `run`、类级元数据、Pydantic 参数模型、定义期校验、无状态实例、JSON Schema 导出 | 已实现 |
| ToolResult | [app/tools/result.py](../app/tools/result.py#L21-L185) | 成功/失败互斥、错误码、JSON 规范化、Path/datetime/Enum 处理、ORM 拒绝 | 已实现 |
| ToolRegistry | [app/tools/registry.py](../app/tools/registry.py#L20-L97) | 注册、重名拒绝、显式替换、精确查询、排序列表、Schema 导出、冻结 | 已实现 |
| ToolPolicy | [app/tools/policy.py](../app/tools/policy.py#L18-L84) | 只读白名单、名称精确匹配、`READ` 权限、默认拒绝 | 已实现 |
| ToolExecutor | [app/tools/executor.py](../app/tools/executor.py#L248-L468) | 查询、校验、授权、Session、执行、异常映射、结果规范化、输出限制、日志 | 已实现 |
| ToolDeadline | [app/tools/executor.py](../app/tools/executor.py#L70-L126) | 单调时钟、执行前检查、返回后检查、ContextVar 恢复 | 已实现 |
| 结构化日志 | [app/core/logging.py](../app/core/logging.py#L21-L112) | request/task/trace 上下文、JSON/Text、递归键名与自由文本脱敏 | 已实现 |
| 工具执行日志 | [app/tools/executor.py](../app/tools/executor.py#L291-L388) | `tool.execution.started/completed/failed`、耗时、输出字符数、错误码、参数键名 | 已实现 |
| API 注入 | [app/main.py](../app/main.py#L25-L68)、[app/api/dependencies.py](../app/api/dependencies.py#L45-L73) | 应用级冻结 Registry、请求级 Executor、无全局可变执行状态 | 已实现 |
| `search_code` | [app/tools/repository/search_code.py](../app/tools/repository/search_code.py#L16-L109) | 参数契约、Service 复用、显式结果投影 | 已实现 |

## 3. 五个核心模块调用关系图

```mermaid
flowchart LR
    Caller[API / CLI / future Agent] --> Executor[ToolExecutor]
    Executor --> Registry[ToolRegistry]
    Executor --> Base[BaseTool.validate]
    Executor --> Policy[ToolPolicy.authorize]
    Executor --> Deadline[ToolDeadline.check]
    Executor --> DB[DatabaseManager.session_scope]
    Executor --> Factory[build_repository_service]
    Factory --> Service[RepositoryService]
    Base --> Tool[SearchCodeTool.run]
    Tool --> Service
    Service --> SQLite[(SQLite / FTS5)]
    Tool --> Result[ToolResult]
    Executor --> Result
    Executor --> Logs[Structured logs]
```

真实执行顺序（`search_code` 为例）：

```text
caller
  -> ToolExecutor.execute("search_code", raw_args)
     1. ToolRegistry.get("search_code")
     2. SearchCodeTool.validate(raw_args)        # Pydantic -> ToolValidationError
     3. ToolPolicy.authorize(tool)               # allowlist + READ
     4. ToolDeadline.check()                     # before session
     5. DatabaseManager.session_scope()
     6. build_repository_service(session, database, settings)
     7. SearchCodeTool.run(args, service)
          -> RepositoryService.search(...)
     8. ToolDeadline.check()                     # after run, before commit
     9. normalize_json_value + output limit
    10. ToolResult(success/error, execution_time_ms, truncated, metadata)
```

关键边界：

- `ToolRegistry` 是应用级、冻结、只读共享的。
- `ToolExecutor` 是请求/任务级短生命周期对象。
- `BaseTool` 实例无状态；`run()` 每次接收 `RepositoryService`。
- `RepositoryService` 与 SQLAlchemy `Session` 只在单次 `session_scope()` 内存在。
- `ToolResult` 是唯一允许离开执行器的结果形态。

## 4. 十个技术问题的源码依据与解释

### 4.1 为什么 BaseTool 使用类级元数据？

**源码**：[base.py:109-117](../app/tools/base.py#L109-L117) 声明 `name/description/args_model/permission/timeout_seconds/max_output_chars` 为 `ClassVar`；[base.py:119-121](../app/tools/base.py#L119-L121) 在 `__init_subclass__` 中做定义期校验；[base.py:123-127](../app/tools/base.py#L123-L127) 拒绝实例属性赋值。

**解释**：工具的身份、描述、参数模型、权限和资源上限是**定义期常量**，不是某次请求的状态。放在类级：

- 注册时无需实例化即可校验；
- Schema 导出稳定、可缓存；
- 同一冻结 Registry 可被多请求共享；
- 实例保持无状态，避免把 Session/Service/请求上下文带进并发执行；
- 工具作者不能在运行时偷偷改 `name`/`permission` 绕过策略。

### 4.2 为什么 ToolRegistry 需要 freeze？

**源码**：[registry.py:27-36](../app/tools/registry.py#L27-L36) 的 `is_frozen/freeze`；[registry.py:38-64](../app/tools/registry.py#L38-L64) 在冻结后拒绝注册；[main.py:37-39](../app/main.py#L37-L39) 在应用创建边界冻结；[test_tool_registry.py:299-383](../tests/unit/test_tool_registry.py#L299-L383) 验证幂等、拒绝修改和只读查询。

**解释**：Registry 是应用级共享对象。若请求期间仍可注册/替换，会出现：

- 并发请求看到不同工具集合；
- Schema 导出与执行时工具不一致；
- 某请求替换了全局工具，造成跨请求污染；
- 安全边界被动态放宽。

`freeze()` 把“启动期组装”和“运行期只读”分开，冻结后仍可 `get/has_tool/list_tools/export_tool_schemas`。

### 4.3 为什么 ToolExecutor 不应该由 Tool 自己管理 Session？

**源码**：[executor.py:5-10](../app/tools/executor.py#L5-L10) 明确 Executor 拥有 Session；[executor.py:306-313](../app/tools/executor.py#L306-L313) 用 `session_scope()` 包住 `run()`；[database.py:73-85](../app/core/database.py#L73-L85) 统一 commit/rollback/close；[base.py:184-190](../app/tools/base.py#L184-L190) 只把 `RepositoryService` 传给 `run()`。

**解释**：SQLAlchemy `Session` 不是线程安全的，也不能跨请求/任务共享。如果工具自己创建或保存 Session：

- 工具实例可能长期持有连接，造成泄漏；
- 并发执行可能共享同一个 Session；
- 事务边界分散到每个工具，无法统一提交/回滚；
- 工具可能绕过统一异常映射和日志。

由 Executor 管理，可以保证每次执行独立 Session、失败回滚、最终关闭，并让工具只依赖 Service。

### 4.4 ToolPolicy 和真正的 RBAC 有什么区别？

**源码**：[policy.py:1-6](../app/tools/policy.py#L1-L6) 明确不是认证/RBAC/沙箱；[policy.py:18-26](../app/tools/policy.py#L18-L26) 只是五个名称的白名单；[policy.py:47-84](../app/tools/policy.py#L47-L84) 只检查 `BaseTool`、名称、`READ`，`context` 被忽略。

**解释**：

- **ToolPolicy** 回答“这个工具定义是否允许执行”，是**能力白名单**。
- **RBAC** 需要用户、角色、权限、资源/租户关系、授权决策和审计；当前没有用户身份、认证、租户、角色存储或请求级主体。
- 当前 Policy 不能阻止同一进程内的任意 Python 代码，也不是沙箱；它只约束通过 Executor 注册的工具名称与权限。

### 4.5 为什么同步函数无法被协作式 Deadline 强制中断？

**源码**：[executor.py:15-19](../app/tools/executor.py#L15-L19) 明确“不合作的工具不能被中断”；[executor.py:70-110](../app/tools/executor.py#L70-L110) 的 `ToolDeadline` 只提供 `check()`；[base.py:184-190](../app/tools/base.py#L184-L190) 的 `run()` 是同步抽象方法；[test_tool_executor.py:592-629](../tests/unit/test_tool_executor.py#L592-L629) 覆盖“工具不检查 deadline、运行超时后正常返回”的回归。

**解释**：Python 没有安全、可移植的方式强行终止一个正在执行的同步线程。`deadline.check()` 只能在代码主动调用时抛异常；如果工具不调用，Executor 只能等它返回。当前实现没有使用线程池、Future 强制超时或异步取消，也没有声称可以强制终止。超时语义是：执行前检查；返回后立即检查；不合作的迟到结果被拒绝。

### 4.6 为什么要在 tool.run() 返回之后再次检查 Deadline？

**源码**：[executor.py:309-313](../app/tools/executor.py#L309-L313) 在 `output = tool.run(...)` 后、Session 提交前调用 `deadline.check()`；[executor.py:314-317](../app/tools/executor.py#L314-L317) 将超时交给统一异常映射；[test_tool_executor.py:592-629](../tests/unit/test_tool_executor.py#L592-L629) 验证 `success=False`、`tool_timeout`、不返回工具数据、Session 回滚并关闭。

**解释**：只在执行前检查，无法发现“工具运行期间超过 deadline、但正常返回”的情况，会把它包装成成功结果。返回后、提交前检查可以在结果进入 `ToolResult` 和数据库提交之前识别超时，并走统一的回滚/关闭路径。

### 4.7 ToolResult 为什么要做 JSON 规范化？

**源码**：[result.py:33-99](../app/tools/result.py#L33-L99) 递归规范化；[result.py:155-166](../app/tools/result.py#L155-L166) 对 `data/metadata` 做 before validator；[result.py:175-185](../app/tools/result.py#L175-L185) 强制成功/失败互斥。

**解释**：工具输出最终要交给 API、日志或 LLM。规范化保证：

- `datetime/date/time` 转 ISO 字符串；
- 相对 `Path` 转 POSIX 字符串，绝对路径和 `..` 被拒绝；
- `Enum`、`set/tuple`、嵌套 Pydantic 转普通 JSON 值；
- ORM、Session、异常、bytes、任意对象被拒绝；
- 成功结果不能同时带 error，失败结果必须带 error 且不能带 data；
- 非有限浮点数被拒绝。

这样调用方拿到的是稳定、可序列化、无数据库内部对象的 payload。

### 4.8 为什么不能直接把 ORM 对象返回给 Agent？

**源码**：[result.py:87-89](../app/tools/result.py#L87-L89) 明确拒绝 `_sa_instance_state`；[result.py:70-71](../app/tools/result.py#L70-L71) 拒绝异常对象；[search_code.py:60-91](../app/tools/repository/search_code.py#L60-L91) 对 `SearchResponse` 做显式字段投影；[test_search_code_tool_app.py:159-194](../tests/integration/test_search_code_tool_app.py#L159-L194) 验证真实索引结果可 JSON 序列化且不含绝对路径/Session。

**解释**：ORM 对象：

- 绑定 Session 生命周期，离开 Session 后可能无法安全访问；
- 可能触发延迟加载，产生额外查询或 `DetachedInstanceError`；
- 暴露主键、外键、关系、内部状态和绝对路径；
- 不是 JSON 可序列化对象；
- 让 Agent 依赖数据库 schema，破坏工具边界。

因此工具必须在 Session 有效期内完成字段投影，只返回普通 DTO/dict。

### 4.9 输出大小限制和执行资源限制有什么区别？

**源码**：[executor.py:390-437](../app/tools/executor.py#L390-L437) 按紧凑 JSON 字符数裁剪/拒绝；[executor.py:15-19](../app/tools/executor.py#L15-L19)、[executor.py:100-110](../app/tools/executor.py#L100-L110) 描述协作式 deadline；[config.py:79-80](../app/core/config.py#L79-L80) 的 `tool_timeout_seconds` 与 `tool_max_output_chars`。

**解释**：

- **输出大小限制**是**结果交付后**的字符数约束，防止 LLM 上下文/API 响应/日志过大；它发生在工具已经执行、结果已经生成之后。
- **执行资源限制**应约束 CPU、内存、数据库扫描、文件读取、运行时间等执行过程；当前只有协作式 deadline，且不能中断同步执行。
- 因此 `tool_max_output_chars` 不是“搜索成本上限”，也不能替代硬超时/沙箱。大型仓库上的同步 SQL/LIKE 扫描仍可能较慢。

### 4.10 当前系统为什么还不能称为完整 Agent？

**源码/文档**：[README.md](../README.md#L28-L43) 明确 P2 仅部分完成；[docs/architecture.md](../docs/architecture.md#L99-L150) 描述工具执行生命周期与未实现能力；[app/tools/repository/search_code.py](../app/tools/repository/search_code.py) 只有 `search_code` 一个内置工具；[app/tools/policy.py:18-26](../app/tools/policy.py#L18-L26) 只是只读白名单。

**解释**：完整 Agent 至少需要：

- 规划/任务分解（Planner）；
- 多轮 Agent Loop；
- 真实 LLM Function Calling 链；
- 五个内置工具（当前只有 `search_code`）；
- 代码修改/Patch/测试执行/验证；
- 沙箱、权限/认证、Trace 持久化、评测；
- 失败恢复与重试。

当前具备的是“Repository Intelligence + 工具执行基础设施 + 一个只读搜索工具”，不是自主 Agent。

## 5. 已知限制清单

### 5.1 功能限制

- 仅 `search_code` 一个内置工具；`read_file`、`find_symbol`、`get_dependencies`、`build_context` 未实现。
- 检索仅关键词：FTS5 + SQL `LIKE` 回退；语义检索只有接口和 `available=false` 降级，没有 Embedding/向量库。
- 依赖分析是静态 Python import 图，不是运行时调用图/包安装验证。
- Context Builder 使用字符级 token 估算（约 4 字符/token），不是模型 tokenizer。
- `search_code` 不支持 `file_path`/`language` 过滤；`total` 是返回条数，不是全库命中数。
- 没有 Agent Planner/Loop、LLM 调用、Function Calling 执行、Patch、Shell、Sandbox、Trace 持久化、Benchmark、多 Agent/UI。
- 没有用户认证、RBAC、多租户、全局仓库白名单；API 仍应只绑定 loopback。

### 5.2 执行/资源限制

- Deadline 是协作式的：执行前检查 + 返回后检查；不能强制终止不合作的同步工具。
- 输出限制是结果字符数裁剪/拒绝，不约束工具执行期间的 CPU/内存/SQL 扫描成本。
- Registry/Executor 的并发安全依赖“Registry 冻结 + Tool 实例无状态 + 每次执行独立 Session”；没有对任意第三方工具代码的沙箱隔离。
- SQLite 单写者；长扫描与读请求并发时可能受写锁影响（未做压力验证）。

### 5.3 工程/环境限制

- Windows 符号链接测试因权限跳过；实现存在但该环境无法验证。
- `ruff format --check .` 会命中既有 `docs/reports/P1.md` 的 Markdown Python 代码块；这是历史文档格式问题，不是本次代码问题。代码路径 `ruff format --check app tests scripts` 通过。
- 默认应用 Registry 现在包含 `search_code`；依赖“默认空 Registry”的调用方应显式注入自定义 Registry。
- 集成测试文件命名为 `test_search_code_tool_app.py`，避免与 unit 测试 basename 冲突。

## 6. 验证证据

| 检查 | 结果 |
| --- | --- |
| `pytest -q -p no:cacheprovider` | 480 passed, 1 skipped |
| 覆盖率（`--cov=app --cov-branch`） | 95%（2948 statements, 99 missed, 624 branches, 73 partial） |
| `app/tools/executor.py` | 100% |
| `app/tools/registry.py` | 100% |
| `app/tools/repository/search_code.py` | 100% |
| `app/tools/base.py` | 97.8% |
| `app/tools/policy.py` | 94.6% |
| `app/tools/result.py` | 98.9% |
| `ruff check .` | 通过 |
| `ruff format --check app tests scripts` | 通过（87 files） |
| `ruff format --check .` | 仅既有 `docs/reports/P1.md` 非零 |
| `pip check` | 无损坏依赖 |

核心测试文件：

- [test_tool_base.py](../tests/unit/test_tool_base.py)（49）
- [test_tool_result.py](../tests/unit/test_tool_result.py)（49）
- [test_tool_registry.py](../tests/unit/test_tool_registry.py)（34）
- [test_tool_policy.py](../tests/unit/test_tool_policy.py)（15）
- [test_tool_executor.py](../tests/unit/test_tool_executor.py)（60）
- [test_search_code_tool.py](../tests/unit/test_search_code_tool.py)（30）
- [test_search_code_tool_app.py](../tests/integration/test_search_code_tool_app.py)（11）
- [test_repository_api.py](../tests/integration/test_repository_api.py)（17）
- [test_repository_cli.py](../tests/integration/test_repository_cli.py)（8）

## 7. 最终结论

RepoPilot 当前的核心架构是清晰的：**BaseTool 定义契约，ToolRegistry 管理应用级工具集合，ToolPolicy 做只读能力白名单，ToolExecutor 负责请求级执行与 Session 生命周期，ToolDeadline 提供协作式超时边界，ToolResult 统一 JSON 安全结果。** 该基础设施已经通过真实 SQLite、真实临时仓库和 480 项测试验证。

它还不是完整 Agent：只实现了一个只读 `search_code` 工具，缺少 Planner、Agent Loop、真实 LLM Function Calling、其余四个内置工具、Patch/Sandbox/Trace/Benchmark 等。任何简历或对外描述都应与这一边界一致。
