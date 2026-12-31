# RepoPilot

**Autonomous Software Engineering Agent & Evaluation Platform**

## 1. Project Overview

RepoPilot provides persistent Repository Intelligence, a deterministic agent
loop, an approval-gated workspace/patch workflow, and secure (container-only)
test discovery, execution, failure analysis, and a bounded recovery loop. The
agent proposes changes; only the user approves and applies them, and tests run
inside a container runtime — never on the host.

Most coding-agent demos stop at "ask an LLM for code." RepoPilot models the rest
of the software-engineering loop: understand a repository, plan a task, call
tools, modify code, generate tests, execute checks, diagnose failures, retry
safely, and verify results.

The project follows two non-negotiable constraints:

1. **Real execution over simulated output.** Scans, ASTs, indexes, imports,
   searches, tests, and results come from actual processes and files.
2. **Deterministic control around probabilistic models.** The LLM may reason and
   propose actions; filesystem boundaries, indexing, search ranking, patch
   application, test outcomes, and state transitions remain deterministic.

### Quick start

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
repopilot serve
```

- Swagger: <http://127.0.0.1:8000/docs>
- Liveness: <http://127.0.0.1:8000/api/v1/health/live>
- Readiness: <http://127.0.0.1:8000/api/v1/health/ready>

The API binds to loopback by default. No model API key is required for the
implemented repository features or tool execution infrastructure.

## 2. Key Capabilities

- Typed configuration, structured logging, a stable error contract, SQLite lifecycle, health API, and CLI
- Safe repository scanner and file classifier
- Python AST parser: modules, classes, methods, functions, parameters, returns, decorators, imports
- Incremental SQLite symbol/file/import index with deletion cleanup
- Static import dependency graph with cycles, degrees, bounded traversal, and external classification
- FTS5 + LIKE fallback keyword retrieval with explainable ranking
- Semantic retrieval interface with explicit unavailable degradation
- Deterministic, token-budgeted repository context builder
- Repository APIs and CLI commands
- Tool contracts, registry, default-deny policy, synchronous executor, and cooperative deadline
- Five built-in repository tools: `repository_summary`, `search_symbols`, `search_code`, `get_dependencies`, `build_context`
- Agent planner, state machine, agent loop, and in-process task service (API/CLI)
- Isolated workspaces, patch engine, unified diff, approval workflow, apply + rollback
- Static test discovery, container-only execution, result parsing, failure analysis, and a bounded recovery loop

See [Technical Capability Matrix](docs/capabilities.md) for the per-capability
source-and-test evidence behind each item above.

## 3. System Architecture

```mermaid
flowchart LR
    Path[Local repository] --> Scanner
    Scanner --> Classifier[File classifier]
    Scanner --> Parser[Python AST parser]
    Parser --> Indexer[Incremental indexer]
    Classifier --> Indexer
    Indexer --> DB[(SQLite tables)]
    Indexer --> FTS[(SQLite FTS5)]
    DB --> Graph[Static dependency graph]
    FTS --> Keyword[Keyword retrieval]
    Graph --> Context[Context builder]
    Keyword --> Context
    Context --> API[Repository APIs / CLI]
