"""SQLite symbol index with FTS5 search and SQL fallback."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.repository.models import Symbol
from app.repository.parsers.base import split_identifier_terms


@dataclass(frozen=True, slots=True)
class KeywordHit:
    """A symbol candidate returned by keyword search."""

    symbol: Symbol
    fts_rank: float | None = None


class SymbolIndex:
    """Query and FTS maintenance for one repository's symbol index."""

    FTS_TABLE = "symbol_fts"

    def __init__(self, session: Session, repository_id: str) -> None:
        self.session = session
        self.repository_id = repository_id

    def get_by_symbol_id(self, symbol_id: str) -> Symbol | None:
        """Return a symbol by its stable public ID."""

        return self.session.scalar(
            select(Symbol).where(
                Symbol.repository_id == self.repository_id,
                Symbol.symbol_id == symbol_id,
            )
        )

    def find_by_name(
        self,
        name: str,
        *,
        symbol_type: str | None = None,
        exact: bool = False,
        limit: int = 50,
    ) -> list[Symbol]:
        """Find symbols by name, optionally filtering type."""

        statement = select(Symbol).where(Symbol.repository_id == self.repository_id)
        if exact:
            statement = statement.where(func.lower(Symbol.symbol_name) == name.casefold())
        else:
            statement = statement.where(
                func.lower(Symbol.symbol_name).contains(name.casefold(), autoescape=True)
            )
        if symbol_type:
            statement = statement.where(Symbol.symbol_type == symbol_type)
        return list(
            self.session.scalars(
                statement.order_by(Symbol.file_path, Symbol.start_line).limit(limit)
            )
        )

    def find_by_qualified_name(self, qualified_name: str, *, limit: int = 50) -> list[Symbol]:
        """Find symbols by exact qualified name."""

        return list(
            self.session.scalars(
                select(Symbol)
                .where(
                    Symbol.repository_id == self.repository_id,
                    Symbol.qualified_name == qualified_name,
                )
                .order_by(Symbol.file_path, Symbol.start_line)
                .limit(limit)
            )
        )

    def list_by_file(self, file_path: str, *, limit: int = 500) -> list[Symbol]:
        """Return symbols in a repository-relative file."""

        return list(
            self.session.scalars(
                select(Symbol)
                .where(
                    Symbol.repository_id == self.repository_id,
                    Symbol.file_path == file_path,
                )
                .order_by(Symbol.start_line, Symbol.symbol_type)
                .limit(limit)
            )
        )

    def list_by_type(self, symbol_type: str, *, limit: int = 500) -> list[Symbol]:
        """Return symbols of one type."""

        return list(
            self.session.scalars(
                select(Symbol)
                .where(
                    Symbol.repository_id == self.repository_id,
                    Symbol.symbol_type == symbol_type,
                )
                .order_by(Symbol.file_path, Symbol.start_line)
                .limit(limit)
            )
        )

    def symbol_at_line(self, file_path: str, line: int) -> Symbol | None:
        """Locate the most specific symbol containing a source line."""

        return self.session.scalar(
            select(Symbol)
            .where(
                Symbol.repository_id == self.repository_id,
                Symbol.file_path == file_path,
                Symbol.start_line <= line,
                Symbol.end_line >= line,
            )
            .order_by((Symbol.end_line - Symbol.start_line).asc(), Symbol.start_line.desc())
            .limit(1)
        )

    def search(self, query: str, *, limit: int = 50) -> list[KeywordHit]:
        """Search symbols using FTS5 when available, with a LIKE fallback."""

        tokens = split_identifier_terms(query)
        if not tokens:
            return []

        fts_hits = self._search_fts(tokens, limit=limit)
        if fts_hits:
            return fts_hits
        return self._search_like(tokens, limit=limit)

    def _search_fts(self, tokens: list[str], *, limit: int) -> list[KeywordHit]:
        fts_query = " OR ".join(f'"{token}"*' for token in tokens)
        sql = text(
            f"""
            SELECT symbol_row_id, bm25({self.FTS_TABLE}) AS rank
            FROM {self.FTS_TABLE}
            WHERE repository_id = :repository_id
              AND {self.FTS_TABLE} MATCH :fts_query
            ORDER BY rank
            LIMIT :limit
            """
        )
        try:
            rows = self.session.execute(
                sql,
                {
                    "repository_id": self.repository_id,
                    "fts_query": fts_query,
                    "limit": max(limit * 4, limit),
                },
            ).all()
        except SQLAlchemyError:
            return []

        if not rows:
            return []
        row_ids = [row.symbol_row_id for row in rows]
        symbols = {
            symbol.id: symbol
            for symbol in self.session.scalars(
                select(Symbol).where(
                    Symbol.repository_id == self.repository_id,
                    Symbol.id.in_(row_ids),
                )
            )
        }
        return [
            KeywordHit(symbol=symbols[row.symbol_row_id], fts_rank=float(row.rank))
            for row in rows
            if row.symbol_row_id in symbols
        ]

    def _search_like(self, tokens: list[str], *, limit: int) -> list[KeywordHit]:
        conditions = []
        for token in tokens:
            conditions.extend(
                [
                    func.lower(Symbol.symbol_name).contains(token, autoescape=True),
                    func.lower(Symbol.qualified_name).contains(token, autoescape=True),
                    func.lower(Symbol.file_path).contains(token, autoescape=True),
                    func.lower(func.coalesce(Symbol.docstring, "")).contains(
                        token,
                        autoescape=True,
                    ),
                    func.lower(Symbol.source_code).contains(token, autoescape=True),
                ]
            )
        symbols = self.session.scalars(
            select(Symbol)
            .where(Symbol.repository_id == self.repository_id, or_(*conditions))
            .order_by(Symbol.file_path, Symbol.start_line)
            .limit(max(limit * 4, limit))
        )
        return [KeywordHit(symbol=symbol) for symbol in symbols]

    @classmethod
    def rebuild_fts(cls, engine: Engine, repository_id: str) -> bool:
        """Rebuild the repository's FTS5 rows, returning whether FTS is available."""

        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        f"""
                        CREATE VIRTUAL TABLE IF NOT EXISTS {cls.FTS_TABLE} USING fts5(
                            symbol_row_id UNINDEXED,
                            repository_id UNINDEXED,
                            file_path,
                            symbol_name,
                            qualified_name,
                            docstring,
                            code,
                            name_terms,
                            tokenize = 'unicode61'
                        )
                        """
                    )
                )
                connection.execute(
                    text(f"DELETE FROM {cls.FTS_TABLE} WHERE repository_id = :repository_id"),
                    {"repository_id": repository_id},
                )
                symbols = connection.execute(
                    select(
                        Symbol.id,
                        Symbol.file_path,
                        Symbol.symbol_name,
                        Symbol.qualified_name,
                        Symbol.docstring,
                        Symbol.source_code,
                    ).where(Symbol.repository_id == repository_id)
                ).all()
                for symbol in symbols:
                    name_terms = " ".join(
                        dict.fromkeys(
                            split_identifier_terms(f"{symbol.symbol_name} {symbol.qualified_name}")
                        )
                    )
                    connection.execute(
                        text(
                            f"""
                            INSERT INTO {cls.FTS_TABLE} (
                                symbol_row_id,
                                repository_id,
                                file_path,
                                symbol_name,
                                qualified_name,
                                docstring,
                                code,
                                name_terms
                            ) VALUES (
                                :symbol_row_id,
                                :repository_id,
                                :file_path,
                                :symbol_name,
                                :qualified_name,
                                :docstring,
                                :code,
                                :name_terms
                            )
                            """
                        ),
                        {
                            "symbol_row_id": symbol.id,
                            "repository_id": repository_id,
                            "file_path": symbol.file_path,
                            "symbol_name": symbol.symbol_name,
                            "qualified_name": symbol.qualified_name,
                            "docstring": symbol.docstring or "",
                            "code": symbol.source_code,
                            "name_terms": name_terms,
                        },
                    )
            return True
        except SQLAlchemyError:
            return False
