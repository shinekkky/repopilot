"""Unit tests for static test discovery (no code execution)."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.testing.discovery import discover_tests
from app.testing.models import TestFramework

pytestmark = pytest.mark.unit


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def test_pytest_project_discovery(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['tests']\n",
            "tests/test_math.py": "def test_add():\n    assert 1 + 1 == 2\n",
            "src/app.py": "x = 1\n",
        },
    )

    report = discover_tests(tmp_path)

    assert report.framework is TestFramework.PYTEST
    assert report.confidence == "high"
    assert "tests/test_math.py" in report.test_files
    assert "tests" in report.test_directories
    assert any(candidate["name"] == "test_add" for candidate in report.test_candidates)


def test_unittest_project_discovery(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tests/test_math.py": (
                "import unittest\n"
                "class TestMath(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(1 + 1, 2)\n"
            ),
        },
    )

    report = discover_tests(tmp_path)

    assert report.framework is TestFramework.UNITTEST
    assert report.confidence in ("high", "medium")
    assert any(candidate["name"] == "TestMath.test_add" for candidate in report.test_candidates)


def test_multiple_test_directories(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tests/unit/test_a.py": "def test_a():\n    pass\n",
            "tests/integration/test_b.py": "def test_b():\n    pass\n",
        },
    )

    report = discover_tests(tmp_path)

    assert len(report.test_files) == 2
    assert {"tests/unit", "tests/integration"} <= set(report.test_directories)


def test_no_tests_returns_none_confidence(tmp_path: Path) -> None:
    _write(tmp_path, {"src/app.py": "x = 1\n"})

    report = discover_tests(tmp_path)

    assert report.framework is None
    assert report.confidence == "none"
    assert report.test_files == ()
    assert any("No test files" in warning for warning in report.warnings)


def test_illegal_config_is_ignored(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pyproject.toml": "this is not valid [ toml\n",
            "tests/test_x.py": "def test_x():\n    pass\n",
        },
    )

    report = discover_tests(tmp_path)

    # Discovery still finds the test file by naming convention.
    assert "tests/test_x.py" in report.test_files


def test_discovery_does_not_execute_repository_code(tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    _write(
        tmp_path,
        {
            "setup.py": (f"with open({str(marker)!r}, 'w') as f:\n    f.write('executed')\n"),
            "tests/test_x.py": "def test_x():\n    pass\n",
        },
    )

    discover_tests(tmp_path)

    assert not marker.exists()


def test_conftest_marks_pytest(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "conftest.py": "import pytest\n",
            "tests/test_x.py": "def test_x():\n    assert True\n",
        },
    )

    report = discover_tests(tmp_path)

    assert report.framework is TestFramework.PYTEST
    assert report.confidence == "high"
