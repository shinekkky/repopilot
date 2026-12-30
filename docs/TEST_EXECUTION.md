# Test Execution

This document describes test discovery, secure execution, result parsing, and
failure analysis.

## 1. Test discovery (`app/testing/discovery.py`)

Discovery is **static**: it reads files and configuration but never executes
repository code, never runs `setup.py`, never installs dependencies, and never
touches the network.

Sources inspected:

- `pyproject.toml` (`[tool.pytest.ini_options]`) via `tomllib`
- `pytest.ini`, `tox.ini`, `setup.cfg` (`[pytest]` / `[tool:pytest]`) via
  `configparser`
- naming conventions (`test_*.py`, `*_test.py`, `test`/`tests` directories)
- AST inspection (no execution) for `test_*` functions, `Test*` classes, and
  `unittest.TestCase` subclasses

Output (`DiscoveryReport`):

- `framework` — `pytest` or `unittest`
- `test_files`, `test_directories`, `test_candidates`
- `discovery_evidence` — where each signal came from
- `confidence` — `high`/`medium`/`low`/`none`
- `warnings` — ambiguity and gaps

Confidence is `none` when no tests are found, and a guessed framework is always
labelled `low` with a warning rather than presented as verified.

## 2. Secure execution (`app/testing/executor.py`)

Test execution is container-only. A subprocess timeout plus a command allowlist
is **not** treated as a sandbox.

- `SandboxPolicy.authorize()` fails unless `REPOPILOT_TESTING_EXECUTION_ENABLED`
  is set **and** a live Docker runtime is detected (`docker version`).
- `SandboxExecutor` runs a server-built `CommandProfile` inside Docker. The
  repository never controls container flags.
- If Docker is unavailable, the run is persisted with status
  `SANDBOX_UNAVAILABLE` and a clear message; it **never** falls back to running
  tests on the host.

Container isolation flags (all built server-side, no shell):

- `--network=none` — no network access
- `--user 1000:1000` — non-root
- `--read-only` — read-only root filesystem
- `--cap-drop ALL` — drop all Linux capabilities
- `--security-opt no-new-privileges`
- `--memory`, `--cpus`, `--pids-limit` — CPU/memory/process limits
- `--tmpfs /tmp:rw,noexec,nosuid` — separate writable, no-exec temp
- `-v <workspace>:/workspace:ro` — only the workspace is mounted, read-only
- `PYTHONDONTWRITEBYTECODE=1`, `TMPDIR=/tmp`

The container command is assembled as an argv list (`subprocess` with
`shell=False`). Targets are validated server-side before being appended; shell
metacharacters, `..`, absolute paths, and drive letters are rejected.

Supported commands (built by `build_entrypoint`):

- pytest: full run, file, directory, node ID
- unittest: `discover`, or a validated dotted module name

## 3. Persistence (`app/testing/models.py`)

Every run is persisted to SQLite (`test_runs`); parsed per-test results are
stored in `test_case_results`. Nothing test-related is kept only in memory.

`TestRun` records: `run_id`, `task_id`, `workspace_id`, `patch_id`, `framework`,
`command_profile`, `status`, `exit_code`, timestamps, `duration_ms`,
truncated `stdout`/`stderr`, `sandbox_metadata`, and `failure_summary`.

`TestRunStatus`: `pending`, `queued`, `running`, `passed`, `failed`, `timeout`,
`cancelled`, `sandbox_unavailable`, `error`.

## 4. Result parsing (`app/testing/parser.py`)

The parser reads captured output only. It extracts:

- `passed`, `failed`, `skipped`, `errors`, `warnings`
- per-failure `test_id`, `error_type`, `error_message`, `traceback_summary`,
  `source_file`, `source_line`

The exit code is cross-validated: a non-zero exit code with a fully-passing
parse is never reported as passed, and an unparseable result is marked
`parse_status="unknown"` rather than guessed.

## 5. Failure analysis (`app/testing/analyzer.py`)

Each failure is classified into:

`ASSERTION_FAILURE`, `IMPORT_ERROR`, `SYNTAX_ERROR`, `TYPE_ERROR`,
`DEPENDENCY_ERROR`, `TIMEOUT`, `ENVIRONMENT_ERROR`, `COLLECTION_ERROR`, or
`UNKNOWN`.

Findings separate **direct evidence** (the failing source file is one the patch
changed) from **inference**. A test failure is never treated as proof of a patch
defect — correlation is evidence, not causation.

## 6. Security summary and limits

- Only the configured trusted image is run; the repository cannot supply flags
  or a custom runner script.
- No `pip install`, no `curl`/`wget`, no shell, no arbitrary executables.
- `--network=none` by default; only the workspace is mounted (read-only).
- Output, duration, concurrency, file count, memory, CPU, and pids are bounded.
- No host fallback: without a container runtime the run is
  `SANDBOX_UNAVAILABLE`.

## 7. Verification status

- **Verified in this environment**: static discovery, command construction and
  isolation flags (unit-tested), the `SANDBOX_UNAVAILABLE` gate, output capping,
  timeout termination, and parsing/analysis against **real** pytest and unittest
  output produced by the host interpreter in the test harness.
- **Not verified in this environment**: real containerized execution, because
  no Docker daemon is running here. Container execution is implemented but must
  be verified on a machine with a Docker daemon and a trusted test image that
  includes the target framework (e.g. an image with pytest installed).
