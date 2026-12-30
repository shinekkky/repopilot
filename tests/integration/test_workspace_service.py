"""Integration tests for workspace isolation against a real filesystem and SQLite."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from app.core.config import Settings
from app.core.exceptions import WorkspaceFileError, WorkspaceLimitError, WorkspacePathError
from app.main import create_app
from app.repository.indexer import RepositoryIndexer
from app.workspace.service import WorkspaceService
from fastapi import FastAPI

pytestmark = pytest.mark.integration

SOURCE = '"""Orders."""\n\n\ndef total(amount: int) -> int:\n    return max(amount, 0)\n'


@pytest.fixture
def application(test_settings: Settings) -> Iterator[FastAPI]:
    app = create_app(test_settings)
    app.state.db.initialize()
    try:
        yield app
    finally:
        app.state.db.dispose()


@pytest.fixture
def indexed(application: FastAPI, make_repo: object) -> tuple[str, Path]:
    root = make_repo(
        {"orders.py": SOURCE, "README.md": "# Orders\n", "nested/util.py": "x = 1\n"},
        name="workspace_repo",
    )
    result = RepositoryIndexer(application.state.db).index_repository(str(root))
    return result.repository_id, root


def _create(application: FastAPI, repository_id: str) -> str:
    with application.state.db.session_scope() as session:
        service = WorkspaceService(session, application.state.db, application.state.settings)
        return service.create(repository_id).workspace_id


def _list_paths(application: FastAPI, workspace_id: str) -> set[str]:
    with application.state.db.session_scope() as session:
        service = WorkspaceService(session, application.state.db, application.state.settings)
        return {record.relative_path for record in service.list_files(workspace_id)}


def test_create_snapshots_indexed_files(indexed: tuple[str, Path], application: FastAPI) -> None:
    repository_id, _root = indexed

    workspace_id = _create(application, repository_id)
    paths = _list_paths(application, workspace_id)

    assert paths == {"orders.py", "README.md", "nested/util.py"}


def test_original_repository_is_not_modified(
    indexed: tuple[str, Path],
    application: FastAPI,
) -> None:
    repository_id, root = indexed
    original = (root / "orders.py").read_text(encoding="utf-8")

    workspace_id = _create(application, repository_id)

    # Mutate the snapshot copy directly and confirm the source is untouched.
    workspace_dir = application.state.settings.workspace_root / workspace_id
    (workspace_dir / "orders.py").write_text("CHANGED\n", encoding="utf-8")

    assert (root / "orders.py").read_text(encoding="utf-8") == original


def test_path_traversal_is_rejected(indexed: tuple[str, Path], application: FastAPI) -> None:
    repository_id, _root = indexed
    workspace_id = _create(application, repository_id)

    with application.state.db.session_scope() as session:
        service = WorkspaceService(session, application.state.db, application.state.settings)
        with pytest.raises(WorkspacePathError):
            service.read_file(workspace_id, "../orders.py")


def test_sensitive_file_is_rejected(indexed: tuple[str, Path], application: FastAPI) -> None:
    repository_id, _root = indexed
    workspace_id = _create(application, repository_id)

    with application.state.db.session_scope() as session:
        service = WorkspaceService(session, application.state.db, application.state.settings)
        with pytest.raises(WorkspaceFileError):
            service.read_file(workspace_id, ".env")


def test_binary_files_are_skipped_from_snapshot(
    application: FastAPI,
    make_repo: object,
) -> None:
    root = make_repo(
        {"text.py": "x = 1\n", "blob.bin": b"\x00\x01\x02\x03"},
        name="binary_repo",
    )
    repository_id = (
        RepositoryIndexer(application.state.db).index_repository(str(root)).repository_id
    )

    workspace_id = _create(application, repository_id)

    assert _list_paths(application, workspace_id) == {"text.py"}


def test_oversized_files_are_skipped(
    application: FastAPI,
    make_repo: object,
    test_settings: Settings,
) -> None:
    test_settings.workspace_max_file_bytes = 10
    root = make_repo(
        {"small.py": "x = 1\n", "large.py": "def big():\n    return " + "x" * 100},
        name="size_repo",
    )
    repository_id = (
        RepositoryIndexer(application.state.db).index_repository(str(root)).repository_id
    )

    workspace_id = _create(application, repository_id)

    assert _list_paths(application, workspace_id) == {"small.py"}


def test_symlink_escape_is_rejected(
    indexed: tuple[str, Path],
    application: FastAPI,
    tmp_path: Path,
) -> None:
    repository_id, _root = indexed
    workspace_id = _create(application, repository_id)
    workspace_dir = application.state.settings.workspace_root / workspace_id

    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    try:
        os.symlink(outside, workspace_dir / "link.py")
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic links are not available in this environment")

    with application.state.db.session_scope() as session:
        service = WorkspaceService(session, application.state.db, application.state.settings)
        with pytest.raises(WorkspacePathError):
            service.read_file(workspace_id, "link.py")


def test_delete_workspace_removes_directory(
    indexed: tuple[str, Path], application: FastAPI
) -> None:
    repository_id, _root = indexed
    workspace_id = _create(application, repository_id)
    workspace_dir = application.state.settings.workspace_root / workspace_id
    assert workspace_dir.is_dir()

    with application.state.db.session_scope() as session:
        WorkspaceService(session, application.state.db, application.state.settings).delete(
            workspace_id
        )

    assert not workspace_dir.exists()


def test_workspace_file_count_limit_is_enforced(
    application: FastAPI,
    make_repo: object,
    test_settings: Settings,
) -> None:
    test_settings.workspace_max_files = 1
    root = make_repo({"a.py": "a = 1\n", "b.py": "b = 2\n"}, name="count_repo")
    repository_id = (
        RepositoryIndexer(application.state.db).index_repository(str(root)).repository_id
    )

    with application.state.db.session_scope() as session:
        service = WorkspaceService(session, application.state.db, application.state.settings)
        with pytest.raises(WorkspaceLimitError):
            service.create(repository_id)
