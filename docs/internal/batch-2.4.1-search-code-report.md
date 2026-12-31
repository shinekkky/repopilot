# RepoPilot Batch 2.4.1 — search_code Built-in Tool Report

> ⚠️ 历史快照：本批次只实现了 `search_code`，已过时。当前五个 Repository Tools
> 均已实现，以 [resume-evidence-matrix.md](resume-evidence-matrix.md) 为准。

## 1. 实现概述

本批次只实现了一个内置 Repository Tool：`search_code`。

- **已实现**：`SearchCodeArgs`、`SearchCodeTool`、仓库工具注册工厂，以及默认应用 Registry 的注册与冻结。
- **已测试**：真实 SQLite + 真实临时 Repository 的端到端搜索；参数校验、策略授权、错误映射、输出裁剪、deadline 前置检查、Session 生命周期，以及原有全量回归。
- **仅设计**：审计报告中讨论过的 `file_path` / `language` 过滤、实时文件读取、图/上下文工具、更细的资源预算。
- **未实现**：`read_file`、`find_symbol`、`get_dependencies`、`build_context`，以及 Agent Runtime、LLM/Function Calling 链、Embedding/Vector Search、Patch Engine、Sandbox 等。

本工具是对现有 `RepositoryService.search()` 的薄适配，没有第二套搜索算法，没有语义检索，也不访问数据库或文件系统。

## 2. 新增和修改文件

| 文件 | 类型 | 作用 |
| --- | --- | --- |
| `app/tools/repository/__init__.py` | 新增 | 导出工具与 `build_repository_tool_registry()` |
| `app/tools/repository/search_code.py` | 新增 | `SearchCodeArgs`、`SearchCodeTool` 与显式结果投影 |
| `tests/unit/test_search_code_tool.py` | 新增 | 参数、schema、策略、投影、异常与 JSON 安全测试 |
| `tests/integration/test_search_code_tool_app.py` | 新增 | 默认注册、真实索引执行、错误映射、裁剪、deadline 与 Session 生命周期 |
| `app/main.py` | 修改 | 未注入 Registry 时构建并冻结 `search_code` 默认 Registry |
| `tests/integration/test_app_factory.py` | 修改 | 默认 Registry 断言由“空”更新为“包含 search_code” |
| `README.md` | 修改 | 状态、参数/输出、调用方式与路线图 |
| `docs/architecture.md` | 修改 | P2 生命周期、注册状态、模块职责与剩余工具状态 |
| `docs/batch-2.4.1-search-code-report.md` | 新增 | 本报告 |

本批次没有修改 `app/services/repository_service.py`、`app/services/factory.py`、`app/repository/` 下的检索/索引实现、数据库结构、API 路由、CLI 或依赖文件。

集成测试文件名为 `test_search_code_tool_app.py`，而不是任务建议的 `test_search_code_tool.py`：pytest 默认 import 模式下，unit 与 integration 两个同名 basename 会冲突；这与 Batch 2.3 的测试命名处理一致。

## 3. SearchCodeArgs 参数契约

```text
repository_id : str, required, 1..64 chars, stripped, non-blank
query         : str, required, 1..500 chars, stripped, non-blank
limit         : int, optional, default 10, 1..50
```

实现：`ConfigDict(extra="forbid", strict=True)`。

- `strict=True` 拒绝类型转换，例如字符串 `"10"` 或布尔值 `true` 不会被当作整数接受。
- 额外字段被拒绝，因此 `file_path` 和 `language` 会得到验证错误，而不是被静默忽略。
- 这两个过滤参数没有加入契约，因为当前 `RepositoryService.search()` 不支持它们；没有虚构过滤能力。
- 明确的 `limit` 上限为 50；若运行时 `repository_max_search_limit` 更低，Service 仍会拒绝超限请求。

## 4. SearchCodeTool 实现

```text
class SearchCodeTool(BaseTool):
    name = "search_code"
    description = "Search indexed repository code with keyword retrieval."
    args_model = SearchCodeArgs
    permission = ToolPermission.READ

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        ...
```

`run()`：

1. 将已验证参数视为 `SearchCodeArgs`。
2. 调用 `service.search(repository_id, query, limit=limit)`。
3. 将 `SearchResponse` 投影为普通 `dict` / `list`。
4. 不创建 Session、不获取数据库连接、不读取文件、不写全局状态。

