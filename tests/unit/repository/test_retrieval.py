"""Hybrid keyword retrieval and semantic degradation tests."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import InvalidInputError
from app.repository.retrieval import HybridSearch, SearchResponse
from app.services.repository_service import RepositoryService

pytestmark = pytest.mark.integration

ORDER_SOURCE = '''"""Order amount calculations."""

def calculate_amount(value: int) -> int:
    """Calculate a positive order amount."""
    return max(value, 0)

class OrderService:
    def total(self, value: int) -> int:
        return calculate_amount(value)
'''


@pytest.fixture
def retrieval_repository(
    make_repo: object,
    index_repo: object,
) -> str:
    root = make_repo(
        {
            "orders.py": ORDER_SOURCE,
            "support.js": "export function calculateFees(amount) { return amount + 1; }\n",
            "README.md": "# Billing documentation\n",
        },
        name="retrieval",
    )
    return index_repo(root).repository_id


def _search(
    query: str,
    *,
    repository_id: str,
    limit: int = 10,
    repository_database: DatabaseManager,
) -> SearchResponse:
    with repository_database.session_scope() as session:
        return HybridSearch(session, repository_id).search(query, limit=limit)


def test_exact_symbol_name_ranks_first(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "calculate_amount",
        repository_id=retrieval_repository,
        repository_database=repository_database,
    )

    assert response.results[0].qualified_name == "orders.calculate_amount"
    assert response.results[0].symbol_type == "function"
    assert "symbol name exactly matches query" in response.results[0].match_reason
    assert response.results[0].start_line == 3


def test_docstring_query_returns_explainable_result(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "positive order amount",
        repository_id=retrieval_repository,
        repository_database=repository_database,
    )

    assert response.results
    assert any("docstring" in result.match_reason for result in response.results)


def test_path_query_is_considered(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "orders.py",
        repository_id=retrieval_repository,
        repository_database=repository_database,
    )

    assert any(result.file_path == "orders.py" for result in response.results)
    assert any("file path" in result.match_reason for result in response.results)


def test_code_text_query_matches_source(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "max value",
        repository_id=retrieval_repository,
        repository_database=repository_database,
    )

    assert any("source code" in result.match_reason for result in response.results)


def test_non_python_text_file_returns_file_result(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "calculateFees",
        repository_id=retrieval_repository,
        repository_database=repository_database,
    )
    file_results = [result for result in response.results if result.symbol_type == "file"]

    assert file_results
    assert file_results[0].file_path == "support.js"
    assert file_results[0].symbol_id is None


def test_no_results_returns_empty_response(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "nonexistent_identifier",
        repository_id=retrieval_repository,
        repository_database=repository_database,
    )

    assert response.results == ()
    assert response.total == 0


def test_limit_is_applied(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "calculate",
        repository_id=retrieval_repository,
        repository_database=repository_database,
        limit=2,
    )

    assert len(response.results) <= 2


def test_redundant_module_results_are_suppressed(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "calculate amount",
        repository_id=retrieval_repository,
        repository_database=repository_database,
    )

    assert all(result.symbol_type != "module" for result in response.results)


def test_semantic_retrieval_reports_unavailable(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    response = _search(
        "order amount",
        repository_id=retrieval_repository,
        repository_database=repository_database,
    )

    assert response.retrieval_mode == "keyword_only"
    assert response.semantic_status.available is False
    assert response.semantic_status.provider is None
    assert "keyword retrieval remains active" in response.semantic_status.reason


def test_configured_provider_is_still_honestly_unavailable(
    retrieval_repository: str,
    repository_database: DatabaseManager,
) -> None:
    class FakeProvider:
        provider_name = "fake-provider"
        model_name = "fake-embedding-v1"
        dimension = 8

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            return [[0.0] * self.dimension for _ in texts]

    with repository_database.session_scope() as session:
        response = HybridSearch(
            session,
            retrieval_repository,
            embedding_provider=FakeProvider(),
        ).search("order amount")

    assert response.semantic_status.available is False
    assert response.semantic_status.provider == "fake-provider"
    assert response.semantic_status.model == "fake-embedding-v1"
    assert response.semantic_status.dimension == 8


def test_blank_query_is_rejected_by_service(
    retrieval_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    with repository_database.session_scope() as session:
        service = RepositoryService(session, repository_database, test_settings)
        with pytest.raises(InvalidInputError, match="must not be empty"):
            service.search(retrieval_repository, "  ")


def test_results_never_include_absolute_paths(
    retrieval_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    with repository_database.session_scope() as session:
        service = RepositoryService(session, repository_database, test_settings)
        response = service.search(retrieval_repository, "calculate_amount")

    serialized = response.model_dump_json()
    assert str(test_settings.workspace_root) not in serialized
    assert ":\\\\" not in serialized
