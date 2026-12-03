"""Unit tests for typed process configuration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.core.config import Settings
from app.core.constants import PROJECT_ROOT, Environment, LogFormat, SandboxMode
from pydantic import ValidationError

pytestmark = pytest.mark.unit


def test_defaults_are_local_and_safe() -> None:
    settings = Settings(_env_file=None)

    assert settings.environment is Environment.DEVELOPMENT
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8000
    assert settings.api_prefix == "/api/v1"
    assert settings.log_format is LogFormat.JSON
    assert settings.sandbox_mode is SandboxMode.SUBPROCESS
    assert settings.sandbox_network_enabled is False
    assert settings.llm_api_key is None
    assert settings.llm_enabled is False
    assert settings.database_path == PROJECT_ROOT / "data" / "repopilot.db"
    assert settings.workspace_root == PROJECT_ROOT / "data" / "workspaces"


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOPILOT_API_PORT", "9123")
    monkeypatch.setenv("REPOPILOT_LOG_LEVEL", "debug")
    monkeypatch.setenv("REPOPILOT_ENVIRONMENT", "testing")

    settings = Settings(_env_file=None)

    assert settings.api_port == 9123
    assert settings.log_level == "DEBUG"
    assert settings.environment is Environment.TESTING


def test_api_prefix_trailing_slash_is_normalized() -> None:
    settings = Settings(_env_file=None, api_prefix="/api/v1/")

    assert settings.api_prefix == "/api/v1"


@pytest.mark.parametrize("prefix", ["", "api/v1"])
def test_api_prefix_requires_leading_slash(prefix: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api_prefix=prefix)


def test_warn_log_level_is_normalized() -> None:
    assert Settings(_env_file=None, log_level="warn").log_level == "WARNING"


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="verbose")


def test_non_sqlite_database_is_rejected() -> None:
    with pytest.raises(ValidationError, match="Only SQLite"):
        Settings(_env_file=None, database_url="postgresql://user:secret@localhost/db")


def test_relative_sqlite_path_is_resolved_from_project_root() -> None:
    settings = Settings(_env_file=None, database_url="sqlite:///relative/test.db")

    assert settings.database_path == (PROJECT_ROOT / "relative" / "test.db").resolve()
    assert settings.database_path is not None
    assert settings.database_path.is_absolute()


def test_relative_workspace_is_resolved_from_project_root() -> None:
    settings = Settings(_env_file=None, workspace_root="custom-workspaces")

    assert settings.workspace_root == (PROJECT_ROOT / "custom-workspaces").resolve()


def test_agent_step_limit_is_bounded() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, agent_max_steps=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, agent_max_steps=201)


def test_invalid_llm_base_url_is_rejected() -> None:
    with pytest.raises(ValidationError, match="absolute HTTP"):
        Settings(_env_file=None, llm_base_url="api.example.com")


def test_api_key_is_secret_and_redacted_from_summary() -> None:
    secret = "sk-test-super-secret-value"
    settings = Settings(_env_file=None, llm_api_key=secret)

    assert settings.llm_enabled is True
    assert secret not in repr(settings)
    assert secret not in json.dumps(settings.safe_summary(), default=str)
    assert settings.safe_summary()["llm_api_key_configured"] is True


def test_empty_api_key_is_treated_as_unconfigured() -> None:
    settings = Settings(_env_file=None, llm_api_key="   ")

    assert settings.llm_api_key is None
    assert settings.llm_enabled is False


def test_runtime_directories_are_created(tmp_path: Path) -> None:
    database_path = tmp_path / "nested" / "db" / "repopilot.db"
    workspace = tmp_path / "nested" / "workspaces"
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{database_path.as_posix()}",
        workspace_root=workspace,
    )

    settings.ensure_runtime_directories()

    assert database_path.parent.is_dir()
    assert workspace.is_dir()
