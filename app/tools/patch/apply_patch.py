"""Built-in ``apply_patch`` tool.

Applying a patch is a user-only operation. Even if this tool were reachable,
the patch service refuses to apply a patch that is not ``APPROVED``, so a direct
tool call can never bypass the approval workflow.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel

from app.tools.base import BaseTool, ToolPermission
from app.tools.patch.args import PatchIdArgs

if TYPE_CHECKING:
    from app.patch.service import PatchService


class ApplyPatchTool(BaseTool):
    """Apply an approved patch to its workspace (user-only)."""

    name = "apply_patch"
    description = "Apply an approved patch to its workspace."
    args_model = PatchIdArgs
    permission = ToolPermission.WRITE
    service_kind = "patch"

    def run(self, args: BaseModel, service: PatchService) -> object:
        validated = cast(PatchIdArgs, args)
        return service.apply(validated.patch_id).model_dump(mode="json")