```

The application is a modular monolith: a FastAPI application and a Typer CLI that
share the same `RepositoryService` and tool-execution layer, backed by SQLite
(ORM + FTS5). See [docs/architecture.md](docs/architecture.md) for the full
module map, persistence model, and security boundaries.

```text
app/
├── agent/                           # Planner, runtime loop, state machine, task service
├── api/
│   ├── routes/health.py             # Liveness/readiness
│   ├── routes/repositories.py       # Repository APIs
│   ├── routes/agent.py              # Agent task submission + traces
│   ├── routes/workspace.py          # Workspace APIs
│   ├── routes/patch.py              # Patch approve/apply/rollback APIs
│   ├── routes/testing.py            # Test discovery/execution APIs
│   ├── schemas/                     # API request/response schemas
│   ├── dependencies.py              # App-scoped dependencies
│   ├── error_handlers.py            # Unified error envelope
│   └── middleware.py                # Request ID + access logs
├── core/                            # Config, logging, database, exceptions, constants
├── repository/                      # Scanner, parsers, indexer, dependency, retrieval, context
├── services/                        # Shared use cases + scoped service factory
├── tools/                           # Tool contracts, registry, policy, executor
│   ├── repository/                  # Five built-in repository tools
│   ├── workspace/                   # Four workspace tools
│   ├── patch/                       # Eight patch tools
│   └── testing/                     # Five test-discovery/execution tools
├── workspace/                       # Isolated workspace snapshot + path safety
├── patch/                           # Unified diff, approval, apply, rollback
├── testing/                         # Discovery, sandbox execution, parsing, analysis, recovery
├── cli.py                           # Typer CLI (repo/agent/workspace/patch/testing)
└── main.py                          # FastAPI app factory and frozen registry

tests/
├── unit/                            # Core, repository, tool, path, diff, model, testing
├── integration/                     # API, indexing, CLI, tool, workspace, patch, testing, recovery
└── security/                        # Secret and scanner boundaries
```

## 4. Technical Implementation

### Repository intelligence

- **Safe scanning**: path containment, symlink skipping, hidden/sensitive file
  exclusion, max files/depth/size, binary and invalid-UTF-8 handling, SHA-256
  hashes, non-fatal per-file errors. Repository code is never executed.
- **AST parsing**: standard-library `ast`; nested classes/functions, async
  functions, decorators, positional-only/keyword-only/varargs parameters,
  annotations, docstrings, relative imports, multiline signatures, and stable
  symbol IDs.
- **Persistence**: `repositories`, `repository_files`, `symbols`, `imports`, and
  the SQLite FTS5 virtual table `symbol_fts`.
- **Incremental indexing**: unchanged content hashes skip reparsing; changed
  files replace only their own symbols/imports; deleted files cascade-delete
  index data; repeated scans do not duplicate rows.
- **Dependency analysis**: internal modules/packages, stdlib, third-party,
  relative imports, unresolved relative imports, cycles, in/out degree, bounded
  incoming/outgoing traversal. This is **static import analysis only**.
- **Retrieval**: FTS5-backed symbol/code/docstring/path search with SQL fallback,
  deterministic ranking reasons, snippets, and source line ranges.
- **Context**: repository summary, relevant files/symbols, static dependency
  context, full function/class snippets, warnings, and a conservative
  character-based token budget. No LLM is called.

### Tool execution infrastructure

- `BaseTool` defines stateless tools, validates arguments with Pydantic, and
  exports function schemas. `ToolRegistry` holds registered tools and is frozen
  when the application is created.
- `ToolPolicy` admits only allowlisted names with `READ` permission. This is a
  tool capability allowlist, not user authentication, RBAC, or a sandbox.
- `ToolExecutor` runs a registered tool synchronously. Each authorized,
  validated call uses its own database Session and the shared service factory;
  the database scope commits on success, rolls back on exceptions, and closes
  the Session in both cases.
- `ToolResult` provides a consistent success/error shape. The executor
  normalizes successful payloads to JSON-compatible values and structurally
  trims or rejects oversized payloads. It emits structured start, completion,
  and failure events with timing and the logging context available to the call.
- `ToolDeadline` is cooperative. The executor checks before running the tool
  and again when it returns, before the Session can commit. Tools can check
  during execution. A synchronous tool that does not check cannot be forcibly
  stopped; a late return becomes `tool_timeout` and its output is discarded.

Tools are invoked through `ToolExecutor`, not by calling `run()` directly:

```python
from app.api.dependencies import get_tool_executor
from app.main import create_app

