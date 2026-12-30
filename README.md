# RepoPilot

**Autonomous Software Engineering Agent & Evaluation Platform**

> **Project status: P0, P1, P2, and P3 are complete.** RepoPilot provides
> persistent Repository Intelligence, an agent loop, an approval-gated
> workspace/patch workflow, and secure (container-only) test discovery,
> execution, failure analysis, and a bounded recovery loop. The agent proposes
> changes; only the user approves and applies them, and tests run only inside a
> container runtime — never on the host. P4–P9 remain planned.

## Why RepoPilot

Most coding-agent demos stop at "ask an LLM for code." RepoPilot is intended to
model the rest of the software-engineering loop: understand a repository, plan a
task, call tools, modify code, generate tests, execute checks, diagnose failures,
retry safely, verify results, and produce reproducible evaluation evidence.

The project follows two non-negotiable constraints:

1. **Real execution over simulated output.** Scans, ASTs, indexes, imports,
   searches, tests, and benchmark results come from actual processes and files.
2. **Deterministic control around probabilistic models.** The LLM may reason and
   propose actions; filesystem boundaries, indexing, search ranking, patch
   application, test outcomes, and state transitions remain deterministic.

## Implemented capability

| Stage | Capability | Status |
| --- | --- | --- |
| P0 | Typed config, logging, error contract, SQLite lifecycle, health API, CLI, tests | Complete |
| P1 | Safe repository scanner and file classifier | Complete |
| P1 | Python AST parser: modules, classes, methods, functions, parameters, returns, decorators, imports | Complete |
| P1 | Incremental SQLite symbol/file/import index with deletion cleanup | Complete |
| P1 | Static import dependency graph, cycles, degrees, bounded traversal, external classification | Complete |
| P1 | FTS5 + LIKE fallback keyword retrieval with explainable ranking | Complete |
| P1 | Semantic retrieval interface with explicit unavailable degradation | Complete |
| P1 | Deterministic, token-budgeted Repository Context Builder | Complete |
| P1 | Repository APIs and CLI commands | Complete |
| P2 | Tool contracts, registry, default-deny policy, synchronous executor, and cooperative deadline | **Complete** |
| P2 | Built-in repository tools: `repository_summary`, `search_symbols`, `search_code`, `get_dependencies`, `build_context` | **Complete** |
| P3 | Agent planner, state machine, agent loop, in-process task service, API/CLI | **Complete** |
| P3 | Isolated workspaces, patch engine, unified diff, approval workflow, apply + rollback | **Complete** |
| P3 | Static test discovery, secure container-only execution, result parsing, failure analysis, bounded recovery loop | **Complete** |
| P4–P9 | Test generation, trace persistence, benchmark evaluator, UI, multi-agent | **Not implemented** |

### P1 in detail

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

### P2 tool execution infrastructure

- `BaseTool` defines stateless tools, validates arguments with Pydantic, and
  exports function schemas. `ToolRegistry` holds registered tools and is frozen
  when the application is created.
- `ToolPolicy` admits only allowlisted names with `READ` permission. This is a
  tool capability allowlist, not user authentication, RBAC, or a sandbox.
- `ToolExecutor` runs a registered tool synchronously. Each authorized,
  validated call uses its own database Session and `RepositoryService`; the
  database scope commits on success, rolls back on exceptions, and closes the
  Session in both cases.
- `ToolResult` provides a consistent success/error shape. The executor
  normalizes successful payloads to JSON-compatible values and structurally
  trims or rejects oversized payloads. It emits structured start, completion,
  and failure events with timing and the logging context available to the call.
- `ToolDeadline` is cooperative. The executor checks before running the tool
  and again when it returns, before the Session can commit. Tools can check
  during execution. A synchronous tool that does not check cannot be forcibly
  stopped; a late return becomes `tool_timeout` and its output is discarded.

The default application registry contains the five built-in repository tools and
is frozen at application creation. Each tool reuses the existing
`RepositoryService`; none re-implements scanning, indexing, or retrieval. All
five declare `READ` permission. Tools are invoked through `ToolExecutor`, not by
calling `run()` directly:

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

The agent registry contains all 17 tools (5 repository + 4 workspace + 8 patch),
but `ToolPolicy` grants only `READ` tools plus the two non-destructive proposal
writes (`create_workspace`, `create_patch`). Approval, application, and rollback
are only reachable through the user-facing API and CLI, never through the agent
loop. See [docs/WORKSPACE_AND_PATCH.md](docs/WORKSPACE_AND_PATCH.md) and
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

See [docs/TEST_EXECUTION.md](docs/TEST_EXECUTION.md) and
[docs/RECOVERY_LOOP.md](docs/RECOVERY_LOOP.md).

