"""Built-in ``create_patch`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.patch.models import PatchChangeInput
from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.patch.service import PatchService


class CreatePatchArgs(BaseModel):
    """Arguments accepted by :class:`CreatePatchTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    workspace_id: str = Field(min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=2000)
    changes: list[PatchChangeInput] = Field(min_length=1, max_length=100)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("workspace_id must not be blank")
        return normalized


class CreatePatchTool(BaseTool):
    """Record a pending-approval patch proposal against a workspace."""

    name = "create_patch"
    description = "Create a pending-approval patch proposal for a workspace."
    args_model = CreatePatchArgs
    permission = ToolPermission.WRITE
    service_kind = "patch"

    def run(self, args: BaseModel, service: PatchService) -> object:
        validated = cast(CreatePatchArgs, args)
        return service.create(
            validated.workspace_id,
            validated.description,
            validated.changes,
        ).model_dump(mode="json")
