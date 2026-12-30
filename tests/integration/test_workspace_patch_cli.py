"""Real CLI execution tests for the workspace and patch commands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.cli import cli
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.patch.models import PatchChangeInput, PatchOperation
from app.patch.service import PatchService
from typer.testing import CliRunner

pytestmark = pytest.mark.integration

SOURCE = "def total(amount: int) -> int:\n    return max(amount, 0)\n"


@pytest.fixture
def cli_ws_repository(
    make_repo: object,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, str, Path]:
    monkeypatch.setattr("app.cli.get_settings", lambda: test_settings)
    root = make_repo({"orders.py": SOURCE}, name="cli_ws_repo")

    scan = CliRunner().invoke(cli, ["repo", "scan", str(root)])
    assert scan.exit_code == 0, scan.stdout
    repository_id = json.loads(scan.stdout)["repository_id"]

    create = CliRunner().invoke(cli, ["workspace", "create", "--repository-id", repository_id])
    assert create.exit_code == 0, create.stdout
    workspace_id = json.loads(create.stdout)["workspace_id"]

    # The CLI has no patch-create command; the agent creates proposals. Here the
    # test creates one directly so the CLI approval/apply/rollback flow can run.
    database = DatabaseManager(test_settings)
    database.initialize()
    try:
        with database.session_scope() as session:
            patch_id = (
                PatchService(session, database, test_settings)
                .create(
                    workspace_id,
                    "cli patch",
                    [
                        PatchChangeInput(
                            operation=PatchOperation.MODIFY, path="orders.py", content="x = 42\n"
                        )
                    ],
                )
                .patch_id
            )
    finally:
        database.dispose()

    return workspace_id, patch_id, root


def test_cli_workspace_and_patch_flow(
    cli_ws_repository: tuple[str, str, Path],
    test_settings: Settings,
) -> None:
    workspace_id, patch_id, root = cli_ws_repository

    inspect = CliRunner().invoke(cli, ["workspace", "inspect", "--workspace-id", workspace_id])
    assert inspect.exit_code == 0, inspect.stdout
    assert json.loads(inspect.stdout)["workspace_id"] == workspace_id

    files = CliRunner().invoke(cli, ["workspace", "files", "--workspace-id", workspace_id])
    assert files.exit_code == 0, files.stdout
    assert json.loads(files.stdout)["total"] == 1

    preview = CliRunner().invoke(cli, ["patch", "preview", "--patch-id", patch_id])
    assert preview.exit_code == 0, preview.stdout
    assert "--- a/orders.py" in json.loads(preview.stdout)["diff"]

    validate = CliRunner().invoke(cli, ["patch", "validate", "--patch-id", patch_id])
    assert validate.exit_code == 0
    assert json.loads(validate.stdout)["valid"] is True

    approve = CliRunner().invoke(cli, ["patch", "approve", "--patch-id", patch_id])
    assert approve.exit_code == 0, approve.stdout
    assert json.loads(approve.stdout)["status"] == "approved"

    applied = CliRunner().invoke(cli, ["patch", "apply", "--patch-id", patch_id])
    assert applied.exit_code == 0, applied.stdout
    assert json.loads(applied.stdout)["status"] == "applied"

    workspace_dir = test_settings.workspace_root / workspace_id
    assert (workspace_dir / "orders.py").read_text(encoding="utf-8") == "x = 42\n"
    # The original repository was never modified.
    assert (root / "orders.py").read_text(encoding="utf-8") == SOURCE

    rolled_back = CliRunner().invoke(cli, ["patch", "rollback", "--patch-id", patch_id])
    assert rolled_back.exit_code == 0, rolled_back.stdout
    assert json.loads(rolled_back.stdout)["status"] == "rolled_back"
    assert (workspace_dir / "orders.py").read_text(encoding="utf-8") == SOURCE


def test_cli_apply_before_approval_fails(
    cli_ws_repository: tuple[str, str, Path],
) -> None:
    _workspace_id, patch_id, _root = cli_ws_repository

    result = CliRunner().invoke(cli, ["patch", "apply", "--patch-id", patch_id])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["error"]["code"] == "patch_approval_required"


def test_workspace_help_lists_commands() -> None:
    result = CliRunner().invoke(cli, ["workspace", "--help"])

    assert result.exit_code == 0
    assert "create" in result.stdout
    assert "inspect" in result.stdout
    assert "files" in result.stdout
