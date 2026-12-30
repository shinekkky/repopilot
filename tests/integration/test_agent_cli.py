"""Real CLI execution tests for the agent run command."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.cli import cli
from app.core.config import Settings
from typer.testing import CliRunner

pytestmark = pytest.mark.integration


@pytest.fixture
def cli_agent_repository(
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
            )
        },
        name="cli_agent_repo",
    )
    scan = CliRunner().invoke(cli, ["repo", "scan", str(root)])
    assert scan.exit_code == 0, scan.stdout
    return json.loads(scan.stdout)["repository_id"], root


def test_cli_agent_run_executes_repository_tools(
    cli_agent_repository: tuple[str, Path],
) -> None:
    repository_id, _root = cli_agent_repository

    result = CliRunner().invoke(
        cli,
        ["agent", "run", "--repository-id", repository_id, "--task", "analyze calculate_amount"],
    )

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["task_id"]
    assert payload["status"] == "completed"
    assert payload["final_answer"]
    assert payload["tool_calls"] >= 1
    assert payload["iterations"] >= payload["tool_calls"]
    assert payload["duration_ms"] >= 0
    assert payload["termination_reason"] == "final_answer"
    assert payload["error"] is None
    assert any(item["tool_name"] == "search_code" for item in payload["tool_call_summary"])


def test_cli_agent_run_missing_repository_reports_honest_tool_failures(
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.cli.get_settings", lambda: test_settings)

    result = CliRunner().invoke(
        cli,
        ["agent", "run", "--repository-id", "missing", "--task", "analyze"],
    )

    # The agent loop still finalizes, but every tool failure is recorded
    # honestly instead of being masked as success.
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "completed"
    assert payload["tool_calls"] >= 1
    assert all(not item["success"] for item in payload["tool_call_summary"])


def test_agent_help_lists_run() -> None:
    result = CliRunner().invoke(cli, ["agent", "--help"])

    assert result.exit_code == 0
    assert "run" in result.stdout
