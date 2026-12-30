# Recovery Loop

The recovery loop turns a single patch cycle into a bounded, approval-gated
fix-test loop:

```
propose fix → user approves → apply → discover tests → run tests →
analyze failures → (pass: done | fail: propose next fix) → …
```

## 1. Components (`app/testing/recovery.py`)

- `RecoverySession` (persisted): workspace, task, status, round, `max_rounds`,
  current patch ID, current test-run ID, final report.
- `RecoveryService.start(task, workspace_id)` proposes the first patch and
  stores its ID.
- `RecoveryService.advance(session_id)` runs the tests for the current applied
  patch, analyzes the result, and either finishes or proposes the next fix.

`RecoveryStatus`: `awaiting_approval`, `completed`, `exhausted`, `error`.

## 2. Flow

1. `start` runs the agent (via `AgentRuntime`) with a planner whose job is to
   propose a patch through `create_patch`. The patch is `PENDING_APPROVAL`.
2. The user approves and applies the patch through the existing patch API/CLI.
3. `advance` discovers the framework, runs the tests (`TestingService.run`)
   with the patch ID, and records the test-run ID.
4. If the run passed, the session is `COMPLETED`. If it failed and the round
   budget remains, the loop proposes the next fix and returns to
   `awaiting_approval`. If the budget is exhausted, the session is `EXHAUSTED`.

## 3. Invariants

- **Bounded**: `REPOPILOT_RECOVERY_MAX_ROUNDS` (default 3) caps fix rounds and
  `REPOPILOT_RECOVERY_MAX_TEST_RUNS` caps test executions.
- **No auto-approval**: the loop never approves or applies a patch; it only
  proposes. Approval/application remain user-only.
- **No host execution**: tests run through `TestingService`, which uses the
  sandbox executor (container-only). Without a container the run is
  `SANDBOX_UNAVAILABLE`.
- **No original-repo writes**: patches apply inside the isolated workspace only.
- **Full trace**: each round records its patch ID and test-run ID; the agent
  trace is produced by the existing `AgentRuntime`.
- **Planner honesty**: no default planner fabricates fixes. `RecoveryService`
  requires a planner factory and raises `ConfigurationError` when none is
  supplied; the deterministic `MockPlanner` remains explicitly labelled.

## 4. Example

```python
from app.testing.recovery import RecoveryService

with database.session_scope() as session:
    recovery = RecoveryService(session, database, settings, planner_factory=factory)
    started = recovery.start("fix the failing test", workspace_id)

# user approves and applies started.current_patch_id ...

with database.session_scope() as session:
    recovery = RecoveryService(session, database, settings, planner_factory=factory)
    advanced = recovery.advance(started.session_id)
```

## 5. Verification status

Verified in this environment with a deterministic planner and **real** pytest
execution in the test harness: a two-round fix (buggy patch → failing test →
fix patch → passing test) reaches `completed`, and a never-fixing planner with
`max_rounds=2` reaches `exhausted`. Containerized execution is unverified here
(no Docker daemon).
