"""Path filtering and containment helpers for repository scanning."""

from __future__ import annotations

from pathlib import Path

from app.core.constants import (
    DEFAULT_EXCLUDED_DIRECTORIES,
    SENSITIVE_FILE_MARKERS,
    SENSITIVE_FILE_NAMES,
    SENSITIVE_FILE_SUFFIXES,
    SUPPORTED_SOURCE_SUFFIXES,
)
from app.repository.exceptions import RepositoryPathError


def resolve_within_root(root: Path, candidate: Path) -> Path:
    """Resolve a candidate path and prove it stays inside the repository root.

    ``root`` must already be resolved. The check is used as defense in depth
    around scan operations; callers must never rely on string-prefix matching.
    """

    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise RepositoryPathError("Repository path could not be resolved") from exc

    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise RepositoryPathError("Repository path escapes the configured root") from exc
    return resolved


class RepositoryPathFilter:
    """Decide which repository paths are safe and relevant to index."""

    def __init__(
        self,
        *,
        included_suffixes: frozenset[str] | set[str] | None = None,
        excluded_directories: frozenset[str] | set[str] | None = None,
        extra_excluded_directories: set[str] | None = None,
        include_hidden: bool = False,
    ) -> None:
        self.included_suffixes = frozenset(
            suffix.casefold() for suffix in (included_suffixes or SUPPORTED_SOURCE_SUFFIXES)
        )
        self.excluded_directories = frozenset(
            name.casefold() for name in (excluded_directories or DEFAULT_EXCLUDED_DIRECTORIES)
        )
        self.extra_excluded_directories = frozenset(
            name.casefold() for name in (extra_excluded_directories or set())
        )
        self.include_hidden = include_hidden

    def should_exclude_directory(self, name: str) -> bool:
        """Return whether a directory should be skipped entirely."""

        normalized = name.casefold()
        if normalized in self.excluded_directories:
            return True
        if normalized in self.extra_excluded_directories:
            return True
        return not self.include_hidden and name.startswith(".")

    def is_supported_file(self, name: str) -> bool:
        """Return whether a filename has a supported extension and is not sensitive."""

        if self.is_sensitive_file(name):
            return False
        suffix = Path(name).suffix.casefold()
        return suffix in self.included_suffixes

    @staticmethod
    def is_sensitive_file(name: str) -> bool:
        """Detect likely secret, key, certificate, and credential files by name.

        Content is deliberately not read to make this decision. A false positive
        is preferable to indexing a private key or environment file.
        """

        normalized = name.casefold()
        if normalized in SENSITIVE_FILE_NAMES:
            return True
        if normalized.startswith(".env"):
            return True
        if any(normalized.endswith(suffix) for suffix in SENSITIVE_FILE_SUFFIXES):
            return True
        return any(marker in normalized for marker in SENSITIVE_FILE_MARKERS)
