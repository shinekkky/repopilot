"""Integration tests for application factory isolation and metadata."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.core.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def _settings(tmp_path: Path, name: str) -> Settings:
    return Settings(
        _env_file=None,
        environment="testing",
        log_level="WARNING",
        log_format="text",
        database_url=f"sqlite:///{(tmp_path / f'{name}.db').as_posix()}",
        workspace_root=tmp_path / f"{name}-workspaces",
    )


def test_each_app_instance_gets_its_own_database(tmp_path: Path) -> None:
    first_settings = _settings(tmp_path, "first")
    second_settings = _settings(tmp_path, "second")

    first_app = create_app(first_settings)
    second_app = create_app(second_settings)

    assert first_app.state.db is not second_app.state.db
    with TestClient(first_app) as first_client, TestClient(second_app) as second_client:
        assert first_client.get("/api/v1/health/ready").status_code == 200
        assert second_client.get("/api/v1/health/ready").status_code == 200

    assert first_settings.database_path is not None
    assert second_settings.database_path is not None
    assert first_settings.database_path.is_file()
    assert second_settings.database_path.is_file()
    assert first_settings.database_path != second_settings.database_path


def test_app_metadata_comes_from_settings(tmp_path: Path) -> None:
    settings = _settings(tmp_path, "metadata").model_copy(
        update={"app_name": "Custom RepoPilot", "api_prefix": "/custom/v1"}
    )
    application = create_app(settings)

    with TestClient(application) as client:
        response = client.get("/custom/v1/health/live")

    assert response.status_code == 200
    assert response.json()["app"] == "Custom RepoPilot"
    assert application.title == "Custom RepoPilot"
    assert application.version == "0.1.0"