工具没有覆盖 `timeout_seconds` 或 `max_output_chars`，因此继承执行器的全局配置。

## 5. RepositoryService 复用情况

复用的真实入口：`RepositoryService.search(repository_id, query, *, limit=None)`。

- 仓库存在性检查、空查询检查、配置上限检查、关键词检索和排序全部由现有 Service 完成。
- 工具只负责参数契约与结果投影。
- 底层仍是 FTS5 + SQL `LIKE` 回退的关键词检索；语义检索不可用。
- 没有新增 Service 方法，没有改变原有 API/CLI 语义。

## 6. Registry 集成情况

- `build_repository_tool_registry()` 创建一个未冻结的 Registry，并注册 `SearchCodeTool`。
- `create_app(settings=None, registry=None)` 在未注入 Registry 时调用该工厂，然后在应用初始化边界调用 `freeze()`。
- 注入 Registry 时仍原样使用，不合并内置工具；注入的 Registry 也在应用边界冻结。
- 不存在模块级全局可变 Registry，也不在请求期间注册工具。
- 这是本批次唯一有意的默认行为变化：`create_app()` 的默认 Registry 从空变为 `{"search_code"}`。`create_app(settings=None, registry=None)` 的参数语义（未注入则创建应用自有 Registry）保持不变。原 `test_app_has_a_frozen_default_tool_registry` 已按新契约更新，而不是删除或弱化。

## 7. ToolPolicy 授权情况

- `READ_ONLY_TOOLS` 已包含 `search_code`，无需修改白名单。
- `SearchCodeTool.permission` 为 `ToolPermission.READ`。
- `ToolPolicy().authorize(SearchCodeTool())` 通过。
- 非白名单工具仍被拒绝（集成测试用 `off_list_probe` 验证）。
- 策略仍是工具能力白名单，不是用户认证、RBAC 或沙箱。

## 8. Executor 端到端调用链

```text
application.state.tool_registry (frozen, contains search_code)
        |
ToolExecutor.execute("search_code", args)
        |
1. registry.get("search_code")
2. SearchCodeTool.validate(args)          # Pydantic / ToolValidationError
3. ToolPolicy.authorize(tool)             # READ + allowlist
4. ToolDeadline.check()                   # before session
5. database.session_scope()
6. build_repository_service(session, database, settings)
7. SearchCodeTool.run(args, service)
8. deadline.check() immediately after run # before commit
9. normalize_json_value + output limit
10. ToolResult(success/error, execution_time_ms, truncated, metadata)
```

验证失败发生在 Session 创建之前；工具异常由 `session_scope` 回滚并关闭，再由执行器映射为 `ToolResult.error`。Batch 2.3.1 的返回后 deadline 检查未被修改，相关测试继续通过。

## 9. 输出数据结构

成功结果位于 `ToolResult.data`：

```json
{
  "repository_id": "repo-id",
  "query": "calculate_total",
  "total": 1,
  "retrieval_mode": "keyword_only",
  "semantic_status": {
    "available": false,
    "provider": null,
    "model": null,
    "dimension": null,
    "reason": "No embedding provider is configured; keyword retrieval remains active"
  },
  "results": [
    {
      "file_path": "orders.py",
      "symbol_id": "0123456789abcdef0123456789abcdef",
      "symbol_name": "calculate_total",
      "symbol_type": "function",
      "qualified_name": "orders.calculate_total",
      "signature": "def calculate_total(amount: float) -> float",
      "start_line": 3,
      "end_line": 5,
      "score": 0.65,
      "match_reason": "symbol name exactly matches query",
      "snippet": "..."
    }
  ]
}
```

- 输出使用真实 `SearchResult` 字段，没有伪造 `match_type`、行号或符号名。
- `file_path` 是索引中的仓库相对路径；没有绝对根路径。
- `symbol_id` 对文件级结果可为 `null`。
- `total` 是本次返回的结果数量，不是全库命中总数。
- `semantic_status.available` 当前始终为 `false`；不宣传语义、Embedding 或向量检索。
- 未返回 ORM、Session、连接或完整源码文件。

## 10. 资源限制

已限制：

- 查询长度：1–500 字符。
- 返回条数：工具层 `1..50`，Service 还受 `repository_max_search_limit` 约束（默认 50）。
- 候选获取：底层 FTS/LIKE 路径按 `limit*4` 获取候选后排序截断。
- 片段长度：现有检索器默认 600 字符。
- 最终输出：执行器全局 `tool_max_output_chars`（默认 200,000），按紧凑 JSON 字符数裁剪或拒绝。

