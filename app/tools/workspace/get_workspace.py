"""Built-in ``get_workspace`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.workspace.service import WorkspaceService


class GetWorkspaceArgs(BaseModel):
    """Arguments accepted by :class:`GetWorkspaceTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    workspace_id: str = Field(min_length=1, max_length=64)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("workspace_id must not be blank")
        return normalized


class GetWorkspaceTool(BaseTool):
    """Return metadata for an existing workspace."""

    name = "get_workspace"
    description = "Return metadata for a workspace."
    args_model = GetWorkspaceArgs
    permission = ToolPermission.READ
    service_kind = "workspace"

    def run(self, args: BaseModel, service: WorkspaceService) -> object:
        validated = cast(GetWorkspaceArgs, args)
        return service.get(validated.workspace_id).model_dump(mode="json")
