"""Deterministic Repository Context Builder."""

from __future__ import annotations

import json
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import InvalidInputError
from app.repository.context.budget import TokenBudget, estimate_tokens
from app.repository.context.models import (
    CodeSnippet,
    DependencyContextEntry,
    RelevantFile,
    RelevantSymbol,
    RepositoryContext,
    RepositoryContextSummary,
)
from app.repository.dependency import DependencyAnalyzer, DependencyGraph
from app.repository.dependency.models import DependencyNodeType
from app.repository.exceptions import RepositoryNotFoundError
from app.repository.models import ImportRecord, Repository, RepositoryFile, Symbol
from app.repository.retrieval.hybrid_search import HybridSearch
from app.repository.retrieval.models import SearchResult
from app.repository.retrieval.semantic_search import EmbeddingProvider


class RepositoryContextBuilder:
    """Build bounded context from indexed repository evidence only."""

    def __init__(
        self,
        session: Session,
        repository_id: str,
        *,
        embedding_provider: EmbeddingProvider | None = None,
        snippet_chars: int = 600,
    ) -> None:
        self.session = session
        self.repository_id = repository_id
        self.embedding_provider = embedding_provider
        self.snippet_chars = snippet_chars

    def build(
        self,
        *,
        task: str,
        token_budget: int = 4000,
        limit: int = 10,
    ) -> RepositoryContext:
        """Build a context payload without calling a model."""

        repository = self.session.get(Repository, self.repository_id)
        if repository is None:
            raise RepositoryNotFoundError("Repository was not found")

        task = task.strip()
        if not task:
            raise InvalidInputError("task must not be empty")
        if token_budget < 1:
            raise InvalidInputError("token_budget must be positive")
        if limit < 1:
            raise InvalidInputError("limit must be positive")
        files = list(
            self.session.scalars(
                select(RepositoryFile)
                .where(RepositoryFile.repository_id == self.repository_id)
                .order_by(RepositoryFile.relative_path)
            )
        )
        symbols = list(
            self.session.scalars(
                select(Symbol)
                .where(Symbol.repository_id == self.repository_id)
                .order_by(Symbol.file_path, Symbol.start_line)
            )
        )
        imports = list(
            self.session.scalars(
                select(ImportRecord).where(ImportRecord.repository_id == self.repository_id)
            )
        )
        summary = self._summary(repository, files)
        warnings = self._file_warnings(files)
        graph = DependencyAnalyzer().analyze(
            repository_id=self.repository_id,
            files=files,
            imports=imports,
        )

        search_response = HybridSearch(
            self.session,
            self.repository_id,
            embedding_provider=self.embedding_provider,
            snippet_chars=self.snippet_chars,
        ).search(task, limit=limit)
        relevant_files = self._relevant_files(search_response.results, files, symbols)
        relevant_symbols = self._relevant_symbols(search_response.results)
        dependency_context = self._dependency_context(relevant_files, graph)

        (
            relevant_files,
            relevant_symbols,
            dependency_context,
            metadata_tokens,
            metadata_trimmed,
        ) = self._fit_metadata(
            task=task,
            summary=summary,
            files=relevant_files,
            symbols=relevant_symbols,
            dependencies=dependency_context,
            warnings=warnings,
            token_budget=token_budget,
        )
        if metadata_trimmed:
            warnings.append("Context metadata was trimmed to respect the token budget")
        budget = TokenBudget(limit=token_budget, used=metadata_tokens)
        if metadata_tokens > token_budget:
            warnings.append(
                "Context metadata alone exceeds the requested token budget; "
                "no source snippets were added"
            )

        symbols_by_id = {symbol.symbol_id: symbol for symbol in symbols}
        code_snippets, code_truncated = self._code_snippets(
            search_response.results,
            symbols_by_id=symbols_by_id,
            budget=budget,
        )
        truncated = code_truncated or metadata_trimmed or metadata_tokens > token_budget
        if code_truncated:
            warnings.append("Code snippets were truncated or omitted to respect the token budget")

        return RepositoryContext(
            repository_id=self.repository_id,
            task=task,
            repository_summary=summary,
            relevant_files=tuple(relevant_files),
            relevant_symbols=tuple(relevant_symbols),
            dependency_context=tuple(dependency_context),
            code_snippets=tuple(code_snippets),
            warnings=tuple(warnings),
            estimated_token_usage=metadata_tokens
            + sum(snippet.token_estimate for snippet in code_snippets),
            token_budget=token_budget,
            truncated=truncated,
            retrieval_mode=search_response.retrieval_mode,
            semantic_status=search_response.semantic_status,
        )

    def _summary(
        self,
        repository: Repository,
        files: list[RepositoryFile],
    ) -> RepositoryContextSummary:
        language_counts = Counter(file.language for file in files)
        classification_counts = Counter(file.classification for file in files)
        return RepositoryContextSummary(
            repository_id=repository.id,
            display_name=repository.display_name,
            index_version=repository.index_version,
            file_count=repository.file_count,
            symbol_count=repository.symbol_count,
            error_count=repository.error_count,
            languages=dict(sorted(language_counts.items())),
            classifications=dict(sorted(classification_counts.items())),
            last_scan_at=repository.last_scan_at,
        )

    @staticmethod
    def _file_warnings(files: list[RepositoryFile]) -> list[str]:
        warnings: list[str] = []
        for file_record in files:
            if file_record.parse_status == "error":
                warnings.append(
                    f"{file_record.relative_path}: parse error: "
                    f"{file_record.parse_error_message or 'unknown error'}"
                )
            elif file_record.scan_status == "error":
                warnings.append(
                    f"{file_record.relative_path}: scan error: "
                    f"{file_record.error_message or 'unknown error'}"
                )
        if len(warnings) > 10:
            omitted = len(warnings) - 10
            warnings = warnings[:10]
            warnings.append(f"{omitted} additional unparsed file warning(s) omitted")
        return warnings

    @staticmethod
    def _relevant_files(
        results: tuple[SearchResult, ...],
        files: list[RepositoryFile],
        symbols: list[Symbol],
    ) -> list[RelevantFile]:
        files_by_path = {file_record.relative_path: file_record for file_record in files}
        symbol_counts = Counter(symbol.file_path for symbol in symbols)
        selected: dict[str, RelevantFile] = {}
        for result in results:
            file_record = files_by_path.get(result.file_path)
            if result.file_path in selected:
                continue
            selected[result.file_path] = RelevantFile(
                file_path=result.file_path,
                language=file_record.language if file_record else "unknown",
                classification=file_record.classification if file_record else "unknown",
                symbol_count=symbol_counts.get(result.file_path, 0),
                match_score=result.score,
                match_reason=result.match_reason,
            )
        return sorted(selected.values(), key=lambda item: (-item.match_score, item.file_path))

    @staticmethod
    def _relevant_symbols(results: tuple[SearchResult, ...]) -> list[RelevantSymbol]:
        selected: list[RelevantSymbol] = []
        seen: set[tuple[str, int, int]] = set()
        for result in results:
            if result.symbol_id is None:
                continue
            key = (result.file_path, result.start_line, result.end_line)
            if key in seen:
                continue
            seen.add(key)
            selected.append(
                RelevantSymbol(
                    symbol_id=result.symbol_id,
                    file_path=result.file_path,
                    symbol_name=result.symbol_name,
                    symbol_type=result.symbol_type,
                    qualified_name=result.qualified_name,
                    start_line=result.start_line,
                    end_line=result.end_line,
                    signature=result.signature,
                    match_score=result.score,
                    match_reason=result.match_reason,
                )
            )
        return selected

    @staticmethod
    def _dependency_context(
        relevant_files: list[RelevantFile],
        graph: DependencyGraph,
    ) -> list[DependencyContextEntry]:
        nodes = {node.id: node for node in graph.data.nodes}
        entries: list[DependencyContextEntry] = []
        for relevant_file in relevant_files[:10]:
            module = graph.module_for_file(relevant_file.file_path)
            if module is None:
                continue
            internal: set[str] = set()
            external: set[str] = set()
            for edge in graph.direct_dependencies(module):
                node = nodes.get(edge.target)
                if node is None:
                    continue
                if node.node_type is DependencyNodeType.EXTERNAL:
                    external.add(node.label)
                else:
                    internal.add(node.id)
            cycles = tuple(cycle for cycle in graph.data.cycles if module in cycle)
            entries.append(
                DependencyContextEntry(
                    module_name=module,
                    file_path=relevant_file.file_path,
                    internal_dependencies=tuple(sorted(internal)),
                    external_dependencies=tuple(sorted(external)),
                    cycles=cycles,
                )
            )
        return entries

    def _fit_metadata(
        self,
        *,
        task: str,
        summary: RepositoryContextSummary,
        files: list[RelevantFile],
        symbols: list[RelevantSymbol],
        dependencies: list[DependencyContextEntry],
        warnings: list[str],
        token_budget: int,
    ) -> tuple[
        list[RelevantFile],
        list[RelevantSymbol],
        list[DependencyContextEntry],
        int,
        bool,
    ]:
        fitted_files = list(files)
        fitted_symbols = list(symbols)
        fitted_dependencies = list(dependencies)
        trimmed = False

        def token_count() -> int:
            return self._metadata_token_estimate(
                task=task,
                summary=summary,
                files=fitted_files,
                symbols=fitted_symbols,
                dependencies=fitted_dependencies,
                warnings=warnings,
            )

        while token_count() > token_budget:
            if fitted_dependencies:
                fitted_dependencies.pop()
            elif fitted_symbols:
                fitted_symbols.pop()
            elif fitted_files:
                fitted_files.pop()
            else:
                break
            trimmed = True

        return (
            fitted_files,
            fitted_symbols,
            fitted_dependencies,
            token_count(),
            trimmed,
        )

    @staticmethod
    def _metadata_token_estimate(
        *,
        task: str,
        summary: RepositoryContextSummary,
        files: list[RelevantFile],
        symbols: list[RelevantSymbol],
        dependencies: list[DependencyContextEntry],
        warnings: list[str],
    ) -> int:
        payload = {
            "task": task,
            "summary": summary.model_dump(mode="json"),
            "files": [item.model_dump(mode="json") for item in files],
            "symbols": [item.model_dump(mode="json") for item in symbols],
            "dependencies": [item.model_dump(mode="json") for item in dependencies],
            "warnings": warnings,
        }
        return estimate_tokens(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))

    def _code_snippets(
        self,
        results: tuple[SearchResult, ...],
        *,
        symbols_by_id: dict[str, Symbol],
        budget: TokenBudget,
    ) -> tuple[list[CodeSnippet], bool]:
        snippets: list[CodeSnippet] = []
        seen: set[tuple[str, int, int]] = set()
        truncated_any = False
        for result in results:
            symbol = symbols_by_id.get(result.symbol_id) if result.symbol_id else None
            content = symbol.source_code if symbol is not None else result.snippet
            if not content:
                continue
            key = (result.file_path, result.start_line, result.end_line)
            if key in seen:
                continue
            seen.add(key)
            fitted, token_count, was_truncated = budget.fit(content)
            truncated_any = truncated_any or was_truncated
            if not fitted:
                break
            included_line_span = fitted.count("\n")
            if symbol is not None and not was_truncated:
                end_line = result.end_line
            else:
                end_line = result.start_line + included_line_span
            snippets.append(
                CodeSnippet(
                    file_path=result.file_path,
                    qualified_name=result.qualified_name,
                    start_line=result.start_line,
                    end_line=max(result.start_line, end_line),
                    content=fitted,
                    token_estimate=token_count,
                    truncated=was_truncated,
                )
            )
            if budget.remaining <= 0:
                break
        return snippets, truncated_any
