"""Built-in ``get_dependencies`` tool backed by the static import graph."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService


class GetDependenciesArgs(BaseModel):
    """Arguments accepted by :class:`GetDependenciesTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    repository_id: str = Field(
        min_length=1,
        max_length=64,
        description="ID of an indexed repository.",
    )
    module: str | None = Field(
        default=None,
        max_length=2048,
        description="Optional internal module name to traverse from.",
    )
    file_path: str | None = Field(
        default=None,
        max_length=4096,
        description="Optional relative Python file path to resolve to a module.",
    )
    depth: int = Field(
        default=1,
        ge=0,
        le=25,
        description="Maximum graph traversal depth.",
    )
    direction: Literal["out", "in", "both"] = Field(
        default="out",
        description="Traversal direction: outgoing, incoming, or both.",
    )

    @field_validator("repository_id")
    @classmethod
    def _repository_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("repository_id must not be blank")
        return normalized

    @field_validator("module", "file_path")
    @classmethod
    def _optional_filters_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class GetDependenciesTool(BaseTool):
    """Return the static import dependency graph for a repository."""

    name = "get_dependencies"
    description = "Return static import relationships (never a runtime call graph)."
    args_model = GetDependenciesArgs
    permission = ToolPermission.READ

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        validated = cast(GetDependenciesArgs, args)
        graph = service.dependency_graph(
            validated.repository_id,
            module=validated.module,
            file_path=validated.file_path,
            depth=validated.depth,
            direction=validated.direction,
        )
        return graph.model_dump(mode="json")
