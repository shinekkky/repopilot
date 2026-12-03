"""Optional semantic retrieval interface with honest degradation."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from app.repository.retrieval.models import SemanticStatus


class EmbeddingProvider(Protocol):
    """Interface for future real embedding providers.

    Implementations may call a local model or an OpenAI-compatible embedding
    endpoint. Importing this module must never perform network I/O.
    """

    @property
    def provider_name(self) -> str:
        """Stable provider identifier."""

    @property
    def model_name(self) -> str:
        """Embedding model identifier."""

    @property
    def dimension(self) -> int:
        """Embedding vector dimension."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed texts. Implementations own timeout and retry behavior."""


class SemanticSearch:
    """P1 semantic retrieval boundary.

    Vector storage and provider execution are intentionally not implemented in
    P1. When no provider is configured, this class reports an explicit
    degradation instead of labeling keyword matches as semantic results.
    """

    def __init__(self, provider: EmbeddingProvider | None = None) -> None:
        self.provider = provider

    @property
    def status(self) -> SemanticStatus:
        """Describe whether semantic retrieval is genuinely available."""

        if self.provider is None:
            return SemanticStatus(
                available=False,
                reason="No embedding provider is configured; keyword retrieval remains active",
            )
        return SemanticStatus(
            available=False,
            provider=self.provider.provider_name,
            model=self.provider.model_name,
            dimension=self.provider.dimension,
            reason="Semantic vector indexing is not implemented in P1; keyword retrieval is active",
        )
