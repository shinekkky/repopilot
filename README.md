# RepoPilot

**Autonomous Software Engineering Agent & Evaluation Platform**

> **Project status: P1 complete. P2–P9 are not implemented yet.**
>
> RepoPilot now has a real, persistent Repository Intelligence layer: safe
> repository scanning, Python AST extraction, incremental SQLite symbol indexing,
> FTS5 keyword retrieval, static import graphs, deterministic context building,
> repository APIs, and repository CLI commands. The agent loop, patch engine,
> sandbox, benchmark evaluation, and web UI remain planned work.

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
| P2–P9 | Tool calling, agent loop, patch/test engineering, sandbox, evaluation, UI, multi-agent | **Not implemented** |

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

The API binds to loopback by default. No model API key is required for P0/P1.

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
| `REPOPILOT_REPOSITORY_MAX_FILES` | `5000` | Scan file cap |
| `REPOPILOT_REPOSITORY_MAX_FILE_BYTES` | `1000000` | Per-file size cap |
| `REPOPILOT_REPOSITORY_MAX_SCAN_DEPTH` | `40` | Directory depth cap |
| `REPOPILOT_REPOSITORY_DEFAULT_SEARCH_LIMIT` | `10` | Default retrieval results |
| `REPOPILOT_REPOSITORY_MAX_SEARCH_LIMIT` | `50` | Search result cap |
| `REPOPILOT_REPOSITORY_CONTEXT_TOKEN_BUDGET` | `4000` | Default estimated context budget |
| `REPOPILOT_REPOSITORY_MAX_CONTEXT_TOKEN_BUDGET` | `50000` | Context budget cap |
| `REPOPILOT_LLM_MODEL` | `gpt-4.1-mini` | Future model selection |
| `REPOPILOT_LLM_API_KEY` | unset | `SecretStr`; never logged |
| `REPOPILOT_SANDBOX_MODE` | `subprocess` | Docker isolation is not implemented |

## Project structure

```text
app/
├── api/
│   ├── routes/health.py             # Liveness/readiness
│   ├── routes/repositories.py       # P1 repository APIs
│   ├── schemas/common.py            # Health/error contracts
│   ├── schemas/repository.py        # Repository API schemas
│   ├── dependencies.py              # App-scoped dependencies
│   ├── error_handlers.py            # Unified error envelope
│   └── middleware.py                # Request ID + access logs
├── core/
│   ├── config.py                    # Pydantic Settings
│   ├── constants.py                 # Shared constants/enums
│   ├── database.py                  # SQLAlchemy lifecycle
│   ├── exceptions.py                # Stable error hierarchy
│   └── logging.py                   # Structured logs + redaction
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
├── services/repository_service.py   # Shared API/CLI use cases
├── cli.py                           # Typer CLI
└── main.py                          # FastAPI app factory

tests/
├── unit/                            # P0 + P1 unit tests
├── integration/                     # APIs, indexing, CLI
└── security/                        # Secret and scanner boundaries

scripts/smoke_http.py                # P0 HTTP smoke
scripts/smoke_repository_api.py      # P1 end-to-end HTTP smoke
docs/architecture.md                 # Current and planned architecture
docs/reports/P0.md                   # P0 stage report
docs/reports/P1.md                   # P1 stage report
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

Current verified result:

```text
208 passed, 1 skipped
94% branch coverage
Ruff: all checks passed
P1 HTTP smoke: scan/files/symbols/dependencies/search/context all 200
P0 HTTP smoke: liveness 200, readiness 200, error envelope 404
pip check: no broken requirements
```

The skipped test is the Windows symlink test; the environment does not grant
symbolic-link creation. Scanner symlink skipping remains implemented.

## Security posture

- No repository code is executed by scanner, parser, indexer, graph, retrieval,
  context builder, or API.
- API never returns the repository absolute root path or raw file content.
- Sensitive filenames (`.env*`, private keys, certificates, credential/secret
  markers) are excluded before reading.
- Path containment is checked with resolved paths, not string prefixes.
- Symlinks are skipped by default.
- API binds to loopback. Authentication and multi-user authorization are absent.
- P1 provides no code-execution sandbox, command allowlist, or Docker isolation.
- Semantic retrieval is unavailable without a real embedding provider; keyword
  results are never relabeled as semantic.
- Token counts are conservative character-based estimates, not provider-billed
  tokens.

### Known P1 limitations

- Dependency analysis is static import analysis, not a function-call graph.
- Only Python has AST/symbol support; other supported languages get file-level
  search only.
- Parser upgrades do not automatically reparse unchanged files; a clean reindex
  is required.
- Symbol IDs include start lines, so they change when source moves.
- No global repository allowlist or authentication is implemented.
- No embedding provider, vector index, LLM call, agent loop, patch engine,
  sandbox, evaluation, or frontend exists yet.
- Windows symlink creation test is skipped due environment permissions.

## Roadmap

| Stage | Scope |
| --- | --- |
| P0 | Foundation, configuration, logging, errors, health, tests — **complete** |
| P1 | Repository Intelligence, APIs, CLI, tests — **complete** |
| P2 | Tool registry, schemas, permissions, real file/search/git tools |
| P3 | Planner, state machine, custom multi-turn agent loop, context management |
| P4 | Patch engine, test generation, pytest/ruff integration, verification |
| P5 | Sandbox, retry controller, failure diagnosis, recovery |
| P6 | Trace persistence, metrics, observability |
| P7 | 30+ benchmark tasks, evaluator, scoring, regression reports |
| P8 | Task APIs, web UI, multi-agent comparison |
| P9 | System/security/load testing, documentation, demo |

Each stage must pass its own tests, lint, and integration checks before the next
stage begins. Planned capabilities are not described as implemented.
