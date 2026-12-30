"""Path safety and file-classification helpers for isolated workspaces.

Every filesystem operation inside a workspace funnels through these helpers so
that path traversal, absolute paths, Windows drive letters, symbolic-link
escapes, and sensitive-file access are rejected in exactly one place. The
helpers are pure functions of paths and never open sessions or mutate state.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.exceptions import (
    WorkspaceFileError,
    WorkspaceFileNotFoundError,
    WorkspacePathError,
)
from app.repository.filters import RepositoryPathFilter

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")

#: Directory reserved for internal workspace state (backups, manifests). It is
#: never treated as user content and is excluded from file listings.
INTERNAL_DIRECTORY = ".repopilot"


def normalize_relative_path(value: str) -> str:
    """Return a normalized POSIX relative path, or raise ``WorkspacePathError``.

    Rejects empty input, null bytes, absolute paths, Windows drive letters,
    ``..`` segments, and redundant separators. ``.`` segments are dropped.
    """

    if not isinstance(value, str) or not value.strip():
        raise WorkspacePathError("Path must not be empty")
    if "\x00" in value:
        raise WorkspacePathError("Path must not contain null bytes")

    candidate = value.replace("\\", "/")
    if candidate.startswith("/"):
        raise WorkspacePathError("Path must be relative to the workspace")
    if _WINDOWS_DRIVE.match(candidate):
        raise WorkspacePathError("Path must not contain a Windows drive")

    parts = [part for part in candidate.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise WorkspacePathError("Path must not contain parent-directory segments")
    if not parts:
        raise WorkspacePathError("Path must not be empty")

    return "/".join(parts)


def is_sensitive_relative_path(relative_path: str) -> bool:
    """Return whether a workspace-relative path names a sensitive file."""

    return RepositoryPathFilter.is_sensitive_file(relative_path)


def resolve_workspace_file(
    workspace_dir: Path,
    relative_path: str,
    *,
    must_exist: bool,
) -> Path:
    """Resolve ``relative_path`` inside ``workspace_dir`` and enforce safety.

    ``workspace_dir`` must already be resolved. The resolved result is proven to
    stay inside the workspace (a symlink pointing outside fails this check), and
    regular-file/symlink requirements are enforced according to ``must_exist``.
    """

    normalized = normalize_relative_path(relative_path)
    root = workspace_dir.resolve()
    candidate = (root / Path(*normalized.split("/"))).resolve(strict=False)

    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise WorkspacePathError("Path escapes the workspace root") from exc

    if candidate.is_symlink():
        raise WorkspacePathError("Path must not be a symbolic link")

    if must_exist:
        if not candidate.exists():
            raise WorkspaceFileNotFoundError(
                "Workspace file was not found",
                details={"path": normalized},
            )
        if not candidate.is_file():
            raise WorkspacePathError("Path must be a regular file")
    elif candidate.exists() and candidate.is_dir():
        raise WorkspacePathError("Path points to a directory")

    return candidate


def ensure_not_sensitive(relative_path: str) -> None:
    """Raise ``WorkspaceFileError`` when ``relative_path`` is sensitive."""

    if is_sensitive_relative_path(relative_path):
        raise WorkspaceFileError(
            "Sensitive files are not allowed in workspaces",
            details={"path": relative_path},
        )
