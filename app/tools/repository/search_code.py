"""Built-in ``search_code`` tool backed by repository keyword retrieval."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.repository.retrieval.models import SearchResponse
    from app.services.repository_service import RepositoryService


class SearchCodeArgs(BaseModel):
    """Arguments accepted by :class:`SearchCodeTool`.

    Only parameters supported by ``RepositoryService.search`` are exposed.
    There is no ``file_path`` or ``language`` filter because the current
    keyword retrieval API does not implement one.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    repository_id: str = Field(
        min_length=1,
        max_length=64,
        description="ID of an indexed repository.",
    )
    query: str = Field(
        min_length=1,
        max_length=500,
        description="Keyword query matched against symbol names, paths, docstrings, and code.",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum number of ranked results to return.",
    )

    @field_validator("repository_id")
    @classmethod
    def _repository_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("repository_id must not be blank")
        return normalized

    @field_validator("query")
    @classmethod
    def _query_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("query must not be blank")
        return normalized


def _project_search_response(response: SearchResponse) -> dict[str, object]:
    """Project the retrieval DTO into a JSON-safe, explicit tool payload."""

    return {
        "repository_id": response.repository_id,
        "query": response.query,
        "total": response.total,
        "retrieval_mode": response.retrieval_mode,
        "semantic_status": {
            "available": response.semantic_status.available,
            "provider": response.semantic_status.provider,
            "model": response.semantic_status.model,
            "dimension": response.semantic_status.dimension,
            "reason": response.semantic_status.reason,
        },
        "results": [
            {
                "file_path": result.file_path,
                "symbol_id": result.symbol_id,
                "symbol_name": result.symbol_name,
                "symbol_type": result.symbol_type,
                "qualified_name": result.qualified_name,
                "signature": result.signature,
                "start_line": result.start_line,
                "end_line": result.end_line,
                "score": result.score,
                "match_reason": result.match_reason,
                "snippet": result.snippet,
            }
            for result in response.results
        ],
    }


class SearchCodeTool(BaseTool):
    """Search an indexed repository using the existing keyword retriever."""

    name = "search_code"
    description = "Search indexed repository code with keyword retrieval."
    args_model = SearchCodeArgs
    permission = ToolPermission.READ

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        validated = cast(SearchCodeArgs, args)
        response = service.search(
            validated.repository_id,
            validated.query,
            limit=validated.limit,
        )
        return _project_search_response(response)
