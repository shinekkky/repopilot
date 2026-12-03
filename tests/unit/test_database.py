"""Unit tests for the SQLAlchemy database foundation."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.core.config import Settings
from app.core.database import DatabaseManager
from sqlalchemy import text

pytestmark = pytest.mark.unit


def test_initialize_creates_database_and_workspace(test_settings: Settings) -> None:
    database = DatabaseManager(test_settings)

    database.initialize()

    assert test_settings.database_path is not None
    assert test_settings.database_path.is_file()
    assert test_settings.workspace_root.is_dir()
    assert database.check() is True
    database.dispose()


def test_sqlite_foreign_keys_are_enabled(test_settings: Settings) -> None:
    database = DatabaseManager(test_settings)
    database.initialize()

    with database.engine.connect() as connection:
        foreign_keys = connection.execute(text("PRAGMA foreign_keys")).scalar_one()

    assert foreign_keys == 1
    database.dispose()


def test_session_scope_commits_successful_transaction(test_settings: Settings) -> None:
    database = DatabaseManager(test_settings)
    database.initialize()

    with database.session_scope() as session:
        session.execute(text("CREATE TABLE transaction_probe (value INTEGER NOT NULL)"))
        session.execute(text("INSERT INTO transaction_probe (value) VALUES (7)"))

    with database.engine.connect() as connection:
        value = connection.execute(text("SELECT value FROM transaction_probe")).scalar_one()

    assert value == 7
    database.dispose()


def test_session_scope_rolls_back_failed_transaction(test_settings: Settings) -> None:
    database = DatabaseManager(test_settings)
    database.initialize()
    with database.engine.begin() as connection:
        connection.execute(text("CREATE TABLE rollback_probe (value INTEGER)"))

    with pytest.raises(RuntimeError, match="force rollback"), database.session_scope() as session:
        session.execute(text("INSERT INTO rollback_probe (value) VALUES (1)"))
        raise RuntimeError("force rollback")

    with database.engine.connect() as connection:
        rows = connection.execute(text("SELECT COUNT(*) FROM rollback_probe")).scalar_one()

    assert rows == 0
    database.dispose()


def test_in_memory_database_has_no_file_path(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        database_url="sqlite:///:memory:",
        workspace_root=tmp_path / "in-memory-workspaces",
    )
    database = DatabaseManager(settings)

    database.initialize()

    assert settings.database_path is None
    assert database.check() is True
    database.dispose()
