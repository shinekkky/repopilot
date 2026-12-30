"""Unit tests for parsing real pytest and unittest output."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from app.testing.models import TestFramework
from app.testing.parser import parse_test_output

pytestmark = pytest.mark.unit


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", *args],
        capture_output=True,
        cwd=str(cwd),
        check=False,
    )


def _text(proc: subprocess.CompletedProcess) -> tuple[int, str, str]:
    return (
        proc.returncode,
        proc.stdout.decode("utf-8", errors="replace"),
        proc.stderr.decode("utf-8", errors="replace"),
    )


def test_parse_pytest_passing(tmp_path: Path) -> None:
    _write(tmp_path, {"test_ok.py": "def test_one():\n    assert 1 == 1\n"})
    proc = _run(tmp_path, "pytest", "-p", "no:cacheprovider", "-q")

    code, out, err = _text(proc)

    parsed = parse_test_output(TestFramework.PYTEST, code, out, err)

    assert parsed.parse_status == "parsed"
    assert parsed.passed == 1
    assert parsed.failed == 0
    assert parsed.exit_code_consistent is True


def test_parse_pytest_failing(tmp_path: Path) -> None:
    _write(tmp_path, {"test_bad.py": "def test_bad():\n    assert 1 == 2\n"})
    proc = _run(tmp_path, "pytest", "-p", "no:cacheprovider", "-q")

    code, out, err = _text(proc)

    parsed = parse_test_output(TestFramework.PYTEST, code, out, err)

    assert parsed.parse_status == "parsed"
    assert parsed.failed >= 1
    assert parsed.exit_code_consistent is True
    assert any(
        "AssertionError" in (case.get("error_type") or "") for case in parsed.failed_test_cases
    )


def test_parse_pytest_collection_error(tmp_path: Path) -> None:
    _write(tmp_path, {"test_syntax.py": "def test_bad(:\n    pass\n"})
    proc = _run(tmp_path, "pytest", "-p", "no:cacheprovider", "-q")

    code, out, err = _text(proc)

    parsed = parse_test_output(TestFramework.PYTEST, code, out, err)

    assert parsed.errors >= 1 or parsed.failed >= 1
    assert parsed.exit_code_consistent is True


def test_parse_unittest_passing(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "test_ok.py": (
                "import unittest\n"
                "class TestOk(unittest.TestCase):\n"
                "    def test_one(self):\n"
                "        self.assertEqual(1, 1)\n"
            )
        },
    )
    proc = _run(tmp_path, "unittest", "discover", "-s", ".", "-p", "test*.py")

    code, out, err = _text(proc)

    parsed = parse_test_output(TestFramework.UNITTEST, code, out, err)

    assert parsed.parse_status == "parsed"
    assert parsed.total == 1
    assert parsed.failed == 0
    assert parsed.exit_code_consistent is True


def test_parse_unittest_failing(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "test_bad.py": (
                "import unittest\n"
                "class TestBad(unittest.TestCase):\n"
                "    def test_one(self):\n"
                "        self.assertEqual(1, 2)\n"
            )
        },
    )
    proc = _run(tmp_path, "unittest", "discover", "-s", ".", "-p", "test*.py")

    code, out, err = _text(proc)

    parsed = parse_test_output(TestFramework.UNITTEST, code, out, err)

    assert parsed.failed == 1
    assert parsed.exit_code_consistent is True


def test_parse_unknown_format_is_marked_unknown() -> None:
    parsed = parse_test_output(TestFramework.PYTEST, 1, "garbage output", "no summary here")

    assert parsed.parse_status == "unknown"


def test_exit_code_zero_but_parsed_failure_is_inconsistent() -> None:
    text = "1 failed, 0 passed in 0.01s"
    parsed = parse_test_output(TestFramework.PYTEST, 0, text, "")

    assert parsed.failed == 1
    assert parsed.exit_code_consistent is False
