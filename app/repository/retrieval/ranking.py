"""Explainable keyword-result ranking."""

from __future__ import annotations

from dataclasses import dataclass

from app.repository.models import Symbol
from app.repository.parsers.base import split_identifier_terms
from app.repository.retrieval.models import SearchResult


@dataclass(frozen=True, slots=True)
class RankedResult:
    """Intermediate search result before final ordering."""

    result: SearchResult


class KeywordRanker:
    """Score keyword candidates from deterministic textual signals."""

    def __init__(self, *, snippet_chars: int = 600) -> None:
        self.snippet_chars = snippet_chars

    def rank_symbol(
        self,
        *,
        query: str,
        tokens: list[str],
        symbol: Symbol,
        fts_rank: float | None = None,
    ) -> RankedResult:
        """Rank one symbol and explain the score."""

        query_normalized = query.strip().casefold()
        name = symbol.symbol_name.casefold()
        name_terms = split_identifier_terms(symbol.symbol_name)
        qualified_terms = split_identifier_terms(symbol.qualified_name)
        path_terms = split_identifier_terms(symbol.file_path)
        docstring = (symbol.docstring or "").casefold()
        code = symbol.source_code.casefold()

        score = 0.0
        reasons: list[str] = []

        if query_normalized == name:
            score += 0.65
            reasons.append("symbol name exactly matches query")
        elif tokens and all(token in name_terms for token in tokens):
            score += 0.5
            reasons.append("symbol name contains all query terms")
        elif any(token in name_terms for token in tokens):
            score += 0.3
            reasons.append("symbol name partially matches query")

        if tokens and all(token in qualified_terms for token in tokens):
            score += 0.1
            reasons.append("qualified name matches query terms")

        if tokens and all(token in path_terms for token in tokens):
            score += 0.1
            reasons.append("file path matches query terms")

        if tokens and all(token in split_identifier_terms(docstring) for token in tokens):
            score += 0.12
            reasons.append("docstring matches query terms")

        if tokens and all(token in code for token in tokens):
            score += 0.12
            reasons.append("source code contains query terms")

        if fts_rank is not None:
            score += 0.04
            reasons.append("SQLite FTS5 keyword match")

        if not reasons:
            reasons.append("SQL LIKE keyword fallback match")

        score = round(min(score, 1.0), 6)
        return RankedResult(
            result=SearchResult(
                file_path=symbol.file_path,
                symbol_id=symbol.symbol_id,
                symbol_name=symbol.symbol_name,
                symbol_type=symbol.symbol_type,
                qualified_name=symbol.qualified_name,
                signature=symbol.signature,
                start_line=symbol.start_line,
                end_line=symbol.end_line,
                score=score,
                match_reason="; ".join(dict.fromkeys(reasons)),
                snippet=self.snippet(symbol.source_code, tokens),
            )
        )

    def snippet(self, source: str, tokens: list[str]) -> str:
        """Extract a bounded snippet around the earliest query token."""

        if not source:
            return ""
        lowered = source.casefold()
        positions = [lowered.find(token) for token in tokens if token in lowered]
        first_position = min(positions) if positions else 0
        start = max(0, first_position - self.snippet_chars // 4)
        end = min(len(source), start + self.snippet_chars)
        snippet = source[start:end]
        if start > 0:
            snippet = f"...{snippet}"
        if end < len(source):
            snippet = f"{snippet}..."
        return snippet
