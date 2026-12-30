"""Agent API request schemas."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AgentTaskRequest(BaseModel):
    """Request to submit an agent task for in-process execution."""

    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1, max_length=4000)
    repository_id: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("task")
    @classmethod
    def task_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("task must not be blank")
        return normalized

    @field_validator("repository_id")
    @classmethod
    def repository_id_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None
