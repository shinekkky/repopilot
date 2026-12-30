"""Built-in ``rollback_patch`` tool (user-only, denied by the default policy)."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel

from app.tools.base import BaseTool, ToolPermission
from app.tools.patch.args import PatchIdArgs

if TYPE_CHECKING:
    from app.patch.service import PatchService


class RollbackPatchTool(BaseTool):
    """Roll back an applied patch (user-only)."""

    name = "rollback_patch"
    description = "Roll back an applied patch and restore previous content."
    args_model = PatchIdArgs
    permission = ToolPermission.WRITE
    service_kind = "patch"

    def run(self, args: BaseModel, service: PatchService) -> object:
        validated = cast(PatchIdArgs, args)
        return service.rollback(validated.patch_id).model_dump(mode="json")
