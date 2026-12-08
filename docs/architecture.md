# RepoPilot Architecture

> **Scope: P0 and P1 are complete.** P2 tool execution infrastructure and the
> `search_code` built-in tool are complete; `read_file`, `find_symbol`,
> `get_dependencies`, and `build_context` are not implemented yet. P3–P9
> remain planned.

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
  repository tool registry (currently `search_code`); it freezes the supplied
  or built registry and stores it in `app.state.tool_registry`. An injected
  registry is used as-is and is not merged with built-ins.
- FastAPI lifespan creates runtime directories and all registered ORM tables,
  and disposes the database engine at shutdown.
- `RequestContextMiddleware` validates/generates `X-Request-ID`, binds logging
  context, and records request duration/status.
- Expected errors, HTTP errors, validation errors, and unexpected exceptions map
  to one API envelope.
- Repository routes share `RepositoryService` with CLI commands.
- P0 health readiness performs a real `SELECT 1`.

### P1 repository API sequence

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

### P2 tool execution lifecycle

The tool layer is a Python interface, not a new HTTP endpoint. FastAPI's
`get_tool_executor` dependency builds an executor when resolved; it shares the
application's frozen `ToolRegistry` but holds neither a Session nor per-call
execution state. The default registry contains `search_code`.

1. `ToolExecutor` looks up the tool, validates arguments via `BaseTool`, and
   authorizes the tool via `ToolPolicy`. The policy checks the tool name and
   `READ` permission. It is a capability allowlist for registered code, not
   user authentication, RBAC, or an execution sandbox.
2. The executor checks a monotonic `ToolDeadline` before opening an independent
   `session_scope()`. Inside that scope, it builds `RepositoryService` via the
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

### P2 built-in search_code

`SearchCodeTool` is the only implemented built-in. It is a thin adapter over
`RepositoryService.search`: it declares a Pydantic argument model
(`repository_id`, `query`, `limit`), calls the existing keyword retriever, and
projects the resulting `SearchResponse` into an explicit JSON-safe payload.
The tool does not open a Session, access the database directly, read the file
system, or implement a second search algorithm.

- Inputs: `repository_id` (required, non-blank), `query` (required, 1–500
  characters), `limit` (default 10, 1–50). `file_path` and `language` filters
  are intentionally absent because the service does not support them.
- Output: repository ID, query, total, `retrieval_mode`, semantic status, and
  ranked results containing relative `file_path`, optional `symbol_id`,
  symbol metadata, `start_line`/`end_line`, score, match reason, and snippet.
- Retrieval is keyword-only. `semantic_status.available` remains `false`; no
  embedding or vector search exists. The tool does not call an LLM.

The remaining four built-ins (`read_file`, `find_symbol`, `get_dependencies`,
and `build_context`) are not implemented. Function schemas can be exported, but
there is no model-backed function-calling chain, Agent Planner, Agent Loop,
Patch Engine, Sandbox, trace persistence, or Benchmark Evaluator.

## 3. Module responsibilities

