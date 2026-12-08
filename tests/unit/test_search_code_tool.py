"""Unit tests for the built-in search_code tool contract and projection."""

from __future__ import annotations

import json

import pytest
from app.core.exceptions import ToolValidationError
from app.repository.retrieval.models import SearchResponse, SearchResult, SemanticStatus
from app.tools.base import ToolPermission
from app.tools.policy import ToolPolicy
from app.tools.repository.search_code import SearchCodeArgs, SearchCodeTool
from app.tools.result import ToolResult
from pydantic import ValidationError

pytestmark = pytest.mark.unit


SEMANTIC_STATUS = SemanticStatus(
    available=False,
    reason="No embedding provider is configured; keyword retrieval remains active",
)


def _result(**overrides: object) -> SearchResult:
    values: dict[str, object] = {
        "file_path": "app/main.py",
        "symbol_id": "symbol-1",
        "symbol_name": "create_app",
        "symbol_type": "function",
        "qualified_name": "app.main.create_app",
        "signature": "def create_app(settings=None, registry=None) -> FastAPI",
        "start_line": 24,
        "end_line": 67,
        "score": 0.5,
        "match_reason": "symbol name partially matches query",
        "snippet": "def create_app(settings=None, registry=None): ...",
    }
    values.update(overrides)
    return SearchResult(**values)  # type: ignore[arg-type]


def _response(
    results: tuple[SearchResult, ...] = (),
    *,
    query: str = "create_app",
) -> SearchResponse:
    return SearchResponse(
        repository_id="repo-1",
        query=query,
        results=results,
        total=len(results),
        retrieval_mode="keyword_only",
        semantic_status=SEMANTIC_STATUS,
    )


class StubSearchService:
    """Minimal service double that records calls and returns a real DTO."""

    def __init__(
        self,
        response: SearchResponse | None = None,
        error: Exception | None = None,
    ) -> None:
        self._response = response
        self._error = error
        self.calls: list[tuple[str, str, int | None]] = []

    def search(
        self,
        repository_id: str,
        query: str,
        *,
        limit: int | None = None,
    ) -> SearchResponse:
        self.calls.append((repository_id, query, limit))
        if self._error is not None:
            raise self._error
        assert self._response is not None
        return self._response


# ---------------------------------------------------------------------------
# Argument contract
# ---------------------------------------------------------------------------


def test_arguments_apply_defaults() -> None:
    args = SearchCodeArgs(repository_id="repo-1", query="create_app")

    assert args.repository_id == "repo-1"
    assert args.query == "create_app"
    assert args.limit == 10


def test_arguments_strip_surrounding_whitespace() -> None:
    args = SearchCodeArgs(repository_id="  repo-1  ", query="  create_app  ")

    assert args.repository_id == "repo-1"
    assert args.query == "create_app"


def test_repository_id_is_required() -> None:
    with pytest.raises(ValidationError):
        SearchCodeArgs(query="create_app")  # type: ignore[call-arg]


@pytest.mark.parametrize("repository_id", ["", "   ", "x" * 65])
def test_repository_id_has_bounded_non_blank_value(repository_id: str) -> None:
    with pytest.raises(ValidationError):
        SearchCodeArgs(repository_id=repository_id, query="create_app")


@pytest.mark.parametrize("query", ["", "   ", "x" * 501])
def test_query_has_bounded_non_blank_value(query: str) -> None:
    with pytest.raises(ValidationError):
        SearchCodeArgs(repository_id="repo-1", query=query)


@pytest.mark.parametrize("limit", [0, 51, -1])
def test_limit_is_bounded(limit: int) -> None:
    with pytest.raises(ValidationError):
        SearchCodeArgs(repository_id="repo-1", query="create_app", limit=limit)


@pytest.mark.parametrize(
    "payload",
    [
        {"repository_id": 1, "query": "create_app"},
        {"repository_id": "repo-1", "query": 2},
        {"repository_id": "repo-1", "query": "create_app", "limit": "10"},
        {"repository_id": "repo-1", "query": "create_app", "limit": True},
    ],
)
def test_wrong_argument_types_are_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SearchCodeArgs(**payload)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "payload",
    [
        {"repository_id": "repo-1", "query": "create_app", "file_path": "app/main.py"},
        {"repository_id": "repo-1", "query": "create_app", "language": "python"},
    ],
)
def test_unsupported_filters_are_rejected(payload: dict[str, object]) -> None:
    """file_path/language are not part of the current retrieval service."""

    with pytest.raises(ValidationError):
        SearchCodeArgs(**payload)  # type: ignore[arg-type]


def test_base_tool_validation_wraps_pydantic_errors() -> None:
    with pytest.raises(ToolValidationError) as exc_info:
        SearchCodeTool().validate({"repository_id": "repo-1", "query": "   "})

    assert exc_info.value.code == "tool_validation_error"
    assert exc_info.value.details["tool_name"] == "search_code"
    locations = [error["location"] for error in exc_info.value.details["errors"]]
    assert ["query"] in locations


def test_base_tool_validation_rejects_non_mapping_input() -> None:
    with pytest.raises(ToolValidationError, match="must be a mapping"):
        SearchCodeTool().validate(["repo-1", "create_app"])  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Tool metadata, policy, and schema
