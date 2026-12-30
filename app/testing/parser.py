"""Parsing of real pytest and unittest output.

The parser only reads already-captured output text; it never executes anything.
When output cannot be parsed reliably it returns ``parse_status="unknown"`` and
never guesses a pass/fail result. The exit code is cross-validated against the
parsed counts, so a non-zero exit code with a fully-passing parse is never
reported as ``PASSED``.
"""

from __future__ import annotations

import re
from typing import Any

from app.testing.models import ParsedTestResult, TestFramework

#: Default cap on the text the parser will inspect.
_DEFAULT_MAX_CHARS = 200_000

_PYTEST_COUNT = re.compile(r"(?P<count>\d+)\s+(?P<kind>passed|failed|error|skipped|warning)s?")
_PYTEST_SUMMARY_CASE = re.compile(
    r"^(?P<kind>FAILED|ERROR)\s+(?P<nodeid>\S+?)\s+-\s+(?P<reason>.+)$",
    re.MULTILINE,
)
_UNITTEST_RAN = re.compile(r"Ran\s+(?P<count>\d+)\s+tests?\s+in")
_UNITTEST_FAIL = re.compile(
    r"FAILED\s+\(failures=(?P<failures>\d+)(?:,\s*errors=(?P<errors>\d+))?\)"
)
_UNITTEST_CASE = re.compile(
    r"^(?P<kind>FAIL|ERROR):\s+(?P<name>\S+)\s+\((?P<path>[^)]+)\)",
    re.MULTILINE,
)
_TRACEBACK_FILE = re.compile(r'File\s+"(?P<path>[^"]+)",\s+line\s+(?P<line>\d+)')
_EXCEPTION_LINE = re.compile(
    r"^(?P<exc>[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Interrupt|Exit|Warning)):\s*(?P<msg>.*)$",
    re.MULTILINE,
)
_TRACEBACK_SUMMARY_EXC = re.compile(
    r":\s+(?P<exc>[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Interrupt))\s*$",
    re.MULTILINE,
)


def parse_test_output(
    framework: TestFramework,
    exit_code: int | None,
    stdout: str,
    stderr: str,
    *,
    max_output_chars: int = _DEFAULT_MAX_CHARS,
) -> ParsedTestResult:
    """Parse captured test output and cross-validate it against the exit code."""

    combined = (stdout or "") + "\n" + (stderr or "")
    text = combined[:max_output_chars]

    if framework is TestFramework.PYTEST:
        return _parse_pytest(text, exit_code)
    return _parse_unittest(text, exit_code)


def _parse_pytest(text: str, exit_code: int | None) -> ParsedTestResult:
    counts = _counts_from_summary(text)

    failed_cases: list[dict[str, Any]] = []
    for match in _PYTEST_SUMMARY_CASE.finditer(text):
        reason = match.group("reason").strip()
        error_type, error_message = _split_reason(reason)
        if error_type is None:
            error_type = _exception_type_from_text(text)
        failed_cases.append(
            {
                "test_id": match.group("nodeid"),
                "error_type": error_type,
                "error_message": error_message,
                "traceback_summary": _traceback_summary(text, match.group("nodeid")),
                "source_file": _source_file(text),
                "source_line": _source_line(text),
            }
        )

    parsed = ParsedTestResult(
        framework=TestFramework.PYTEST,
        parse_status="parsed",
        total=max(
            counts["passed"] + counts["failed"] + counts["error"] + counts["skipped"],
            len(failed_cases),
        ),
        passed=counts["passed"],
        failed=counts["failed"],
        skipped=counts["skipped"],
        errors=counts["error"],
        warnings=counts["warning"],
        failed_test_cases=tuple(failed_cases),
    )
    return _cross_validate(parsed, exit_code, text)


