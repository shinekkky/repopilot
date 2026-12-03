"""Repository context builder and token budget tests."""

from __future__ import annotations

import pytest
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import InvalidInputError
from app.repository.context import RepositoryContextBuilder, TokenBudget, estimate_tokens
from app.repository.exceptions import RepositoryNotFoundError
from app.services.repository_service import RepositoryService

pytestmark = pytest.mark.integration


@pytest.fixture
def context_repository(
    make_repo: object,
    index_repo: object,
) -> str:
    root = make_repo(
        {
            "orders.py": (
                '"""Order calculations."""\n'
                "\n"
                "from tax import calculate_tax\n"
                "\n"
                "def calculate_total(amount: float, tax_rate: float) -> float:\n"
                '    """Calculate order total including tax."""\n'
                "    if amount < 0:\n"
                "        raise ValueError('amount must be positive')\n"
                "    return amount + calculate_tax(amount, tax_rate)\n"
            ),
            "tax.py": (
                "def calculate_tax(amount: float, rate: float) -> float:\n"
                '    """Calculate tax for an order amount."""\n'
                "    return amount * rate\n"
            ),
            "broken.py": "def broken(:\n",
            "README.md": "# Order system\n",
        },
        name="context_repo",
    )
    return index_repo(root).repository_id


def _build(
    repository_id: str,
    *,
    task: str = "fix order amount boundary bug",
    token_budget: int = 4000,
    repository_database: DatabaseManager,
) -> object:
    with repository_database.session_scope() as session:
        return RepositoryContextBuilder(session, repository_id).build(
            task=task,
            token_budget=token_budget,
            limit=10,
        )


def test_estimate_tokens_is_deterministic() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2


def test_token_budget_truncates() -> None:
    budget = TokenBudget(limit=30, used=0)

    fitted, used, truncated = budget.fit("x" * 200)

    assert truncated is True
    assert used > 0
    assert fitted.endswith("[truncated]")
    assert budget.used <= budget.limit


def test_token_budget_exhausted_returns_empty() -> None:
    budget = TokenBudget(limit=10, used=10)

    fitted, used, truncated = budget.fit("some content")

    assert fitted == ""
    assert used == 0
    assert truncated is True


def test_context_summary_and_sources(
    context_repository: str,
    repository_database: DatabaseManager,
) -> None:
    context = _build(context_repository, repository_database=repository_database)

    assert context.repository_summary.repository_id == context_repository
    assert context.repository_summary.file_count == 4
    assert context.repository_summary.languages["python"] == 3
    assert context.repository_summary.content_kind == "database_index"
    assert context.relevant_files
    assert context.relevant_symbols
    assert context.code_snippets
    assert all(snippet.content_kind == "source_code" for snippet in context.code_snippets)


def test_context_code_snippet_has_accurate_source_lines(
    context_repository: str,
    repository_database: DatabaseManager,
) -> None:
    context = _build(
        context_repository,
        task="calculate_total boundary validation",
        repository_database=repository_database,
    )
    snippet = next(
        snippet for snippet in context.code_snippets if "calculate_total" in snippet.content
    )

    assert snippet.file_path == "orders.py"
    assert snippet.start_line >= 1
    assert "calculate_total" in snippet.content
    assert snippet.qualified_name.endswith("calculate_total")


def test_context_includes_dependency_context(
    context_repository: str,
    repository_database: DatabaseManager,
) -> None:
    context = _build(
        context_repository,
        task="calculate_total tax dependency",
        repository_database=repository_database,
    )

    assert context.dependency_context
    entry = context.dependency_context[0]
    assert entry.content_kind == "static_import_analysis"
    assert any("tax" in dependency for dependency in entry.internal_dependencies)


def test_context_reports_unparsed_files(
    context_repository: str,
    repository_database: DatabaseManager,
) -> None:
    context = _build(context_repository, repository_database=repository_database)

    assert any("broken.py" in warning for warning in context.warnings)


def test_small_budget_truncates_code(
    context_repository: str,
    repository_database: DatabaseManager,
) -> None:
    context = _build(
        context_repository,
        task="calculate_total boundary validation tax",
        token_budget=160,
        repository_database=repository_database,
    )

    assert context.truncated is True
    assert context.estimated_token_usage <= 200
    assert all(
        snippet.truncated or len(snippet.content) < 1000 for snippet in context.code_snippets
    )


def test_very_small_budget_truncates_snippets(
    context_repository: str,
    repository_database: DatabaseManager,
) -> None:
    context = _build(
        context_repository,
        task="calculate_total boundary validation tax order amount",
        token_budget=128,
        repository_database=repository_database,
    )

    assert context.estimated_token_usage <= 128
    assert all(snippet.truncated for snippet in context.code_snippets)
    assert context.truncated is True
    assert any("token budget" in warning for warning in context.warnings)


def test_semantic_status_is_explicit(
    context_repository: str,
    repository_database: DatabaseManager,
) -> None:
    context = _build(context_repository, repository_database=repository_database)

    assert context.retrieval_mode == "keyword_only"
    assert context.semantic_status.available is False


def test_unknown_repository_raises(repository_database: DatabaseManager) -> None:
    with repository_database.session_scope() as session, pytest.raises(RepositoryNotFoundError):
        RepositoryContextBuilder(session, "missing").build(task="fix bug")


def test_empty_task_is_rejected(
    context_repository: str,
    repository_database: DatabaseManager,
) -> None:
    with (
        repository_database.session_scope() as session,
        pytest.raises(InvalidInputError, match="task"),
    ):
        RepositoryContextBuilder(session, context_repository).build(task="  ")


def test_context_service_enforces_budget_cap(
    context_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    with repository_database.session_scope() as session:
        service = RepositoryService(session, repository_database, test_settings)
        with pytest.raises(InvalidInputError, match="configured maximum"):
            service.build_context(
                context_repository,
                task="fix bug",
                token_budget=test_settings.repository_max_context_token_budget + 1,
            )
