"""Built-in patch tools."""

from app.tools.patch.apply_patch import ApplyPatchTool
from app.tools.patch.approve_patch import ApprovePatchTool
from app.tools.patch.create_patch import CreatePatchArgs, CreatePatchTool
from app.tools.patch.get_patch_status import GetPatchStatusTool
from app.tools.patch.preview_patch import PreviewPatchTool
from app.tools.patch.reject_patch import RejectPatchTool
from app.tools.patch.rollback_patch import RollbackPatchTool
from app.tools.patch.validate_patch import ValidatePatchTool
from app.tools.registry import ToolRegistry

__all__ = [
    "ApplyPatchTool",
    "ApprovePatchTool",
    "CreatePatchArgs",
    "CreatePatchTool",
    "GetPatchStatusTool",
    "PreviewPatchTool",
    "RejectPatchTool",
    "RollbackPatchTool",
    "ValidatePatchTool",
    "build_patch_tool_registry",
]


def build_patch_tool_registry() -> ToolRegistry:
    """Build an unfrozen registry containing the patch tools."""

    registry = ToolRegistry()
    registry.register(CreatePatchTool())
    registry.register(PreviewPatchTool())
    registry.register(ValidatePatchTool())
    registry.register(GetPatchStatusTool())
    registry.register(ApprovePatchTool())
    registry.register(RejectPatchTool())
    registry.register(ApplyPatchTool())
    registry.register(RollbackPatchTool())
    return registry
