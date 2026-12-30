"""Unit tests for workspace path-safety helpers."""

from __future__ import annotations

import pytest
from app.core.exceptions import WorkspaceFileNotFoundError, WorkspacePathError
from app.workspace.paths import (
    is_sensitive_relative_path,
    normalize_relative_path,
    resolve_workspace_file,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a/b.py", "a/b.py"),
        ("a\\b.py", "a/b.py"),
        ("a//b/./c.py", "a/b/c.py"),
        ("src/main.py", "src/main.py"),
    ],
)
def test_normalize_relative_path_accepts_valid_paths(raw: str, expected: str) -> None:
    assert normalize_relative_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "../x",
        "a/../../b",
        "..",
        "/etc/passwd",
        "//server/share",
        "C:\\Windows\\system32",
        "C:/Windows",
        "a\x00b",
    ],
)
def test_normalize_relative_path_rejects_unsafe_paths(raw: str) -> None:
    with pytest.raises(WorkspacePathError):
        normalize_relative_path(raw)


def test_sensitive_path_detection() -> None:
    assert is_sensitive_relative_path(".env") is True
    assert is_sensitive_relative_path("id_rsa") is True
    assert is_sensitive_relative_path("secrets/credentials.json") is True
    assert is_sensitive_relative_path("src/main.py") is False


def test_resolve_workspace_file_stays_inside_root(tmp_path) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")

    resolved = resolve_workspace_file(root, "a.py", must_exist=True)

    assert resolved == (root / "a.py").resolve()


def test_resolve_workspace_file_rejects_escape(tmp_path) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    (tmp_path / "outside.py").write_text("secret\n", encoding="utf-8")

    with pytest.raises(WorkspacePathError):
        resolve_workspace_file(root, "../outside.py", must_exist=True)


def test_resolve_workspace_file_rejects_missing(tmp_path) -> None:
    root = tmp_path / "ws"
    root.mkdir()

    with pytest.raises(WorkspaceFileNotFoundError):
        resolve_workspace_file(root, "missing.py", must_exist=True)
