"""Integration tests for health endpoints and request context."""

from __future__ import annotations

from datetime import datetime

import pytest
from app.core.config import Settings
from app.core.constants import REQUEST_ID_HEADER
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def test_liveness_returns_process_health(client: TestClient) -> None:
    response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "RepoPilot"
    assert body["version"] == "0.1.0"
    assert body["environment"] == "testing"
    assert body["checks"] == {"process": "ok"}
    datetime.fromisoformat(body["timestamp"])
    assert response.headers[REQUEST_ID_HEADER]


def test_readiness_performs_real_database_check(
    client: TestClient,
    test_settings: Settings,
) -> None:
    response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "ok"}
    assert test_settings.database_path is not None
    assert test_settings.database_path.is_file()


def test_valid_incoming_request_id_is_preserved(client: TestClient) -> None:
    response = client.get(
        "/api/v1/health/live",
        headers={REQUEST_ID_HEADER: "client-request_123"},
    )

    assert response.headers[REQUEST_ID_HEADER] == "client-request_123"


def test_invalid_request_id_is_replaced(client: TestClient) -> None:
    response = client.get(
        "/api/v1/health/live",
        headers={REQUEST_ID_HEADER: "bad id with spaces!"},
    )

    request_id = response.headers[REQUEST_ID_HEADER]
    assert request_id != "bad id with spaces!"
    assert len(request_id) == 32
    assert request_id.isalnum()


def test_readiness_returns_structured_503_when_database_is_unhealthy(
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app.state.db, "check", lambda: False)

    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "service_unavailable"
    assert error["category"] == "dependency"
    assert error["retryable"] is True
    assert response.headers[REQUEST_ID_HEADER] == error["request_id"]


def test_openapi_documents_health_routes(client: TestClient) -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/health/live" in paths
    assert "/api/v1/health/ready" in paths
