"""Built-in ``validate_patch`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel

from app.tools.base import BaseTool, ToolPermission
from app.tools.patch.args import PatchIdArgs

if TYPE_CHECKING:
    from app.patch.service import PatchService


class ValidatePatchTool(BaseTool):
    """Re-validate a patch against the current workspace state."""

    name = "validate_patch"
    description = "Validate a patch against the current workspace state."
    args_model = PatchIdArgs
    permission = ToolPermission.READ
    service_kind = "patch"

    def run(self, args: BaseModel, service: PatchService) -> object:
        validated = cast(PatchIdArgs, args)
        return service.validate(validated.patch_id).model_dump(mode="json")
