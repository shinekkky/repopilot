"""Repository intelligence HTTP routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.dependencies import AppDatabase, AppSettings, DatabaseSession
from app.api.schemas.repository import (
    ContextRequest,
    ContextResponse,
    FileListResponse,
    FileResponse,
    RepositoryResponse,
    ScanRepositoryRequest,
    ScanRepositoryResponse,
    ScanWarningResponse,
    SearchRepositoryRequest,
    SearchRepositoryResponse,
    SymbolListResponse,
    SymbolResponse,
)
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.repository.dependency import DependencyGraphData
from app.repository.indexer import IndexingResult
from app.repository.scanner import ScanOptions
from app.services.factory import build_repository_service
from app.services.repository_service import RepositoryService

router = APIRouter(prefix="/repositories", tags=["repositories"])


def get_repository_service(
    session: DatabaseSession,
    database: AppDatabase,
    settings: AppSettings,
) -> RepositoryService:
    """Build the shared repository use-case service for a request."""

    return build_repository_service(session, database, settings)


RepositoryServiceDep = Annotated[RepositoryService, Depends(get_repository_service)]


def _scan_options(payload: ScanRepositoryRequest, settings: Settings) -> ScanOptions:
    return ScanOptions(
        max_files=payload.max_files or settings.repository_max_files,
        max_file_bytes=payload.max_file_bytes or settings.repository_max_file_bytes,
        max_scan_depth=(
            settings.repository_max_scan_depth
            if payload.max_scan_depth is None
            else payload.max_scan_depth
        ),
        include_hidden=payload.include_hidden,
        extra_excluded_directories=frozenset(payload.extra_excluded_directories),
    )


def _scan_response(
    request: Request,
    result: IndexingResult,
) -> ScanRepositoryResponse:
    database: DatabaseManager = request.app.state.db
    with database.session_scope() as session:
        service = build_repository_service(session, database, request.app.state.settings)
        repository = service.get_repository(result.repository_id)
        repository_payload = RepositoryResponse.model_validate(repository)
    return ScanRepositoryResponse(
        repository=repository_payload,
        index_version=result.index_version,
        files_scanned=result.files_scanned,
        changed_files=result.changed_files,
        unchanged_files=result.unchanged_files,
        removed_files=result.removed_files,
        symbols_indexed=result.symbols_indexed,
        imports_indexed=result.imports_indexed,
        parse_errors=result.parse_errors,
        warnings=tuple(
            ScanWarningResponse(
                code=warning.code,
                message=warning.message,
                relative_path=warning.relative_path,
            )
            for warning in result.warnings
        ),
        truncated=result.truncated,
        fts_available=result.fts_available,
        duration_ms=result.duration_ms,
    )


@router.post(
    "/scan",
    response_model=ScanRepositoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Scan and incrementally index a local repository",
)
def scan_repository(
    payload: ScanRepositoryRequest,
    request: Request,
    service: RepositoryServiceDep,
) -> ScanRepositoryResponse:
    """Scan a directory, parse Python symbols, and update the persistent index."""

    result = service.scan(
        payload.path,
        options=_scan_options(payload, request.app.state.settings),
    )
    return _scan_response(request, result)


@router.get(
    "/{repository_id}",
    response_model=RepositoryResponse,
    summary="Get repository index metadata",
)
def get_repository(repository_id: str, service: RepositoryServiceDep) -> RepositoryResponse:
    """Return repository metadata without exposing its absolute root path."""

    return RepositoryResponse.model_validate(service.get_repository(repository_id))


@router.get(
    "/{repository_id}/files",
    response_model=FileListResponse,
    summary="List indexed repository files",
)
def list_files(
    repository_id: str,
    service: RepositoryServiceDep,
    language: str | None = None,
    classification: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> FileListResponse:
    """List file metadata without content or absolute filesystem paths."""

    files, total = service.list_files(
        repository_id,
        language=language,
        classification=classification,
        limit=limit,
        offset=offset,
    )
    return FileListResponse(
        repository_id=repository_id,
        total=total,
        offset=offset,
        limit=limit,
        files=tuple(FileResponse.model_validate(file_record) for file_record in files),
    )


@router.get(
    "/{repository_id}/symbols",
    response_model=SymbolListResponse,
    summary="List repository symbols",
)
def list_symbols(
    repository_id: str,
    service: RepositoryServiceDep,
    name: str | None = None,
    file_path: str | None = None,
    symbol_type: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> SymbolListResponse:
    """List classes, functions, methods, and modules with source ranges."""

    symbols, total = service.list_symbols(
        repository_id,
        name=name,
        file_path=file_path,
        symbol_type=symbol_type,
        limit=limit,
        offset=offset,
    )
    return SymbolListResponse(
        repository_id=repository_id,
        total=total,
        offset=offset,
        limit=limit,
        symbols=tuple(SymbolResponse.model_validate(symbol) for symbol in symbols),
    )


@router.get(
    "/{repository_id}/dependencies",
    response_model=DependencyGraphData,
    summary="Get static import dependency graph",
)
def get_dependencies(
    repository_id: str,
    service: RepositoryServiceDep,
    module: str | None = None,
    file_path: str | None = None,
    depth: int = Query(default=1, ge=0, le=25),
    direction: Literal["out", "in", "both"] = "out",
) -> DependencyGraphData:
    """Return static import relationships, never a runtime call graph."""

    return service.dependency_graph(
        repository_id,
        module=module,
        file_path=file_path,
        depth=depth,
        direction=direction,
    )


@router.post(
    "/{repository_id}/search",
    response_model=SearchRepositoryResponse,
    summary="Search repository symbols and code",
)
def search_repository(
    repository_id: str,
    payload: SearchRepositoryRequest,
    service: RepositoryServiceDep,
) -> SearchRepositoryResponse:
    """Return explainable keyword matches and explicit semantic degradation."""

    result = service.search(repository_id, payload.query, limit=payload.limit)
    return SearchRepositoryResponse.model_validate(result.model_dump())


@router.post(
    "/{repository_id}/context",
    response_model=ContextResponse,
    summary="Build bounded repository context",
)
def build_context(
    repository_id: str,
    payload: ContextRequest,
    service: RepositoryServiceDep,
) -> ContextResponse:
    """Build deterministic context from indexed evidence without calling an LLM."""

    context = service.build_context(
        repository_id,
        task=payload.task,
        token_budget=payload.token_budget,
        limit=payload.limit,
    )
    return ContextResponse.model_validate(context.model_dump())
