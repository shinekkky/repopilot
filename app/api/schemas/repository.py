"""Repository API request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.repository.context.models import RepositoryContext
from app.repository.retrieval.models import SearchResponse


class ScanRepositoryRequest(BaseModel):
    """Request to scan and index a local repository."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=4096)
    max_files: int | None = Field(default=None, ge=1, le=100_000)
    max_file_bytes: int | None = Field(default=None, ge=1, le=100_000_000)
    max_scan_depth: int | None = Field(default=None, ge=0, le=500)
    include_hidden: bool = False
    extra_excluded_directories: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("path")
    @classmethod
    def reject_null_bytes(cls, value: str) -> str:
        value = value.strip()
        if "\x00" in value:
            raise ValueError("Repository path must not contain null bytes")
        if not value:
            raise ValueError("Repository path must not be empty")
        return value


class RepositoryResponse(BaseModel):
    """Public repository metadata. Absolute root paths are never exposed."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: str
    display_name: str
    status: str
    index_version: int
    file_count: int
    symbol_count: int
    error_count: int
    created_at: datetime
    updated_at: datetime
    last_scan_at: datetime | None


class ScanWarningResponse(BaseModel):
    """Non-fatal scan or parse warning."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    relative_path: str | None = None


class ScanRepositoryResponse(BaseModel):
    """Repository scan and index summary."""

    model_config = ConfigDict(extra="forbid")

    repository: RepositoryResponse
    index_version: int
    files_scanned: int
    changed_files: int
    unchanged_files: int
    removed_files: int
    symbols_indexed: int
    imports_indexed: int
    parse_errors: int
    warnings: tuple[ScanWarningResponse, ...]
    truncated: bool
    fts_available: bool
    duration_ms: float


class FileResponse(BaseModel):
    """Public repository file metadata without content or absolute paths."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    relative_path: str
    extension: str
    language: str
    classification: str
    file_size: int
    last_modified: datetime
    content_hash: str | None
    is_binary: bool
    scan_status: str
    parse_status: str
    error_message: str | None
    parse_error_message: str | None


class FileListResponse(BaseModel):
    """Paged repository file response."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    total: int
    offset: int
    limit: int
    files: tuple[FileResponse, ...]


class SymbolResponse(BaseModel):
    """Public symbol metadata."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    symbol_id: str
    file_path: str
    symbol_name: str
    symbol_type: str
    qualified_name: str
    start_line: int
    end_line: int
    signature: str
    docstring: str | None
    parent_symbol: str | None
    language: str
    is_async: bool
    return_annotation: str | None
    parameters: list[dict[str, Any]]
    decorators: list[str]


class SymbolListResponse(BaseModel):
    """Paged repository symbol response."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    total: int
    offset: int
    limit: int
    symbols: tuple[SymbolResponse, ...]


class SearchRepositoryRequest(BaseModel):
    """Repository search request."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=10, ge=1, le=100)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Search query must not be blank")
        return value


class SearchRepositoryResponse(SearchResponse):
    """Repository search response."""


class ContextRequest(BaseModel):
    """Repository context construction request."""

    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1, max_length=4000)
    token_budget: int = Field(default=4000, ge=128, le=50_000)
    limit: int = Field(default=10, ge=1, le=50)

    @field_validator("task")
    @classmethod
    def task_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Task must not be blank")
        return value


class ContextResponse(RepositoryContext):
    """Repository context response."""
