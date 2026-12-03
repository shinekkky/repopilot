"""Security-focused tests for secret handling at trust boundaries."""

from __future__ import annotations

import json

import pytest
from app.core.config import Settings
from app.core.exceptions import InvalidInputError
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.security


def test_nested_error_details_are_redacted() -> None:
    error = InvalidInputError(
        "rejected",
        details={
            "outer": {
                "api_key": "sk-live-secret",
                "safe": "visible",
            },
            "access_token": "token-value",
        },
    )

    serialized = json.dumps(error.to_dict())

    assert "sk-live-secret" not in serialized
    assert "token-value" not in serialized
    assert "visible" in serialized


def test_config_summary_never_exposes_api_key() -> None:
    secret = "sk-configuration-secret"
    settings = Settings(_env_file=None, llm_api_key=secret)

    serialized = json.dumps(settings.safe_summary())

    assert secret not in serialized
    assert settings.safe_summary()["llm_api_key_configured"] is True


def test_unexpected_error_response_does_not_expose_internal_message(app: FastAPI) -> None:
    @app.get("/api/v1/security/explode")
    def explode() -> None:
        raise ValueError("password=hunter2 internal detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/security/explode")

    assert response.status_code == 500
    assert "hunter2" not in response.text
    assert "internal detail" not in response.text