| Module | Responsibility | Status |
| --- | --- | --- |
| `app/core/config.py` | Typed settings, path/URL validation, safe summaries | P0 |
| `app/core/logging.py` | JSON/text logs, context, recursive redaction | P0 |
| `app/core/exceptions.py` | Stable codes, categories, HTTP status, retryability | P0 |
| `app/core/database.py` | Engine/session lifecycle, SQLite pragmas, transactions | P0 |
| `app/api/middleware.py` | Request ID and access logging | P0 |
| `app/api/error_handlers.py` | Unified API error envelope | P0 |
| `app/api/routes/health.py` | Liveness/readiness | P0 |
| `app/repository/scanner.py` | Safe non-executing repository traversal | P1 |
| `app/repository/filters.py` | Containment, exclusion, sensitive-file policy | P1 |
| `app/repository/file_classifier.py` | Category and language detection | P1 |
| `app/repository/parsers/` | Parser interface, registry, Python AST extraction | P1 |
| `app/repository/indexer/` | Incremental SQLite indexing, FTS maintenance | P1 |
| `app/repository/dependency/` | Static import graph + NetworkX queries | P1 |
| `app/repository/retrieval/` | Keyword search, explainable ranking, semantic boundary | P1 |
| `app/repository/context/` | Bounded context construction | P1 |
| `app/services/repository_service.py` | API/CLI use-case orchestration | P1 |
| `app/api/routes/repositories.py` | Repository HTTP surface | P1 |
| `app/cli.py` | Config, server, repository commands | P0/P1 |
| `app/services/factory.py` | Shared scoped service construction for API routes and tools | P2 |
| `app/api/dependencies.py` | App state access and request-scoped tool executor factory | P0/P2 |
| `app/tools/base.py` | `BaseTool`, argument validation, and function schema export | P2 |
| `app/tools/result.py` | `ToolResult`, typed errors, and JSON normalization | P2 |
| `app/tools/registry.py` | Tool registration, lookup, schema export, and freeze | P2 |
| `app/tools/policy.py` | Read-only tool capability allowlist | P2 |
| `app/tools/executor.py` | `ToolExecutor`, `ToolDeadline`, Session scope, output limits, and structured logs | P2 |
| `app/tools/repository/search_code.py` | Built-in `search_code` adapter over `RepositoryService.search` | P2 |

## 4. Persistence model

P1 uses SQLite and SQLAlchemy 2.x. P0's `DatabaseManager` is reused unchanged
except for table registration through imports.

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

No task, plan, tool-call, patch, test-run, trace, or benchmark tables exist yet.
They belong to later stages.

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

P1 defines an `EmbeddingProvider` protocol but does not implement vector storage
or provider calls. Search responses always report:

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
- all repository APIs use the P0 error envelope and request ID
- tool execution checks a read-only capability allowlist; it does not isolate
  or sandbox registered Python code

Explicitly absent:

- user authentication, RBAC, and multi-tenant authorization
- global repository path allowlist
- code execution sandbox
- command allowlist
- network egress policy
- Docker isolation
- resource-limited execution
- rate limiting

The API must remain loopback-only until authentication and sandboxing exist.

## 11. Testing strategy

P1 tests use real temporary repositories and real SQLite, not mocked scan/index
results. Coverage includes:

- path traversal, sensitive files, symlinks, invalid encoding, binary, size/depth
- AST functions/classes/methods/nesting/async/imports/syntax errors
- incremental updates, deletion cleanup, duplicate consistency, FTS rebuild
- internal/relative/external/unresolved imports, cycles, degrees, traversal
- keyword retrieval, ranking reasons, file results, FTS fallback, semantic status
- context summary, source line accuracy, budget trimming, warnings
- API error envelopes, request IDs, no absolute path leakage
- real CLI execution

P2 infrastructure tests cover tool contracts, registry isolation, policy,
structured execution results, and Session lifecycle with test tools and
SQLite. Deadline regression tests cover both cooperative checks and a
non-cooperative synchronous tool returning after its deadline. See the
[P1 report](reports/P1.md) for the historical P1 test baseline. The Windows
symlink creation test is skipped when the environment does not permit it.

## 12. Stage gates

P1 is accepted only when:

- scanner, parser, index, graph, retrieval, context, API, and CLI run for real;
- P0's 69 tests still pass;
- at least 50 meaningful P1 tests pass;
- branch coverage stays at or above 90%;
- Ruff and dependency checks pass;
- real HTTP and CLI smoke tests pass;
- documentation records limitations honestly.

P0 and P1 are complete. P2 has delivered the tool execution infrastructure and
the `search_code` built-in; the remaining four repository tools are planned for
later batches. P2 changes must preserve P0/P1 public behavior, with
compatibility tests for any intentional changes.
P3 onward remains planned: agent planning, agent loop, and model-backed function
calling (P3); patch and test engineering (P4); sandbox (P5); trace persistence
(P6); benchmark evaluation (P7); APIs and UI (P8); system testing (P9).

## 13. Key decisions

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
| No auth in P1 | Local developer tool; documented as loopback-only |
