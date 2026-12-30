"""Unit tests for failure classification and evidence attribution."""

from __future__ import annotations

import pytest
from app.testing.analyzer import analyze_test_run
from app.testing.models import (
    FailureCategory,
    ParsedTestResult,
    TestFramework,
    TestRun,
)

pytestmark = pytest.mark.unit


def _run(status: str, exit_code: int) -> TestRun:
    return TestRun(
        id="run-1",
        workspace_id="ws-1",
        framework="pytest",
        status=status,
        exit_code=exit_code,
        command_profile={},
        sandbox_metadata={},
    )


def _parsed(cases: list[dict]) -> ParsedTestResult:
    return ParsedTestResult(
        framework=TestFramework.PYTEST,
        parse_status="parsed",
        total=len(cases),
        passed=0,
        failed=len(cases),
        errors=0,
        failed_test_cases=tuple(cases),
    )


def test_classifies_assertion_failure() -> None:
    report = analyze_test_run(
        _run("failed", 1),
        _parsed([{"test_id": "t1", "error_type": "AssertionError", "error_message": "1 != 2"}]),
    )

    assert report.findings[0].category is FailureCategory.ASSERTION_FAILURE


def test_classifies_import_error() -> None:
    report = analyze_test_run(
        _run("failed", 1),
        _parsed(
            [
                {
                    "test_id": "t1",
                    "error_type": "ModuleNotFoundError",
                    "error_message": "No module named 'x'",
                }
            ]
        ),
    )

    assert report.findings[0].category is FailureCategory.IMPORT_ERROR


def test_classifies_timeout() -> None:
    report = analyze_test_run(
        _run("timeout", None),
        _parsed([{"test_id": "t1", "error_type": None, "error_message": "timed out"}]),
    )

    assert report.findings[0].category is FailureCategory.TIMEOUT


def test_direct_evidence_when_source_matches_patch(tmp_path) -> None:
    del tmp_path
    report = analyze_test_run(
        _run("failed", 1),
        _parsed(
            [
                {
                    "test_id": "t1",
                    "error_type": "AssertionError",
                    "error_message": "boom",
                    "source_file": "orders.py",
                    "source_line": 3,
                }
            ]
        ),
        patch_files=["orders.py"],
    )

    finding = report.findings[0]
    assert finding.evidence_type == "direct"
    assert finding.related_patch_files == ("orders.py",)


def test_inference_when_source_not_in_patch() -> None:
    report = analyze_test_run(
        _run("failed", 1),
        _parsed(
            [
                {
                    "test_id": "t1",
                    "error_type": "ValueError",
                    "error_message": "x",
                    "source_file": "a.py",
                }
            ]
        ),
        patch_files=["b.py"],
    )

    assert report.findings[0].evidence_type == "inference"
