# RepoPilot Resume Evidence Matrix (RP-02)

> 只读核验。基线：`feature/phase-2-tool-execution` @ `9f2eb91`。
> 本文件只记录当前源码、测试与运行结果，不代表新增开发。

## 1. 状态定义

| 状态 | 含义 |
| --- | --- |
| TESTED | 已实现，并由自动化测试覆盖；可在当前环境运行 |
| IMPLEMENTED | 已实现，但测试证据不完整或仅部分路径覆盖 |
| PARTIALLY IMPLEMENTED | 只完成了能力子集 |
| DESIGNED ONLY | 只有接口/文档/降级状态，没有真实实现 |
| NOT IMPLEMENTED | 当前源码中不存在 |

## 2. 简历能力核验矩阵

| # | 简历表述 | 状态 | 源码证据 | 测试证据 | 可运行 | 说明 / 过度风险 |
| ---: | --- | --- | --- | --- | --- | --- |
| 1 | Python AST 代码解析 | TESTED | [python_parser.py](../app/repository/parsers/python_parser.py) | [test_python_parser.py](../tests/unit/repository/test_python_parser.py)（12） | 是 | 解析模块/类/函数/方法/嵌套/async/参数/装饰器/import；仅 Python |
| 2 | 全量仓库扫描与文件分类 | TESTED | [scanner.py](../app/repository/scanner.py)、[filters.py](../app/repository/filters.py)、[file_classifier.py](../app/repository/file_classifier.py) | [test_scanner.py](../tests/unit/repository/test_scanner.py)（17）、[test_filters.py](../tests/unit/repository/test_filters.py) | 是 | 跳过 symlink、敏感文件、隐藏目录、大小/深度/数量限制；不是沙箱 |
| 3 | 增量索引 | TESTED | [index_service.py](../app/repository/indexer/index_service.py) | [test_index_service.py](../tests/unit/repository/test_index_service.py)（11） | 是 | 内容哈希复用、变更文件重解析、删除级联、FTS 重建 |
| 4 | FTS5 搜索 | TESTED | [symbol_index.py](../app/repository/indexer/symbol_index.py) | [test_symbol_index.py](../tests/unit/repository/test_symbol_index.py)（11）、[test_retrieval.py](../tests/unit/repository/test_retrieval.py)（12） | 是 | FTS5 + SQL `LIKE` 回退；不是语义/向量搜索 |
| 5 | 静态 Import 依赖图 | TESTED | [analyzer.py](../app/repository/dependency/analyzer.py)、[graph.py](../app/repository/dependency/graph.py) | [test_dependency.py](../tests/unit/repository/test_dependency.py)（10） | 是 | 仅静态 import，不是运行时调用图/包安装验证 |
| 6 | Repository Context Builder | TESTED | [builder.py](../app/repository/context/builder.py)、[budget.py](../app/repository/context/budget.py) | [test_context.py](../tests/unit/repository/test_context.py)（13） | 是 | 字符级 token 估算（约 4 字符/token），不是模型 tokenizer |
| 7 | FastAPI Repository API | TESTED | [routes/repositories.py](../app/api/routes/repositories.py) | [test_repository_api.py](../tests/integration/test_repository_api.py)（17） | 是 | 无文件正文/绝对根路径；无认证 |
| 8 | Typer CLI | TESTED | [cli.py](../app/cli.py) | [test_repository_cli.py](../tests/integration/test_repository_cli.py)（8） | 是 | 与 API 共享 Service；不是 Agent CLI |
| 9 | BaseTool 工具契约 | TESTED | [base.py](../app/tools/base.py) | [test_tool_base.py](../tests/unit/test_tool_base.py)（49） | 是 | 类级元数据、Pydantic 参数、JSON Schema、无状态实例 |
| 10 | ToolResult 统一结果 | TESTED | [result.py](../app/tools/result.py) | [test_tool_result.py](../tests/unit/test_tool_result.py)（49） | 是 | 成功/失败互斥、JSON 规范化、ORM/绝对路径拒绝 |
| 11 | Tool Registry | TESTED | [registry.py](../app/tools/registry.py) | [test_tool_registry.py](../tests/unit/test_tool_registry.py)（34） | 是 | 注册/重名拒绝/替换/排序/冻结；应用级只读共享 |
| 12 | Tool Policy | TESTED | [policy.py](../app/tools/policy.py) | [test_tool_policy.py](../tests/unit/test_tool_policy.py)（15） | 是 | 只读能力白名单；不是认证/RBAC/沙箱 |
| 13 | Tool Executor | TESTED | [executor.py](../app/tools/executor.py) | [test_tool_executor.py](../tests/unit/test_tool_executor.py)（60）、[test_search_code_tool_app.py](../tests/integration/test_search_code_tool_app.py)（11） | 是 | 查询/校验/授权/Session/执行/异常/输出/日志；当前只接一个内置工具 |
| 14 | Deadline 控制 | TESTED | [executor.py:70-110](../app/tools/executor.py#L70-L110)、[executor.py:309-313](../app/tools/executor.py#L309-L313) | [test_tool_executor.py:592-629](../tests/unit/test_tool_executor.py#L592-L629)、[test_tool_executor.py:538-589](../tests/unit/test_tool_executor.py#L538-L589) | 是 | 协作式超时；不能强制终止同步工具；迟到结果被拒绝 |
| 15 | 结构化日志 | TESTED | [logging.py](../app/core/logging.py)、[executor.py:291-388](../app/tools/executor.py#L291-L388) | [test_logging.py](../tests/unit/test_logging.py)（17）、executor 日志测试 | 是 | request/task/trace 上下文、JSON/Text、递归脱敏；不是 Trace 持久化 |
| 16 | Session 生命周期管理 | TESTED | [database.py:73-85](../app/core/database.py#L73-L85)、[executor.py:306-313](../app/tools/executor.py#L306-L313) | [test_tool_executor.py:398-495](../tests/unit/test_tool_executor.py#L398-L495) | 是 | 每次执行独立 Session；成功 commit、异常 rollback、最终 close |
| 17 | search_code 内置工具 | TESTED | [search_code.py](../app/tools/repository/search_code.py) | [test_search_code_tool.py](../tests/unit/test_search_code_tool.py)（30）、[test_search_code_tool_app.py](../tests/integration/test_search_code_tool_app.py)（11） | 是 | 真实临时 Repository + SQLite + 索引端到端；关键词检索 |
| 18 | 五个内置 Repository Tools | PARTIALLY IMPLEMENTED | 仅 [search_code.py](../app/tools/repository/search_code.py) | 仅 search_code 测试 | 部分 | `read_file`、`find_symbol`、`get_dependencies`、`build_context` **NOT IMPLEMENTED**；不能写“五个工具已完成” |
| 19 | Semantic / Embedding / Vector Search | DESIGNED ONLY | [semantic_search.py](../app/repository/retrieval/semantic_search.py) | [test_retrieval.py:169-208](../tests/unit/repository/test_retrieval.py#L169-L208) 验证降级 | 否 | 只有 `EmbeddingProvider` 协议和 `available=false` 状态；无 provider/向量库 |
| 20 | Agent Planner / Agent Loop | NOT IMPLEMENTED | 无对应源码 | 无 | 否 | README/架构明确 P3 计划 |
| 21 | LLM Function Calling 真实模型调用链 | NOT IMPLEMENTED | 只有 `BaseTool.json_schema()` 导出 | Schema 测试 | 否 | 未调用任何 LLM；没有 function-call 执行循环 |
| 22 | Patch Engine | NOT IMPLEMENTED | 无 | 无 | 否 | 计划 P4 |
| 23 | Sandbox / Shell 执行 | NOT IMPLEMENTED | 无 | 无 | 否 | 计划 P5；现有 Policy 不是沙箱 |
| 24 | Trace 持久化 | NOT IMPLEMENTED | 只有结构化日志 | 日志测试 | 否 | 日志不是持久化 Trace/回放 |
| 25 | Benchmark Evaluator | NOT IMPLEMENTED | 无 | 无 | 否 | 计划 P7 |
| 26 | 多 Agent / Web UI | NOT IMPLEMENTED | 无 | 无 | 否 | 计划 P8 |
| 27 | 用户认证 / RBAC / 多租户 | NOT IMPLEMENTED | 无 | 无 | 否 | ToolPolicy 只是工具能力白名单；API 应保持 loopback |
| 28 | 95% Coverage | TESTED | [pyproject.toml](../pyproject.toml#L81-L93) | 本次实跑见 §3 | 是 | **95% 总覆盖率（启用 branch 统计）**；不是“95% line-only” |

## 3. 实际运行证据

### 3.1 全量测试

```text
python -m pytest -q -p no:cacheprovider
480 passed, 1 skipped in 34.85s
```

- 跳过：`tests/unit/repository/test_scanner.py:98`，Windows 环境不允许创建符号链接。
- 未把跳过项写成通过。
- 测试使用真实临时 Repository、真实 SQLite、真实 AST、真实 HTTP/CLI；`search_code` 集成测试使用真实索引和真实 `ToolExecutor`。
- 无外部网络依赖。

### 3.2 覆盖率

```text
pytest --cov=app --cov-branch --cov-report=term
TOTAL 2948 statements, 99 missed, 624 branches, 73 partial, 95%
```

| 模块 | 覆盖率 |
| --- | ---: |
| `app/tools/executor.py` | 100% |
| `app/tools/registry.py` | 100% |
| `app/tools/repository/search_code.py` | 100% |
| `app/tools/base.py` | 97.8% |
| `app/tools/policy.py` | 94.6% |
| `app/tools/result.py` | 98.9% |

### 3.3 质量命令

| 命令 | 结果 |
| --- | --- |
| `ruff check .` | 通过 |
| `ruff format --check app tests scripts` | 通过（87 files） |
| `ruff format --check .` | 仅既有 `docs/reports/P1.md` 的 Markdown Python 代码块非零；本批次未修改该文件 |
| `pip check` | 无损坏依赖 |

## 4. 简历安全表述建议

可以使用：

- 构建了 Repository-aware 的代码智能与工具执行基础设施：Python AST 解析、增量 SQLite/FTS5 索引、静态 Import 依赖图、确定性 Context Builder、FastAPI/CLI。
- 设计了统一工具契约：BaseTool、ToolResult、ToolRegistry、只读 ToolPolicy、同步 ToolExecutor、协作式 ToolDeadline、JSON 安全结果与结构化执行日志。
- 实现 `search_code` 内置 Repository Tool，并通过真实 SQLite + 临时 Repository 的端到端测试。
- 480 项自动化测试通过（1 项因 Windows symlink 权限跳过），95% 总覆盖率（启用 branch 统计），Ruff/pip check 通过。

## 5. 不应出现的表述

以下说法与当前源码不一致，简历/面试中应避免：

- “实现五个 Repository Tools” → 只实现了 `search_code`，其余四个未实现。
- “完整 Agent / 自主 Agent” → 只有工具执行基础设施，没有 Planner/Agent Loop/LLM Function Calling。
- “语义检索 / Embedding / 向量搜索” → 只有接口和不可用降级。
- “硬超时 / 强制终止同步工具” → Deadline 是协作式的，不能中断不合作工具。
- “RBAC / 用户认证 / 多租户 / 沙箱” → 未实现；ToolPolicy 只是只读工具白名单。
- “运行时依赖图 / 函数调用图” → 只有静态 Import 图。
- “文件内容 API / 完整源码返回” → 文件 API 不返回正文；`search_code` 只返回片段。
- “Trace 持久化 / Benchmark 评测 / Patch Engine” → 未实现。
- “95% line coverage” → 应说“95% 总覆盖率（启用 branch 统计）”，避免口径夸大。

## 6. Git 状态

```text
branch: feature/phase-2-tool-execution
HEAD:   9f2eb91
```

本文件与 [final-architecture-review.md](final-architecture-review.md) 是本次只读核验新增的文档；未修改源代码、未提交、未推送。工作区只应出现这两个未跟踪文档。

## 7. 结论

RepoPilot 的 Repository Intelligence 和 Tool Execution Infrastructure 是真实实现、可运行、有测试的；`search_code` 是当前唯一完成的内置 Repository Tool。简历应把它描述为“Repository-aware 代码智能 + 工具执行基础设施 + 一个只读搜索工具”，而不是完整自主 Agent 或五个工具全部完成。95% 覆盖率、480 项测试、真实 SQLite/FTS5、Tool Registry/Executor/Deadline 均有对应源码和测试证据。
