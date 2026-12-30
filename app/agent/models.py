"""Unified data models for the agent planning and execution layer.

All models are Pydantic documents that serialize to JSON. Tool execution output
is recorded through :class:`app.tools.result.ToolResult`, which is already JSON
safe; the agent layer never stores raw ORM objects, sessions, or model hidden
reasoning.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.tools.result import ToolResult


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(UTC)


class AgentTaskStatus(StrEnum):
    """Lifecycle states of an agent task."""

    PENDING = "pending"
    PLANNING = "planning"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AgentActionType(StrEnum):
    """Kinds of action a planner may emit."""

    TOOL_CALL = "tool_call"
    FINAL_ANSWER = "final_answer"


class AgentAction(BaseModel):
    """One auditable action produced by a planner.

    ``reasoning_summary`` holds a short, auditable summary only; hidden model
    reasoning is never stored or returned.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: AgentActionType
    tool_name: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    content: str | None = None
    reasoning_summary: str | None = None

    @model_validator(mode="after")
    def _validate_action_shape(self) -> AgentAction:
        if self.type is AgentActionType.TOOL_CALL and (
            not self.tool_name or not self.tool_name.strip()
        ):
            raise ValueError("tool_call action requires a non-blank tool_name")
        if self.type is AgentActionType.FINAL_ANSWER and (
            not self.content or not self.content.strip()
        ):
            raise ValueError("final_answer action requires non-blank content")
        return self


class AgentMessage(BaseModel):
    """One message in a model conversation (used by model-backed planners)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_name: str | None = None
    tool_call_id: str | None = None


class AgentStep(BaseModel):
    """One executed step: the action and its (optional) tool result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    step_number: int = Field(ge=1)
    action: AgentAction
    tool_result: ToolResult | None = None
    started_at: datetime
    completed_at: datetime | None = None


class StateTransition(BaseModel):
    """One recorded state-machine transition."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    previous_state: AgentTaskStatus
    current_state: AgentTaskStatus
    timestamp: datetime
    reason: str = Field(min_length=1)


class AgentTask(BaseModel):
    """A submitted agent task with its current lifecycle status."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str = Field(default_factory=lambda: uuid4().hex)
    task: str = Field(min_length=1)
    repository_id: str | None = None
    status: AgentTaskStatus = AgentTaskStatus.PENDING
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("task")
    @classmethod
    def _task_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("task must not be blank")
        return normalized


class AgentContext(BaseModel):
    """Inputs a planner receives for one planning turn."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task: str
    repository_id: str | None = None
    tool_schemas: tuple[dict[str, Any], ...] = ()


class AgentToolCallSummary(BaseModel):
    """Compact, auditable summary of one tool call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    step_number: int
    tool_name: str
    success: bool
    duration_ms: float = Field(ge=0)
    truncated: bool = False
    error_code: str | None = None
    error_message: str | None = None


class AgentExecutionResult(BaseModel):
    """Outcome of one agent task, suitable for API and CLI presentation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str
    task: str
    repository_id: str | None = None
    status: AgentTaskStatus
    final_answer: str | None = None
    termination_reason: str | None = None
    error: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: float = Field(ge=0)
    iterations: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    tool_call_summary: tuple[AgentToolCallSummary, ...] = ()


class AgentExecutionTrace(BaseModel):
    """Full execution trace, including every step and tool result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str
    task: str
    repository_id: str | None = None
    status: AgentTaskStatus
    termination_reason: str | None = None
    error: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: float = Field(ge=0)
    iterations: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    steps: tuple[AgentStep, ...] = ()

    def to_result(self) -> AgentExecutionResult:
        """Project the full trace into a summary result payload."""

        summaries: list[AgentToolCallSummary] = []
        for step in self.steps:
            if step.tool_result is None:
                continue
            result = step.tool_result
            summaries.append(
                AgentToolCallSummary(
                    step_number=step.step_number,
                    tool_name=result.tool_name,
                    success=result.success,
                    duration_ms=result.execution_time_ms,
                    truncated=result.truncated,
                    error_code=result.error.code.value if result.error else None,
                    error_message=result.error.message if result.error else None,
                )
            )
        return AgentExecutionResult(
            task_id=self.task_id,
            task=self.task,
            repository_id=self.repository_id,
            status=self.status,
            final_answer=_final_answer_from_trace(self.steps),
            termination_reason=self.termination_reason,
            error=self.error,
            started_at=self.started_at,
            completed_at=self.completed_at,
            duration_ms=self.duration_ms,
            iterations=self.iterations,
            tool_calls=self.tool_calls,
            tool_call_summary=tuple(summaries),
        )


def _final_answer_from_trace(steps: tuple[AgentStep, ...]) -> str | None:
    """Return the final-answer content recorded on the last step, if any."""

    for step in reversed(steps):
        if step.action.type is AgentActionType.FINAL_ANSWER and step.action.content:
            return step.action.content
    return None
