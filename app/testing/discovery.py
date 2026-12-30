"""Static test discovery for pytest and unittest.

Discovery reads files and configuration but never executes repository code: no
``setup.py``/``setup.cfg`` code is run, no dependencies are installed, and no
network is accessed. Only the Python standard library ``ast``, ``tomllib``, and
``configparser`` are used to inspect source and configuration text.
"""

from __future__ import annotations

import ast
import configparser
import fnmatch
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from app.testing.models import DiscoveryReport, TestFramework

#: Default pytest file-name globs (mirrors pytest's own defaults).
DEFAULT_PYTHON_FILES = ("test_*.py", "*_test.py")

#: Common unittest/test directories looked for when no config declares one.
COMMON_TEST_DIRECTORIES = ("test", "tests")

#: Configuration files inspected for test declarations (never executed).
CONFIG_FILES = ("pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg")


@dataclass(frozen=True, slots=True)
class _Candidate:
    kind: str
    name: str
    file: str
    line: int


def discover_tests(workspace_dir: Path) -> DiscoveryReport:
    """Discover tests in ``workspace_dir`` without executing anything."""

    files = _walk_files(workspace_dir)
    config, pytest_config_found = _parse_config(workspace_dir, files)

    python_files = config.get("python_files", DEFAULT_PYTHON_FILES)
    testpaths = config.get("testpaths", ())

    test_files = sorted(f for f in files if _is_test_file(f, python_files, workspace_dir))
    test_directories = _resolve_test_directories(workspace_dir, files, testpaths, test_files)

    candidates: list[_Candidate] = []
    unittest_classes = 0
    pytest_style = 0
    for relative in test_files:
        path = workspace_dir / Path(*relative.split("/"))
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        extracted, has_unittest, has_pytest = _extract_candidates(relative, source)
        candidates.extend(extracted)
        unittest_classes += 1 if has_unittest else 0
        pytest_style += 1 if has_pytest else 0

    framework, evidence, confidence, warnings = _resolve_framework(
        config, files, test_files, unittest_classes, pytest_style, pytest_config_found, candidates
    )

    return DiscoveryReport(
        framework=framework,
        test_files=tuple(test_files),
        test_directories=tuple(test_directories),
        test_candidates=tuple(
            {
                "kind": candidate.kind,
                "name": candidate.name,
                "file": candidate.file,
                "line": candidate.line,
            }
            for candidate in candidates
        ),
        discovery_evidence=tuple(evidence),
        confidence=confidence,
        warnings=tuple(warnings),
    )


def _walk_files(workspace_dir: Path) -> list[str]:
    """Return workspace-relative paths of regular files, skipping internals."""

    results: list[str] = []

    def walk(directory: Path, prefix: str) -> None:
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name.casefold())
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
            except OSError:
                continue
            name = entry.name
            relative = f"{prefix}{name}" if not prefix else f"{prefix}/{name}"
            if entry.is_dir(follow_symlinks=False):
                if name == ".repopilot":
                    continue
                walk(Path(entry.path), relative)
            elif entry.is_file(follow_symlinks=False):
                results.append(relative)

    walk(workspace_dir, "")
    return results


