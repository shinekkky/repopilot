"""Incremental repository indexing tests with real SQLite and files."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.core.database import DatabaseManager
from app.repository.indexer import RepositoryIndexer
from app.repository.indexer.symbol_index import SymbolIndex
from app.repository.models import ImportRecord, Repository, RepositoryFile, Symbol
from app.repository.scanner import ScanOptions
from sqlalchemy import func, select

pytestmark = pytest.mark.integration


def _repo_files() -> dict[str, str | bytes]:
    return {
        "pkg/__init__.py": '"""Package."""\nfrom .service import OrderService\n',
        "pkg/service.py": (
            '"""Order service."""\n'
            "import json\n\n"
            "class OrderService:\n"
            "    def calculate(self, amount: float) -> float:\n"
            '        """Calculate amount."""\n'
            "        return amount if amount > 0 else 0.0\n"
        ),
        "tests/test_service.py": "def test_placeholder() -> None:\n    assert True\n",
        "README.md": "# Orders\n",
        "app.js": "export function calculate() { return 1; }\n",
        ".env": "SECRET=value\n",
    }


def test_index_persists_repository_files_symbols_and_imports(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo(_repo_files())

    result = index_repo(root)

    assert result.index_version == 1
    assert result.files_scanned == 5
    assert result.symbols_indexed >= 4
    assert result.imports_indexed == 2
    assert result.parse_errors == 0
    assert result.fts_available is True

    with repository_database.session_scope() as session:
        repository = session.get(Repository, result.repository_id)
        assert repository is not None
        assert repository.display_name == "sample_repo"
        assert repository.file_count == 5
        assert repository.symbol_count >= 4
        assert repository.error_count == 0
        assert session.scalar(select(func.count(RepositoryFile.id))) == 5
        assert session.scalar(select(func.count(Symbol.id))) >= 4
        assert session.scalar(select(func.count(ImportRecord.id))) == 2


def test_index_is_incremental_and_does_not_duplicate_symbols(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo(_repo_files())
    first = index_repo(root)
    second = index_repo(root)

    assert first.repository_id == second.repository_id
    assert second.index_version == 2
    assert second.changed_files == 0
    assert second.unchanged_files == first.files_scanned
    assert second.symbols_indexed == 0
    assert second.imports_indexed == 0

    with repository_database.session_scope() as session:
        assert session.scalar(select(func.count(Symbol.id))) == first.symbols_indexed


def test_changed_file_is_reparsed(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo(_repo_files())
    first = index_repo(root)
    (root / "pkg/service.py").write_text(
        '"""Order service."""\n\n'
        "class OrderService:\n"
        "    def refund(self, amount: float) -> float:\n"
        "        return amount\n",
        encoding="utf-8",
    )

    second = index_repo(root)

    assert second.changed_files == 1
    assert second.unchanged_files == first.files_scanned - 1
    with repository_database.session_scope() as session:
        names = set(session.scalars(select(Symbol.symbol_name)))
    assert "refund" in names
    assert "calculate" not in names


def test_deleted_file_cleans_symbols_and_imports(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo(_repo_files())
    index_repo(root)
    (root / "pkg/service.py").unlink()

    result = index_repo(root)

    assert result.removed_files == 1
    with repository_database.session_scope() as session:
        assert (
            session.scalar(
                select(func.count(Symbol.id)).where(Symbol.file_path == "pkg/service.py")
            )
            == 0
        )
        assert (
            session.scalar(
                select(func.count(ImportRecord.id)).where(ImportRecord.module_name == "json")
            )
            == 0
        )


def test_parse_error_is_recorded_without_failing_scan(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo({"broken.py": "def broken(:\n    pass\n", "ok.py": "x = 1\n"})

    result = index_repo(root)

    assert result.parse_errors == 1
    assert any(warning.code == "parse_error" for warning in result.warnings)
    with repository_database.session_scope() as session:
        broken = session.scalar(
            select(RepositoryFile).where(RepositoryFile.relative_path == "broken.py")
        )
        assert broken is not None
        assert broken.parse_status == "error"
        assert broken.parse_error_message
        repository = session.get(Repository, result.repository_id)
        assert repository is not None
        assert repository.error_count == 1


def test_non_python_files_are_searchable_but_not_parsed(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo({"app.js": "export function calculate() { return 1; }\n"})

    result = index_repo(root)

    assert result.symbols_indexed == 0
    with repository_database.session_scope() as session:
        file_record = session.scalar(select(RepositoryFile))
        assert file_record is not None
        assert file_record.parse_status == "not_supported"
        assert file_record.language == "javascript"
        assert "calculate" in (file_record.content or "")


def test_binary_and_oversized_files_are_not_parsed(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo({"blob.py": b"abc\x00def", "large.py": "x" * 200})

    result = index_repo(root, options=ScanOptions(max_file_bytes=50))

    assert result.files_scanned == 2
    with repository_database.session_scope() as session:
        statuses = {
            file.relative_path: (file.scan_status, file.parse_status)
            for file in session.scalars(select(RepositoryFile))
        }
    assert statuses["blob.py"] == ("binary", "not_applicable")
    assert statuses["large.py"] == ("skipped_too_large", "not_applicable")


def test_sensitive_files_are_not_persisted(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo({".env": "SECRET=value\n", "app.py": "x = 1\n"})

    index_repo(root)

    with repository_database.session_scope() as session:
        paths = set(session.scalars(select(RepositoryFile.relative_path)))
    assert paths == {"app.py"}


def test_fts_index_contains_symbol_rows(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo(_repo_files())
    result = index_repo(root)

    with repository_database.engine.connect() as connection:
        count = connection.exec_driver_sql(
            "SELECT COUNT(*) FROM symbol_fts WHERE repository_id = ?",
            (result.repository_id,),
        ).scalar_one()

    assert count == result.symbols_indexed
    assert SymbolIndex.rebuild_fts(repository_database.engine, result.repository_id) is True


def test_repository_root_must_exist(repository_database: DatabaseManager, tmp_path: Path) -> None:
    with pytest.raises(Exception, match="does not exist"):
        RepositoryIndexer(repository_database).index_repository(str(tmp_path / "missing"))


def test_index_records_source_ranges(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
) -> None:
    root = make_repo(_repo_files())
    index_repo(root)

    with repository_database.session_scope() as session:
        method = session.scalar(select(Symbol).where(Symbol.symbol_name == "calculate"))
        assert method is not None
        assert method.start_line == 5
        assert method.end_line == 7
        assert "def calculate" in method.signature
        assert method.docstring == "Calculate amount."
