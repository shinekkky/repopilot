"""Built-in ``search_symbols`` tool backed by the indexed symbol table."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.repository.models import Symbol
    from app.services.repository_service import RepositoryService


class SearchSymbolsArgs(BaseModel):
    """Arguments accepted by :class:`SearchSymbolsTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    repository_id: str = Field(
        min_length=1,
        max_length=64,
        description="ID of an indexed repository.",
    )
    name: str | None = Field(
        default=None,
        max_length=200,
        description="Optional case-insensitive substring filter on symbol name.",
    )
    file_path: str | None = Field(
        default=None,
        max_length=4096,
        description="Optional relative file path filter.",
    )
    symbol_type: str | None = Field(
        default=None,
        max_length=32,
        description="Optional symbol type filter (e.g. function, class, method).",
    )
    limit: int = Field(
        default=20,
        ge=1,
        le=200,
        description="Maximum number of symbols to return.",
    )

    @field_validator("repository_id")
    @classmethod
    def _repository_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("repository_id must not be blank")
        return normalized

    @field_validator("name", "file_path", "symbol_type")
    @classmethod
    def _optional_filters_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


def _project_symbol(symbol: Symbol) -> dict[str, object]:
    """Project an ORM ``Symbol`` into a JSON-safe payload without content."""

    return {
        "symbol_id": symbol.symbol_id,
        "file_path": symbol.file_path,
        "symbol_name": symbol.symbol_name,
        "symbol_type": symbol.symbol_type,
        "qualified_name": symbol.qualified_name,
        "start_line": symbol.start_line,
        "end_line": symbol.end_line,
        "signature": symbol.signature,
        "docstring": symbol.docstring,
        "parent_symbol": symbol.parent_symbol,
        "language": symbol.language,
        "is_async": symbol.is_async,
        "return_annotation": symbol.return_annotation,
        "parameters": symbol.parameters,
        "decorators": symbol.decorators,
    }


class SearchSymbolsTool(BaseTool):
    """List indexed repository symbols with optional filters."""

    name = "search_symbols"
    description = "List indexed classes, functions, and methods with source ranges and filters."
    args_model = SearchSymbolsArgs
    permission = ToolPermission.READ

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        validated = cast(SearchSymbolsArgs, args)
        symbols, total = service.list_symbols(
            validated.repository_id,
            name=validated.name,
            file_path=validated.file_path,
            symbol_type=validated.symbol_type,
            limit=validated.limit,
        )
        return {
            "repository_id": validated.repository_id,
            "total": total,
            "symbols": [_project_symbol(symbol) for symbol in symbols],
        }
