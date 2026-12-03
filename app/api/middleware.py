"""HTTP request context and access logging middleware."""

from __future__ import annotations

import re
from time import perf_counter
from uuid import uuid4

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.core.constants import REQUEST_ID_HEADER, REQUEST_ID_MAX_LENGTH
from app.core.logging import bind_log_context, get_logger

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]+$")

logger = get_logger("repopilot.http")


def _resolve_request_id(candidate: str | None) -> str:
    if candidate:
        normalized = candidate.strip()
        if (
            normalized
            and len(normalized) <= REQUEST_ID_MAX_LENGTH
            and _REQUEST_ID_PATTERN.fullmatch(normalized)
        ):
            return normalized
    return uuid4().hex


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attach a validated request ID and emit structured request timing."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = _resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
        request.state.request_id = request_id
        started_at = perf_counter()

        with bind_log_context(request_id=request_id):
            logger.info(
                "http.request.started",
                extra={"data": {"method": request.method, "path": request.url.path}},
            )
            try:
                response = await call_next(request)
            except Exception as exc:
                logger.info(
                    "http.request.failed",
                    extra={
                        "data": {
                            "method": request.method,
                            "path": request.url.path,
                            "error_type": type(exc).__name__,
                        }
                    },
                )
                raise

            duration_ms = round((perf_counter() - started_at) * 1000, 3)
            response.headers[REQUEST_ID_HEADER] = request_id
            logger.info(
                "http.request.completed",
                extra={
                    "data": {
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": response.status_code,
                        "duration_ms": duration_ms,
                    }
                },
            )
            return response
