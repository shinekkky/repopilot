"""Central API exception-to-response mapping."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.constants import REQUEST_ID_HEADER, ErrorCategory
from app.core.exceptions import RepoPilotError
from app.core.logging import get_logger

logger = get_logger("repopilot.api")


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _response_headers(request: Request, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = dict(extra or {})
    request_id = _request_id(request)
    if request_id:
        headers[REQUEST_ID_HEADER] = request_id
    return headers


def _error_content(
    *,
    code: str,
    message: str,
    category: ErrorCategory | str,
    details: dict[str, Any] | None = None,
    retryable: bool = False,
    request: Request,
) -> dict[str, Any]:
    category_value = category.value if isinstance(category, ErrorCategory) else category
    return {
        "error": {
            "code": code,
            "message": message,
            "category": category_value,
            "retryable": retryable,
            "details": details or {},
            "request_id": _request_id(request),
        }
    }


async def handle_repopilot_error(request: Request, exc: Exception) -> JSONResponse:
    """Render expected application errors without exposing internals."""

    if not isinstance(exc, RepoPilotError):
        raise exc

    error_payload = exc.to_dict(request_id=_request_id(request))
    log_level = logger.warning if exc.http_status < 500 else logger.error
    log_level(
        "application.error",
        extra={
            "data": {
                "code": exc.code,
                "category": exc.category.value,
                "http_status": exc.http_status,
                "path": request.url.path,
            }
        },
    )
    return JSONResponse(
        status_code=exc.http_status,
        content=jsonable_encoder({"error": error_payload}),
        headers=_response_headers(request),
    )


async def handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    """Render Starlette HTTP errors in RepoPilot's error envelope."""

    if not isinstance(exc, StarletteHTTPException):
        raise exc

    detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
    content = _error_content(
        code=f"http_{exc.status_code}",
        message=detail,
        category=ErrorCategory.REQUEST,
        details={"status_code": exc.status_code},
        request=request,
    )
    return JSONResponse(
        status_code=exc.status_code,
        content=jsonable_encoder(content),
        headers=_response_headers(request, exc.headers),
    )


async def handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    """Return validation locations and messages without echoing raw input."""

    if not isinstance(exc, RequestValidationError):
        raise exc

    errors = [
        {
            "location": list(error.get("loc", ())),
            "message": error.get("msg", "Invalid value"),
            "type": error.get("type", "value_error"),
        }
        for error in exc.errors()
    ]
    content = _error_content(
        code="validation_error",
        message="Request validation failed",
        category=ErrorCategory.VALIDATION,
        details={"errors": errors},
        request=request,
    )
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder(content),
        headers=_response_headers(request),
    )


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Log unexpected failures and return a non-leaking generic response."""

    logger.exception(
        "application.unhandled_error",
        extra={
            "data": {
                "path": request.url.path,
                "error_type": type(exc).__name__,
                "request_id": _request_id(request),
            }
        },
    )
    content = _error_content(
        code="internal_error",
        message="Internal server error",
        category=ErrorCategory.INTERNAL,
        request=request,
    )
    return JSONResponse(
        status_code=500,
        content=jsonable_encoder(content),
        headers=_response_headers(request),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach the unified error envelope to a FastAPI application."""

    app.add_exception_handler(RepoPilotError, handle_repopilot_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_exception)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
