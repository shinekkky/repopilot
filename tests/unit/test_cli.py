"""Unit tests for the CLI entry points."""

from __future__ import annotations

from typing import Any

import pytest
from app.cli import cli
from app.core.config import Settings
from typer.testing import CliRunner

pytestmark = pytest.mark.unit


def test_version_command() -> None:
    result = CliRunner().invoke(cli, ["version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "RepoPilot 0.1.0"


def test_config_command_never_prints_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-cli-super-secret"
    settings = Settings(_env_file=None, llm_api_key=secret)
    monkeypatch.setattr("app.cli.get_settings", lambda: settings)

    result = CliRunner().invoke(cli, ["config"])

    assert result.exit_code == 0
    assert secret not in result.stdout
    assert '"llm_api_key_configured": true' in result.stdout


def test_serve_passes_overrides_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    settings = Settings(_env_file=None, api_host="127.0.0.1", api_port=8000)

    def fake_run(*args: Any, **kwargs: Any) -> None:
        calls.append((args, kwargs))

    monkeypatch.setattr("app.cli.get_settings", lambda: settings)
    monkeypatch.setattr("app.cli.uvicorn.run", fake_run)

    result = CliRunner().invoke(cli, ["serve", "--host", "0.0.0.0", "--port", "9001"])

    assert result.exit_code == 0
    assert calls
    _args, kwargs = calls[0]
    assert kwargs["host"] == "0.0.0.0"
    assert kwargs["port"] == 9001
    assert kwargs["reload"] is False
    assert kwargs["log_config"] is None
