"""Built-in ``preview_patch`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel

from app.tools.base import BaseTool, ToolPermission
from app.tools.patch.args import PatchIdArgs

if TYPE_CHECKING:
    from app.patch.service import PatchService


class PreviewPatchTool(BaseTool):
    """Return a patch's unified diff and per-file change summary."""

    name = "preview_patch"
    description = "Preview a patch's unified diff without applying it."
    args_model = PatchIdArgs
    permission = ToolPermission.READ
    service_kind = "patch"

    def run(self, args: BaseModel, service: PatchService) -> object:
        validated = cast(PatchIdArgs, args)
        return service.preview(validated.patch_id).model_dump(mode="json")
