# RepoPilot Architecture

> This document covers repository intelligence, the five built-in repository
> tools, the agent loop, the approval-gated workspace/patch workflow, and secure
> (container-only) test discovery, execution, failure analysis, and a bounded
> recovery loop. The agent proposes changes; only the user approves and applies
> them, and tests run inside a container runtime.

## 1. Architectural goals

RepoPilot is a repository-aware autonomous software engineering agent with a
reproducible evaluation loop. The architecture prioritizes:

- deterministic boundaries around model-generated actions;
- inspectable state, traces, tool calls, and retrieval reasons;
- safe file mutation and bounded process execution;
- repeatable benchmarks with real tests rather than LLM self-assessment;
- a modular monolith that one engineer can run and understand.

Non-goals for the current release:

- microservices or distributed orchestration;
- unrestricted shell or network execution;
- multi-agent complexity before single-agent correctness;
- framework-driven orchestration that hides the core loop.

## 2. Current architecture

```mermaid
flowchart LR
    Client[HTTP client / CLI] --> API[FastAPI application]
    API --> MW[RequestContextMiddleware]
    API --> Health[Health routes]
    API --> RepoAPI[Repository routes]
    RepoAPI --> Service[RepositoryService]
    Service --> Scanner[Safe Scanner]
    Service --> Indexer[Incremental Indexer]
    Service --> Graph[Dependency Analyzer]
    Service --> Retrieval[Hybrid Retrieval]
    Service --> Context[Context Builder]
    Scanner --> AST[Python AST Parser]
    Indexer --> DB[(SQLite ORM tables)]
    Indexer --> FTS[(SQLite FTS5)]
    Graph --> DB
    Retrieval --> DB
    Retrieval --> FTS
    Context --> Retrieval
    Context --> Graph
    Settings[Pydantic Settings] --> API
    Settings --> Service
    Logging[Structured logging + redaction] --> API
    Logging --> Service
```

### Request lifecycle

- `app.main.create_app(settings, registry=None)` creates an isolated FastAPI
  instance and `DatabaseManager`. When no registry is supplied it builds the
  repository tool registry (five built-in repository tools); it freezes the
  supplied or built registry and stores it in `app.state.tool_registry`. An
  injected registry is used as-is and is not merged with built-ins.
- FastAPI lifespan creates runtime directories and all registered ORM tables,
  and disposes the database engine at shutdown.
- `RequestContextMiddleware` validates/generates `X-Request-ID`, binds logging
  context, and records request duration/status.
- Expected errors, HTTP errors, validation errors, and unexpected exceptions map
  to one API envelope.
- Repository routes share `RepositoryService` with CLI commands.
- Health readiness performs a real `SELECT 1`.

### Repository API sequence

```mermaid
sequenceDiagram
    participant C as Client
    participant A as Repository API
    participant S as RepositoryService
    participant Sc as Scanner
    participant P as Python Parser
    participant I as Indexer
    participant DB as SQLite
    participant F as FTS5

    C->>A: POST /repositories/scan {path}
    A->>S: scan(path, options)
    S->>Sc: scan(root)
    Sc->>Sc: containment/filter/hash/decode
    Sc-->>S: files + warnings
    S->>I: reconcile files
    I->>P: parse changed Python files
    P-->>I: symbols + imports
    I->>DB: upsert files/symbols/imports
    I->>DB: delete removed files (cascade)
    I->>F: rebuild repository FTS rows
    I-->>S: IndexingResult
    S-->>A: public-safe summary
    A-->>C: 200
```

### Tool execution lifecycle

The tool layer is a Python interface, not a new HTTP endpoint. FastAPI's
`get_tool_executor` dependency builds an executor when resolved; it shares the
application's frozen `ToolRegistry` but holds neither a Session nor per-call
execution state. The default registry contains the five built-in repository
tools; the agent's full registry additionally contains workspace and patch tools.

1. `ToolExecutor` looks up the tool, validates arguments via `BaseTool`, and
   authorizes the tool via `ToolPolicy`. The policy is default-deny: it grants
   allowlisted `READ` tools plus two non-destructive proposal writes
   (`create_workspace`, `create_patch`), and denies every other `WRITE`/`EXECUTE`
   tool. It is a capability allowlist for registered code, not user
   authentication, RBAC, or an execution sandbox.
2. The executor checks a monotonic `ToolDeadline` before opening an independent
   `session_scope()`. Inside that scope, it builds the service kind the tool
   declares (`RepositoryService`, `WorkspaceService`, or `PatchService`) via the
   shared factory and binds the deadline while invoking `run(args, service)`.
3. The executor checks the deadline again immediately after `run()` returns,
   before the scope commits. A tool can also check cooperatively during `run()`
   using `current_deadline()`. Both timeout paths restore the previous deadline
   context, roll back and close the Session, and return `tool_timeout` without
   the tool's payload. The deadline does not force-stop synchronous work or
   bound the time spent waiting for a non-cooperative tool to return.
