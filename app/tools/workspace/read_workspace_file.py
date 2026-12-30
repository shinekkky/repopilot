"""Built-in ``read_workspace_file`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.workspace.service import WorkspaceService


class ReadWorkspaceFileArgs(BaseModel):
    """Arguments accepted by :class:`ReadWorkspaceFileTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    workspace_id: str = Field(min_length=1, max_length=64)
    path: str = Field(min_length=1, max_length=4096)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("workspace_id must not be blank")
        return normalized

    @field_validator("path")
    @classmethod
    def _path_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("path must not be blank")
        return normalized


class ReadWorkspaceFileTool(BaseTool):
    """Read the text content of one workspace file."""

    name = "read_workspace_file"
    description = "Read the text content of a file inside a workspace."
    args_model = ReadWorkspaceFileArgs
    permission = ToolPermission.READ
    service_kind = "workspace"

    def run(self, args: BaseModel, service: WorkspaceService) -> object:
        validated = cast(ReadWorkspaceFileArgs, args)
        return service.read_file(validated.workspace_id, validated.path).model_dump(mode="json")
