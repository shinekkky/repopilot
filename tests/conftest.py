"""Shared test fixtures and deterministic environment isolation."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from app.core.config import Settings, clear_settings_cache
from app.core.database import DatabaseManager
from app.main import create_app
from app.repository.indexer import IndexingResult, RepositoryIndexer
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def isolate_repopilot_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Prevent developer shell configuration from changing test outcomes."""

    for key in list(os.environ):
        if key.upper().startswith("REPOPILOT_"):
            monkeypatch.delenv(key)
    clear_settings_cache()
    yield
    clear_settings_cache()


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    database_path = tmp_path / "repopilot-test.db"
    return Settings(
        _env_file=None,
        environment="testing",
        debug=True,
        log_level="WARNING",
        log_format="text",
        database_url=f"sqlite:///{database_path.as_posix()}",
        workspace_root=tmp_path / "workspaces",
    )


@pytest.fixture
def app(test_settings: Settings) -> FastAPI:
    return create_app(test_settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def repository_database(test_settings: Settings) -> Iterator[DatabaseManager]:
    database = DatabaseManager(test_settings)
    database.initialize()
    try:
        yield database
    finally:
        database.dispose()


RepoFactory = Callable[[dict[str, str | bytes], str], Path]
IndexCallable = Callable[..., IndexingResult]


@pytest.fixture
def make_repo(tmp_path: Path) -> RepoFactory:
    """Create a real temporary repository from relative path/content mappings."""

    def _make(files: dict[str, str | bytes], name: str = "sample_repo") -> Path:
        root = tmp_path / name
        root.mkdir(parents=True, exist_ok=True)
        for relative_path, content in files.items():
            path = root / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8")
        return root

    return _make


@pytest.fixture
def index_repo(repository_database: DatabaseManager) -> IndexCallable:
    """Index a real temporary repository with the P1 indexer."""

    def _index(root: Path, **kwargs: object) -> IndexingResult:
        return RepositoryIndexer(repository_database).index_repository(str(root), **kwargs)

    return _index
