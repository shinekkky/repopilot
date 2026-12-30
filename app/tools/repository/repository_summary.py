"""Built-in ``repository_summary`` tool backed by repository index metadata."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService


class RepositorySummaryArgs(BaseModel):
    """Arguments accepted by :class:`RepositorySummaryTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    repository_id: str = Field(
        min_length=1,
        max_length=64,
        description="ID of an indexed repository.",
    )

    @field_validator("repository_id")
    @classmethod
    def _repository_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("repository_id must not be blank")
        return normalized


class RepositorySummaryTool(BaseTool):
    """Return index metadata and language distribution for a repository."""

    name = "repository_summary"
    description = "Return index metadata, counts, and language distribution for a repository."
    args_model = RepositorySummaryArgs
    permission = ToolPermission.READ

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        validated = cast(RepositorySummaryArgs, args)
        return service.summary(validated.repository_id)
