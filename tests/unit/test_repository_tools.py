"""Unit tests for the built-in repository tools' contracts and projection."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from app.core.exceptions import ToolValidationError
from app.tools.base import ToolPermission
from app.tools.policy import ToolPolicy
from app.tools.repository.build_context import BuildContextArgs, BuildContextTool
from app.tools.repository.get_dependencies import GetDependenciesArgs, GetDependenciesTool
from app.tools.repository.repository_summary import RepositorySummaryArgs, RepositorySummaryTool
from app.tools.repository.search_symbols import SearchSymbolsArgs, SearchSymbolsTool
from pydantic import ValidationError

pytestmark = pytest.mark.unit


class FakeDumpable:
    """Minimal object exposing a Pydantic-like ``model_dump``."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.calls: list[str] = []

    def model_dump(self, *, mode: str = "python") -> dict[str, Any]:
        self.calls.append(mode)
        return self._payload


def _fake_symbol(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "symbol_id": "sym-1",
        "file_path": "app/main.py",
        "symbol_name": "create_app",
        "symbol_type": "function",
        "qualified_name": "app.main.create_app",
        "start_line": 24,
        "end_line": 67,
        "signature": "def create_app()",
        "docstring": None,
        "parent_symbol": None,
        "language": "python",
        "is_async": False,
        "return_annotation": None,
        "parameters": [],
        "decorators": [],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class StubService:
    """Recording service double with configurable results."""

    def __init__(self) -> None:
        self.summary_result: dict[str, Any] = {"repository_id": "repo-1", "file_count": 3}
        self.symbols_result: tuple[list[Any], int] = ([_fake_symbol()], 1)
        self.dependency_result = FakeDumpable({"repository_id": "repo-1", "nodes": ()})
        self.context_result = FakeDumpable({"repository_id": "repo-1", "task": "find it"})
        self.calls: dict[str, list[Any]] = {}

    def summary(self, repository_id: str) -> dict[str, Any]:
        self.calls.setdefault("summary", []).append(repository_id)
        return self.summary_result

    def list_symbols(self, repository_id: str, **kwargs: object) -> tuple[list[Any], int]:
        self.calls.setdefault("list_symbols", []).append((repository_id, kwargs))
        return self.symbols_result

    def dependency_graph(self, repository_id: str, **kwargs: object) -> FakeDumpable:
        self.calls.setdefault("dependency_graph", []).append((repository_id, kwargs))
        return self.dependency_result

    def build_context(self, repository_id: str, **kwargs: object) -> FakeDumpable:
        self.calls.setdefault("build_context", []).append((repository_id, kwargs))
        return self.context_result


def test_all_repository_tools_are_read_only() -> None:
    for tool in (
        RepositorySummaryTool(),
        SearchSymbolsTool(),
        GetDependenciesTool(),
        BuildContextTool(),
    ):
        assert tool.permission is ToolPermission.READ
        ToolPolicy().authorize(tool)


def test_repository_summary_delegates_to_service() -> None:
    service = StubService()
    args = RepositorySummaryArgs(repository_id="repo-1")

    payload = RepositorySummaryTool().run(args, service)  # type: ignore[arg-type]

    assert payload == service.summary_result
    assert service.calls["summary"] == ["repo-1"]


@pytest.mark.parametrize("tool_cls", [RepositorySummaryArgs, SearchSymbolsArgs])
def test_repository_id_is_required_and_non_blank(tool_cls: type) -> None:
    with pytest.raises(ValidationError):
        tool_cls(repository_id="   ")


def test_search_symbols_projects_symbols_and_passes_filters() -> None:
    service = StubService()
    service.symbols_result = ([_fake_symbol(symbol_name="calculate")], 1)
    args = SearchSymbolsArgs(repository_id="repo-1", name="calc", limit=5)

    payload = SearchSymbolsTool().run(args, service)  # type: ignore[arg-type]

    assert payload["repository_id"] == "repo-1"
    assert payload["total"] == 1
    symbol = payload["symbols"][0]
    assert symbol["symbol_name"] == "calculate"
    assert symbol["qualified_name"] == "app.main.create_app"
    assert symbol["file_path"] == "app/main.py"
    assert "source_code" not in symbol
    assert service.calls["list_symbols"] == [
        ("repo-1", {"name": "calc", "file_path": None, "symbol_type": None, "limit": 5})
    ]


def test_search_symbols_optional_filters_are_stripped() -> None:
    args = SearchSymbolsArgs(repository_id="repo-1", name="   ", file_path=" ")

    assert args.name is None
    assert args.file_path is None


def test_get_dependencies_delegates_and_dumps() -> None:
    service = StubService()
    args = GetDependenciesArgs(repository_id="repo-1", module="app.main", depth=2)

    payload = GetDependenciesTool().run(args, service)  # type: ignore[arg-type]

    assert payload == {"repository_id": "repo-1", "nodes": ()}
    assert service.dependency_result.calls == ["json"]
    assert service.calls["dependency_graph"] == [
        ("repo-1", {"module": "app.main", "file_path": None, "depth": 2, "direction": "out"})
    ]


def test_build_context_delegates_and_dumps() -> None:
    service = StubService()
    args = BuildContextArgs(repository_id="repo-1", task="find it", token_budget=4000, limit=5)

    payload = BuildContextTool().run(args, service)  # type: ignore[arg-type]

    assert payload == {"repository_id": "repo-1", "task": "find it"}
    assert service.context_result.calls == ["json"]
    assert service.calls["build_context"] == [
        ("repo-1", {"task": "find it", "token_budget": 4000, "limit": 5})
    ]


def test_build_context_rejects_blank_task() -> None:
    with pytest.raises(ValidationError):
        BuildContextArgs(repository_id="repo-1", task="   ")


def test_tool_validation_wraps_pydantic_errors() -> None:
    with pytest.raises(ToolValidationError) as exc_info:
        RepositorySummaryTool().validate({"repository_id": "   "})

    assert exc_info.value.code == "tool_validation_error"
    assert exc_info.value.details["tool_name"] == "repository_summary"
