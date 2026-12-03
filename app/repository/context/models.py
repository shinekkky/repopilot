"""Repository context DTOs."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.repository.retrieval.models import SemanticStatus


class RepositoryContextSummary(BaseModel):
    """Index-derived repository summary."""

    model_config = ConfigDict(frozen=True)

    repository_id: str
    display_name: str
    index_version: int
    file_count: int
    symbol_count: int
    error_count: int
    languages: dict[str, int]
    classifications: dict[str, int]
    last_scan_at: datetime | None = None
    content_kind: Literal["database_index"] = "database_index"


class RelevantFile(BaseModel):
    """File selected by retrieval for the task context."""

    model_config = ConfigDict(frozen=True)

    file_path: str
    language: str
    classification: str
    symbol_count: int
    match_score: float
    match_reason: str


class RelevantSymbol(BaseModel):
    """Symbol selected by retrieval for the task context."""

    model_config = ConfigDict(frozen=True)

    symbol_id: str
    file_path: str
    symbol_name: str
    symbol_type: str
    qualified_name: str
    start_line: int
    end_line: int
    signature: str
    match_score: float
    match_reason: str


class DependencyContextEntry(BaseModel):
    """Static import information around a selected file."""

    model_config = ConfigDict(frozen=True)

    module_name: str
    file_path: str
    internal_dependencies: tuple[str, ...]
    external_dependencies: tuple[str, ...]
    cycles: tuple[tuple[str, ...], ...] = ()
    content_kind: Literal["static_import_analysis"] = "static_import_analysis"


class CodeSnippet(BaseModel):
    """Actual repository source selected for the context window."""

    model_config = ConfigDict(frozen=True)

    file_path: str
    qualified_name: str
    start_line: int
    end_line: int
    content: str
    token_estimate: int
    truncated: bool = False
    content_kind: Literal["source_code"] = "source_code"


class RepositoryContext(BaseModel):
    """Bounded, explainable context for a later agent planning stage."""

    model_config = ConfigDict(frozen=True)

    repository_id: str
    task: str
    repository_summary: RepositoryContextSummary
    relevant_files: tuple[RelevantFile, ...]
    relevant_symbols: tuple[RelevantSymbol, ...]
    dependency_context: tuple[DependencyContextEntry, ...]
    code_snippets: tuple[CodeSnippet, ...]
    warnings: tuple[str, ...]
    estimated_token_usage: int = Field(ge=0)
    token_budget: int = Field(ge=1)
    truncated: bool
    retrieval_mode: Literal["keyword_only", "hybrid"]
    semantic_status: SemanticStatus
