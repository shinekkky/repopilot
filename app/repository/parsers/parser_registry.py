"""Language parser registry."""

from __future__ import annotations

from pathlib import Path

from app.repository.file_classifier import language_for_path
from app.repository.parsers.base import SourceParser
from app.repository.parsers.python_parser import PythonAstParser


class ParserRegistry:
    """Resolve source parsers by language."""

    def __init__(self) -> None:
        self._parsers: dict[str, SourceParser] = {}

    def register(self, parser: SourceParser) -> None:
        """Register a parser, replacing an existing parser for its language."""

        self._parsers[parser.language] = parser

    def get(self, language: str) -> SourceParser | None:
        """Return a parser for a language, if available."""

        return self._parsers.get(language)

    def get_for_path(self, file_path: str | Path) -> SourceParser | None:
        """Return a parser by file extension."""

        return self.get(language_for_path(file_path).value)


def build_default_parser_registry() -> ParserRegistry:
    """Build the P1 parser registry. Only Python is implemented in this stage."""

    registry = ParserRegistry()
    registry.register(PythonAstParser())
    return registry