## Quick start

### Windows PowerShell

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
repopilot serve
```

### Bash

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp .env.example .env
repopilot serve
```

- Swagger: <http://127.0.0.1:8000/docs>
- Liveness: <http://127.0.0.1:8000/api/v1/health/live>
- Readiness: <http://127.0.0.1:8000/api/v1/health/ready>

The API binds to loopback by default. No model API key is required for the
implemented repository features or tool execution infrastructure.

## Scan a repository

```bash
repopilot repo scan .
```

The result includes a repository ID and public-safe index summary. Then:

```bash
repopilot repo summary <repository_id>
repopilot repo symbols <repository_id> --name calculate --limit 20
repopilot repo search <repository_id> "calculate order amount" --limit 5
repopilot repo dependencies <repository_id> --module app.services.repository_service --depth 1
```

Use `repopilot repo scan .` again to exercise incremental indexing.

## API

### Scan and index

```bash
curl -X POST http://127.0.0.1:8000/api/v1/repositories/scan \
  -H "Content-Type: application/json" \
  -d '{"path":"D:/path/to/repository"}'
```

### Inspect

```text
GET  /api/v1/repositories/{repository_id}
GET  /api/v1/repositories/{repository_id}/files
GET  /api/v1/repositories/{repository_id}/symbols
GET  /api/v1/repositories/{repository_id}/dependencies
POST /api/v1/repositories/{repository_id}/search
POST /api/v1/repositories/{repository_id}/context
GET  /api/v1/health/live
GET  /api/v1/health/ready
```

Search:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/repositories/<id>/search \
  -H "Content-Type: application/json" \
  -d '{"query":"validate order amount","limit":5}'
```

Context:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/repositories/<id>/context \
  -H "Content-Type: application/json" \
  -d '{"task":"fix order amount boundary bug","token_budget":4000,"limit":10}'
```

### Workspaces and patches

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

All errors use the P0 envelope:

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

## Configuration

All settings use the `REPOPILOT_` prefix. See [`.env.example`](.env.example).

| Setting | Default | Notes |
| --- | --- | --- |
| `REPOPILOT_ENVIRONMENT` | `development` | `development`, `testing`, `production` |
| `REPOPILOT_API_HOST` | `127.0.0.1` | Loopback by default |
| `REPOPILOT_API_PORT` | `8000` | Validated port range |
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
| `REPOPILOT_LLM_MODEL` | `gpt-4.1-mini` | Future model selection |
| `REPOPILOT_LLM_API_KEY` | unset | `SecretStr`; never logged |
| `REPOPILOT_SANDBOX_MODE` | `subprocess` | Docker isolation is not implemented |

## Project structure

```text
app/
├── agent/                           # Planner, runtime loop, state machine, task service
├── api/
│   ├── routes/health.py             # Liveness/readiness
│   ├── routes/repositories.py       # P1 repository APIs
│   ├── routes/agent.py              # Agent task submission + traces
│   ├── routes/workspace.py          # Workspace APIs
│   ├── routes/patch.py              # Patch approve/apply/rollback APIs
│   ├── schemas/common.py            # Health/error contracts
│   ├── schemas/repository.py        # Repository API schemas
│   ├── schemas/agent.py             # Agent API schemas
│   ├── schemas/workspace.py         # Workspace API schemas
│   ├── schemas/patch.py             # Patch API schemas
│   ├── dependencies.py              # App-scoped dependencies
│   ├── error_handlers.py            # Unified error envelope
│   └── middleware.py                # Request ID + access logs
├── core/
│   ├── config.py                    # Pydantic Settings
│   ├── constants.py                 # Shared constants/enums
│   ├── database.py                  # SQLAlchemy lifecycle
│   ├── exceptions.py                # Stable error hierarchy
│   └── logging.py                   # Structured logs + redaction
├── patch/                           # Unified diff, approval, apply, rollback
├── testing/                         # Discovery, sandbox execution, parsing, analysis, recovery
├── repository/
│   ├── scanner.py                   # Safe filesystem scanning
│   ├── filters.py                   # Exclusion/containment policy
│   ├── file_classifier.py           # Category/language classification
│   ├── models.py                    # Repository/File/Symbol/Import ORM
│   ├── parsers/                     # Parser interface + Python AST
│   ├── indexer/                     # Incremental index + FTS maintenance
│   ├── dependency/                  # Static import graph + NetworkX queries
│   ├── retrieval/                   # Keyword/semantic boundary/ranking
│   └── context/                     # Token budget + context builder
├── services/
│   ├── repository_service.py        # Shared repository use cases
│   └── factory.py                   # Scoped service construction for API and tools
├── tools/
│   ├── base.py                      # BaseTool, validation, and function schemas
│   ├── result.py                    # ToolResult and JSON normalization
│   ├── registry.py                  # Application-scoped tool registry
│   ├── policy.py                    # Default-deny capability allowlist
│   ├── executor.py                  # ToolExecutor, ToolDeadline, and output limits
│   ├── factory.py                   # Full agent tool registry builder
│   ├── repository/                  # Five built-in repository tools
│   ├── workspace/                   # Four workspace tools
│   ├── patch/                       # Eight patch tools
│   └── testing/                     # Five test-discovery/execution tools
├── workspace/                       # Isolated workspace snapshot + path safety
├── cli.py                           # Typer CLI (repo/agent/workspace/patch)
└── main.py                          # FastAPI app factory and frozen registry

tests/
├── unit/                            # Core, repository, tool, path, diff, and model tests
├── integration/                     # APIs, indexing, CLI, tool, workspace, and patch flows
└── security/                        # Secret and scanner boundaries

scripts/smoke_http.py                # P0 HTTP smoke
scripts/smoke_repository_api.py      # P1 end-to-end HTTP smoke
docs/architecture.md                 # Current and planned architecture
docs/AGENT_CORE.md                   # Agent loop, policy, and workspace/patch integration
docs/WORKSPACE_AND_PATCH.md          # Workspace isolation + patch approval/rollback design
docs/TEST_EXECUTION.md               # Discovery, sandbox execution, parsing, analysis
docs/RECOVERY_LOOP.md                # Bounded, approval-gated fix-test loop
docs/reports/P0.md                   # P0 stage report
docs/reports/P1.md                   # P1 stage report
docs/reports/PHASE_2.md              # P2/P3 agent + workspace/patch stage report
docs/reports/PHASE_3.md              # P3 test execution + recovery stage report
```

