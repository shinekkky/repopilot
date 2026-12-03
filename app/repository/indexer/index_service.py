"""Incremental repository indexing service."""

from __future__ import annotations

from collections.abc import Iterable
from time import perf_counter
from uuid import uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.database import DatabaseManager
from app.repository.exceptions import RepositoryParseError
from app.repository.indexer.symbol_index import SymbolIndex
from app.repository.models import ImportRecord, Repository, RepositoryFile, Symbol, utc_now
from app.repository.parsers.parser_registry import ParserRegistry, build_default_parser_registry
from app.repository.scanner import (
    RepositoryScanner,
    ScannedFile,
    ScanOptions,
    ScanResult,
    ScanStatus,
    ScanWarning,
)


class IndexingResult(BaseModel):
    """Public-safe summary of one repository indexing run."""

    model_config = ConfigDict(frozen=True)

    repository_id: str
    display_name: str
    status: str
    index_version: int
    files_scanned: int
    changed_files: int
    unchanged_files: int
    removed_files: int
    symbols_indexed: int
    imports_indexed: int
    parse_errors: int
    warnings: tuple[ScanWarning, ...]
    truncated: bool
    fts_available: bool
    duration_ms: float


class RepositoryIndexer:
    """Synchronize a scanned repository into SQLite incrementally."""

    def __init__(
        self,
        database: DatabaseManager,
        *,
        parser_registry: ParserRegistry | None = None,
    ) -> None:
        self.database = database
        self.parser_registry = parser_registry or build_default_parser_registry()

    def index_repository(
        self,
        root_path: str,
        *,
        options: ScanOptions | None = None,
    ) -> IndexingResult:
        """Scan and incrementally index a repository."""

        started_at = perf_counter()
        scan_result = RepositoryScanner(options=options).scan(root_path)
        with self.database.session_scope() as session:
            repository, index_version = self._get_or_create_repository(session, scan_result)
            metrics, parse_warnings = self._reconcile_files(session, repository, scan_result)
            session.flush()

            symbol_count = session.scalar(
                select(func.count(Symbol.id)).where(Symbol.repository_id == repository.id)
            )
            error_count = session.scalar(
                select(func.count(RepositoryFile.id)).where(
                    RepositoryFile.repository_id == repository.id,
                    (RepositoryFile.scan_status == ScanStatus.ERROR.value)
                    | (RepositoryFile.parse_status == "error"),
                )
            )
            repository.file_count = len(scan_result.files)
            repository.symbol_count = int(symbol_count or 0)
            repository.error_count = int(error_count or 0)
            repository.index_version = index_version
            repository.last_scan_at = utc_now()
            repository.status = "ready"
            repository_id = repository.id
            display_name = repository.display_name

        fts_available = SymbolIndex.rebuild_fts(self.database.engine, repository_id)
        warnings = [*scan_result.warnings, *parse_warnings]
        if not fts_available:
            warnings.append(
                ScanWarning(
                    code="fts_unavailable",
                    message="SQLite FTS5 is unavailable; keyword search will use LIKE fallback",
                )
            )

        return IndexingResult(
            repository_id=repository_id,
            display_name=display_name,
            status="ready",
            index_version=index_version,
            files_scanned=scan_result.files_scanned,
            changed_files=metrics["changed_files"],
            unchanged_files=metrics["unchanged_files"],
            removed_files=metrics["removed_files"],
            symbols_indexed=metrics["symbols_indexed"],
            imports_indexed=metrics["imports_indexed"],
            parse_errors=metrics["parse_errors"],
            warnings=tuple(warnings),
            truncated=scan_result.truncated,
            fts_available=fts_available,
            duration_ms=round((perf_counter() - started_at) * 1000, 3),
        )

    @staticmethod
    def _get_or_create_repository(
        session: Session,
        scan_result: ScanResult,
    ) -> tuple[Repository, int]:
        root_path = str(scan_result.root_path)
        repository = session.scalar(select(Repository).where(Repository.root_path == root_path))
        if repository is None:
            repository = Repository(
                id=uuid4().hex,
                root_path=root_path,
                display_name=scan_result.root_path.name or "repository",
                status="ready",
                index_version=1,
            )
            session.add(repository)
            session.flush()
            return repository, 1

        repository.display_name = scan_result.root_path.name or repository.display_name
        repository.index_version += 1
        return repository, repository.index_version

    def _reconcile_files(
        self,
        session: Session,
        repository: Repository,
        scan_result: ScanResult,
    ) -> tuple[dict[str, int], list[ScanWarning]]:
        existing_files = {
            file.relative_path: file
            for file in session.scalars(
                select(RepositoryFile).where(RepositoryFile.repository_id == repository.id)
            )
        }
        metrics = {
            "changed_files": 0,
            "unchanged_files": 0,
            "removed_files": 0,
            "symbols_indexed": 0,
            "imports_indexed": 0,
            "parse_errors": 0,
        }
        warnings: list[ScanWarning] = []
        seen_paths: set[str] = set()

        for scanned_file in scan_result.files:
            seen_paths.add(scanned_file.relative_path)
            existing = existing_files.get(scanned_file.relative_path)
            unchanged = (
                existing is not None
                and existing.content_hash == scanned_file.content_hash
                and existing.scan_status == scanned_file.scan_status.value
            )

            file_record = existing or RepositoryFile(
                repository_id=repository.id,
                relative_path=scanned_file.relative_path,
                last_modified=scanned_file.last_modified,
            )
            self._update_file_metadata(file_record, scanned_file)
            if existing is None:
                session.add(file_record)
                session.flush()

            if unchanged:
                metrics["unchanged_files"] += 1
                continue

            metrics["changed_files"] += 1
            session.execute(delete(Symbol).where(Symbol.file_id == file_record.id))
            session.execute(delete(ImportRecord).where(ImportRecord.file_id == file_record.id))
            self._parse_file(
                session=session,
                repository=repository,
                file_record=file_record,
                scanned_file=scanned_file,
                metrics=metrics,
                warnings=warnings,
            )

        for relative_path, file_record in existing_files.items():
            if relative_path not in seen_paths:
                session.delete(file_record)
                metrics["removed_files"] += 1

        return metrics, warnings

    @staticmethod
    def _update_file_metadata(file_record: RepositoryFile, scanned_file: ScannedFile) -> None:
        file_record.extension = scanned_file.extension
        file_record.language = scanned_file.language.value
        file_record.classification = scanned_file.classification.value
        file_record.file_size = scanned_file.file_size
        file_record.last_modified = scanned_file.last_modified
        file_record.content_hash = scanned_file.content_hash
        file_record.is_binary = scanned_file.is_binary
        file_record.scan_status = scanned_file.scan_status.value
        file_record.error_message = scanned_file.error_message
        file_record.content = scanned_file.content

    def _parse_file(
        self,
        *,
        session: Session,
        repository: Repository,
        file_record: RepositoryFile,
        scanned_file: ScannedFile,
        metrics: dict[str, int],
        warnings: list[ScanWarning],
    ) -> None:
        if scanned_file.scan_status is not ScanStatus.OK or scanned_file.content is None:
            file_record.parse_status = "not_applicable"
            file_record.parse_error_message = None
            return

        parser = self.parser_registry.get_for_path(scanned_file.relative_path)
        if parser is None:
            file_record.parse_status = "not_supported"
            file_record.parse_error_message = None
            return

        try:
            result = parser.parse(
                source=scanned_file.content,
                file_path=scanned_file.relative_path,
                repository_id=repository.id,
            )
        except RepositoryParseError as exc:
            file_record.parse_status = "error"
            file_record.parse_error_message = exc.message
            metrics["parse_errors"] += 1
            warnings.append(
                ScanWarning(
                    code="parse_error",
                    message=exc.message,
                    relative_path=scanned_file.relative_path,
                )
            )
            return

        file_record.parse_status = "ok"
        file_record.parse_error_message = None
        for symbol in result.symbols:
            session.add(
                Symbol(
                    symbol_id=symbol.symbol_id,
                    repository_id=repository.id,
                    file_id=file_record.id,
                    file_path=symbol.file_path,
                    symbol_name=symbol.symbol_name,
                    symbol_type=symbol.symbol_type.value,
                    qualified_name=symbol.qualified_name,
                    start_line=symbol.start_line,
                    end_line=symbol.end_line,
                    signature=symbol.signature,
                    docstring=symbol.docstring,
                    parent_symbol=symbol.parent_symbol,
                    language=symbol.language,
                    is_async=symbol.is_async,
                    return_annotation=symbol.return_annotation,
                    parameters=[parameter.model_dump() for parameter in symbol.parameters],
                    decorators=list(symbol.decorators),
                    source_code=symbol.source_code,
                )
            )
        for imported in result.imports:
            session.add(
                ImportRecord(
                    repository_id=repository.id,
                    file_id=file_record.id,
                    module_name=imported.module_name,
                    imported_name=imported.imported_name,
                    alias=imported.alias,
                    relative_level=imported.relative_level,
                    import_type=imported.import_type,
                    source_line=imported.source_line,
                    raw_statement=imported.raw_statement,
                )
            )
        metrics["symbols_indexed"] += len(result.symbols)
        metrics["imports_indexed"] += len(result.imports)


def iterate_index_warnings(result: IndexingResult) -> Iterable[ScanWarning]:
    """Expose warnings as an iterable for API and CLI adapters."""

    return result.warnings
