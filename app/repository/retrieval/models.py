"""Retrieval DTOs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SemanticStatus(BaseModel):
    """Availability and provenance of semantic retrieval."""

    model_config = ConfigDict(frozen=True)

    available: bool
    provider: str | None = None
    model: str | None = None
    dimension: int | None = None
    reason: str


class SearchResult(BaseModel):
    """One explainable repository search result."""

    model_config = ConfigDict(frozen=True)

    file_path: str
    symbol_id: str | None = None
    symbol_name: str
    symbol_type: str
    qualified_name: str
    signature: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    score: float = Field(ge=0.0, le=1.0)
    match_reason: str
    snippet: str


class SearchResponse(BaseModel):
    """Repository search response with explicit retrieval mode."""

    model_config = ConfigDict(frozen=True)

    repository_id: str
    query: str
    results: tuple[SearchResult, ...]
    total: int
    retrieval_mode: Literal["keyword_only", "hybrid"]
    semantic_status: SemanticStatus
