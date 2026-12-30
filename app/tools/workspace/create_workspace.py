"""Built-in ``create_workspace`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.workspace.service import WorkspaceService


class CreateWorkspaceArgs(BaseModel):
    """Arguments accepted by :class:`CreateWorkspaceTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    repository_id: str = Field(min_length=1, max_length=64)

    @field_validator("repository_id")
    @classmethod
    def _repository_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("repository_id must not be blank")
        return normalized


class CreateWorkspaceTool(BaseTool):
    """Snapshot a repository into a new isolated workspace."""

    name = "create_workspace"
    description = "Create an isolated workspace snapshot from an indexed repository."
    args_model = CreateWorkspaceArgs
    permission = ToolPermission.WRITE
    service_kind = "workspace"

    def run(self, args: BaseModel, service: WorkspaceService) -> object:
        validated = cast(CreateWorkspaceArgs, args)
        return service.create(validated.repository_id).model_dump(mode="json")
