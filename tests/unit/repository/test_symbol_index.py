"""Symbol index and FTS fallback tests."""

from __future__ import annotations

import pytest
from app.core.database import DatabaseManager
from app.repository.indexer.symbol_index import SymbolIndex
from sqlalchemy import text

pytestmark = pytest.mark.integration

SOURCE = '''"""Order module."""

def calculate_amount(value: int) -> int:
    """Calculate an order amount."""
    return max(value, 0)

class OrderService:
    def calculate(self) -> int:
        return calculate_amount(1)
'''


@pytest.fixture
def indexed_repository(
    make_repo: object, index_repo: object, repository_database: DatabaseManager
) -> str:
    root = make_repo(
        {"orders.py": SOURCE, "app.js": "export const calculate = () => 1;\n"}, name="indexed"
    )
    return index_repo(root).repository_id


def test_get_by_symbol_id(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        index = SymbolIndex(session, indexed_repository)
        symbols = index.find_by_name("calculate", exact=False)
        symbol = index.get_by_symbol_id(symbols[0].symbol_id)

    assert symbol is not None
    assert symbol.symbol_id == symbols[0].symbol_id


def test_find_by_name_exact_and_contains(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        index = SymbolIndex(session, indexed_repository)
        exact = index.find_by_name("calculate", exact=True)
        contains = index.find_by_name("amount", exact=False)

    assert [symbol.qualified_name for symbol in exact] == ["orders.OrderService.calculate"]
    assert {symbol.qualified_name for symbol in contains} == {"orders.calculate_amount"}


def test_find_by_name_filters_type(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        index = SymbolIndex(session, indexed_repository)
        methods = index.find_by_name("calculate", symbol_type="method", exact=True)

    assert [symbol.qualified_name for symbol in methods] == ["orders.OrderService.calculate"]


def test_find_by_qualified_name(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        symbols = SymbolIndex(session, indexed_repository).find_by_qualified_name(
            "orders.calculate_amount"
        )

    assert len(symbols) == 1


def test_list_by_file_and_type(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        index = SymbolIndex(session, indexed_repository)
        by_file = index.list_by_file("orders.py")
        classes = index.list_by_type("class")

    assert by_file[0].qualified_name == "orders"
    assert [symbol.qualified_name for symbol in classes] == ["orders.OrderService"]


def test_symbol_at_line_returns_most_specific_symbol(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        index = SymbolIndex(session, indexed_repository)
        method = index.symbol_at_line("orders.py", 9)
        module = index.symbol_at_line("orders.py", 1)

    assert method is not None
    assert method.qualified_name == "orders.OrderService.calculate"
    assert module is not None
    assert module.qualified_name == "orders"


def test_search_uses_fts_and_explains_candidate(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        hits = SymbolIndex(session, indexed_repository).search("calculate amount")

    assert hits
    assert hits[0].symbol.qualified_name == "orders.calculate_amount"
    assert hits[0].fts_rank is not None


def test_search_falls_back_when_fts_table_is_missing(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.engine.begin() as connection:
        connection.execute(text("DROP TABLE symbol_fts"))

    with repository_database.session_scope() as session:
        hits = SymbolIndex(session, indexed_repository).search("calculate amount")

    assert hits
    assert hits[0].fts_rank is None


def test_search_with_no_identifier_tokens_returns_empty(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        assert SymbolIndex(session, indexed_repository).search("!!!") == []


def test_limit_is_respected(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        symbols = SymbolIndex(session, indexed_repository).list_by_file("orders.py", limit=1)

    assert len(symbols) == 1


def test_missing_symbol_returns_none(
    indexed_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with repository_database.session_scope() as session:
        assert SymbolIndex(session, indexed_repository).get_by_symbol_id("missing") is None