def _parse_config(workspace_dir: Path, files: list[str]) -> tuple[dict[str, object], bool]:
    """Read test configuration without executing it."""

    config: dict[str, object] = {"python_files": DEFAULT_PYTHON_FILES, "testpaths": ()}
    pytest_config_found = False

    if "pyproject.toml" in files:
        try:
            data = tomllib.loads((workspace_dir / "pyproject.toml").read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        tool = data.get("tool", {}) if isinstance(data, dict) else {}
        pytest_cfg = tool.get("pytest", {}) if isinstance(tool, dict) else {}
        ini = pytest_cfg.get("ini_options", {}) if isinstance(pytest_cfg, dict) else {}
        if isinstance(ini, dict) and ini:
            pytest_config_found = True
            _merge_pytest_config(config, ini)

    parser = configparser.ConfigParser(interpolation=None)
    for name in ("pytest.ini", "tox.ini", "setup.cfg"):
        if name in files:
            try:
                parser.read(workspace_dir / name, encoding="utf-8")
            except (OSError, configparser.Error):
                continue
            for section in ("pytest", "tool:pytest"):
                if parser.has_section(section):
                    pytest_config_found = True
                    _merge_pytest_config(config, dict(parser.items(section)))

    return config, pytest_config_found


def _merge_pytest_config(config: dict[str, object], section: dict[str, object]) -> None:
    python_files = section.get("python_files")
    if isinstance(python_files, str) and python_files.strip():
        config["python_files"] = tuple(pattern for pattern in _split_lines(python_files) if pattern)
    testpaths = section.get("testpaths")
    if isinstance(testpaths, str) and testpaths.strip():
        config["testpaths"] = tuple(path for path in _split_lines(testpaths) if path)


def _split_lines(value: str) -> list[str]:
    return [part.strip() for part in value.replace(",", " ").split() if part.strip()]


def _is_test_file(relative: str, patterns: tuple[str, ...], workspace_dir: Path) -> bool:
    del workspace_dir
    name = Path(relative).name
    return any(fnmatch.fnmatch(name, pattern) for pattern in patterns)


def _resolve_test_directories(
    workspace_dir: Path,
    files: list[str],
    testpaths: tuple[str, ...],
    test_files: list[str],
) -> list[str]:
    directories: set[str] = set()

    for configured in testpaths:
        directory = workspace_dir / Path(*configured.split("/"))
        if directory.is_dir():
            directories.add(configured.strip("/"))

    for name in COMMON_TEST_DIRECTORIES:
        candidate = workspace_dir / name
        if candidate.is_dir():
            directories.add(name)

    for relative in test_files:
        parent = Path(relative).parent
        if str(parent) != ".":
            directories.add(parent.as_posix())

    for relative in files:
        if Path(relative).name == "__init__.py":
            parent = Path(relative).parent
            if any(test_file.startswith(str(parent)) for test_file in test_files):
                directories.add(parent.as_posix() if str(parent) != "." else ".")

    return sorted(directories)


def _extract_candidates(
    relative: str,
    source: str,
) -> tuple[list[_Candidate], bool, bool]:
    candidates: list[_Candidate] = []
    has_unittest = False
    has_pytest = False
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return candidates, has_unittest, has_pytest

    for node in tree.body:
        if (
            isinstance(node, ast.FunctionDef)
            and (node.name.startswith("test_") or node.name.endswith("_test"))
        ) or (isinstance(node, ast.AsyncFunctionDef) and node.name.startswith("test_")):
            candidates.append(_Candidate("function", node.name, relative, node.lineno))
            has_pytest = True
        elif isinstance(node, ast.ClassDef):
            is_unittest = _is_unittest_case(node)
            if node.name.startswith("Test") or is_unittest:
                if is_unittest:
                    has_unittest = True
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                        item.name.startswith("test") or item.name.startswith("test_")
                    ):
                        candidates.append(
                            _Candidate("method", f"{node.name}.{item.name}", relative, item.lineno)
                        )
                if not any(
                    isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) for item in node.body
                ):
                    candidates.append(_Candidate("class", node.name, relative, node.lineno))

    return candidates, has_unittest, has_pytest


def _is_unittest_case(node: ast.ClassDef) -> bool:
    for base in node.bases:
        if isinstance(base, ast.Attribute) and base.attr == "TestCase":
            return True
        if isinstance(base, ast.Name) and base.id == "TestCase":
            return True
    return False


def _resolve_framework(
    config: dict[str, object],
    files: list[str],
    test_files: list[str],
    unittest_classes: int,
    pytest_style: int,
    pytest_config_found: bool,
    candidates: list[_Candidate],
) -> tuple[TestFramework | None, list[dict[str, object]], str, list[str]]:
    del config
    evidence: list[dict[str, object]] = []
    warnings: list[str] = []

    has_conftest = any(Path(f).name == "conftest.py" for f in files)
    if pytest_config_found:
        evidence.append(
            {"source": "config", "framework": "pytest", "detail": "pytest config section"}
        )
    if has_conftest:
        evidence.append({"source": "file", "framework": "pytest", "detail": "conftest.py present"})
    if unittest_classes:
        evidence.append(
            {
                "source": "ast",
                "framework": "unittest",
                "detail": f"{unittest_classes} unittest.TestCase files",
            }
        )
    if pytest_style and not unittest_classes:
        evidence.append(
            {"source": "ast", "framework": "pytest", "detail": "pytest-style test functions"}
        )

    strong_pytest = pytest_config_found or has_conftest

    framework: TestFramework | None = None
    if not test_files:
        confidence = "none"
        warnings.append("No test files were discovered in the workspace.")
    elif strong_pytest and unittest_classes:
        framework = TestFramework.PYTEST
        confidence = "medium"
        warnings.append(
            "Both pytest configuration and unittest.TestCase classes were found; "
            "pytest was selected because it is explicitly configured."
        )
    elif strong_pytest:
        framework = TestFramework.PYTEST
        confidence = "high"
    elif unittest_classes and not pytest_style:
        framework = TestFramework.UNITTEST
        confidence = "high"
    elif unittest_classes:
        framework = TestFramework.UNITTEST
        confidence = "medium"
        warnings.append("Mixed pytest and unittest conventions detected.")
    elif pytest_style:
        framework = TestFramework.PYTEST
        confidence = "low"
        warnings.append("Test framework was inferred from naming conventions only.")
    else:
        framework = TestFramework.PYTEST
        confidence = "low"
        warnings.append("Test framework was inferred from file naming conventions only.")

    if not candidates:
        warnings.append("No test functions or classes were identified in the discovered files.")

    return framework, evidence, confidence, warnings
