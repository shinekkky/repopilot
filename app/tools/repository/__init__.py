"""Built-in repository tools."""

from app.tools.registry import ToolRegistry
from app.tools.repository.search_code import SearchCodeArgs, SearchCodeTool

__all__ = [
    "SearchCodeArgs",
    "SearchCodeTool",
    "build_repository_tool_registry",
]


def build_repository_tool_registry() -> ToolRegistry:
    """Build an unfrozen registry containing the available repository tools.

    Only ``search_code`` is implemented in Batch 2.4.1. The caller (the
    application factory or a test) owns freezing the returned registry.
    """

    registry = ToolRegistry()
    registry.register(SearchCodeTool())
    return registry
