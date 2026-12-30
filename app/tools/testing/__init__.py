"""Built-in test-execution tools."""

from app.tools.registry import ToolRegistry
from app.tools.testing.analyze_test_failure import AnalyzeTestFailureArgs, AnalyzeTestFailureTool
from app.tools.testing.discover_tests import DiscoverTestsArgs, DiscoverTestsTool
from app.tools.testing.get_test_run import GetTestRunArgs, GetTestRunTool
from app.tools.testing.list_test_runs import ListTestRunsArgs, ListTestRunsTool
from app.tools.testing.run_tests import RunTestsArgs, RunTestsTool

__all__ = [
    "AnalyzeTestFailureArgs",
    "AnalyzeTestFailureTool",
    "DiscoverTestsArgs",
    "DiscoverTestsTool",
    "GetTestRunArgs",
    "GetTestRunTool",
    "ListTestRunsArgs",
    "ListTestRunsTool",
    "RunTestsArgs",
    "RunTestsTool",
    "build_testing_tool_registry",
]


def build_testing_tool_registry() -> ToolRegistry:
    """Build an unfrozen registry containing the test-execution tools."""

    registry = ToolRegistry()
    registry.register(DiscoverTestsTool())
    registry.register(RunTestsTool())
    registry.register(GetTestRunTool())
    registry.register(ListTestRunsTool())
    registry.register(AnalyzeTestFailureTool())
    return registry
