"""Test discovery, secure execution, parsing, and analysis.

``RecoveryService`` lives in :mod:`app.testing.recovery` and is intentionally
not re-exported here: it depends on the agent runtime, and importing it from
this package would create a circular import with ``app.agent``.
"""

from app.testing.discovery import discover_tests
from app.testing.executor import SandboxExecutor, SandboxPolicy, detect_runtime
from app.testing.models import (
    CommandProfile,
    DiscoveryReport,
    FailureCategory,
    ParsedTestResult,
    TestAnalysisReport,
    TestFramework,
    TestRunLogs,
    TestRunRecord,
    TestRunStatus,
)
from app.testing.service import TestingService

__all__ = [
    "CommandProfile",
    "DiscoveryReport",
    "FailureCategory",
    "ParsedTestResult",
    "SandboxExecutor",
    "SandboxPolicy",
    "TestAnalysisReport",
    "TestFramework",
    "TestRunLogs",
    "TestRunRecord",
    "TestRunStatus",
    "TestingService",
    "detect_runtime",
    "discover_tests",
]