def _parse_unittest(text: str, exit_code: int | None) -> ParsedTestResult:
    ran = _UNITTEST_RAN.search(text)
    total = int(ran.group("count")) if ran else 0

    fail_match = _UNITTEST_FAIL.search(text)
    failures = int(fail_match.group("failures")) if fail_match else 0
    errors = int(fail_match.group("errors")) if fail_match and fail_match.group("errors") else 0

    failed_cases: list[dict[str, Any]] = []
    for match in _UNITTEST_CASE.finditer(text):
        name = match.group("name")
        path = match.group("path")
        exception = _exception_from_traceback(text, name)
        failed_cases.append(
            {
                "test_id": f"{path}.{name}" if path else name,
                "error_type": exception[0],
                "error_message": exception[1],
                "traceback_summary": _traceback_summary(text, name),
                "source_file": _source_file(text),
                "source_line": _source_line(text),
            }
        )

    parsed = ParsedTestResult(
        framework=TestFramework.UNITTEST,
        parse_status="parsed",
        total=total,
        passed=max(total - failures - errors, 0),
        failed=failures,
        skipped=0,
        errors=errors,
        warnings=0,
        failed_test_cases=tuple(failed_cases),
    )
    return _cross_validate(parsed, exit_code, text)


def _cross_validate(
    parsed: ParsedTestResult,
    exit_code: int | None,
    text: str,
) -> ParsedTestResult:
    """Reject a parse that contradicts the process exit code."""

    if parsed.parse_status != "parsed":
        return parsed

    failed_total = parsed.failed + parsed.errors
    exit_nonzero = exit_code is not None and exit_code != 0
    exit_consistent = (exit_nonzero and failed_total > 0) or (
        not exit_nonzero and failed_total == 0
    )

    if exit_code is not None and exit_code != 0 and failed_total == 0 and _looks_unparseable(text):
        return parsed.model_copy(update={"parse_status": "unknown", "exit_code_consistent": False})

    if exit_code is not None and exit_code == 0 and failed_total > 0:
        exit_consistent = False

    return parsed.model_copy(update={"exit_code_consistent": exit_consistent})


def _looks_unparseable(text: str) -> bool:
    """Return whether the text carries no recognizable result summary."""

    return "passed" not in text and "failed" not in text and "Ran " not in text and "OK" not in text


def _counts_from_summary(text: str) -> dict[str, int]:
    counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "warning": 0}
    summary = _summary_line(text)
    if not summary:
        return counts
    for match in _PYTEST_COUNT.finditer(summary):
        counts[match.group("kind")] = int(match.group("count"))
    return counts


def _summary_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines):
        if re.search(r"\d+\s+(passed|failed|error|skipped)", line) and " in " in line:
            return line
    return ""


def _split_reason(reason: str) -> tuple[str | None, str | None]:
    match = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Interrupt)):\s*(.*)$", reason)
    if match:
        return match.group(1), match.group(2) or None
    return reason.split(":")[0] if ":" in reason else None, reason


def _exception_from_traceback(text: str, name: str) -> tuple[str | None, str | None]:
    del name
    for match in _EXCEPTION_LINE.finditer(text):
        return match.group("exc"), match.group("msg") or None
    return None, None


def _exception_type_from_text(text: str) -> str | None:
    for match in _TRACEBACK_SUMMARY_EXC.finditer(text):
        return match.group("exc")
    for match in _EXCEPTION_LINE.finditer(text):
        return match.group("exc")
    return None


def _traceback_summary(text: str, key: str) -> str | None:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if key in line and (
            "FAIL" in line or "ERROR" in line or "Traceback" in line or key in line
        ):
            window = lines[index : index + 12]
            for window_line in window:
                if "Traceback" in window_line or "Error" in window_line or "Error:" in window_line:
                    return "\n".join(line.rstrip() for line in window[:12])
    return None


def _source_file(text: str) -> str | None:
    for match in _TRACEBACK_FILE.finditer(text):
        path = match.group("path")
        if _is_project_source(path):
            return path
    return None


def _source_line(text: str) -> int | None:
    for match in _TRACEBACK_FILE.finditer(text):
        if _is_project_source(match.group("path")):
            return int(match.group("line"))
    return None


def _is_project_source(path: str) -> bool:
    skip_markers = ("site-packages", "dist-packages", "lib/python", "Lib\\", "/usr/lib")
    return not any(marker in path for marker in skip_markers)