application = create_app()
executor = get_tool_executor(
    application.state.tool_registry,
    application.state.db,
    application.state.settings,
)
result = executor.execute(
    "search_code",
    {"repository_id": repository_id, "query": "calculate order total", "limit": 5},
)
```

### Agent, workspaces, and patches

The agent loop (`app/agent/`) runs a planner against the tool registry inside
bounded limits (max steps, max tool calls, task timeout, context chars). A
deterministic `MockPlanner` is the offline default; `LLMPlanner` calls the
configured OpenAI-compatible provider and fails honestly when no key is set.

The workspace and patch layers turn the read-only agent into a proposal-driven
coding agent **without giving it write access**:

- `create_workspace` snapshots an indexed repository into an isolated directory
  under `REPOPILOT_WORKSPACE_ROOT`. The original repository is never modified.
- `create_patch` records a `PENDING_APPROVAL` patch with a standard unified diff
  and per-file SHA-256 before/after hashes.
- `preview_patch`, `validate_patch`, and `get_patch_status` are read-only.
- `approve_patch`, `reject_patch`, `apply_patch`, and `rollback_patch` are
  user-only: the default-deny policy refuses them for the agent, and `apply`
  additionally refuses any patch that is not `APPROVED`.

The agent registry contains all 22 tools (5 repository + 4 workspace + 8 patch +
5 testing), but `ToolPolicy` grants only `READ` tools plus the two non-destructive
proposal writes (`create_workspace`, `create_patch`). Approval, application,
rollback, and test execution are only reachable through the user-facing API and
CLI, never through the agent loop. See [docs/WORKSPACE_AND_PATCH.md](docs/WORKSPACE_AND_PATCH.md) and
[docs/AGENT_CORE.md](docs/AGENT_CORE.md).

### Test execution and recovery

- `discover_tests` statically finds pytest/unittest tests (AST + config files)
  without executing repository code.
- `run_tests` is an **EXECUTE** tool, denied to the agent by default. Test
  execution is user-only and runs **inside Docker** (`--network=none`, non-root,
  read-only root, `--cap-drop ALL`, no-new-privileges, memory/cpu/pids limits,
  workspace mounted read-only). Without a runtime it returns
  `SANDBOX_UNAVAILABLE` — it never falls back to the host.
- Parsing and failure analysis extract real results (pass/fail/errors/traceback)
  and classify failures, distinguishing direct evidence from inference.
- The recovery loop (`RecoveryService`) proposes a fix, waits for user approval,
  applies, runs the tests, and either finishes or proposes the next fix — bounded
  by `REPOPILOT_RECOVERY_MAX_ROUNDS` (default 3) and never auto-approving.

Containerized execution is not yet verified against a real Docker daemon in this
environment; the sandbox adapter is unit-tested, but real container runs must be
verified with a Docker daemon and a trusted test image. See
[docs/TEST_EXECUTION.md](docs/TEST_EXECUTION.md) and
[docs/RECOVERY_LOOP.md](docs/RECOVERY_LOOP.md).

### Index consistency

1. Resolve and validate root.
2. Traverse without following symlinks or executing repository code.
3. Exclude hidden/vendor/sensitive paths; enforce limits.
4. Hash and decode supported files.
5. Reuse unchanged file hashes; reparse changed/new Python files.
6. Replace that file's symbols/imports atomically.
7. Cascade-delete removed files.
8. Rebuild repository FTS rows.
9. Update repository counts and index version.

## 5. Security Design

- No repository code is executed by scanner, parser, indexer, graph, retrieval,
  context builder, workspace snapshot, patch engine, or API.
- API never returns the repository or workspace absolute root path. Raw file
  content is only returned for explicitly requested workspace text files.
- Sensitive filenames (`.env*`, private keys, certificates, credential/secret
  markers) are excluded before reading or copying.
- Path containment is checked with resolved paths, not string prefixes.
  `..` traversal, absolute paths, Windows drive letters, and symlink escapes are
  all rejected in workspace and patch operations.
- Symlinks are skipped by default during scanning and never followed inside a
  workspace.
- The original repository is never written: patches apply inside the isolated
  workspace copy only, and rollback restores from a pre-apply backup.
- The agent cannot approve, apply, or roll back a patch. The default-deny tool
  policy refuses every WRITE tool except the two non-destructive proposals
  (`create_workspace`, `create_patch`), and `apply` also re-checks `APPROVED`.
- Test execution is sandboxed inside a container (non-root, read-only root,
  dropped capabilities, `--network=none`, bounded memory/CPU/pids) and never
  falls back to host execution.
- API binds to loopback. Authentication and multi-user authorization are absent;
  the approval workflow gates mutation but does not authenticate callers.
- The tool capability allowlist does not sandbox registered Python code; the tool
  layer itself is not a general code-execution sandbox.
- Semantic retrieval is unavailable without a real embedding provider; keyword
  results are never relabeled as semantic.
- Token counts are conservative character-based estimates, not provider-billed
  tokens.

## 6. API & CLI

### CLI

```bash
repopilot repo scan .
repopilot repo summary <repository_id>
repopilot repo symbols <repository_id> --name calculate --limit 20
repopilot repo search <repository_id> "calculate order amount" --limit 5
repopilot repo dependencies <repository_id> --module app.services.repository_service --depth 1
```

### Repository API

```text
POST /api/v1/repositories/scan                            index a repository
GET  /api/v1/repositories/{repository_id}                 repository summary
GET  /api/v1/repositories/{repository_id}/files           indexed files
GET  /api/v1/repositories/{repository_id}/symbols         symbols
GET  /api/v1/repositories/{repository_id}/dependencies    dependency graph queries
POST /api/v1/repositories/{repository_id}/search          keyword retrieval
POST /api/v1/repositories/{repository_id}/context         bounded context builder
GET  /api/v1/health/live                                  liveness
GET  /api/v1/health/ready                                 readiness
```

### Agent API

```text
POST /api/v1/agent/tasks                     submit and run a task in-process
GET  /api/v1/agent/tasks/{task_id}           task summary result
GET  /api/v1/agent/tasks/{task_id}/trace     step-by-step execution trace
```

Agent task results and traces are held in memory and do not survive a restart.

### Workspace and patch API

```text
POST /api/v1/workspaces                                    create a workspace snapshot
GET  /api/v1/workspaces/{workspace_id}                     workspace metadata
GET  /api/v1/workspaces/{workspace_id}/files               list current files + hashes
GET  /api/v1/workspaces/{workspace_id}/files/content?path= read one file

