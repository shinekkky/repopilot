# RepoPilot Technical Capability Matrix

> 只读核验当前源码、测试与运行结果；不代表新增开发。每一行都映射到可核验的
> 源码与测试证据。

## 1. 状态定义

| 状态 | 含义 |
| --- | --- |
| TESTED | 已实现，并由自动化测试覆盖；可在当前环境运行 |
| IMPLEMENTED | 已实现，但测试证据不完整或仅部分路径覆盖 |
| PARTIALLY IMPLEMENTED | 只完成了能力子集 |
| DESIGNED ONLY | 只有接口/文档/降级状态，没有真实实现 |
| NOT IMPLEMENTED | 当前源码中不存在 |

## 2. 能力核验矩阵

| # | 能力 | 状态 | 源码证据 | 测试证据 | 可运行 | 说明 / 边界 |
| ---: | --- | --- | --- | --- | --- | --- |
| 1 | Python AST 代码解析 | TESTED | [python_parser.py](../app/repository/parsers/python_parser.py) | [test_python_parser.py](../tests/unit/repository/test_python_parser.py)（12） | 是 | 模块/类/函数/方法/嵌套/async/参数/装饰器/import；仅 Python |
| 2 | 全量仓库扫描与文件分类 | TESTED | [scanner.py](../app/repository/scanner.py)、[filters.py](../app/repository/filters.py)、[file_classifier.py](../app/repository/file_classifier.py) | [test_scanner.py](../tests/unit/repository/test_scanner.py)（17）、[test_filters.py](../tests/unit/repository/test_filters.py)（29） | 是 | 跳过 symlink、敏感文件、隐藏目录、大小/深度/数量限制；不是沙箱 |
| 3 | 增量索引 | TESTED | [index_service.py](../app/repository/indexer/index_service.py) | [test_index_service.py](../tests/unit/repository/test_index_service.py)（11） | 是 | 内容哈希复用、变更文件重解析、删除级联、FTS 重建 |
| 4 | FTS5 搜索 | TESTED | [symbol_index.py](../app/repository/indexer/symbol_index.py) | [test_symbol_index.py](../tests/unit/repository/test_symbol_index.py)（11）、[test_retrieval.py](../tests/unit/repository/test_retrieval.py)（12） | 是 | FTS5 + SQL `LIKE` 回退；**不是语义/向量搜索** |
| 5 | 静态 Import 依赖图 | TESTED | [analyzer.py](../app/repository/dependency/analyzer.py)、[graph.py](../app/repository/dependency/graph.py) | [test_dependency.py](../tests/unit/repository/test_dependency.py)（10） | 是 | **仅静态 import，不是运行时调用图/包安装验证** |
| 6 | Repository Context Builder | TESTED | [builder.py](../app/repository/context/builder.py)、[budget.py](../app/repository/context/budget.py) | [test_context.py](../tests/unit/repository/test_context.py)（13） | 是 | 字符级 token 估算，不是模型 tokenizer |
| 7 | FastAPI Repository API | TESTED | [routes/repositories.py](../app/api/routes/repositories.py) | [test_repository_api.py](../tests/integration/test_repository_api.py)（17） | 是 | 无文件正文/绝对根路径；无认证 |
| 8 | Typer CLI | TESTED | [cli.py](../app/cli.py) | [test_repository_cli.py](../tests/integration/test_repository_cli.py)（8）、[test_agent_cli.py](../tests/integration/test_agent_cli.py)（3）、[test_workspace_patch_cli.py](../tests/integration/test_workspace_patch_cli.py)（3）、[test_testing_cli.py](../tests/integration/test_testing_cli.py)（3） | 是 | 与 API 共享 Service；repo/agent/workspace/patch/testing 命令组 |
| 9 | BaseTool 工具契约 | TESTED | [base.py](../app/tools/base.py) | [test_tool_base.py](../tests/unit/test_tool_base.py)（49） | 是 | 类级元数据、Pydantic 参数、JSON Schema、无状态实例 |
| 10 | ToolResult 统一结果 | TESTED | [result.py](../app/tools/result.py) | [test_tool_result.py](../tests/unit/test_tool_result.py)（49） | 是 | 成功/失败互斥、JSON 规范化、ORM/绝对路径拒绝 |
| 11 | Tool Registry | TESTED | [registry.py](../app/tools/registry.py) | [test_tool_registry.py](../tests/unit/test_tool_registry.py)（40） | 是 | 注册/重名拒绝/替换/排序/冻结；应用级只读共享 |
| 12 | Tool Policy | TESTED | [policy.py](../app/tools/policy.py) | [test_tool_policy.py](../tests/unit/test_tool_policy.py)（17） | 是 | 只读能力白名单；**不是认证/RBAC/沙箱** |
| 13 | Tool Executor | TESTED | [executor.py](../app/tools/executor.py) | [test_tool_executor.py](../tests/unit/test_tool_executor.py)（60）、[test_tool_executor_app.py](../tests/integration/test_tool_executor_app.py)（14） | 是 | 查询/校验/授权/Session/执行/异常/输出/日志 |
| 14 | Deadline 控制 | TESTED | [executor.py](../app/tools/executor.py) | [test_tool_executor.py](../tests/unit/test_tool_executor.py)（60） | 是 | 协作式超时；不能强制终止同步工具；迟到结果被拒绝 |
| 15 | 结构化日志 | TESTED | [logging.py](../app/core/logging.py) | [test_logging.py](../tests/unit/test_logging.py)（17） | 是 | request/task/trace 上下文、JSON/Text、递归脱敏；**不是 Trace 持久化** |
| 16 | Session 生命周期管理 | TESTED | [database.py](../app/core/database.py) | executor/服务测试 | 是 | 每次执行独立 Session；成功 commit、异常 rollback、最终 close |
| 17 | search_code 内置工具 | TESTED | [search_code.py](../app/tools/repository/search_code.py) | [test_search_code_tool.py](../tests/unit/test_search_code_tool.py)（30）、[test_search_code_tool_app.py](../tests/integration/test_search_code_tool_app.py)（11） | 是 | 真实临时 Repository + SQLite + 索引端到端；关键词检索 |
| 18 | 五个内置 Repository Tools | TESTED | [repository/](../app/tools/repository/)（search_code、search_symbols、get_dependencies、build_context、repository_summary） | [test_repository_tools.py](../tests/unit/test_repository_tools.py)（10）、[test_repository_tools_app.py](../tests/integration/test_repository_tools_app.py)（6） | 是 | 五个工具均已实现并有测试 |
| 19 | Semantic / Embedding / Vector Search | DESIGNED ONLY | [semantic_search.py](../app/repository/retrieval/semantic_search.py) | 降级路径测试 | 否 | 只有 `EmbeddingProvider` 协议和 `available=false`；无 provider/向量库；**不是向量语义检索** |
| 20 | Agent Planner / Agent Loop | TESTED | [planner.py](../app/agent/planner.py)、[runtime.py](../app/agent/runtime.py)、[state.py](../app/agent/state.py)、[service.py](../app/agent/service.py) | [test_agent_planner.py](../tests/unit/test_agent_planner.py)（16）、[test_agent_runtime.py](../tests/unit/test_agent_runtime.py)（8）、[test_agent_state.py](../tests/unit/test_agent_state.py)（20）、[test_agent_api.py](../tests/integration/test_agent_api.py)（7） | 是 | 默认 **MockPlanner**（确定性）；Agent Loop 有界（max steps/tool calls/timeout） |
| 21 | LLM Function Calling 真实模型调用链 | IMPLEMENTED | [LLMPlanner](../app/agent/planner.py#L276) | [test_agent_runtime.py](../tests/unit/test_agent_runtime.py) 验证无 key 失败路径 | 否（需真实 key） | **MockPlanner 不是真实模型**；LLMPlanner 调 OpenAI-compatible client，但未用真实模型端到端验证 |
| 22 | Patch Engine | TESTED | [patch/](../app/patch/)（diff、models、service） | [test_patch_diff.py](../tests/unit/test_patch_diff.py)（4）、[test_patch_models.py](../tests/unit/test_patch_models.py)（6）、[test_patch_service.py](../tests/integration/test_patch_service.py)（13） | 是 | 统一 diff、前后哈希、审批→应用→回滚；不写原仓库 |
| 23 | 隔离 Workspace | TESTED | [workspace/](../app/workspace/) | [test_workspace_paths.py](../tests/unit/test_workspace_paths.py)（18）、[test_workspace_service.py](../tests/integration/test_workspace_service.py)（9） | 是 | 快照隔离、路径包含性/穿越/symlink 拒绝；不是 copy-on-write |
| 24 | 测试发现（静态） | TESTED | [discovery.py](../app/testing/discovery.py) | [test_testing_discovery.py](../tests/unit/test_testing_discovery.py)（7） | 是 | 静态 AST + 配置发现 pytest/unittest；不执行仓库代码 |
| 25 | 测试执行沙箱 | IMPLEMENTED | [executor.py](../app/testing/executor.py) | [test_testing_executor.py](../tests/unit/test_testing_executor.py)（9） | 否（需 Docker） | 容器专属（非 root/只读/cap-drop/无网络/资源限制）；**仅单元测试，未做真实容器集成测试** |
| 26 | 测试结果解析 / 失败分析 | TESTED | [parser.py](../app/testing/parser.py)、[analyzer.py](../app/testing/analyzer.py) | [test_testing_parser.py](../tests/unit/test_testing_parser.py)（7）、[test_testing_analyzer.py](../tests/unit/test_testing_analyzer.py)（5） | 是 | 用**真实 pytest/unittest 输出**验证；区分 direct evidence 与 inference |
| 27 | Recovery Loop | TESTED | [recovery.py](../app/testing/recovery.py) | [test_recovery_loop.py](../tests/integration/test_recovery_loop.py)（3） | 是 | 有界、审批门控、确定性 planner + 真实 pytest；不自动审批 |
| 28 | Testing API / CLI / Tools | TESTED | [routes/testing.py](../app/api/routes/testing.py)、[tools/testing/](../app/tools/testing/) | [test_testing_service.py](../tests/integration/test_testing_service.py)（7）、[test_testing_api.py](../tests/integration/test_testing_api.py)（4）、[test_testing_cli.py](../tests/integration/test_testing_cli.py)（3）、[test_testing_tools.py](../tests/unit/test_testing_tools.py)（3） | 是 | 5 个 testing 工具 + HTTP + CLI |
| 29 | 通用代码执行沙箱 | NOT IMPLEMENTED | 仅测试执行沙箱（见 #25） | — | 否 | 无任意代码执行/Shell 沙箱；现有 Policy 不是沙箱 |
| 30 | Trace 持久化 | NOT IMPLEMENTED | 只有结构化日志 | 日志测试 | 否 | Agent trace 在内存，日志不是持久化 Trace/回放 |
| 31 | Benchmark Evaluator | NOT IMPLEMENTED | 无 | 无 | 否 | 未实现 |
| 32 | 多 Agent / Web UI | NOT IMPLEMENTED | 无 | 无 | 否 | 未实现 |
| 33 | 用户认证 / RBAC / 多租户 | NOT IMPLEMENTED | 无 | 无 | 否 | ToolPolicy 只是工具能力白名单；API 保持 loopback |
| 34 | 91% Coverage | TESTED | [pyproject.toml](../pyproject.toml#L86-L91) | 本次实跑见 §3 | 是 | **91% 总覆盖率（启用 branch 统计）**；不是 line-only |

## 3. 实际运行证据

### 3.1 全量测试

```text
python -m pytest -q --basetemp=/d/repopilot_tmp/pytest
677 passed, 2 skipped in 139.20s
```

- 跳过：`tests/unit/repository/test_scanner.py:98` 与 `tests/integration/test_workspace_service.py:149`，Windows 环境不允许创建符号链接。
- 未把跳过项写成通过。
- 测试使用真实临时 Repository、真实 SQLite、真实 AST、真实 HTTP/CLI、真实 pytest/unittest 子进程输出；无外部网络依赖。

### 3.2 覆盖率

```text
pytest --cov=app --cov-branch --cov-report=term
TOTAL 6022 statements, 416 missed, 1236 branches, 184 partial, 91%
```

覆盖率在 85% 阈值之上（`branch = true`），46 个文件达到 100%。

### 3.3 质量命令

| 命令 | 结果 |
| --- | --- |
| `ruff check app tests scripts` | 通过 |
| `ruff format --check app tests scripts` | 通过（169 files） |
| `pip check` | 无损坏依赖 |
| `scripts/smoke_http.py` | 通过 |
| `scripts/smoke_repository_api.py` | 通过 |

## 4. 可如实表述的能力

- 构建了 Repository-aware 的代码智能与工具执行基础设施：Python AST 解析、增量 SQLite/FTS5 索引、静态 Import 依赖图、确定性 Context Builder、FastAPI/CLI。
- 设计了统一工具契约：BaseTool、ToolResult、ToolRegistry、只读 ToolPolicy、同步 ToolExecutor、协作式 ToolDeadline。
- 实现了五个内置 Repository Tools（summary/search_symbols/search_code/get_dependencies/build_context），并通过真实 SQLite + 临时 Repository 端到端测试。
- 实现了有界 Agent Loop（确定性 MockPlanner 离线默认 + 审批门控的 Workspace/Patch 提案流程），Agent 无写权限，审批/应用/回滚仅用户可达。
- 实现了静态测试发现、容器专属测试执行、结果解析、失败分析，以及有界、审批门控的 Recovery Loop。
- 677 项自动化测试通过（2 项因 Windows symlink 权限跳过），91% 总覆盖率（启用 branch 统计），Ruff/pip check 通过。

## 5. 不应表述为已完成的能力

以下说法与当前源码不一致，应避免：

- “完整自主 Agent / 真实模型调用链” → 默认是 MockPlanner；LLMPlanner 有真实调用代码但未端到端验证。
- “语义检索 / Embedding / 向量搜索” → 只有接口和不可用降级，是关键词检索。
- “硬超时 / 强制终止同步工具” → Deadline 是协作式的，不能中断不合作工具。
- “RBAC / 用户认证 / 多租户 / 通用代码执行沙箱” → 未实现；测试执行沙箱只用于测试，不是任意代码沙箱。
- “运行时依赖图 / 函数调用图” → 只有静态 Import 图。
- “真实容器集成测试已验证” → 测试沙箱仅单元测试，未在真实 Docker daemon 上验证。
- “Trace 持久化 / Benchmark 评测 / Web UI / 多 Agent” → 未实现。
- “95% coverage” → 应为“91% 总覆盖率（启用 branch 统计）”。

## 6. 结论

RepoPilot 的 Repository Intelligence、Tool Execution Infrastructure、Agent Loop、Workspace/Patch 工程、测试执行与 Recovery Loop 均为真实实现、可运行、有测试。可以把它描述为“Repository-aware 代码智能 + 工具执行基础设施 + 审批门控的代码修改与测试修复流程”，并如实说明：默认 planner 是确定性 MockPlanner、语义检索与 Benchmark/Evaluator 未实现、容器测试执行未经真实 Docker 验证。677 项测试、91% 分支覆盖率、真实 SQLite/FTS5、真实 pytest/unittest 输出均有对应源码与测试证据。
