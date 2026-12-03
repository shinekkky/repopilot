"""Shared repository orchestration for API and CLI adapters."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import PROJECT_ROOT
from app.core.database import DatabaseManager
from app.core.exceptions import InvalidInputError
from app.repository.context import RepositoryContext, RepositoryContextBuilder
from app.repository.dependency import DependencyAnalyzer, DependencyGraphData
from app.repository.exceptions import RepositoryNotFoundError
from app.repository.indexer import IndexingResult, RepositoryIndexer
from app.repository.models import ImportRecord, Repository, RepositoryFile, Symbol
from app.repository.retrieval import HybridSearch, SearchResponse
from app.repository.scanner import ScanOptions


class RepositoryService:
    """Repository use cases independent of HTTP and CLI presentation."""

    def __init__(
        self,
        session: Session,
        database: DatabaseManager,
        settings: Settings,
    ) -> None:
        self.session = session
        self.database = database
        self.settings = settings

    def scan(self, path: str, *, options: ScanOptions | None = None) -> IndexingResult:
        """Scan and incrementally index a local repository."""

        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            candidate = PROJECT_ROOT / candidate
        resolved_options = options or ScanOptions(
            max_files=self.settings.repository_max_files,
            max_file_bytes=self.settings.repository_max_file_bytes,
            max_scan_depth=self.settings.repository_max_scan_depth,
        )
        return RepositoryIndexer(self.database).index_repository(
            str(candidate),
            options=resolved_options,
        )

    def get_repository(self, repository_id: str) -> Repository:
        """Return a repository or raise a domain 404."""

        repository = self.session.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError("Repository was not found")
        return repository

    def list_files(
        self,
        repository_id: str,
        *,
        language: str | None = None,
        classification: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> tuple[list[RepositoryFile], int]:
        """List public file metadata with deterministic ordering."""

        self.get_repository(repository_id)
        conditions = [RepositoryFile.repository_id == repository_id]
        if language:
            conditions.append(RepositoryFile.language == language)
        if classification:
            conditions.append(RepositoryFile.classification == classification)
        total = self.session.scalar(select(func.count(RepositoryFile.id)).where(*conditions))
        files = list(
            self.session.scalars(
                select(RepositoryFile)
                .where(*conditions)
                .order_by(RepositoryFile.relative_path)
                .offset(offset)
                .limit(limit)
            )
        )
        return files, int(total or 0)

    def list_symbols(
        self,
        repository_id: str,
        *,
        name: str | None = None,
        file_path: str | None = None,
        symbol_type: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> tuple[list[Symbol], int]:
        """List symbol metadata with optional filters."""

        self.get_repository(repository_id)
        conditions = [Symbol.repository_id == repository_id]
        if name:
            conditions.append(
                func.lower(Symbol.symbol_name).contains(name.casefold(), autoescape=True)
            )
        if file_path:
            conditions.append(Symbol.file_path == file_path)
        if symbol_type:
            conditions.append(Symbol.symbol_type == symbol_type)
        total = self.session.scalar(select(func.count(Symbol.id)).where(*conditions))
        symbols = list(
            self.session.scalars(
                select(Symbol)
                .where(*conditions)
                .order_by(Symbol.file_path, Symbol.start_line)
                .offset(offset)
                .limit(limit)
            )
        )
        return symbols, int(total or 0)

    def dependency_graph(
        self,
        repository_id: str,
        *,
        module: str | None = None,
        file_path: str | None = None,
        depth: int = 1,
        direction: Literal["out", "in", "both"] = "out",
    ) -> DependencyGraphData:
        """Build and filter the static import graph."""

        self.get_repository(repository_id)
        files = list(
            self.session.scalars(
                select(RepositoryFile).where(RepositoryFile.repository_id == repository_id)
            )
        )
        imports = list(
            self.session.scalars(
                select(ImportRecord).where(ImportRecord.repository_id == repository_id)
            )
        )
        graph = DependencyAnalyzer().analyze(
            repository_id=repository_id,
            files=files,
            imports=imports,
        )
        return graph.subset(
            module=module,
            file_path=file_path,
            depth=depth,
            direction=direction,
        )

    def search(self, repository_id: str, query: str, *, limit: int | None = None) -> SearchResponse:
        """Run explainable keyword retrieval with honest semantic degradation."""

        self.get_repository(repository_id)
        normalized = query.strip()
        if not normalized:
            raise InvalidInputError("Search query must not be empty")
        resolved_limit = limit or self.settings.repository_default_search_limit
        if resolved_limit > self.settings.repository_max_search_limit:
            raise InvalidInputError(
                "Search limit exceeds the configured maximum",
                details={"max_limit": self.settings.repository_max_search_limit},
            )
        return HybridSearch(self.session, repository_id).search(
            normalized,
            limit=resolved_limit,
        )

    def build_context(
        self,
        repository_id: str,
        *,
        task: str,
        token_budget: int | None = None,
        limit: int = 10,
    ) -> RepositoryContext:
        """Build bounded repository context for a later planning stage."""

        self.get_repository(repository_id)
        resolved_budget = token_budget or self.settings.repository_context_token_budget
        if resolved_budget > self.settings.repository_max_context_token_budget:
            raise InvalidInputError(
                "Token budget exceeds the configured maximum",
                details={"max_budget": self.settings.repository_max_context_token_budget},
            )
        return RepositoryContextBuilder(self.session, repository_id).build(
            task=task,
            token_budget=resolved_budget,
            limit=limit,
        )

    def summary(self, repository_id: str) -> dict[str, object]:
        """Return a deterministic repository summary for CLI use."""

        repository = self.get_repository(repository_id)
        files = list(
            self.session.scalars(
                select(RepositoryFile).where(RepositoryFile.repository_id == repository_id)
            )
        )
        languages = Counter(file.language for file in files)
        classifications = Counter(file.classification for file in files)
        return {
            "repository_id": repository.id,
            "display_name": repository.display_name,
            "status": repository.status,
            "index_version": repository.index_version,
            "file_count": repository.file_count,
            "symbol_count": repository.symbol_count,
            "error_count": repository.error_count,
            "languages": dict(sorted(languages.items())),
            "classifications": dict(sorted(classifications.items())),
            "last_scan_at": repository.last_scan_at.isoformat()
            if repository.last_scan_at
            else None,
        }
