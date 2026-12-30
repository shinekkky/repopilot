# Agent Core

This document describes the agent loop, its planner contract, the state machine,
the tool policy, and how the workspace/patch workflow plugs into the agent
without granting it write access.

## 1. Components

| Module | Responsibility |
| --- | --- |
| `app/agent/planner.py` | `Planner` protocol, `MockPlanner`, `LLMPlanner`, strict action parser |
| `app/agent/models.py` | Pydantic documents: actions, steps, traces, results |
| `app/agent/state.py` | `AgentStateMachine` with validated transitions |
| `app/agent/runtime.py` | `AgentRuntime`: bounded loop, limits, honest tool recording |
| `app/agent/service.py` | `AgentService`: in-process task submission and retrieval |
| `app/api/routes/agent.py` | `POST /agent/tasks`, `GET /agent/tasks/{id}`, `GET /agent/tasks/{id}/trace` |

## 2. The loop

`AgentRuntime.run` owns every limit and never trusts the planner:

1. Transition to `PLANNING`.
2. Check resource limits before each iteration: task timeout, max steps, max
   tool calls. Any breach fails the task with a stable `termination_reason`.
3. Build an `AgentContext` (task, repository id, tool schemas) whose serialized
   size is bounded by `agent_max_context_chars`.
4. Ask the planner for one `AgentAction`.
5. `FINAL_ANSWER` → `COMPLETED`. `TOOL_CALL` → execute through `ToolExecutor`,
   record the `ToolResult` honestly (including failures), and loop.

A tool failure is handed back to the planner; it is never relabeled as success.
Unexpected exceptions become a `FAILED` task with a generic message and a
server-side traceback log.

## 3. Planner contract

A planner reduces every model decision to a validated `AgentAction`. It never
returns hidden reasoning — only a short auditable `reasoning_summary`.

- `MockPlanner` is the deterministic offline default. It runs a fixed repository
  inspection script and emits a final answer citing collected evidence. It is
  explicitly labelled "deterministic mock" and never claims to be a model.
- `LLMPlanner` uses the OpenAI-compatible client configured in `Settings`. It
  raises `AgentProviderUnavailableError` when no key is set and never fabricates
  a successful model call.

`parse_action` is the strict, shared parser used by both planners. It rejects
invalid JSON, unknown action types, blank tool names/content, non-mapping
arguments, and tool names outside `available_tools` without echoing raw inputs.

## 4. State machine

`AgentTaskStatus`: `pending → planning ⇄ running → completed | failed | cancelled`.

Every transition records the previous state, the new state, a UTC timestamp, and
a reason. Illegal transitions raise `AgentStateError` rather than corrupting the
status. Terminal states have no outgoing edges.

## 5. Tool policy (default-deny)

`ToolPolicy` is a capability boundary for tool definitions, not authentication,
RBAC, or a sandbox. It never inspects arguments and never executes tools.

- `READ` tools whose names are on the repository or workspace/patch read
  allowlists are granted.
- `create_workspace` and `create_patch` are granted as **non-destructive
  proposal writes**: the former copies into an isolated directory, the latter
  records a `PENDING_APPROVAL` patch. Neither mutates the original repository.
- Every other `WRITE` tool (`approve_patch`, `reject_patch`, `apply_patch`,
  `rollback_patch`) and every `EXECUTE` tool is denied.
- `discover_tests`, `get_test_run`, `list_test_runs`, and
  `analyze_test_failure` are READ tools the agent may call. `run_tests` is
  `EXECUTE` and denied by default: test execution is user-only and additionally
  gated by a separate sandbox policy (enabled flag + container runtime).

This is what makes the agent a *proposal* agent: it can inspect and propose, but
it cannot approve, apply, or roll back.

## 6. Workspace/patch integration

The agent's full registry contains all 17 tools (5 repository + 4 workspace + 8
patch). The default-deny policy means the agent can only:

- snapshot a workspace (`create_workspace`),
- list/read workspace files,
- propose a patch (`create_patch`),
- preview/validate a patch and read its status.

The approval, application, and rollback steps are user-only API/CLI operations
that call `PatchService` directly, bypassing the tool executor entirely.

### Invariants

1. **The agent cannot approve.** `approve_patch`/`apply_patch`/`rollback_patch`
   are WRITE tools denied by policy, so an agent tool call returns
   `tool_permission_denied` before reaching the patch service.
2. **The runtime has no approval path.** There is no action, state, or branch in
   `AgentRuntime` that produces an approval result.
3. **Direct tool calls cannot bypass approval.** Even if `apply_patch` were
   reachable, `PatchService.apply` refuses any patch that is not `APPROVED`
   (`PatchApprovalRequiredError`).
4. **The original repository is never written.** Patches apply inside the
   isolated workspace copy only.

## 7. Example: propose, approve, apply

```python
from app.agent.runtime import AgentRuntime
from app.tools.factory import build_agent_tool_registry

registry = build_agent_tool_registry()
registry.freeze()

trace = AgentRuntime(registry, database, settings, planner=WorkflowPlanner(...)).run(
    "make the change", repository_id=repository_id
)
# The agent created a workspace and a PENDING_APPROVAL patch. The user now
# approves and applies through PatchService / the HTTP API / the CLI.
```

See [WORKSPACE_AND_PATCH.md](WORKSPACE_AND_PATCH.md) for the patch lifecycle and
rollback semantics.
