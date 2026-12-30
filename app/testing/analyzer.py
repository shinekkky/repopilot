"""Failure analysis over parsed test results.

Analysis classifies each failure into a category, separates direct evidence
from inference, and correlates failures with the files a patch changed. It
never treats a test failure as proof of a patch defect: correlation is evidence,
not causation.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.testing.models import (
    FailureCategory,
    FailureFinding,
    ParsedTestResult,
    TestAnalysisReport,
    TestRun,
)

_IMPORT_ERROR_TYPES = {"ImportError", "ModuleNotFoundError"}
_SYNTAX_ERROR_TYPES = {"SyntaxError", "IndentationError"}
_TYPE_ERROR_TYPES = {
    "TypeError",
    "AttributeError",
    "ValueError",
    "NameError",
    "IndexError",
    "KeyError",
    "ZeroDivisionError",
}


def analyze_test_run(
    run: TestRun,
    parsed: ParsedTestResult,
    *,
    patch_files: Iterable[str] = (),
) -> TestAnalysisReport:
    """Produce a structured analysis report for a test run."""

    patch_set = set(patch_files)
    findings: list[FailureFinding] = []
    for case in parsed.failed_test_cases:
        error_type = case.get("error_type")
        error_message = case.get("error_message") or ""
        source_file = case.get("source_file")
        category = _classify(run.status, error_type, error_message)

        related = ()
        evidence_type = "inference"
        if source_file and source_file in patch_set:
            related = (source_file,)
            evidence_type = "direct"

        findings.append(
            FailureFinding(
                test_id=str(case.get("test_id", "")),
                category=category,
                evidence_type=evidence_type,
                error_type=error_type,
                error_message=error_message or None,
                source_file=source_file,
                source_line=case.get("source_line"),
                related_patch_files=related,
            )
        )

    return TestAnalysisReport(
        run_id=run.id,
        status=run.status,
        exit_code=run.exit_code,
        passed=parsed.passed,
        failed=parsed.failed,
        skipped=parsed.skipped,
        errors=parsed.errors,
        findings=tuple(findings),
        summary=_summary(run, parsed, findings),
    )


def _classify(run_status: str, error_type: str | None, message: str) -> FailureCategory:
    if run_status == "timeout" or "timed out" in message or "Timeout" in message:
        return FailureCategory.TIMEOUT
    if "sandbox" in message or "docker" in message or "container" in message:
        return FailureCategory.ENVIRONMENT_ERROR

    if error_type in _IMPORT_ERROR_TYPES:
        return FailureCategory.IMPORT_ERROR
    if error_type in _SYNTAX_ERROR_TYPES:
        return FailureCategory.SYNTAX_ERROR
    if error_type == "AssertionError":
        return FailureCategory.ASSERTION_FAILURE
    if error_type in _TYPE_ERROR_TYPES:
        return FailureCategory.TYPE_ERROR
    if "error collecting" in message or "Collection" in message:
        return FailureCategory.COLLECTION_ERROR
    if "No module named" in message:
        return FailureCategory.DEPENDENCY_ERROR
    if error_type:
        return FailureCategory.UNKNOWN
    return FailureCategory.UNKNOWN


def _summary(
    run: TestRun,
    parsed: ParsedTestResult,
    findings: list[FailureFinding],
) -> str:
    if run.status == "passed":
        return f"{parsed.passed} tests passed"
    if run.status == "timeout":
        return "Test run exceeded the execution time limit"
    if run.status == "sandbox_unavailable":
        return "No safe container runtime was available for test execution"
    if run.status == "error":
        return f"Test run ended in error: {run.error or 'unknown error'}"
    categories = ", ".join(sorted({finding.category.value for finding in findings}))
    return f"{parsed.failed} failed, {parsed.errors} errors (categories: {categories or 'unknown'})"
