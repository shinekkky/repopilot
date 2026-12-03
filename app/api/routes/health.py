"""Operational health endpoints."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, status

from app import __version__
from app.api.dependencies import AppDatabase, AppSettings
from app.api.schemas.common import ErrorResponse, HealthResponse
from app.core.exceptions import ServiceUnavailableError
from app.core.logging import get_logger

router = APIRouter(prefix="/health", tags=["health"])
logger = get_logger("repopilot.health")


def _health_response(settings: AppSettings, checks: dict[str, str]) -> HealthResponse:
    return HealthResponse(
        status="ok",
        app=settings.app_name,
        version=__version__,
        environment=settings.environment.value,
        checks=checks,
        timestamp=datetime.now(UTC),
    )


@router.get(
    "/live",
    response_model=HealthResponse,
    summary="Process liveness",
    description="Reports that the API process can serve requests. Does not check dependencies.",
)
def liveness(settings: AppSettings) -> HealthResponse:
    """Return process liveness without touching external dependencies."""

    return _health_response(settings, {"process": "ok"})


@router.get(
    "/ready",
    response_model=HealthResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse}},
    summary="Dependency readiness",
    description="Runs a real SQLite round trip and reports readiness only after it succeeds.",
)
def readiness(settings: AppSettings, database: AppDatabase) -> HealthResponse:
    """Check required dependencies with a real database query."""

    try:
        database_ready = database.check()
    except Exception as exc:
        logger.exception("health.database_check_failed")
        raise ServiceUnavailableError("Database readiness check failed") from exc

    if not database_ready:
        raise ServiceUnavailableError("Database readiness check returned an unhealthy result")

    return _health_response(settings, {"database": "ok"})
