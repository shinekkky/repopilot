"""Built-in read-only repository tools."""

from app.tools.registry import ToolRegistry
from app.tools.repository.build_context import BuildContextArgs, BuildContextTool
from app.tools.repository.get_dependencies import GetDependenciesArgs, GetDependenciesTool
from app.tools.repository.repository_summary import RepositorySummaryArgs, RepositorySummaryTool
from app.tools.repository.search_code import SearchCodeArgs, SearchCodeTool
from app.tools.repository.search_symbols import SearchSymbolsArgs, SearchSymbolsTool

__all__ = [
    "BuildContextArgs",
    "BuildContextTool",
    "GetDependenciesArgs",
    "GetDependenciesTool",
    "RepositorySummaryArgs",
    "RepositorySummaryTool",
    "SearchCodeArgs",
    "SearchCodeTool",
    "SearchSymbolsArgs",
    "SearchSymbolsTool",
    "build_repository_tool_registry",
]


def build_repository_tool_registry() -> ToolRegistry:
    """Build an unfrozen registry containing the built-in repository tools.

    The caller (the application factory or a test) owns freezing the returned
    registry. All built-in tools are read-only adapters over the existing
    ``RepositoryService``; none re-implements scanning, indexing, or retrieval.
    """

    registry = ToolRegistry()
    registry.register(RepositorySummaryTool())
    registry.register(SearchSymbolsTool())
    registry.register(SearchCodeTool())
    registry.register(GetDependenciesTool())
    registry.register(BuildContextTool())
    return registry
