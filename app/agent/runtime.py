"""Autonomous agent execution loop.

The runtime is the deterministic shell around a planner. It owns the loop, the
state machine, and every resource limit; it never trusts the planner to be
correct. Tool calls go through :class:`ToolExecutor`, which re-validates
arguments and re-checks the read-only policy before anything runs. A tool that
fails is recorded honestly and handed back to the planner — it is never masked
as success — while an unrecoverable planning or state error fails the task.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from uuid import uuid4

from app.agent.models import (
    AgentActionType,
    AgentContext,
    AgentExecutionTrace,
    AgentStep,
    AgentTaskStatus,
    utc_now,
)
from app.agent.planner import MockPlanner, Planner
from app.agent.state import AgentStateMachine
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import AgentError, AgentPlanningError, AgentProviderUnavailableError
from app.core.logging import get_logger
from app.tools.executor import ToolExecutor
from app.tools.policy import ToolPolicy
from app.tools.registry import ToolRegistry

logger = get_logger("repopilot.agent")

_TERMINATION_FINAL_ANSWER = "final_answer"
_TERMINATION_MAX_ITERATIONS = "max_iterations"
_TERMINATION_MAX_TOOL_CALLS = "max_tool_calls"
_TERMINATION_TASK_TIMEOUT = "task_timeout"
_TERMINATION_PLANNING_ERROR = "planning_error"
_TERMINATION_PROVIDER_UNAVAILABLE = "provider_unavailable"
_TERMINATION_STATE_ERROR = "state_error"
_TERMINATION_INTERNAL_ERROR = "internal_error"


class AgentRuntime:
    """Run one agent task to completion inside a bounded loop."""

    def __init__(
        self,
        registry: ToolRegistry,
        database: DatabaseManager,
        settings: Settings,
        planner: Planner | None = None,
        policy: ToolPolicy | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._registry = registry
        self._database = database
        self._settings = settings
        self._planner = planner if planner is not None else MockPlanner()
        self._executor = ToolExecutor(registry, database, settings, policy=policy, clock=clock)
        self._clock = clock

    def run(
        self,
        task: str,
        *,
        repository_id: str | None = None,
        task_id: str | None = None,
    ) -> AgentExecutionTrace:
        """Execute the loop and return a full, JSON-safe execution trace."""

        resolved_task_id = task_id or uuid4().hex
        started_mono = self._clock()
        started_at = utc_now()
        state = AgentStateMachine()
        steps: list[AgentStep] = []
        termination_reason: str | None = None
        error: str | None = None
        iterations = 0
        tool_calls = 0

        try:
            state.transition(AgentTaskStatus.PLANNING, "agent task started")
            while True:
                outcome = self._limit_breach(
                    state,
                    started_mono,
                    iterations,
                    tool_calls,
                )
                if outcome is not None:
                    termination_reason, error = outcome
                    break

                iterations += 1
                context = self._build_context(task, repository_id)
                try:
                    action = self._planner.plan(task, context, self._registry.export_tool_schemas())
                except AgentProviderUnavailableError as exc:
                    termination_reason = _TERMINATION_PROVIDER_UNAVAILABLE
                    error = exc.message
                    state.transition(AgentTaskStatus.FAILED, termination_reason)
                    break
                except AgentError as exc:
                    termination_reason = _TERMINATION_PLANNING_ERROR
                    error = exc.message
                    state.transition(AgentTaskStatus.FAILED, termination_reason)
                    break

                if action.type is AgentActionType.FINAL_ANSWER:
                    termination_reason = _TERMINATION_FINAL_ANSWER
                    steps.append(
                        AgentStep(
                            step_number=iterations,
                            action=action,
                            tool_result=None,
                            started_at=utc_now(),
                            completed_at=utc_now(),
                        )
                    )
                    state.transition(AgentTaskStatus.COMPLETED, termination_reason)
                    break

                if action.type is AgentActionType.TOOL_CALL:
                    tool_name = action.tool_name
                    if not tool_name:
                        raise AgentPlanningError("tool_call action is missing a tool name")
                    step_started = utc_now()
                    state.transition(AgentTaskStatus.RUNNING, f"executing tool '{tool_name}'")
                    result = self._executor.execute(tool_name, action.arguments)
                    tool_calls += 1
                    self._planner.observe(result)
                    steps.append(
                        AgentStep(
                            step_number=iterations,
                            action=action,
                            tool_result=result,
                            started_at=step_started,
                            completed_at=utc_now(),
                        )
                    )
                    state.transition(AgentTaskStatus.PLANNING, "tool call completed")
                    continue

                raise AgentPlanningError(f"unknown action type: {action.type.value}")
        except AgentError as exc:
            termination_reason = _TERMINATION_PLANNING_ERROR
            error = exc.message
            _mark_failed(state, termination_reason)
        except Exception:
            # Unexpected failures become a FAILED task and never propagate to
            # the caller; the traceback is logged server-side only.
            termination_reason = _TERMINATION_INTERNAL_ERROR
            error = "Agent runtime encountered an unexpected error"
            logger.exception("agent.task.failed", extra={"data": {"task_id": resolved_task_id}})
            _mark_failed(state, termination_reason)

        completed_at = utc_now()
        duration_ms = max(0.0, (self._clock() - started_mono) * 1000.0)
        logger.info(
            "agent.task.completed",
            extra={
                "data": {
                    "task_id": resolved_task_id,
                    "status": state.state.value,
                    "iterations": iterations,
                    "tool_calls": tool_calls,
                    "duration_ms": duration_ms,
                }
            },
        )
        return AgentExecutionTrace(
            task_id=resolved_task_id,
            task=task,
            repository_id=repository_id,
            status=state.state,
            termination_reason=termination_reason,
            error=error,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            iterations=iterations,
            tool_calls=tool_calls,
            steps=tuple(steps),
        )

    def _limit_breach(
        self,
        state: AgentStateMachine,
        started_mono: float,
        iterations: int,
        tool_calls: int,
    ) -> tuple[str, str] | None:
        """Return a (reason, message) pair when a resource limit is reached."""

        elapsed = max(0.0, self._clock() - started_mono)
        if elapsed >= self._settings.agent_task_timeout_seconds:
            reason = _TERMINATION_TASK_TIMEOUT
            message = f"Task exceeded its {self._settings.agent_task_timeout_seconds}s timeout"
        elif iterations >= self._settings.agent_max_steps:
            reason = _TERMINATION_MAX_ITERATIONS
            message = f"Reached the maximum of {self._settings.agent_max_steps} iterations"
        elif tool_calls >= self._settings.agent_max_tool_calls:
            reason = _TERMINATION_MAX_TOOL_CALLS
            message = f"Reached the maximum of {self._settings.agent_max_tool_calls} tool calls"
        else:
            return None
        state.transition(AgentTaskStatus.FAILED, reason)
        return reason, message

    def _build_context(self, task: str, repository_id: str | None) -> AgentContext:
        schemas = self._registry.export_tool_schemas()
        limit = self._settings.agent_max_context_chars
        context = AgentContext(task=task, repository_id=repository_id, tool_schemas=tuple(schemas))
        while schemas and len(context.model_dump_json()) > limit:
            schemas.pop()
            context = AgentContext(
                task=task,
                repository_id=repository_id,
                tool_schemas=tuple(schemas),
            )
        return context


def _mark_failed(state: AgentStateMachine, reason: str) -> None:
    """Move a non-terminal machine to FAILED, preserving an earlier terminal state."""

    if not state.is_terminal:
        state.transition(AgentTaskStatus.FAILED, reason)