4. After a successful scope exit, the executor normalizes the payload to JSON,
   trims it structurally or rejects it if it exceeds the configured character
   limit, and packages the result as `ToolResult`. Tools may override the
   timeout and character limit. Structured start, completion, and failure logs
   carry available request/task/trace IDs; they are not persisted tool traces.

### Built-in repository tools

Five tools wrap the existing `RepositoryService` and declare `READ` permission:
`repository_summary`, `search_symbols`, `search_code`, `get_dependencies`, and
`build_context`. Each is a thin adapter with a Pydantic argument model; none
opens a Session, touches the database directly, reads the filesystem, or
re-implements a search/retrieval algorithm.

### Agent loop

`AgentRuntime` is the deterministic shell around a `Planner`. It owns the loop,
the `AgentStateMachine`, and every resource limit (max steps, max tool calls,
task timeout, context chars); it never trusts the planner to be correct. Tool
calls go through `ToolExecutor`, which re-validates arguments and re-checks
policy before anything runs. A failed tool is recorded honestly; it is never
masked as success. `MockPlanner` is the deterministic offline default and
`LLMPlanner` is the model-backed path (which fails honestly when no key is set).

### Workspaces and patches

Workspaces and patches are described in full in
[docs/WORKSPACE_AND_PATCH.md](WORKSPACE_AND_PATCH.md). In short:

- `WorkspaceService` snapshots an indexed repository into an isolated directory
  under `workspace_root`. Every later operation is confined to that directory by
  `app/workspace/paths.py` (no `..`, absolute paths, drive letters, or symlink
  escapes), and the original repository is never written.
- `PatchService` records `PENDING_APPROVAL` patches with a stored unified diff
  and per-file before/after SHA-256 hashes. It applies only `APPROVED` patches,
  backs up affected files first for best-effort atomicity, and rolls back by
  verifying the post-apply hash and restoring the backup.
- The state machine is `PENDING_APPROVAL → APPROVED → APPLIED → ROLLED_BACK`
  (with `REJECTED` and `FAILED` terminal branches). The agent cannot approve,
  apply, or roll back: those are user-only API/CLI operations.

## 3. Module responsibilities

| Module | Responsibility |
| --- | --- |
| `app/core/config.py` | Typed settings, path/URL validation, safe summaries |
| `app/core/logging.py` | JSON/text logs, context, recursive redaction |
| `app/core/exceptions.py` | Stable codes, categories, HTTP status, retryability |
| `app/core/database.py` | Engine/session lifecycle, SQLite pragmas, transactions |
| `app/api/middleware.py` | Request ID and access logging |
| `app/api/error_handlers.py` | Unified API error envelope |
| `app/api/routes/health.py` | Liveness/readiness |
| `app/repository/scanner.py` | Safe non-executing repository traversal |
| `app/repository/filters.py` | Containment, exclusion, sensitive-file policy |
| `app/repository/file_classifier.py` | Category and language detection |
| `app/repository/parsers/` | Parser interface, registry, Python AST extraction |
| `app/repository/indexer/` | Incremental SQLite indexing, FTS maintenance |
| `app/repository/dependency/` | Static import graph + NetworkX queries |
| `app/repository/retrieval/` | Keyword search, explainable ranking, semantic boundary |
| `app/repository/context/` | Bounded context construction |
| `app/services/repository_service.py` | API/CLI use-case orchestration |
| `app/api/routes/repositories.py` | Repository HTTP surface |
| `app/cli.py` | Config, server, repository/agent/workspace/patch/testing commands |
| `app/services/factory.py` | Shared scoped service construction for API routes and tools |
| `app/api/dependencies.py` | App state access and request-scoped tool executor factory |
| `app/tools/base.py` | `BaseTool`, argument validation, and function schema export |
| `app/tools/result.py` | `ToolResult`, typed errors, and JSON normalization |
| `app/tools/registry.py` | Tool registration, lookup, schema export, and freeze |
| `app/tools/policy.py` | Default-deny capability allowlist (read + proposal writes) |
| `app/tools/executor.py` | `ToolExecutor`, `ToolDeadline`, Session scope, output limits, and structured logs |
| `app/tools/repository/` | Five built-in repository tools |
| `app/tools/workspace/` | Four workspace tools |
| `app/tools/patch/` | Eight patch tools |
| `app/tools/factory.py` | Full agent tool registry builder |
| `app/agent/` | Planner, state machine, runtime loop, in-process task service |
| `app/workspace/` | Isolated snapshot, path safety, file listing/reading |
| `app/patch/` | Unified diff, approval, apply, rollback, audit |
| `app/api/routes/agent.py` | Agent task HTTP surface |
| `app/api/routes/workspace.py` | Workspace HTTP surface |
| `app/api/routes/patch.py` | Patch HTTP surface |
| `app/api/routes/testing.py` | Test discovery/execution HTTP surface |
| `app/testing/` | Discovery, sandbox executor, parser, analyzer, recovery |
| `app/tools/testing/` | Five test-discovery/execution tools |