POST /api/v1/patches                                       create a pending-approval patch
GET  /api/v1/patches/{patch_id}                            patch status
GET  /api/v1/patches/{patch_id}/preview                    unified diff
POST /api/v1/patches/{patch_id}/validate                   re-validate hashes/paths
POST /api/v1/patches/{patch_id}/approve                    approve (user-only)
POST /api/v1/patches/{patch_id}/reject                     reject (user-only)
POST /api/v1/patches/{patch_id}/apply                      apply an approved patch
POST /api/v1/patches/{patch_id}/rollback                   roll back an applied patch
```

### Test execution API

```text
POST /api/v1/testing/discover                             discover tests (static)
POST /api/v1/testing/runs                                 run tests in the sandbox
GET  /api/v1/testing/runs                                 list persisted runs (paged)
GET  /api/v1/testing/runs/{run_id}                        run metadata
GET  /api/v1/testing/runs/{run_id}/logs                   captured stdout/stderr
POST /api/v1/testing/runs/{run_id}/cancel                 cancel a queued run
GET  /api/v1/testing/runs/{run_id}/analysis               failure analysis
```

Example: create a workspace, propose a change, approve, and apply.

```bash
# snapshot
curl -X POST http://127.0.0.1:8000/api/v1/workspaces \
  -H "Content-Type: application/json" -d '{"repository_id":"<id>"}'

# propose (PENDING_APPROVAL; nothing is written yet)
curl -X POST http://127.0.0.1:8000/api/v1/patches \
  -H "Content-Type: application/json" -d '{
    "workspace_id":"<workspace_id>",
    "description":"clamp totals",
    "changes":[{"operation":"modify","path":"orders.py","content":"x = 42\n"}]
  }'