未解决：

- 搜索没有独立的硬时间预算；deadline 只能在执行前/返回后检查，不能中断正在执行的同步 SQL/LIKE 扫描。大型仓库上的 `LIKE` 成本仍可能较高。
- `total` 不是全库命中数，也没有 offset/分页。
- 输出裁剪可能按通用算法裁剪结果字段；本工具没有在内部实现额外的语义截断。

这些限制已在 README/架构文档和本报告中明确记录，未把最终 JSON 截断描述成搜索过程成本上限。

## 11. 测试覆盖

### 单元测试（30 个）

`tests/unit/test_search_code_tool.py`：

- 参数默认值、去空白、必填、长度、范围、严格类型、额外字段拒绝。
- `ToolValidationError` 包装、非 Mapping 输入。
- 工具元数据、`READ` 权限、Policy 授权。
- JSON Schema 的 function 结构、required、limit 边界。
- 正常结果、空结果、多结果顺序、文件级 `symbol_id=None`。
- Service 异常向工具调用方传播。
- 输出 JSON 可序列化、只含普通数据、可构造 `ToolResult`。

### 集成测试（11 个）

`tests/integration/test_search_code_tool_app.py`：

- 默认应用 Registry 包含并冻结 `search_code`；schema 可导出。
- 注册工厂返回未冻结 Registry。
- Policy 授权 `search_code`、拒绝非白名单工具。
- 真实临时 Repository + 真实 SQLite + 真实索引 + `ToolExecutor` 的端到端搜索。
- 无匹配时成功返回空列表。
- 参数校验失败不创建 Session。
- 仓库不存在时映射 `repository_not_found`。
- 非预期 Service 异常映射为通用 `tool_execution_error`，不泄露堆栈/秘密，Session 关闭。
- 输出超限时 `truncated=True` 且 JSON 长度受限。
- deadline 在 Session 创建前生效。
- 成功/失败路径的 transaction scope 均正常退出；失败路径记录到 `raised`，Session 的 `get_transaction()` 为 `None`。

原有 `test_synchronous_tool_returning_after_deadline_fails_and_closes_session` 保持不变并通过。

### 测试质量

至少一条端到端测试使用真实临时 Repository、真实 SQLite 索引和真实 `RepositoryService`，不是全 Mock。`RecordingDatabase` 只包装真实 `DatabaseManager.session_scope`，用于观测事务作用域；检索本身仍走真实实现。

## 12. 全量测试结果

| 命令 | 退出码 | 结果 |
| --- | ---: | --- |
| `venv python -m pytest tests/unit/test_search_code_tool.py -q` | 0 | 30 passed |
| `venv python -m pytest tests/integration/test_search_code_tool_app.py -q` | 0 | 11 passed |
| `venv python -m pytest -q` | 0 | **480 passed, 1 skipped** |
| `venv python -m ruff check .` | 0 | All checks passed |
| `venv python -m ruff format --check .` | **1** | 仅 `docs/reports/P1.md` 的既有 Markdown 代码块需要重排；本次未修改该文件 |
| `venv python -m ruff format --check app tests scripts` | 0 | 87 files already formatted |
| `venv python -m pip check` | 0 | No broken requirements found |
| `git diff --check` | 0 | 无空白错误（仅有 Windows LF/CRLF 提示） |

跳过项：`tests/unit/repository/test_scanner.py:98`，Windows 环境不允许创建符号链接；如实记录，不视为通过。

## 13. Coverage

命令：`pytest --cov=app --cov-branch --cov-report=term`，覆盖率数据文件重定向到系统临时目录。

- **全库：95%**（2948 statements，99 missed，624 branches，73 partial）。
- `app/tools/repository/search_code.py`：**100%**（34 statements，4 branches，无缺失）。
- `app/tools/executor.py`：100%。
- `app/tools/registry.py`：100%。
- `app/tools/base.py`：97.8%（第 76 行为仅 READ 枚举下的不可达防御分支）。
- `app/tools/policy.py`：94.6%（第 33 行为不可达的 ToolPermission 分支）。
- `app/tools/result.py`：98.9%（第 67–68 行为 `model_dump` 失败防御分支）。

未新增测试依赖，未降低原有覆盖率门槛。

## 14. Ruff 和 pip check

