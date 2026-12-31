# Phase 3 Report — Test Execution & Recovery

**Branch:** `feature/phase-2-tool-execution` · **Date:** 2026-12-30

## 1. Scope

This phase adds safe test discovery, secure (container-only) test execution,
real result parsing, failure analysis, and a bounded, approval-gated recovery
loop on top of the existing workspace and patch engine.

## 2. Delivered modules

| Module | Contents |
| --- | --- |
| `app/testing/discovery.py` | Static pytest/unittest discovery (AST + config) |
| `app/testing/executor.py` | Docker-only sandbox executor, policy, command builder |
| `app/testing/parser.py` | pytest/unittest output parsing + exit-code cross-validation |
| `app/testing/analyzer.py` | Failure classification + evidence attribution |
| `app/testing/service.py` | `TestingService` (discover/run/get/list/cancel/analyze/logs) |
| `app/testing/recovery.py` | `RecoveryService` + `RecoverySession` |
| `app/testing/models.py` | `TestRun`, `TestCaseResult`, `RecoverySession` ORM + DTOs |
| `app/tools/testing/` | `discover_tests`, `run_tests`, `get_test_run`, `list_test_runs`, `analyze_test_failure` |
| `app/api/routes/testing.py` | Testing HTTP surface |
| `app/cli.py` | `repopilot testing …` commands |

## 3. Sandbox architecture and isolation

Test execution is **container-only**. `SandboxPolicy` requires both
`REPOPILOT_TESTING_EXECUTION_ENABLED` and a live Docker runtime. The executor
builds the Docker argv itself (no shell, `--network=none`, non-root, read-only
root, `--cap-drop ALL`, `no-new-privileges`, memory/cpu/pids limits, noexec
tmpfs, workspace mounted read-only). Without a runtime the run is persisted as
`SANDBOX_UNAVAILABLE`; it never falls back to host execution.

## 4. Verification

- **pytest:** 677 passed, 0 failed, 2 skipped (symlink creation unavailable on Windows)
- **coverage:** 91% (threshold 85%)
- **ruff check / format:** passed
- **pip check:** passed
- **HTTP / Repository API smoke:** passed

Real execution used throughout: static discovery over real files; the parser
and analyzer were validated against **real** pytest and unittest output produced
by the host interpreter in the test harness (via an explicitly-labelled
`LocalSubprocessRunner` test double — not the production executor). The recovery
loop was verified end-to-end with a deterministic planner and real pytest runs.

## 5. Security-review fixes

A final pre-commit security review added three hardening fixes:

- **Container termination on timeout**: the Docker client now runs with a unique
  `--name`; on timeout the executor explicitly issues `docker kill <name>` and
  `docker rm -f <name>` so a killed client cannot leave the container running.
- **`testing_image` validation**: the setting now rejects blank values and shell
  metacharacters, keeping the image a plain, server-controlled reference.
- **Recovery on `SANDBOX_UNAVAILABLE`**: the recovery loop now terminates with
  `ERROR` when a run is `sandbox_unavailable` or `error`, instead of proposing
  another fix that could never be validated.

## 6. Real-container verification

**Not verified in this environment** — no Docker daemon is running here. The
sandbox adapter (command construction, isolation flags, `SANDBOX_UNAVAILABLE`
gate, output capping, timeout kill) is unit-tested, but real containerized
execution must be verified on a machine with a Docker daemon and a trusted test
image containing the target framework (pytest is not in `python:3.11-slim`;
configure `REPOPILOT_TESTING_IMAGE` accordingly).

## 7. Known issues

- No Docker daemon in this environment, so containerized execution is unverified.
- Test runs are synchronous (no background queue); `cancel` can only cancel a
  not-yet-started run.
- `LocalSubprocessRunner` is test-only and clearly labelled; it is not reachable
  from the production executor.
- The default image `python:3.11-slim` does not include pytest; users must
  configure `REPOPILOT_TESTING_IMAGE` to a trusted image that does.
