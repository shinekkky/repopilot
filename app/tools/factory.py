"""Construction of the agent's full tool registry.

The agent is given the repository read tools plus the workspace and patch tools
so it can propose changes inside an isolated workspace. Approval, application,
and rollback tools are registered too, but the default-deny policy refuses them
for agent execution; those operations remain user-only.
"""

from __future__ import annotations

from app.tools.patch import build_patch_tool_registry
from app.tools.registry import ToolRegistry
from app.tools.repository import build_repository_tool_registry
from app.tools.testing import build_testing_tool_registry
from app.tools.workspace import build_workspace_tool_registry


def build_agent_tool_registry() -> ToolRegistry:
    """Build an unfrozen registry containing all agent-facing tools."""

    registry = build_repository_tool_registry()
    for tool in build_workspace_tool_registry().list_tools():
        registry.register(tool)
    for tool in build_patch_tool_registry().list_tools():
        registry.register(tool)
    for tool in build_testing_tool_registry().list_tools():
        registry.register(tool)
    return registry
