"""Unit tests for the application error hierarchy."""

from __future__ import annotations

import pytest
from app.core.constants import ErrorCategory
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    InvalidInputError,
    LLMServiceError,
    NotFoundError,
    PatchConflictError,
    PermissionDeniedError,
    RepoPilotError,
    SandboxViolationError,
    ServiceUnavailableError,
    ToolTimeoutError,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("error_type", "http_status", "code", "category"),
    [
        (InvalidInputError, 400, "invalid_input", ErrorCategory.VALIDATION),
        (AuthenticationError, 401, "authentication_error", ErrorCategory.AUTHENTICATION),
        (PermissionDeniedError, 403, "permission_denied", ErrorCategory.PERMISSION),
        (NotFoundError, 404, "not_found", ErrorCategory.NOT_FOUND),
        (ConflictError, 409, "conflict", ErrorCategory.CONFLICT),
        (SandboxViolationError, 403, "sandbox_violation", ErrorCategory.SANDBOX),
        (LLMServiceError, 502, "llm_service_error", ErrorCategory.LLM),
        (ServiceUnavailableError, 503, "service_unavailable", ErrorCategory.DEPENDENCY),
    ],
)
def test_error_subclasses_expose_stable_metadata(
    error_type: type[RepoPilotError],
    http_status: int,
    code: str,
    category: ErrorCategory,
) -> None:
    error = error_type("failure")

    assert error.http_status == http_status
    assert error.code == code
    assert error.category is category
    assert error.to_dict()["code"] == code


def test_custom_code_details_and_retryability_override_defaults() -> None:
    error = RepoPilotError(
        "custom failure",
        code="custom_code",
        details={"field": "value"},
        retryable=True,
    )

    payload = error.to_dict(request_id="req-1")

    assert payload["code"] == "custom_code"
    assert payload["details"] == {"field": "value"}
    assert payload["retryable"] is True
    assert payload["request_id"] == "req-1"


def test_retryable_subclasses_are_marked() -> None:
    assert ToolTimeoutError("slow").retryable is True
    assert PatchConflictError("stale").retryable is True
    assert LLMServiceError("upstream").retryable is True
    assert NotFoundError("missing").retryable is False


def test_string_representation_contains_code_and_message() -> None:
    assert str(InvalidInputError("bad input")) == "[invalid_input] bad input"


def test_default_details_are_not_shared_between_instances() -> None:
    first = RepoPilotError("first")
    second = RepoPilotError("second")

    first.details["leak"] = True

    assert second.details == {}
