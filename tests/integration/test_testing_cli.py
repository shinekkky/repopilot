"""Real CLI execution tests for the testing commands."""

from __future__ import annotations

import json

import pytest
from app.cli import cli
from app.core.config import Settings
from typer.testing import CliRunner

pytestmark = pytest.mark.integration


@pytest.fixture
def cli_testing_workspace(
    make_repo: object,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, str]:
    monkeypatch.setattr("app.cli.get_settings", lambda: test_settings)
    root = make_repo(
        {"tests/test_x.py": "def test_x():\n    assert True\n"}, name="cli_testing_repo"
    )

    scan = CliRunner().invoke(cli, ["repo", "scan", str(root)])
    assert scan.exit_code == 0, scan.stdout
    repository_id = json.loads(scan.stdout)["repository_id"]

    create = CliRunner().invoke(cli, ["workspace", "create", "--repository-id", repository_id])
    assert create.exit_code == 0, create.stdout
    workspace_id = json.loads(create.stdout)["workspace_id"]

    return workspace_id, repository_id


def test_cli_testing_discover(cli_testing_workspace: tuple[str, str]) -> None:
    workspace_id, _repo = cli_testing_workspace

    result = CliRunner().invoke(cli, ["testing", "discover", "--workspace-id", workspace_id])

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["framework"] == "pytest"
    assert "tests/test_x.py" in payload["test_files"]


def test_cli_testing_run_reports_sandbox_unavailable(
    cli_testing_workspace: tuple[str, str],
) -> None:
    workspace_id, _repo = cli_testing_workspace

    result = CliRunner().invoke(
        cli,
        [
            "testing",
            "run",
            "--workspace-id",
            workspace_id,
            "--framework",
            "pytest",
            "--target",
            "tests/",
        ],
    )

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "sandbox_unavailable"
    assert payload["error"]

    run_id = payload["run_id"]
    status = CliRunner().invoke(cli, ["testing", "status", "--run-id", run_id])
    assert status.exit_code == 0
    assert json.loads(status.stdout)["status"] == "sandbox_unavailable"

    logs = CliRunner().invoke(cli, ["testing", "logs", "--run-id", run_id])
    assert logs.exit_code == 0

    analyze = CliRunner().invoke(cli, ["testing", "analyze", "--run-id", run_id])
    assert analyze.exit_code == 0


def test_testing_help_lists_commands() -> None:
    result = CliRunner().invoke(cli, ["testing", "--help"])

    assert result.exit_code == 0
    assert "discover" in result.stdout
    assert "run" in result.stdout
    assert "status" in result.stdout
    assert "logs" in result.stdout
    assert "analyze" in result.stdout
