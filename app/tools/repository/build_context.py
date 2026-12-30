"""Built-in ``build_context`` tool backed by the repository context builder."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService


class BuildContextArgs(BaseModel):
    """Arguments accepted by :class:`BuildContextTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    repository_id: str = Field(
        min_length=1,
        max_length=64,
        description="ID of an indexed repository.",
    )
    task: str = Field(
        min_length=1,
        max_length=4000,
        description="Task description used to select relevant evidence.",
    )
    token_budget: int | None = Field(
        default=None,
        ge=128,
        le=50_000,
        description="Optional character-based context budget; defaults to settings.",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum number of relevant retrieval results.",
    )

    @field_validator("repository_id")
    @classmethod
    def _repository_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("repository_id must not be blank")
        return normalized

    @field_validator("task")
    @classmethod
    def _task_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("task must not be blank")
        return normalized


class BuildContextTool(BaseTool):
    """Build bounded repository context from indexed evidence without an LLM."""

    name = "build_context"
    description = "Build bounded repository context (summary, symbols, dependencies, snippets)."
    args_model = BuildContextArgs
    permission = ToolPermission.READ

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        validated = cast(BuildContextArgs, args)
        context = service.build_context(
            validated.repository_id,
            task=validated.task,
            token_budget=validated.token_budget,
            limit=validated.limit,
        )
        return context.model_dump(mode="json")
