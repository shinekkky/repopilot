"""Built-in ``approve_patch`` tool.

This tool is registered for completeness and direct-tool testing, but the
default-deny policy rejects it for agent execution: approval is a user-only
operation reached through the API and CLI, never through the agent loop.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel

from app.tools.base import BaseTool, ToolPermission
from app.tools.patch.args import PatchIdArgs

if TYPE_CHECKING:
    from app.patch.service import PatchService


class ApprovePatchTool(BaseTool):
    """Approve a pending patch (user-only)."""

    name = "approve_patch"
    description = "Approve a pending patch for application."
    args_model = PatchIdArgs
    permission = ToolPermission.WRITE
    service_kind = "patch"

    def run(self, args: BaseModel, service: PatchService) -> object:
        validated = cast(PatchIdArgs, args)
        return service.approve(validated.patch_id).model_dump(mode="json")
