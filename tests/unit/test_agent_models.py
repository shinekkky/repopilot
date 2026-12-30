"""Unit tests for the agent data models."""

from __future__ import annotations

import json

import pytest
from app.agent.models import (
    AgentAction,
    AgentActionType,
    AgentExecutionResult,
    AgentExecutionTrace,
    AgentStep,
    AgentTask,
    AgentTaskStatus,
    utc_now,
)
from app.tools.result import ToolResult
from pydantic import ValidationError

pytestmark = pytest.mark.unit


def test_agent_task_has_uuid_identifier_and_serializes() -> None:
    task = AgentTask(task="find the bug", repository_id="repo-1")

    assert task.task_id
    assert task.status is AgentTaskStatus.PENDING
    assert task.created_at == task.updated_at
    json.dumps(task.model_dump(mode="json"))


def test_agent_task_rejects_blank_task() -> None:
    with pytest.raises(ValidationError):
        AgentTask(task="   ")


def test_tool_call_action_requires_a_tool_name() -> None:
    with pytest.raises(ValidationError):
        AgentAction(type=AgentActionType.TOOL_CALL, arguments={})


def test_final_answer_action_requires_content() -> None:
    with pytest.raises(ValidationError):
        AgentAction(type=AgentActionType.FINAL_ANSWER)


def test_action_is_json_serializable() -> None:
    action = AgentAction(
        type=AgentActionType.TOOL_CALL,
        tool_name="search_code",
        arguments={"query": "calculate"},
        reasoning_summary="short auditable summary",
    )

    serialized = json.dumps(action.model_dump(mode="json"))

    assert '"tool_name": "search_code"' in serialized


def test_trace_to_result_derives_summary_and_final_answer() -> None:
    tool_result = ToolResult(
        tool_name="search_code",
        success=True,
        data={"results": []},
        execution_time_ms=1.0,
    )
    steps = (
        AgentStep(
            step_number=1,
            action=AgentAction(
                type=AgentActionType.TOOL_CALL,
                tool_name="search_code",
                arguments={"query": "x"},
            ),
            tool_result=tool_result,
            started_at=utc_now(),
            completed_at=utc_now(),
        ),
        AgentStep(
            step_number=2,
            action=AgentAction(type=AgentActionType.FINAL_ANSWER, content="done"),
            tool_result=None,
            started_at=utc_now(),
            completed_at=utc_now(),
        ),
    )
    trace = AgentExecutionTrace(
        task_id="task-1",
        task="find it",
        repository_id="repo-1",
        status=AgentTaskStatus.COMPLETED,
        termination_reason="final_answer",
        started_at=utc_now(),
        completed_at=utc_now(),
        duration_ms=5.0,
        iterations=2,
        tool_calls=1,
        steps=steps,
    )

    result = trace.to_result()

    assert isinstance(result, AgentExecutionResult)
    assert result.task_id == "task-1"
    assert result.status is AgentTaskStatus.COMPLETED
    assert result.final_answer == "done"
    assert result.iterations == 2
    assert result.tool_calls == 1
    assert len(result.tool_call_summary) == 1
    assert result.tool_call_summary[0].tool_name == "search_code"
    assert result.tool_call_summary[0].success is True


def test_failed_tool_summary_preserves_error_code() -> None:
    from app.tools.result import ToolErrorCode, ToolErrorDetail

    result = ToolResult(
        tool_name="search_code",
        success=False,
        error=ToolErrorDetail(code=ToolErrorCode.TOOL_TIMEOUT, message="timed out"),
        execution_time_ms=1.0,
    )
    steps = (
        AgentStep(
            step_number=1,
            action=AgentAction(
                type=AgentActionType.TOOL_CALL,
                tool_name="search_code",
                arguments={},
            ),
            tool_result=result,
            started_at=utc_now(),
            completed_at=utc_now(),
        ),
    )
    trace = AgentExecutionTrace(
        task_id="task-2",
        task="find it",
        repository_id="repo-1",
        status=AgentTaskStatus.FAILED,
        termination_reason="max_iterations",
        started_at=utc_now(),
        completed_at=utc_now(),
        duration_ms=1.0,
        iterations=1,
        tool_calls=1,
        steps=steps,
    )

    summary = trace.to_result().tool_call_summary[0]

    assert summary.success is False
    assert summary.error_code == "tool_timeout"
    assert summary.error_message == "timed out"
