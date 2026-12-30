"""Test discovery and execution HTTP routes.

Test execution is gated by the sandbox policy: when execution is disabled or no
container runtime is available, ``POST /testing/runs`` returns a clear error
(``403``/``503``) rather than running anything on the host.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import AppDatabase, AppSettings, DatabaseSession
from app.api.schemas.testing import (
    TestDiscoverRequest,
    TestRunListResponse,
    TestRunRequest,
)
from app.services.factory import build_testing_service
from app.testing.models import (
    DiscoveryReport,
    TestAnalysisReport,
    TestRunLogs,
    TestRunRecord,
)
from app.testing.service import TestingService

router = APIRouter(prefix="/testing", tags=["testing"])


def get_testing_service(
    session: DatabaseSession,
    database: AppDatabase,
    settings: AppSettings,
) -> TestingService:
    """Build the testing use-case service for a request."""

    return build_testing_service(session, database, settings)


TestingServiceDep = Annotated[TestingService, Depends(get_testing_service)]


@router.post(
    "/discover",
    response_model=DiscoveryReport,
    status_code=status.HTTP_200_OK,
    summary="Discover tests in a workspace",
)
def discover(payload: TestDiscoverRequest, service: TestingServiceDep) -> DiscoveryReport:
    """Discover pytest/unittest tests without executing repository code."""

    return service.discover(payload.workspace_id)


@router.post(
    "/runs",
    response_model=TestRunRecord,
    status_code=status.HTTP_200_OK,
    summary="Run tests inside a secure sandbox",
)
def run_tests(payload: TestRunRequest, service: TestingServiceDep) -> TestRunRecord:
    """Run tests in the workspace inside a secure sandbox and persist the run."""

    return service.run(
        payload.workspace_id,
        payload.framework,
        mode=payload.mode,
        target=payload.target,
        patch_id=payload.patch_id,
    )


@router.get(
    "/runs",
    response_model=TestRunListResponse,
    summary="List persisted test runs",
)
def list_runs(
    service: TestingServiceDep,
    workspace_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> TestRunListResponse:
    """List persisted test runs, optionally filtered by workspace."""

    runs, total = service.list(workspace_id=workspace_id, limit=limit, offset=offset)
    return TestRunListResponse(
        workspace_id=workspace_id,
        total=total,
        offset=offset,
        limit=limit,
        runs=tuple(runs),
    )


@router.get(
    "/runs/{run_id}",
    response_model=TestRunRecord,
    summary="Get test-run metadata",
)
def get_run(run_id: str, service: TestingServiceDep) -> TestRunRecord:
    """Return metadata for a persisted test run."""

    return service.get(run_id)


@router.get(
    "/runs/{run_id}/logs",
    response_model=TestRunLogs,
    summary="Get test-run captured output",
)
def get_run_logs(run_id: str, service: TestingServiceDep) -> TestRunLogs:
    """Return the captured stdout/stderr for a test run."""

    return service.get_logs(run_id)


@router.post(
    "/runs/{run_id}/cancel",
    response_model=TestRunRecord,
    summary="Cancel a queued test run",
)
def cancel_run(run_id: str, service: TestingServiceDep) -> TestRunRecord:
    """Cancel a test run that has not started executing."""

    return service.cancel(run_id)


@router.get(
    "/runs/{run_id}/analysis",
    response_model=TestAnalysisReport,
    summary="Analyze a test run's failures",
)
def analyze_run(run_id: str, service: TestingServiceDep) -> TestAnalysisReport:
    """Analyze a run's failures, correlated with its patch's changed files."""

    return service.analyze(run_id)
