"""Built-in ``get_patch_status`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel

from app.tools.base import BaseTool, ToolPermission
from app.tools.patch.args import PatchIdArgs

if TYPE_CHECKING:
    from app.patch.service import PatchService


class GetPatchStatusTool(BaseTool):
    """Return the current lifecycle status of a patch."""

    name = "get_patch_status"
    description = "Return a patch's current status."
    args_model = PatchIdArgs
    permission = ToolPermission.READ
    service_kind = "patch"

    def run(self, args: BaseModel, service: PatchService) -> object:
        validated = cast(PatchIdArgs, args)
        return service.get(validated.patch_id).model_dump(mode="json")