- `ruff check .`：通过，退出码 0。
- `ruff format --check app tests scripts`：通过，退出码 0。
- `ruff format --check .`：退出码 1，仅因既有 `docs/reports/P1.md` 的 Python 代码块格式；该文件不在本批次修改范围内，未擅自格式化。
- `pip check`：通过，无损坏依赖。
- 本批次新增/修改的 Python 文件均通过 Ruff check 与 format check。

## 15. Git status

当前分支：`feature/phase-2-tool-execution`
HEAD：`3d4afb287c2927683eee14e5e860d17c82ac2aa8`

```text
## feature/phase-2-tool-execution...origin/feature/phase-2-tool-execution
 M README.md
 M app/main.py
 M app/tools/executor.py
 M docs/architecture.md
 M tests/integration/test_app_factory.py
 M tests/unit/test_tool_executor.py
?? app/tools/repository/__init__.py
?? app/tools/repository/search_code.py
?? docs/batch-2.4-implementation-audit.md
?? docs/batch-2.4.1-search-code-report.md
?? tests/integration/test_search_code_tool_app.py
?? tests/unit/test_search_code_tool.py
```

归属区分：

- **Batch 2.3.1 原有改动**：`app/tools/executor.py`、`tests/unit/test_tool_executor.py`（本批次未再修改）；`README.md`、`docs/architecture.md` 也含 2.3.1 的既有改动，本批次在其上再次增量修改。
- **Batch 2.4.0 原有产物**：`docs/batch-2.4-implementation-audit.md`（未修改）。
- **Batch 2.4.1 新增**：`app/tools/repository/`、两个测试文件、本报告。
- **Batch 2.4.1 修改**：`app/main.py`、`tests/integration/test_app_factory.py`、`README.md`、`docs/architecture.md`。

暂存区为空；未 `git add`、未 commit、未 push、未创建 PR、未修改远程 main。工作区中 Batch 2.3.1 与 2.4.0 的既有未提交内容均保留。

## 16. 已知问题

1. **默认 Registry 行为变化**：`create_app()` 不再返回空 Registry，而是包含 `search_code`。这是 §7 的明确要求；注入 Registry 的语义未变，原默认空断言已更新。依赖“默认为空”的调用方应改为显式注入 Registry。
2. **没有 `file_path` / `language` 过滤**：底层 Service 不支持；参数模型拒绝这两个字段，而不是静默忽略。若需要过滤，应单独扩展 Service 并补测试，不在本批次临时拼装。
3. **仅关键词检索**：`semantic_status.available` 恒为 `false`；没有 Embedding、向量库或自然语言检索。
4. **搜索成本不是硬上限**：结果条数、片段长度和最终 JSON 有界，但同步 SQL/LIKE 的扫描时间没有强制预算；deadline 只在执行前/返回后检查。大型仓库上仍可能较慢。
5. **行号/片段语义**：结果中的 `start_line`/`end_line` 是检索候选的范围，`snippet` 是围绕查询词的片段，二者不保证逐行精确对齐；`total` 是返回条数，不是全库命中数。
6. **默认 `limit` 上限 50**：工具层固定上限 50；若配置的 `repository_max_search_limit` 更低，Service 仍会拒绝超限；若更高，工具不会自动放宽。
7. **`ruff format --check .` 非零**：唯一原因是既有 `docs/reports/P1.md`，与本批次代码无关；本批次未修改该文件。
8. **集成测试文件名**：使用 `test_search_code_tool_app.py` 以避免与 unit 文件 basename 冲突；测试内容完整。

## 17. 尚未实现的四个工具

以下能力**未实现、未注册、未测试**：

- `read_file`
- `find_symbol`
- `get_dependencies`
- `build_context`

它们仍处于 Batch 2.4.0 审计中的设计/计划状态。本批次没有注册这些工具，没有创建它们的模块，也没有在 README/架构文档中把它们描述为已完成。Agent Runtime、Agent Loop、LLM/Function Calling 模型调用链、Embedding/Vector Search、Patch Engine、Sandbox、Trace 持久化和 Benchmark Evaluator 同样未实现。

## 验收结论

Batch 2.4.1 的 `search_code` 实现、Registry 集成、Executor 集成、单元测试、集成测试、文档更新和全量回归均已完成并通过。除 `ruff format --check .` 的既有 `docs/reports/P1.md` 问题外，验收命令通过。已停止在 Batch 2.4.1，未进入 Batch 2.4.2。
