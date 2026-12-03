"""Hybrid retrieval orchestration."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.repository.retrieval.keyword_search import KeywordSearch
from app.repository.retrieval.models import SearchResponse, SearchResult
from app.repository.retrieval.semantic_search import EmbeddingProvider, SemanticSearch


class HybridSearch:
    """Combine real keyword retrieval with optional semantic retrieval."""

    def __init__(
        self,
        session: Session,
        repository_id: str,
        *,
        embedding_provider: EmbeddingProvider | None = None,
        snippet_chars: int = 600,
    ) -> None:
        self.repository_id = repository_id
        self.keyword = KeywordSearch(session, repository_id, snippet_chars=snippet_chars)
        self.semantic = SemanticSearch(embedding_provider)

    def search(self, query: str, *, limit: int = 10) -> SearchResponse:
        """Return keyword results and an honest semantic availability status."""

        keyword_results = self.keyword.search(query, limit=limit)
        semantic_status = self.semantic.status
        results: list[SearchResult] = list(keyword_results)
        retrieval_mode = "keyword_only"

        return SearchResponse(
            repository_id=self.repository_id,
            query=query,
            results=tuple(results),
            total=len(results),
            retrieval_mode=retrieval_mode,
            semantic_status=semantic_status,
        )
