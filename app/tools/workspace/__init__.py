"""Built-in workspace tools."""

from app.tools.registry import ToolRegistry
from app.tools.workspace.create_workspace import CreateWorkspaceArgs, CreateWorkspaceTool
from app.tools.workspace.get_workspace import GetWorkspaceArgs, GetWorkspaceTool
from app.tools.workspace.list_workspace_files import ListWorkspaceFilesArgs, ListWorkspaceFilesTool
from app.tools.workspace.read_workspace_file import ReadWorkspaceFileArgs, ReadWorkspaceFileTool

__all__ = [
    "CreateWorkspaceArgs",
    "CreateWorkspaceTool",
    "GetWorkspaceArgs",
    "GetWorkspaceTool",
    "ListWorkspaceFilesArgs",
    "ListWorkspaceFilesTool",
    "ReadWorkspaceFileArgs",
    "ReadWorkspaceFileTool",
    "build_workspace_tool_registry",
]


def build_workspace_tool_registry() -> ToolRegistry:
    """Build an unfrozen registry containing the workspace tools."""

    registry = ToolRegistry()
    registry.register(CreateWorkspaceTool())
    registry.register(GetWorkspaceTool())
    registry.register(ListWorkspaceFilesTool())
    registry.register(ReadWorkspaceFileTool())
    return registry
