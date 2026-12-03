"""Repository-domain exceptions built on RepoPilot's stable error contract."""

from __future__ import annotations

from app.core.constants import ErrorCategory
from app.core.exceptions import NotFoundError, RepositoryAccessError, RepositoryIndexError


class RepositoryPathError(RepositoryAccessError):
    """A repository path is missing, not a directory, or escapes its root."""

    code = "repository_path_error"


class RepositoryNotFoundError(NotFoundError):
    """A repository ID is not present in the index."""

    code = "repository_not_found"
    category = ErrorCategory.REPOSITORY


class RepositoryModuleNotFoundError(NotFoundError):
    """A module is not present in the indexed dependency graph."""

    code = "module_not_found"
    category = ErrorCategory.REPOSITORY


class RepositoryScanError(RepositoryIndexError):
    """Repository scanning failed unexpectedly."""

    code = "repository_scan_error"


class RepositoryParseError(RepositoryIndexError):
    """A source file could not be parsed."""

    code = "repository_parse_error"

    def __init__(
        self,
        message: str,
        *,
        file_path: str,
        line: int | None = None,
        column: int | None = None,
    ) -> None:
        details: dict[str, object] = {"file_path": file_path}
        if line is not None:
            details["line"] = line
        if column is not None:
            details["column"] = column
        super().__init__(message, details=details)
