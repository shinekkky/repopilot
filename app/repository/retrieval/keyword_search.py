"""Keyword search across symbols and text files."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.repository.indexer.symbol_index import SymbolIndex
from app.repository.models import RepositoryFile, Symbol
from app.repository.parsers.base import split_identifier_terms
from app.repository.retrieval.models import SearchResult
from app.repository.retrieval.ranking import KeywordRanker


class KeywordSearch:
    """Search symbols first, then files without parsable symbols."""

    def __init__(
        self,
        session: Session,
        repository_id: str,
        *,
        snippet_chars: int = 600,
    ) -> None:
        self.session = session
        self.repository_id = repository_id
        self.ranker = KeywordRanker(snippet_chars=snippet_chars)

    def search(self, query: str, *, limit: int = 10) -> list[SearchResult]:
        """Return ranked keyword matches with explainable reasons."""

        tokens = split_identifier_terms(query)
        if not tokens:
            return []

        results: list[SearchResult] = []
        seen: set[tuple[str, str, int, int]] = set()
        index = SymbolIndex(self.session, self.repository_id)
        for hit in index.search(query, limit=limit):
            ranked = self.ranker.rank_symbol(
                query=query,
                tokens=tokens,
                symbol=hit.symbol,
                fts_rank=hit.fts_rank,
            ).result
            key = (
                ranked.file_path,
                ranked.qualified_name,
                ranked.start_line,
                ranked.end_line,
            )
            if key not in seen:
                seen.add(key)
                results.append(ranked)

        # A module symbol contains all file text, so it otherwise matches every
        # code query. Keep it only when there is no more specific symbol in the
        # same file or when the module itself (name/path/docstring) matched.
        files_with_specific_matches = {
            result.file_path for result in results if result.symbol_type != "module"
        }
        results = [
            result
            for result in results
            if not (
                result.symbol_type == "module"
                and result.file_path in files_with_specific_matches
                and not any(
                    reason in result.match_reason
                    for reason in (
                        "symbol name",
                        "qualified name",
                        "file path",
                        "docstring",
                    )
                )
            )
        ]

        for file_result in self._search_unparsed_files(tokens, limit=limit):
            key = (
                file_result.file_path,
                file_result.qualified_name,
                file_result.start_line,
                file_result.end_line,
            )
            if key not in seen:
                seen.add(key)
                results.append(file_result)

        return sorted(
            results,
            key=lambda result: (-result.score, result.file_path, result.start_line),
        )[:limit]

    def _search_unparsed_files(
        self,
        tokens: list[str],
        *,
        limit: int,
    ) -> list[SearchResult]:
        conditions = []
        for token in tokens:
            conditions.extend(
                [
                    func.lower(RepositoryFile.relative_path).contains(token, autoescape=True),
                    func.lower(func.coalesce(RepositoryFile.content, "")).contains(
                        token,
                        autoescape=True,
                    ),
                ]
            )

        symbol_exists = exists(select(Symbol.id).where(Symbol.file_id == RepositoryFile.id))
        files = self.session.scalars(
            select(RepositoryFile)
            .where(
                RepositoryFile.repository_id == self.repository_id,
                RepositoryFile.content.is_not(None),
                ~symbol_exists,
                or_(*conditions),
            )
            .order_by(RepositoryFile.relative_path)
            .limit(limit)
        )

        results: list[SearchResult] = []
        for file_record in files:
            content = file_record.content or ""
            lowered = content.casefold()
            positions = [lowered.find(token) for token in tokens if token in lowered]
            first_position = min(positions) if positions else -1
            line_number = content.count("\n", 0, first_position) + 1 if first_position >= 0 else 1
            reasons = ["file text matches query terms"]
            if any(token in split_identifier_terms(file_record.relative_path) for token in tokens):
                reasons.append("file path matches query terms")
            results.append(
                SearchResult(
                    file_path=file_record.relative_path,
                    symbol_id=None,
                    symbol_name=Path(file_record.relative_path).name,
                    symbol_type="file",
                    qualified_name=file_record.relative_path,
                    signature=f"file {file_record.relative_path}",
                    start_line=line_number,
                    end_line=line_number,
                    score=0.25,
                    match_reason="; ".join(reasons),
                    snippet=self.ranker.snippet(content, tokens),
                )
            )
        return results
