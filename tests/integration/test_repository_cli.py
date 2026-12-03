"""Real CLI execution tests for repository commands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.cli import cli
from app.core.config import Settings
from typer.testing import CliRunner

pytestmark = pytest.mark.integration


@pytest.fixture
def cli_repository(
    make_repo: object,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, Path]:
    monkeypatch.setattr("app.cli.get_settings", lambda: test_settings)
    root = make_repo(
        {
            "service.py": (
                '"""Service module."""\n'
                "\n"
                "def calculate_amount(amount: int) -> int:\n"
                '    """Return a non-negative amount."""\n'
                "    return max(amount, 0)\n"
            ),
            "README.md": "# Service\n",
        },
        name="cli_repo",
    )
    result = CliRunner().invoke(cli, ["repo", "scan", str(root)])
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    return payload["repository_id"], root


def test_cli_scan_reports_index_summary(
    make_repo: object,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.cli.get_settings", lambda: test_settings)
    root = make_repo({"app.py": "x = 1\n"}, name="cli_scan")

    result = CliRunner().invoke(cli, ["repo", "scan", str(root)])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["files_scanned"] == 1
    assert payload["symbols_indexed"] == 1
    assert payload["repository_id"]


def test_cli_symbols(cli_repository: tuple[str, Path]) -> None:
    repository_id, _root = cli_repository

    result = CliRunner().invoke(cli, ["repo", "symbols", repository_id, "--name", "calculate"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["total"] == 1
    assert payload["symbols"][0]["qualified_name"] == "service.calculate_amount"


def test_cli_search(cli_repository: tuple[str, Path]) -> None:
    repository_id, _root = cli_repository

    result = CliRunner().invoke(cli, ["repo", "search", repository_id, "calculate amount"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["results"]
    assert payload["semantic_status"]["available"] is False


def test_cli_dependencies(cli_repository: tuple[str, Path]) -> None:
    repository_id, _root = cli_repository

    result = CliRunner().invoke(
        cli,
        ["repo", "dependencies", repository_id, "--module", "service", "--depth", "1"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert any(node["id"] == "service" for node in payload["nodes"])


def test_cli_summary(cli_repository: tuple[str, Path]) -> None:
    repository_id, _root = cli_repository

    result = CliRunner().invoke(cli, ["repo", "summary", repository_id])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["file_count"] == 2
    assert payload["languages"]["python"] == 1


def test_cli_missing_repository_returns_error(
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.cli.get_settings", lambda: test_settings)

    result = CliRunner().invoke(cli, ["repo", "summary", "missing"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["error"]["code"] == "repository_not_found"


def test_cli_rejects_invalid_dependency_direction(
    cli_repository: tuple[str, Path],
) -> None:
    repository_id, _root = cli_repository

    result = CliRunner().invoke(
        cli,
        ["repo", "dependencies", repository_id, "--direction", "sideways"],
    )

    assert result.exit_code != 0
    assert "direction must be" in result.stdout or "direction must be" in result.stderr


def test_repo_help_lists_commands() -> None:
    result = CliRunner().invoke(cli, ["repo", "--help"])

    assert result.exit_code == 0
    for command in ["scan", "symbols", "search", "dependencies", "summary"]:
        assert command in result.stdout
