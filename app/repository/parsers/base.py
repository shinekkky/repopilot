"""Parser interfaces and stable repository symbol DTOs."""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SymbolType(StrEnum):
    """Static symbol categories."""

    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"


class ParameterInfo(BaseModel):
    """One normalized function parameter."""

    model_config = ConfigDict(frozen=True)

    name: str
    annotation: str | None = None
    default: str | None = None
    kind: Literal[
        "positional_only",
        "positional_or_keyword",
        "var_positional",
        "keyword_only",
        "var_keyword",
    ]


class ImportInfo(BaseModel):
    """One static import alias."""

    model_config = ConfigDict(frozen=True)

    module_name: str | None = None
    imported_name: str | None = None
    alias: str | None = None
    relative_level: int = 0
    import_type: Literal["import", "from"]
    source_line: int = 0
    raw_statement: str = ""


class ParsedSymbol(BaseModel):
    """Structured symbol extracted from one source file."""

    model_config = ConfigDict(frozen=True)

    symbol_id: str
    symbol_name: str
    symbol_type: SymbolType
    file_path: str
    qualified_name: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    signature: str
    docstring: str | None = None
    parent_symbol: str | None = None
    language: str = "python"
    is_async: bool = False
    return_annotation: str | None = None
    parameters: tuple[ParameterInfo, ...] = ()
    decorators: tuple[str, ...] = ()
    source_code: str = ""


class ParseResult(BaseModel):
    """Result of parsing one source file."""

    model_config = ConfigDict(frozen=True)

    file_path: str
    module_path: str
    module_docstring: str | None
    language: str
    symbols: tuple[ParsedSymbol, ...]
    imports: tuple[ImportInfo, ...]


class SourceParser(ABC):
    """Language parser interface used by the incremental indexer."""

    language: str

    @abstractmethod
    def parse(
        self,
        *,
        source: str,
        file_path: str,
        repository_id: str,
    ) -> ParseResult:
        """Parse source text into deterministic symbols and imports."""


def module_path_for_file(file_path: str) -> str:
    """Convert a repository-relative Python path into a dotted module path."""

    path = PurePosixPath(file_path)
    parts = list(path.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else "__init__"


def make_symbol_id(
    *,
    repository_id: str,
    file_path: str,
    qualified_name: str,
    symbol_type: SymbolType,
    start_line: int,
) -> str:
    """Create a deterministic, repository-namespaced symbol ID.

    Line numbers disambiguate duplicate definitions in the same scope. The ID is
    stable for unchanged source and never random.
    """

    identity = f"{repository_id}:{file_path}:{qualified_name}:{symbol_type.value}:{start_line}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def split_identifier_terms(value: str) -> list[str]:
    """Split snake_case, kebab-case, dotted, and camelCase identifiers."""

    acronym_split = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", value)
    camel_split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", acronym_split)
    normalized = re.sub(r"[_\W]+", " ", camel_split, flags=re.UNICODE)
    return [token.casefold() for token in normalized.split() if token]
