"""Unit tests for the agent execution loop.

These tests use a fake database (mirroring ``DatabaseManager.session_scope``)
and allowlisted probe tools so the loop, its limits, and its failure handling
can be exercised deterministically without SQLite. The real repository tools
and SQLite are exercised by the integration suite.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import pytest
from app.agent.models import AgentAction, AgentActionType, AgentTaskStatus
from app.agent.planner import MockPlanner
from app.agent.runtime import AgentRuntime
from app.core.config import Settings
from app.tools.base import BaseTool
from app.tools.policy import ToolPolicy
from app.tools.registry import ToolRegistry
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService

pytestmark = pytest.mark.unit


class ProbeArgs(BaseModel):
    """Argument model shared by the runtime probes."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, description="Probe query")


class EchoProbe(BaseTool):
    """Allowlisted probe that echoes its query."""

    name = "search_code"
    description = "Echo probe for agent runtime tests."
    args_model = ProbeArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        return {"query": args.query, "echo": True}


class FailingProbe(BaseTool):
    """Allowlisted probe whose run always fails."""

    name = "build_context"
    description = "Failing probe for agent runtime tests."
    args_model = ProbeArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise RuntimeError("probe boom")


class FakeSession:
    """Minimal session double."""

    def __init__(self) -> None:
        self.committed = False
        self.closed = False


class FakeDatabase:
    """Mirror of ``DatabaseManager.session_scope`` semantics."""

    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []

    @contextmanager
    def session_scope(self) -> Iterator[FakeSession]:
        session = FakeSession()
        self.sessions.append(session)
        try:
            yield session
            session.committed = True
        except Exception:
            raise
        finally:
            session.closed = True


class FakeClock:
    """Controllable monotonic clock."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class AdvancingPolicy(ToolPolicy):
    """Policy double that consumes clock time during authorization."""

    def __init__(self, clock: FakeClock, advance_seconds: float = 60.0) -> None:
        self._clock = clock
        self._advance_seconds = advance_seconds

    def authorize(self, tool: object, context: object | None = None) -> None:
        super().authorize(tool, context)
        self._clock.advance(self._advance_seconds)


def _settings(**overrides: object) -> Settings:
    values: dict[str, Any] = {
        "agent_max_steps": 30,
        "agent_max_tool_calls": 20,
        "agent_task_timeout_seconds": 900,
        "tool_timeout_seconds": 30.0,
        "tool_max_output_chars": 200_000,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def _registry(*tools: BaseTool) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    registry.freeze()
    return registry


def _run(
    *,
    script: list[AgentAction],
    settings: Settings | None = None,
    clock: FakeClock | None = None,
    policy: ToolPolicy | None = None,
    repository_id: str = "repo-1",
) -> object:
    planner = MockPlanner(script=script)
    runtime = AgentRuntime(
        registry=_registry(EchoProbe(), FailingProbe()),
        database=FakeDatabase(),
        settings=settings or _settings(),
        planner=planner,
        policy=policy,
        clock=clock if clock is not None else FakeClock(),
    )
    return runtime.run("find the bug", repository_id=repository_id)


def _tool_call(name: str) -> AgentAction:
    return AgentAction(
        type=AgentActionType.TOOL_CALL,
        tool_name=name,
        arguments={"query": "x"},
        reasoning_summary="test step",
    )


def _final_answer(content: str = "analysis complete") -> AgentAction:
    return AgentAction(type=AgentActionType.FINAL_ANSWER, content=content)


def test_normal_multi_round_execution_completes() -> None:
    trace = _run(script=[_tool_call("search_code"), _tool_call("search_code"), _final_answer()])

    assert trace.status is AgentTaskStatus.COMPLETED
    assert trace.termination_reason == "final_answer"
    assert trace.iterations == 3
    assert trace.tool_calls == 2
    assert len(trace.steps) == 3
    assert all(step.tool_result is not None for step in trace.steps[:2])
    assert trace.steps[2].action.type is AgentActionType.FINAL_ANSWER


def test_final_answer_is_returned() -> None:
    trace = _run(script=[_final_answer("the final conclusion")])

    assert trace.status is AgentTaskStatus.COMPLETED
    assert trace.to_result().final_answer == "the final conclusion"
    assert trace.tool_calls == 0


def test_max_iterations_fails_safely() -> None:
    settings = _settings(agent_max_steps=2)
    trace = _run(script=[_tool_call("search_code")] * 10, settings=settings)

    assert trace.status is AgentTaskStatus.FAILED
    assert trace.termination_reason == "max_iterations"
    assert trace.iterations == 2
    assert trace.error


def test_max_tool_calls_fails_safely() -> None:
    settings = _settings(agent_max_tool_calls=2)
    trace = _run(script=[_tool_call("search_code")] * 10, settings=settings)

    assert trace.status is AgentTaskStatus.FAILED
    assert trace.termination_reason == "max_tool_calls"
    assert trace.tool_calls == 2


def test_task_timeout_fails_safely() -> None:
    clock = FakeClock()
    settings = _settings(agent_task_timeout_seconds=30)
    trace = _run(
        script=[_tool_call("search_code"), _tool_call("search_code")],
        settings=settings,
        clock=clock,
        policy=AdvancingPolicy(clock, advance_seconds=60.0),
    )

    assert trace.status is AgentTaskStatus.FAILED
    assert trace.termination_reason == "task_timeout"


def test_intermediate_tool_failure_is_recorded_and_continues() -> None:
    trace = _run(script=[_tool_call("build_context"), _final_answer()])

    assert trace.status is AgentTaskStatus.COMPLETED
    assert trace.tool_calls == 1
    summary = trace.to_result().tool_call_summary[0]
    assert summary.success is False
    assert summary.error_code == "tool_execution_error"


def test_unregistered_tool_call_is_recorded_without_crashing() -> None:
    trace = _run(script=[_tool_call("missing_tool"), _final_answer()])

    assert trace.status is AgentTaskStatus.COMPLETED
    summary = trace.to_result().tool_call_summary[0]
    assert summary.success is False
    assert summary.error_code == "tool_not_found"


def test_planner_provider_unavailable_fails_task() -> None:
    from app.core.exceptions import AgentProviderUnavailableError

    class UnavailablePlanner(MockPlanner):
        def plan(self, task, context, available_tools):
            raise AgentProviderUnavailableError("no api key")

    runtime = AgentRuntime(
        registry=_registry(EchoProbe()),
        database=FakeDatabase(),
        settings=_settings(),
        planner=UnavailablePlanner(script=[]),
    )

    trace = runtime.run("task", repository_id="repo-1")

    assert trace.status is AgentTaskStatus.FAILED
    assert trace.termination_reason == "provider_unavailable"
    assert trace.error == "no api key"