# approve then apply
curl -X POST http://127.0.0.1:8000/api/v1/patches/<patch_id>/approve
curl -X POST http://127.0.0.1:8000/api/v1/patches/<patch_id>/apply
curl -X POST http://127.0.0.1:8000/api/v1/patches/<patch_id>/rollback
```

All errors use a unified error envelope:

```json
{
  "error": {
    "code": "repository_not_found",
    "message": "Repository was not found",
    "category": "repository",
    "retryable": false,
    "details": {},
    "request_id": "..."
  }
}
```

## 7. Configuration

All settings use the `REPOPILOT_` prefix. See [`.env.example`](.env.example).

| Setting | Default | Notes |
| --- | --- | --- |
| `REPOPILOT_ENVIRONMENT` | `development` | `development`, `testing`, `production` |
| `REPOPILOT_DEBUG` | `false` | Debug flag |
| `REPOPILOT_LOG_LEVEL` | `INFO` | Log level |
| `REPOPILOT_LOG_FORMAT` | `json` | `json` or `text` |
| `REPOPILOT_API_HOST` | `127.0.0.1` | Loopback by default |
| `REPOPILOT_API_PORT` | `8000` | Validated port range |
| `REPOPILOT_API_PREFIX` | `/api/v1` | API route prefix |
| `REPOPILOT_DATABASE_URL` | `sqlite:///.../data/repopilot.db` | SQLite only |
| `REPOPILOT_WORKSPACE_ROOT` | `./data/workspaces` | Relative paths resolve from project root |
| `REPOPILOT_WORKSPACE_MAX_FILES` | `5000` | Workspace snapshot file cap |
| `REPOPILOT_WORKSPACE_MAX_FILE_BYTES` | `1000000` | Workspace per-file size cap |
| `REPOPILOT_WORKSPACE_MAX_TOTAL_BYTES` | `200000000` | Workspace total size cap |
| `REPOPILOT_PATCH_MAX_FILES` | `100` | Changes per patch cap |
| `REPOPILOT_PATCH_MAX_FILE_BYTES` | `1000000` | Patch per-file content cap |
| `REPOPILOT_PATCH_MAX_TOTAL_BYTES` | `10000000` | Patch total content cap |
| `REPOPILOT_AGENT_MAX_STEPS` | `30` | Agent iteration cap |
| `REPOPILOT_AGENT_MAX_TOOL_CALLS` | `20` | Agent tool-call cap |
| `REPOPILOT_AGENT_MAX_CONTEXT_CHARS` | `200000` | Agent context char cap |
| `REPOPILOT_AGENT_TASK_TIMEOUT_SECONDS` | `900` | Agent task timeout |
| `REPOPILOT_TESTING_EXECUTION_ENABLED` | `false` | Gate for container test execution |
| `REPOPILOT_TESTING_IMAGE` | `python:3.11-slim` | Trusted container test image |
| `REPOPILOT_TESTING_MAX_DURATION_SECONDS` | `600` | Test run wall-clock cap |
| `REPOPILOT_TESTING_MAX_OUTPUT_BYTES` | `1000000` | Captured stdout/stderr cap |
| `REPOPILOT_TESTING_MAX_CONCURRENT_RUNS` | `1` | Concurrent test-run cap |
| `REPOPILOT_TESTING_MAX_TEST_FILES` | `1000` | Discovery test-file cap |
| `REPOPILOT_SANDBOX_MAX_PIDS` | `128` | Container process cap |
| `REPOPILOT_RECOVERY_MAX_ROUNDS` | `3` | Recovery fix-round cap |
| `REPOPILOT_RECOVERY_MAX_TEST_RUNS` | `10` | Recovery test-run cap |
| `REPOPILOT_REPOSITORY_MAX_FILES` | `5000` | Scan file cap |
| `REPOPILOT_REPOSITORY_MAX_FILE_BYTES` | `1000000` | Per-file size cap |
| `REPOPILOT_REPOSITORY_MAX_SCAN_DEPTH` | `40` | Directory depth cap |
| `REPOPILOT_REPOSITORY_DEFAULT_SEARCH_LIMIT` | `10` | Default retrieval results |
| `REPOPILOT_REPOSITORY_MAX_SEARCH_LIMIT` | `50` | Search result cap |
| `REPOPILOT_REPOSITORY_CONTEXT_TOKEN_BUDGET` | `4000` | Default estimated context budget |
| `REPOPILOT_REPOSITORY_MAX_CONTEXT_TOKEN_BUDGET` | `50000` | Context budget cap |
| `REPOPILOT_TOOL_TIMEOUT_SECONDS` | `60` | Default cooperative deadline; a tool can override it |
| `REPOPILOT_TOOL_MAX_OUTPUT_CHARS` | `200000` | Default compact JSON character limit for a successful tool payload; a tool can override it |
| `REPOPILOT_LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible base URL |
| `REPOPILOT_LLM_MODEL` | `gpt-4.1-mini` | Model selection |
| `REPOPILOT_LLM_API_KEY` | unset | `SecretStr`; never logged |
| `REPOPILOT_LLM_TIMEOUT_SECONDS` | `60` | Model call timeout |
| `REPOPILOT_LLM_MAX_RETRIES` | `2` | Model call retries |
| `REPOPILOT_SANDBOX_MODE` | `subprocess` | Sandbox mode |
| `REPOPILOT_SANDBOX_NETWORK_ENABLED` | `false` | Network access in the sandbox |
| `REPOPILOT_SANDBOX_TIMEOUT_SECONDS` | `120` | Sandbox command timeout |
| `REPOPILOT_SANDBOX_MAX_OUTPUT_BYTES` | `1000000` | Captured sandbox output cap |
| `REPOPILOT_SANDBOX_MAX_MEMORY_MB` | `512` | Sandbox memory cap |
| `REPOPILOT_SANDBOX_MAX_CPU_SECONDS` | `60` | Sandbox CPU cap |

## 8. Testing & Quality

```bash
python -m pytest
python -m pytest --cov=app --cov-report=term-missing
python -m ruff check app tests scripts
python -m ruff format --check app tests scripts
python scripts/smoke_repository_api.py
python scripts/smoke_http.py
```

Current verified results: **677 tests passed, 2 skipped** (both skips are the
Windows symlink-creation tests), and **91% branch coverage** (coverage threshold
85%). `ruff check`, `ruff format --check`, `pip check`, and the HTTP/repository
smoke scripts all pass. See [docs/capabilities.md](docs/capabilities.md) for the
full per-capability evidence matrix.

## 9. Limitations

- Dependency analysis is static import analysis, not a function-call graph.
- Only Python has AST/symbol support; other supported languages get file-level
  search only.
- Parser upgrades do not automatically reparse unchanged files; a clean reindex
  is required.
- Symbol IDs include start lines, so they change when source moves.
- No global repository allowlist or authentication is implemented.
- No embedding provider, vector index, general-purpose code-execution sandbox,
  trace persistence, benchmark evaluator, or frontend exists yet. Test execution
  is containerized (see above); there is no arbitrary code-execution sandbox.
- Containerized test execution is unit-tested but not yet verified against a
  real Docker daemon in this environment.
- Agent tasks and workspaces are local: agent task results are in-memory, and
  workspace snapshots copy files on creation rather than using a copy-on-write
  overlay.

## 10. Future Improvements

The capabilities above are what is implemented and tested. The following are
planned and not yet implemented:

- Automated test generation and a benchmark suite with a reproducible evaluator.
- Persistent execution-trace storage and replay.
- A web UI and multi-agent orchestration.
- User authentication and authorization (the API currently binds to loopback).

Internal delivery and acceptance records are kept separately in
[docs/internal/](docs/internal/) and are not part of the public documentation.