## 4. Persistence model

The persistence layer uses SQLite and SQLAlchemy 2.x. The `DatabaseManager` is
shared across the application and extended only through table registration via
imports.

### `repositories`

- `id` UUID-like string
- unique resolved `root_path` (internal only; never exposed)
- display name, status, index version
- file/symbol/error counts
- created/updated/last-scan timestamps

### `repository_files`

- repository/file foreign keys
- repository-relative path (unique per repository)
- extension, language, classification
- size, last-modified, SHA-256 content hash
- binary/scan status/error
- parse status/error
- decoded content for retrieval (never returned by file APIs)

### `symbols`

- stable `symbol_id` (repository + path + qualified name + type + start line)
- file/repository foreign keys
- name, type, qualified name, parent
- start/end lines, signature, docstring
- language, async flag, return annotation
- JSON parameters/decorators
- full symbol source (used by context builder)

### `imports`

- repository/file foreign keys
- module, imported name, alias
- relative level, import type
- source line and raw statement

### `symbol_fts` (SQLite FTS5)

Virtual table over symbol name, qualified name, docstring, source path, source
code, and normalized name terms. It is rebuilt per repository after indexing.
If FTS5 is unavailable, keyword search degrades to SQL `LIKE`; the scanner
reports the fallback in warnings.

### `workspaces`

- `id` UUID-like string, repository foreign key, status, file count, total bytes
- created/updated timestamps. The on-disk directory lives under `workspace_root`.

### `workspace_files`

- workspace foreign key, repository-relative path, snapshot SHA-256 hash, size
- immutable snapshot metadata; live files live on disk and may change on apply.

### `patches`

- `id` UUID-like string, workspace foreign key, status
- description, change count, stored unified diff, created/updated timestamps.

### `patch_file_changes`

- patch foreign key, operation (`create`/`modify`/`delete`), relative path
- before/after SHA-256 hashes, new content for create/modify.

### `patch_audit_records`

- patch foreign key, action, from/to status, detail, timestamp. One row per
  lifecycle transition (`created`, `approved`, `rejected`, `applied`,
  `apply_failed`, `rolled_back`).

### `test_runs`

- id, task/workspace/patch foreign keys, framework, command profile, status,
  exit code, timestamps, duration, truncated stdout/stderr, sandbox metadata,
  failure summary, error.

### `test_case_results`

- run foreign key, test id, status, duration, error type/message, traceback
  summary, source file/line.

### `recovery_sessions`

- workspace foreign key, task, status, round, max rounds, current patch/run IDs,
  final report, timestamps.

No trace-persistence or benchmark tables exist yet.

## 5. Repository scanning

### Safety controls

- Resolve the repository root with `Path.resolve(strict=True)`.
- Reject missing paths, files, and filesystem roots.
- Resolve every candidate and prove it stays under the root.
- Skip symlinks.
- Exclude `.git`, `.venv`, `venv`, `node_modules`, caches, build output, data,
  and IDE state by default.
- Exclude `.env*`, private keys, certs, credential/secret filenames before read.
- Enforce max files, per-file bytes, and directory depth.
- Detect binary and invalid UTF-8 files without failing the scan.
- Record per-file errors as non-fatal warnings.

No repository code is imported or executed.

### Incremental reconciliation

- Same content hash + scan status: reuse file and symbol rows.
- New/changed: update file metadata and replace its symbols/imports.
- Removed: delete file row; foreign keys cascade.
- Rebuild FTS after commit.
- Update repository counts and index version.

## 6. AST extraction

Python uses the standard library `ast`:

- module path/docstring
- classes, bases, decorators, methods, nested classes
- functions, async functions, nested functions
- positional-only, positional-or-keyword, keyword-only, varargs, kwargs
- annotations, defaults, return annotations
- docstrings and exact source ranges
- all static `import`/`from` forms, aliases, relative levels, raw statements

Example normalized signature:

```text
async def calculate(self, amount: float, *, currency: str = 'CNY', **kwargs) -> Decimal
```

Symbol extraction is resilient per file: a syntax error is recorded against that
file and does not abort the repository index.

## 7. Dependency graph boundary

The graph is a **static Import dependency graph**, not a runtime call graph.

Node types:

- internal Python module
- internal Python package (`__init__.py`)
- external stdlib/third-party/unresolved dependency

Edges aggregate static imports and carry imported names, source lines, relative
levels, dependency category, and resolution status. Queries support direct
dependencies, direct dependents, in/out degree, cycle detection, maximum depth,
file-to-module resolution, and bounded out/in/both traversal.