# ---------------------------------------------------------------------------


def test_tool_metadata_matches_the_allowlist_contract() -> None:
    assert SearchCodeTool.name == "search_code"
    assert SearchCodeTool.permission is ToolPermission.READ
    assert SearchCodeTool.args_model is SearchCodeArgs
    assert SearchCodeTool.description


def test_policy_authorizes_search_code() -> None:
    ToolPolicy().authorize(SearchCodeTool())


def test_json_schema_documents_supported_arguments() -> None:
    schema = SearchCodeTool.json_schema()
    function = schema["function"]
    assert isinstance(function, dict)

    assert function["name"] == "search_code"
    parameters = function["parameters"]
    assert isinstance(parameters, dict)
    assert parameters["required"] == ["repository_id", "query"]
    properties = parameters["properties"]
    assert isinstance(properties, dict)
    assert set(properties) == {"repository_id", "query", "limit"}
    limit = properties["limit"]
    assert isinstance(limit, dict)
    assert limit["minimum"] == 1
    assert limit["maximum"] == 50
    assert limit["default"] == 10


# ---------------------------------------------------------------------------
# Execution and projection
# ---------------------------------------------------------------------------


def test_run_delegates_to_service_and_projects_results() -> None:
    service = StubSearchService(_response((_result(),)))
    args = SearchCodeArgs(repository_id="repo-1", query="create_app", limit=5)

    payload = SearchCodeTool().run(args, service)  # type: ignore[arg-type]

    assert service.calls == [("repo-1", "create_app", 5)]
    assert isinstance(payload, dict)
    assert payload["repository_id"] == "repo-1"
    assert payload["query"] == "create_app"
    assert payload["total"] == 1
    assert payload["retrieval_mode"] == "keyword_only"
    assert payload["semantic_status"]["available"] is False
    result = payload["results"][0]
    assert result == {
        "file_path": "app/main.py",
        "symbol_id": "symbol-1",
        "symbol_name": "create_app",
        "symbol_type": "function",
        "qualified_name": "app.main.create_app",
        "signature": "def create_app(settings=None, registry=None) -> FastAPI",
        "start_line": 24,
        "end_line": 67,
        "score": 0.5,
        "match_reason": "symbol name partially matches query",
        "snippet": "def create_app(settings=None, registry=None): ...",
    }


def test_run_returns_an_empty_result_set() -> None:
    payload = SearchCodeTool().run(
        SearchCodeArgs(repository_id="repo-1", query="missing"),
        StubSearchService(_response()),  # type: ignore[arg-type]
    )

    assert isinstance(payload, dict)
    assert payload["total"] == 0
    assert payload["results"] == []


def test_run_preserves_service_result_order() -> None:
    first = _result(file_path="a.py", symbol_id="a")
    second = _result(file_path="b.py", symbol_id="b")
    payload = SearchCodeTool().run(
        SearchCodeArgs(repository_id="repo-1", query="create_app"),
        StubSearchService(_response((first, second))),  # type: ignore[arg-type]
    )

    assert isinstance(payload, dict)
    assert [item["file_path"] for item in payload["results"]] == ["a.py", "b.py"]


def test_run_preserves_file_level_results_without_a_symbol_id() -> None:
    file_result = _result(
        file_path="README.md",
        symbol_id=None,
        symbol_name="README.md",
        symbol_type="file",
        qualified_name="README.md",
        signature="file README.md",
        start_line=1,
        end_line=1,
    )
    payload = SearchCodeTool().run(
        SearchCodeArgs(repository_id="repo-1", query="readme"),
        StubSearchService(_response((file_result,))),  # type: ignore[arg-type]
    )

    assert isinstance(payload, dict)
    assert payload["results"][0]["symbol_id"] is None
    assert payload["results"][0]["symbol_type"] == "file"


def test_run_propagates_service_exceptions() -> None:
    service = StubSearchService(error=RuntimeError("service failed"))

    with pytest.raises(RuntimeError, match="service failed"):
        SearchCodeTool().run(
            SearchCodeArgs(repository_id="repo-1", query="create_app"),
            service,  # type: ignore[arg-type]
        )


def test_payload_is_json_serializable_and_contains_only_plain_data() -> None:
    payload = SearchCodeTool().run(
        SearchCodeArgs(repository_id="repo-1", query="create_app"),
        StubSearchService(_response((_result(),))),  # type: ignore[arg-type]
    )

    serialized = json.dumps(payload, ensure_ascii=False)
    assert "app/main.py" in serialized
    assert "Session" not in serialized
    assert "RepositoryService" not in serialized


def test_payload_builds_a_valid_tool_result() -> None:
    payload = SearchCodeTool().run(
        SearchCodeArgs(repository_id="repo-1", query="create_app"),
        StubSearchService(_response((_result(),))),  # type: ignore[arg-type]
    )

    result = ToolResult(
        tool_name="search_code",
        success=True,
        data=payload,
        execution_time_ms=1.0,
    )
    dumped = result.model_dump(mode="json")

    assert dumped["success"] is True
    assert dumped["data"]["results"][0]["file_path"] == "app/main.py"
    json.dumps(dumped)