## Repository Intelligence flow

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

## Testing

```bash
python -m pytest
python -m pytest --cov=app --cov-report=term-missing
python -m ruff check app tests scripts
python -m ruff format --check app tests scripts
python scripts/smoke_repository_api.py
python scripts/smoke_http.py
```

See the [P0](docs/reports/P0.md) and [P1](docs/reports/P1.md) reports for the
historical stage results, including the HTTP smoke runs. The current suite also
covers tool registration, policy, execution, and Session lifecycle. On Windows,
the scanner's symlink test is skipped if the environment does not allow
creating a symbolic link.

## Security posture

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
- API binds to loopback. Authentication and multi-user authorization are absent;
  the approval workflow gates mutation but does not authenticate callers.
- The tool capability allowlist does not sandbox registered Python code. No
  code-execution sandbox, shell command allowlist, or Docker isolation is
  implemented; no test execution is implemented in this phase.
- Semantic retrieval is unavailable without a real embedding provider; keyword
  results are never relabeled as semantic.
- Token counts are conservative character-based estimates, not provider-billed
  tokens.

### Known limitations

- Dependency analysis is static import analysis, not a function-call graph.
- Only Python has AST/symbol support; other supported languages get file-level
  search only.
- Parser upgrades do not automatically reparse unchanged files; a clean reindex
  is required.
- Symbol IDs include start lines, so they change when source moves.
- No global repository allowlist or authentication is implemented.
- No embedding provider, vector index, code-execution sandbox, test execution,
  trace persistence, benchmark evaluator, or frontend exists yet.
- Agent tasks and workspaces are local: agent task results are in-memory, and
  workspace snapshots copy files on creation rather than using a copy-on-write
  overlay.
- Windows symlink creation test is skipped due to environment permissions.

## Roadmap

| Stage | Scope |
| --- | --- |
| P0 | Foundation, configuration, logging, errors, health, tests — **complete** |
| P1 | Repository Intelligence, APIs, CLI, tests — **complete** |
| P2 | Tool execution infrastructure + five built-in repository tools — **complete** |
| P3 | Agent planner, state machine, agent loop, workspaces, patch engine, approval + rollback, test discovery/execution, recovery loop — **complete** |
| P4 | Test generation, pytest/ruff integration, verification — **planned** |
| P5 | Sandbox, retry controller, failure diagnosis, recovery — **planned** |
| P6 | Trace persistence, metrics, observability — **planned** |
| P7 | 30+ benchmark tasks, evaluator, scoring, regression reports — **planned** |
| P8 | Task APIs, web UI, multi-agent comparison — **planned** |
| P9 | System/security/load testing, documentation, demo — **planned** |

Each stage must pass its own tests, lint, and integration checks before the next
stage begins. Planned capabilities are not described as implemented.
