"""Integration tests for the unified API error envelope."""

from __future__ import annotations

import pytest
from app.core.config import Settings
from app.core.constants import REQUEST_ID_HEADER
from app.core.exceptions import InvalidInputError
from app.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def test_unknown_route_uses_error_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "http_404"
    assert error["message"] == "Not Found"
    assert error["category"] == "request"
    assert error["details"] == {"status_code": 404}
    assert error["request_id"] == response.headers[REQUEST_ID_HEADER]


def test_validation_error_omits_raw_input(test_settings: Settings) -> None:
    application = create_app(test_settings)

    @application.get("/api/v1/dev/typed")
    def typed_endpoint(count: int) -> dict[str, int]:
        return {"count": count}

    with TestClient(application) as client:
        response = client.get("/api/v1/dev/typed", params={"count": "not-an-integer"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["category"] == "validation"
    assert error["details"]["errors"][0]["location"] == ["query", "count"]
    assert "input" not in error["details"]["errors"][0]
    assert "not-an-integer" not in response.text
    assert error["request_id"] == response.headers[REQUEST_ID_HEADER]


def test_expected_application_error_is_rendered_and_redacted(test_settings: Settings) -> None:
    application = create_app(test_settings)

    @application.get("/api/v1/dev/application-error")
    def application_error() -> None:
        raise InvalidInputError(
            "Invalid task",
            details={"field": "instruction", "password": "do-not-leak"},
        )

    with TestClient(application) as client:
        response = client.get("/api/v1/dev/application-error")

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_input"
    assert error["details"]["field"] == "instruction"
    assert error["details"]["password"] == "[REDACTED]"
    assert "do-not-leak" not in response.text
    assert error["request_id"] == response.headers[REQUEST_ID_HEADER]


def test_unexpected_error_returns_generic_500_without_leaking_details(
    test_settings: Settings,
) -> None:
    application = create_app(test_settings)

    @application.get("/api/v1/dev/unexpected-error")
    def unexpected_error() -> None:
        raise RuntimeError("sk-super-secret-internal-detail")

    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/dev/unexpected-error")

    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "internal_error"
    assert error["message"] == "Internal server error"
    assert error["details"] == {}
    assert "sk-super-secret" not in response.text
    assert error["request_id"] == response.headers[REQUEST_ID_HEADER]


def test_error_response_includes_client_request_id(test_settings: Settings) -> None:
    application = create_app(test_settings)

    @application.get("/api/v1/dev/not-found")
    def not_found() -> None:
        raise InvalidInputError("missing", code="missing_resource")

    with TestClient(application) as client:
        response = client.get(
            "/api/v1/dev/not-found",
            headers={REQUEST_ID_HEADER: "traceable-request"},
        )

    assert response.headers[REQUEST_ID_HEADER] == "traceable-request"
    assert response.json()["error"]["request_id"] == "traceable-request"


def test_app_factory_exposes_typed_state(test_settings: Settings) -> None:
    application: FastAPI = create_app(test_settings)

    assert application.state.settings is test_settings
    assert application.state.db is not None
