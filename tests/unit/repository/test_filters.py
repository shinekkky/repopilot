"""Tests for path filtering and classification."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.repository.exceptions import RepositoryPathError
from app.repository.file_classifier import (
    FileCategory,
    Language,
    classify_repository_file,
    language_for_path,
)
from app.repository.filters import RepositoryPathFilter, resolve_within_root
from app.repository.parsers.base import (
    SymbolType,
    make_symbol_id,
    module_path_for_file,
    split_identifier_terms,
)

pytestmark = pytest.mark.unit


def test_resolve_within_root_accepts_nested_path(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()

    resolved = resolve_within_root(root, root / "pkg" / "module.py")

    assert resolved == (root / "pkg" / "module.py").resolve()


def test_resolve_within_root_rejects_traversal(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()

    with pytest.raises(RepositoryPathError, match="escapes"):
        resolve_within_root(root, root / ".." / "outside.py")


def test_supported_file_extensions() -> None:
    path_filter = RepositoryPathFilter()

    assert path_filter.is_supported_file("module.py") is True
    assert path_filter.is_supported_file("component.tsx") is True
    assert path_filter.is_supported_file("README.md") is True
    assert path_filter.is_supported_file("image.png") is False


@pytest.mark.parametrize(
    "name",
    [".env", ".env.production", "server.pem", "private.key", "id_rsa", "secrets.json"],
)
def test_sensitive_files_are_rejected(name: str) -> None:
    assert RepositoryPathFilter.is_sensitive_file(name) is True


@pytest.mark.parametrize("name", ["service.py", "README.md", "config.yaml"])
def test_normal_files_are_not_sensitive(name: str) -> None:
    assert RepositoryPathFilter.is_sensitive_file(name) is False


def test_default_excluded_directories() -> None:
    path_filter = RepositoryPathFilter()

    assert path_filter.should_exclude_directory(".venv") is True
    assert path_filter.should_exclude_directory("node_modules") is True
    assert path_filter.should_exclude_directory("src") is False


def test_custom_and_hidden_directories() -> None:
    path_filter = RepositoryPathFilter(extra_excluded_directories={"generated"})

    assert path_filter.should_exclude_directory("generated") is True
    assert path_filter.should_exclude_directory(".hidden") is True


def test_hidden_directories_can_be_included() -> None:
    path_filter = RepositoryPathFilter(include_hidden=True)

    assert path_filter.should_exclude_directory(".hidden") is False


@pytest.mark.parametrize(
    ("path", "category", "language"),
    [
        ("pkg/service.py", FileCategory.SOURCE_CODE, Language.PYTHON),
        ("tests/test_service.py", FileCategory.TEST_CODE, Language.PYTHON),
        ("web/button.spec.tsx", FileCategory.TEST_CODE, Language.TYPESCRIPT),
        ("docs/architecture.md", FileCategory.DOCUMENTATION, Language.MARKDOWN),
        ("config/settings.yaml", FileCategory.CONFIGURATION, Language.YAML),
        ("setup.py", FileCategory.BUILD_SCRIPT, Language.PYTHON),
        ("assets/blob.xyz", FileCategory.UNKNOWN, Language.UNKNOWN),
    ],
)
def test_file_classification(
    path: str,
    category: FileCategory,
    language: Language,
) -> None:
    classification = classify_repository_file(path)

    assert classification.category is category
    assert classification.language is language


def test_language_for_path_handles_cpp_and_config() -> None:
    assert language_for_path("main.cpp") is Language.CPP
    assert language_for_path("settings.toml") is Language.TOML


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("pkg/service.py", "pkg.service"),
        ("pkg/__init__.py", "pkg"),
        ("__init__.py", "__init__"),
        ("module.py", "module"),
    ],
)
def test_module_path_for_file(path: str, expected: str) -> None:
    assert module_path_for_file(path) == expected


def test_symbol_id_is_deterministic_and_discriminating() -> None:
    first = make_symbol_id(
        repository_id="repo",
        file_path="pkg/service.py",
        qualified_name="pkg.service.run",
        symbol_type=SymbolType.FUNCTION,
        start_line=10,
    )
    second = make_symbol_id(
        repository_id="repo",
        file_path="pkg/service.py",
        qualified_name="pkg.service.run",
        symbol_type=SymbolType.FUNCTION,
        start_line=10,
    )
    different = make_symbol_id(
        repository_id="repo",
        file_path="pkg/service.py",
        qualified_name="pkg.service.run",
        symbol_type=SymbolType.METHOD,
        start_line=10,
    )

    assert first == second
    assert first != different
    assert len(first) == 32


def test_split_identifier_terms() -> None:
    assert split_identifier_terms("HTTPOrderService.validate_amount") == [
        "http",
        "order",
        "service",
        "validate",
        "amount",
    ]
