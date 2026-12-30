"""Integration tests for the built-in repository tools against real SQLite."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from app.core.config import Settings
from app.main import create_app
from app.repository.indexer import RepositoryIndexer
from app.tools.executor import ToolExecutor
from fastapi import FastAPI

pytestmark = pytest.mark.integration


SOURCE = (
    '"""Order calculations."""\n'
    "\n"
    "from decimal import Decimal\n"
    "\n"
    "def calculate_total(amount: Decimal) -> Decimal:\n"
    '    """Calculate the order total."""\n'
    "    return max(amount, Decimal('0'))\n"
    "\n"
    "class OrderService:\n"
    "    def calculate(self, amount: Decimal) -> Decimal:\n"
    "        return calculate_total(amount)\n"
)


@pytest.fixture
def application(test_settings: Settings) -> Iterator[FastAPI]:
    app = create_app(test_settings)
    app.state.db.initialize()
    try:
        yield app
    finally:
        app.state.db.dispose()


@pytest.fixture
def indexed_tools(application: FastAPI, make_repo: object) -> tuple[str, ToolExecutor]:
    root = make_repo(
        {"orders.py": SOURCE, "README.md": "# Orders\n"},
        name="repo_tools_repo",
    )
    indexed = RepositoryIndexer(application.state.db).index_repository(str(root))
    executor = ToolExecutor(
        registry=application.state.tool_registry,
        database=application.state.db,
        settings=application.state.settings,
    )
    return indexed.repository_id, executor


def test_repository_summary_tool(indexed_tools: tuple[str, ToolExecutor]) -> None:
    repository_id, executor = indexed_tools

    result = executor.execute("repository_summary", {"repository_id": repository_id})

    assert result.success is True
    assert result.data is not None
    assert result.data["repository_id"] == repository_id
    assert result.data["file_count"] == 2
    assert result.data["symbol_count"] >= 3
    assert result.data["languages"]["python"] == 1
    json.dumps(result.model_dump(mode="json"))


def test_search_symbols_tool(indexed_tools: tuple[str, ToolExecutor]) -> None:
    repository_id, executor = indexed_tools

    result = executor.execute(
        "search_symbols",
        {"repository_id": repository_id, "name": "calculate", "limit": 20},
    )

    assert result.success is True
    assert result.data is not None
    assert result.data["total"] >= 2
    assert any(item["symbol_name"] == "calculate_total" for item in result.data["symbols"])
    symbol = result.data["symbols"][0]
    assert "source_code" not in symbol
    assert symbol["file_path"] == "orders.py"
    json.dumps(result.model_dump(mode="json"))


def test_get_dependencies_tool(indexed_tools: tuple[str, ToolExecutor]) -> None:
    repository_id, executor = indexed_tools

    result = executor.execute(
        "get_dependencies",
        {"repository_id": repository_id, "module": "orders", "depth": 1},
    )

    assert result.success is True
    assert result.data is not None
    assert any(node["id"] == "orders" for node in result.data["nodes"])
    json.dumps(result.model_dump(mode="json"))


def test_build_context_tool(indexed_tools: tuple[str, ToolExecutor]) -> None:
    repository_id, executor = indexed_tools

    result = executor.execute(
        "build_context",
        {"repository_id": repository_id, "task": "calculate order total", "limit": 5},
    )

    assert result.success is True
    assert result.data is not None
    assert result.data["repository_id"] == repository_id
    assert result.data["repository_summary"]["file_count"] == 2
    assert result.data["semantic_status"]["available"] is False
    json.dumps(result.model_dump(mode="json"))


def test_search_code_tool_still_works(indexed_tools: tuple[str, ToolExecutor]) -> None:
    repository_id, executor = indexed_tools

    result = executor.execute(
        "search_code",
        {"repository_id": repository_id, "query": "calculate_total", "limit": 5},
    )

    assert result.success is True
    assert result.data is not None
    assert result.data["total"] >= 1


def test_unknown_repository_maps_to_tool_execution_error(
    indexed_tools: tuple[str, ToolExecutor],
) -> None:
    _repository_id, executor = indexed_tools

    result = executor.execute("repository_summary", {"repository_id": "missing"})

    assert result.success is False
    assert result.error is not None
    assert result.error.details["error_code"] == "repository_not_found"
