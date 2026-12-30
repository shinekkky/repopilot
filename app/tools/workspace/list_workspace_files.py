"""Built-in ``list_workspace_files`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.workspace.service import WorkspaceService


class ListWorkspaceFilesArgs(BaseModel):
    """Arguments accepted by :class:`ListWorkspaceFilesTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    workspace_id: str = Field(min_length=1, max_length=64)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("workspace_id must not be blank")
        return normalized


class ListWorkspaceFilesTool(BaseTool):
    """List current files in a workspace with live content hashes."""

    name = "list_workspace_files"
    description = "List files in a workspace with their current SHA-256 hashes."
    args_model = ListWorkspaceFilesArgs
    permission = ToolPermission.READ
    service_kind = "workspace"

    def run(self, args: BaseModel, service: WorkspaceService) -> object:
        validated = cast(ListWorkspaceFilesArgs, args)
        files = service.list_files(validated.workspace_id)
        return {
            "workspace_id": validated.workspace_id,
            "total": len(files),
            "files": [file.model_dump(mode="json") for file in files],
        }
