"""Integration tests for application factory isolation and metadata."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from app.api.dependencies import get_tool_registry
from app.core.config import Settings
from app.core.exceptions import ConfigurationError, ToolRegistrationError
from app.main import create_app
from app.tools.base import BaseTool
from app.tools.registry import ToolRegistry
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService

pytestmark = pytest.mark.integration


class FactoryProbeArgs(BaseModel):
    """Argument model for the application-factory probe tool."""

    query: str = Field(min_length=1, description="Probe query")


class FactoryProbeTool(BaseTool):
    """Minimal tool used to verify registry injection into the app factory."""

    name = "factory_probe"
    description = "Application factory probe tool."
    args_model = FactoryProbeArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise NotImplementedError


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


# ---------------------------------------------------------------------------
# Tool registry application lifecycle
# ---------------------------------------------------------------------------


def test_app_has_a_frozen_default_tool_registry(tmp_path: Path) -> None:
    application = create_app(_settings(tmp_path, "registry-default"))

    registry = application.state.tool_registry

    assert isinstance(registry, ToolRegistry)
    assert registry.is_frozen is True
    assert [tool.name for tool in registry.list_tools()] == [
        "build_context",
        "get_dependencies",
        "repository_summary",
        "search_code",
        "search_symbols",
    ]
    assert [schema["function"]["name"] for schema in registry.export_tool_schemas()] == [
        "build_context",
        "get_dependencies",
        "repository_summary",
        "search_code",
        "search_symbols",
    ]


def test_each_app_instance_gets_its_own_default_registry(tmp_path: Path) -> None:
    first_app = create_app(_settings(tmp_path, "registry-first"))
    second_app = create_app(_settings(tmp_path, "registry-second"))

    assert isinstance(first_app.state.tool_registry, ToolRegistry)
    assert first_app.state.tool_registry is not second_app.state.tool_registry


def test_injected_registry_is_used_and_frozen_by_the_app(tmp_path: Path) -> None:
    injected = ToolRegistry()
    injected.register(FactoryProbeTool())

    application = create_app(_settings(tmp_path, "registry-injected"), registry=injected)

    assert application.state.tool_registry is injected
    assert application.state.tool_registry.is_frozen is True
    assert application.state.tool_registry.has_tool("factory_probe") is True
    assert application.state.tool_registry.get("factory_probe").name == "factory_probe"


def test_injected_registry_cannot_register_after_app_creation(tmp_path: Path) -> None:
    injected = ToolRegistry()
    create_app(_settings(tmp_path, "registry-locked"), registry=injected)

    assert injected.is_frozen is True
    with pytest.raises(ToolRegistrationError):
        injected.register(FactoryProbeTool())


def test_already_frozen_injected_registry_is_used_as_is(tmp_path: Path) -> None:
    injected = ToolRegistry()
    injected.freeze()

    application = create_app(_settings(tmp_path, "registry-frozen"), registry=injected)

    assert application.state.tool_registry is injected
    assert application.state.tool_registry.is_frozen is True


def test_default_registry_path_keeps_existing_api_working(tmp_path: Path) -> None:
    application = create_app(_settings(tmp_path, "registry-api"))

    with TestClient(application) as client:
        live = client.get("/api/v1/health/live")
        ready = client.get("/api/v1/health/ready")
        repository = client.get("/api/v1/repositories/missing")

    assert live.status_code == 200
    assert ready.status_code == 200
    assert repository.status_code == 404
    assert repository.json()["error"]["code"] == "repository_not_found"
    assert application.state.tool_registry.is_frozen is True


def test_client_fixture_app_uses_a_frozen_registry(client: TestClient) -> None:
    registry = client.app.state.tool_registry  # type: ignore[attr-defined]

    assert isinstance(registry, ToolRegistry)
    assert registry.is_frozen is True


def test_get_tool_registry_dependency_returns_app_registry(tmp_path: Path) -> None:
    application = create_app(_settings(tmp_path, "registry-dep"))
    request = Request({"type": "http", "app": application})

    assert get_tool_registry(request) is application.state.tool_registry


def test_get_tool_registry_dependency_requires_initialized_state() -> None:
    request = Request({"type": "http", "app": FastAPI()})

    with pytest.raises(ConfigurationError, match="tool registry"):
        get_tool_registry(request)


def test_get_tool_registry_dependency_rejects_wrong_state_type(tmp_path: Path) -> None:
    application = create_app(_settings(tmp_path, "registry-dep-wrong"))
    application.state.tool_registry = "not-a-registry"
    request = Request({"type": "http", "app": application})

    with pytest.raises(ConfigurationError, match="tool registry"):
        get_tool_registry(request)
