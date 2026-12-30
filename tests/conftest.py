"""Shared test fixtures and deterministic environment isolation."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from app.core.config import Settings, clear_settings_cache
from app.core.database import DatabaseManager
from app.main import create_app
from app.repository.indexer import IndexingResult, RepositoryIndexer
from app.testing.executor import TestExecutionResult
from app.testing.models import CommandProfile
from fastapi import FastAPI
from fastapi.testclient import TestClient


class LocalSubprocessRunner:
    """Real subprocess test runner used ONLY in tests to exercise the parser and
    recovery loop against real pytest/unittest output.

    This is not the production sandbox executor: it runs the host interpreter
    directly. It exists so that parser and recovery tests use real execution
    results without a container runtime; the container path is unit-tested
    separately and is never claimed to be verified by these tests.
    """

    def run(self, profile: CommandProfile, workspace_dir: Path) -> TestExecutionResult:
        argv = [sys.executable, *profile.entrypoint[1:]]
        env = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
        }
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                timeout=120,
                cwd=str(workspace_dir),
                env=env,
                check=False,
            )
            return TestExecutionResult(
                exit_code=proc.returncode,
                stdout=proc.stdout.decode("utf-8", errors="replace"),
                stderr=proc.stderr.decode("utf-8", errors="replace"),
                stdout_truncated=False,
                stderr_truncated=False,
                timed_out=False,
                sandbox_metadata={"runtime": "host-subprocess-test"},
            )
        except subprocess.TimeoutExpired:
            return TestExecutionResult(
                exit_code=None,
                stdout="",
                stderr="",
                stdout_truncated=False,
                stderr_truncated=False,
                timed_out=True,
                sandbox_metadata={"runtime": "host-subprocess-test"},
            )


@pytest.fixture
def local_runner() -> LocalSubprocessRunner:
    """Return the real-subprocess test runner (host execution, tests only)."""

    return LocalSubprocessRunner()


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