Dynamic imports, plugin loading, attribute calls, and monkey-patching are not
resolved and must not be described as known runtime edges.

## 8. Retrieval

### Keyword layer

- SQLite FTS5 when available, SQL `LIKE` fallback otherwise.
- Symbol names, qualified names, paths, docstrings, and source code.
- File-level results for non-Python/unparsed text files.
- Deterministic ranking reasons such as exact name, query-term overlap, path,
  docstring, source code, and FTS5 match.
- Redundant module results are suppressed when a file already has more specific
  matching symbols and the module name/path/docstring did not match.

### Semantic layer

The retrieval layer defines an `EmbeddingProvider` protocol but does not
implement vector storage or provider calls. Search responses always report:

```json
{
  "available": false,
  "provider": null,
  "model": null,
  "dimension": null,
  "reason": "No embedding provider is configured; keyword retrieval remains active"
}
```

Keyword results are never relabeled as semantic results.

## 9. Context Builder

Inputs: repository ID, task text, retrieval limit, token budget.

Outputs:

- database-derived repository summary
- relevant files and symbols with match reasons
- static dependency context
- actual source snippets with file/line ranges and `content_kind=source_code`
- warnings for unparsed files and budget trimming
- estimated token usage and explicit semantic degradation

Budgeting is deterministic (roughly four characters per token). Metadata is
trimmed first, then code snippets are truncated or omitted by relevance until
the budget is respected where possible. Essential task/summary text may still
exceed a pathologically small budget; this is reported in warnings.

## 10. Security boundaries

Current controls:

- loopback bind by default
- no repository code execution
- sensitive filename and hidden directory filtering
- resolved path containment
- symlink skip
- max file/depth/count limits
- no absolute root paths or file content in metadata APIs
- recursive secret redaction in logs/errors
- semantic unavailability cannot be spoofed
- all repository APIs use a unified error envelope and request ID
- tool execution checks a default-deny capability allowlist; it does not isolate
  or sandbox registered Python code
- test execution is sandboxed inside a container (`--network=none`, non-root,
  read-only root, dropped capabilities, bounded memory/CPU/pids) and never falls
  back to host execution
- workspace/patch operations reject `..`, absolute paths, drive letters, and
  symlink escapes; sensitive and binary files are refused
- the original repository is never written; patches mutate only the isolated
  workspace copy
- the agent cannot approve, apply, or roll back a patch (default-deny + `APPLIED`
  re-check); those are user-only API/CLI operations

Explicitly absent:

- user authentication, RBAC, and multi-tenant authorization
- global repository path allowlist
- general-purpose code execution sandbox (only test execution is sandboxed)
- command allowlist
- network egress policy
- rate limiting

The API must remain loopback-only until authentication and authorization exist.

## 11. Testing strategy

Tests use real temporary repositories, real workspaces on disk, and real SQLite
(never mocked filesystems or scan/index results). Coverage includes:

- path traversal, sensitive files, symlinks, invalid encoding, binary, size/depth
- AST functions/classes/methods/nesting/async/imports/syntax errors
- incremental updates, deletion cleanup, duplicate consistency, FTS rebuild
- internal/relative/external/unresolved imports, cycles, degrees, traversal
- keyword retrieval, ranking reasons, file results, FTS fallback, semantic status
- context summary, source line accuracy, budget trimming, warnings
- API error envelopes, request IDs, no absolute path leakage
- real CLI execution
- tool contracts, registry isolation, policy, structured execution results, and
  Session lifecycle; deadline regression covers both cooperative checks and a
  non-cooperative synchronous tool returning after its deadline
- workspace isolation, original-repo immutability, symlink escape,
  sensitive/binary rejection, size limits, CREATE/MODIFY/DELETE, multi-file
  patches, unified diffs, hash conflicts, double apply/rollback, partial-apply
  compensation, rollback conflicts, unapproved apply, tool-level permission
  denial
- test discovery, sandbox command construction, output parsing and failure
  analysis against real pytest/unittest output, and the bounded recovery loop
- full API/CLI flows

The Windows symlink creation test is skipped when the environment does not
permit it.

## 12. Key decisions

| Decision | Rationale |
| --- | --- |
| SQLite + FTS5 | Local reproducibility, zero infrastructure, real ranking |
| Incremental hash reconciliation | Avoid reparse cost and index churn |
| Static import graph | Honest boundary; no fabricated call relationships |
| No embedding provider | No real service configured; explicit degradation |
| Deterministic context builder | Inspectable and testable before LLM planning |
| Shared service for API/CLI | Consistent behavior, less duplication |
| Content stored in SQLite | Enables snippets/retrieval; excluded from API metadata |
| Symlink skip | Simple containment-first policy on Windows |
| No authentication | Local developer tool; documented as loopback-only |
