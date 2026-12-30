"""Integration tests for the patch engine against a real filesystem and SQLite."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from app.core.config import Settings
from app.core.exceptions import (
    PatchApprovalRequiredError,
    PatchConflictError,
    PatchStateError,
    PatchValidationError,
    WorkspaceFileError,
)
from app.main import create_app
from app.patch.models import PatchChangeInput, PatchOperation, PatchRecord
from app.patch.service import PatchService
from app.repository.indexer import RepositoryIndexer
from app.workspace.service import WorkspaceService
from fastapi import FastAPI

pytestmark = pytest.mark.integration

SOURCE = "def total(amount: int) -> int:\n    return max(amount, 0)\n"


@pytest.fixture
def application(test_settings: Settings) -> Iterator[FastAPI]:
    app = create_app(test_settings)
    app.state.db.initialize()
    try:
        yield app
    finally:
        app.state.db.dispose()


@pytest.fixture
def indexed(application: FastAPI, make_repo: object) -> tuple[str, Path, str]:
    root = make_repo(
        {"orders.py": SOURCE, "README.md": "# Orders\n"},
        name="patch_repo",
    )
    result = RepositoryIndexer(application.state.db).index_repository(str(root))
    return result.repository_id, root, str(root / "orders.py")


def _workspace(application: FastAPI, repository_id: str) -> str:
    with application.state.db.session_scope() as session:
        service = WorkspaceService(session, application.state.db, application.state.settings)
        return service.create(repository_id).workspace_id


def _create_patch(application: FastAPI, workspace_id: str, changes: list[PatchChangeInput]) -> str:
    with application.state.db.session_scope() as session:
        service = PatchService(session, application.state.db, application.state.settings)
        return service.create(workspace_id, "test patch", changes).patch_id


def _get(application: FastAPI, patch_id: str) -> PatchRecord:
    with application.state.db.session_scope() as session:
        service = PatchService(session, application.state.db, application.state.settings)
        return service.get(patch_id)


def _approve(application: FastAPI, patch_id: str) -> None:
    with application.state.db.session_scope() as session:
        PatchService(session, application.state.db, application.state.settings).approve(patch_id)


def _apply(application: FastAPI, patch_id: str) -> PatchRecord:
    with application.state.db.session_scope() as session:
        return PatchService(session, application.state.db, application.state.settings).apply(
            patch_id
        )


def _rollback(application: FastAPI, patch_id: str) -> PatchRecord:
    with application.state.db.session_scope() as session:
        return PatchService(session, application.state.db, application.state.settings).rollback(
            patch_id
        )


def _read_ws(application: FastAPI, workspace_id: str, path: str) -> str:
    return (application.state.settings.workspace_root / workspace_id / path).read_text(
        encoding="utf-8"
    )


def _modify(path: str, content: str) -> PatchChangeInput:
    return PatchChangeInput(operation=PatchOperation.MODIFY, path=path, content=content)


def test_create_patch_records_diff_and_hashes(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)

    with application.state.db.session_scope() as session:
        service = PatchService(session, application.state.db, application.state.settings)
        preview = service.create(
            workspace_id,
            "increase clamp",
            [_modify("orders.py", SOURCE.replace("max(amount, 0)", "max(amount, 10)"))],
        )

    assert preview.status == "pending_approval"
    assert "--- a/orders.py" in preview.diff
    assert "+++ b/orders.py" in preview.diff
    change = preview.changes[0]
    assert change.operation == "modify"
    assert change.before_hash is not None
    assert change.after_hash is not None
    assert change.before_hash != change.after_hash


def test_apply_requires_approval(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    patch_id = _create_patch(application, workspace_id, [_modify("orders.py", "x = 1\n")])

    with pytest.raises(PatchApprovalRequiredError):
        _apply(application, patch_id)


def test_apply_and_rollback_roundtrip(indexed: tuple, application: FastAPI) -> None:
    repository_id, root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    patch_id = _create_patch(application, workspace_id, [_modify("orders.py", "x = 42\n")])

    _approve(application, patch_id)
    applied = _apply(application, patch_id)

    assert applied.status == "applied"
    assert _read_ws(application, workspace_id, "orders.py") == "x = 42\n"
    # The original repository is never modified.
    assert (root / "orders.py").read_text(encoding="utf-8") == SOURCE

    rolled_back = _rollback(application, patch_id)
    assert rolled_back.status == "rolled_back"
    assert _read_ws(application, workspace_id, "orders.py") == SOURCE


def test_double_apply_is_rejected(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    patch_id = _create_patch(application, workspace_id, [_modify("orders.py", "x = 1\n")])

    _approve(application, patch_id)
    _apply(application, patch_id)

    with pytest.raises(PatchStateError):
        _apply(application, patch_id)


def test_double_rollback_is_rejected(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    patch_id = _create_patch(application, workspace_id, [_modify("orders.py", "x = 1\n")])

    _approve(application, patch_id)
    _apply(application, patch_id)
    _rollback(application, patch_id)

    with pytest.raises(PatchStateError):
        _rollback(application, patch_id)


def test_hash_conflict_on_apply(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    patch_id = _create_patch(application, workspace_id, [_modify("orders.py", "x = 1\n")])

    # The workspace file changes after the patch recorded its before hash.
    (application.state.settings.workspace_root / workspace_id / "orders.py").write_text(
        "changed elsewhere\n", encoding="utf-8"
    )
    _approve(application, patch_id)

    with pytest.raises(PatchConflictError):
        _apply(application, patch_id)


def test_rollback_conflict_when_modified_after_apply(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    patch_id = _create_patch(application, workspace_id, [_modify("orders.py", "x = 1\n")])

    _approve(application, patch_id)
    _apply(application, patch_id)
    (application.state.settings.workspace_root / workspace_id / "orders.py").write_text(
        "edited after apply\n", encoding="utf-8"
    )

    with pytest.raises(PatchConflictError):
        _rollback(application, patch_id)


def test_create_and_delete_roundtrip(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    patch_id = _create_patch(
        application,
        workspace_id,
        [
            PatchChangeInput(
                operation=PatchOperation.CREATE, path="new_file.py", content="new = 1\n"
            ),
            PatchChangeInput(operation=PatchOperation.DELETE, path="README.md"),
        ],
    )

    _approve(application, patch_id)
    _apply(application, patch_id)

    workspace_dir = application.state.settings.workspace_root / workspace_id
    assert (workspace_dir / "new_file.py").exists()
    assert not (workspace_dir / "README.md").exists()

    _rollback(application, patch_id)
    assert not (workspace_dir / "new_file.py").exists()
    assert (workspace_dir / "README.md").exists()


def test_multi_file_patch(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    patch_id = _create_patch(
        application,
        workspace_id,
        [
            _modify("orders.py", "a = 1\n"),
            _modify("README.md", "# Changed\n"),
        ],
    )

    _approve(application, patch_id)
    result = _apply(application, patch_id)

    assert result.status == "applied"
    assert result.change_count == 2
    assert _read_ws(application, workspace_id, "orders.py") == "a = 1\n"
    assert _read_ws(application, workspace_id, "README.md") == "# Changed\n"


def test_empty_patch_is_rejected(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)

    with application.state.db.session_scope() as session:
        service = PatchService(session, application.state.db, application.state.settings)
        with pytest.raises(PatchValidationError):
            service.create(workspace_id, "empty", [])


def test_sensitive_path_is_rejected(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)

    with application.state.db.session_scope() as session:
        service = PatchService(session, application.state.db, application.state.settings)
        with pytest.raises(WorkspaceFileError):
            service.create(
                workspace_id,
                "secret",
                [PatchChangeInput(operation=PatchOperation.CREATE, path=".env", content="KEY=x")],
            )


def test_duplicate_paths_are_rejected(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)

    with application.state.db.session_scope() as session:
        service = PatchService(session, application.state.db, application.state.settings)
        with pytest.raises(PatchValidationError):
            service.create(
                workspace_id,
                "dup",
                [_modify("orders.py", "a = 1\n"), _modify("orders.py", "b = 2\n")],
            )


def test_partial_apply_failure_is_compensated(indexed: tuple, application: FastAPI) -> None:
    repository_id, _root, _src = indexed
    workspace_id = _workspace(application, repository_id)
    original = _read_ws(application, workspace_id, "orders.py")

    # The CREATE targets a path under an existing regular file, so the apply
    # fails midway after the MODIFY has already written. Compensation must
    # restore the modified file and mark the patch FAILED.
    patch_id = _create_patch(
        application,
        workspace_id,
        [
            _modify("orders.py", "x = 999\n"),
            PatchChangeInput(
                operation=PatchOperation.CREATE, path="orders.py/sub.py", content="y = 1\n"
            ),
        ],
    )
    _approve(application, patch_id)

    result = _apply(application, patch_id)

    assert result.status == "failed"
    assert _read_ws(application, workspace_id, "orders.py") == original
    assert not (
        application.state.settings.workspace_root / workspace_id / "orders.py" / "sub.py"
    ).exists()
