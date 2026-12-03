"""Tests for Python AST extraction."""

from __future__ import annotations

import pytest
from app.repository.exceptions import RepositoryParseError
from app.repository.parsers import PythonAstParser, SymbolType

pytestmark = pytest.mark.unit

SOURCE = '''"""Order service module."""

from __future__ import annotations

import json
import os.path as osp
from decimal import Decimal as D
from .models import Order
from ..shared import util

@decorator
class OrderService(BaseService, Generic[T]):
    """Coordinates order operations."""

    async def calculate(self, amount: float, *, currency: str = "CNY", **kwargs) -> Decimal:
        """Calculate a positive amount."""

        def normalize(value: int) -> int:
            return max(value, 0)

        class Nested:
            def inner(self) -> None:
                pass

        return D(str(normalize(int(amount))))
'''


@pytest.fixture
def parser() -> PythonAstParser:
    return PythonAstParser()


def _by_qualified_name(result: object) -> dict[str, object]:
    return {symbol.qualified_name: symbol for symbol in result.symbols}


def test_module_docstring_and_path(parser: PythonAstParser) -> None:
    result = parser.parse(source=SOURCE, file_path="pkg/service.py", repository_id="repo")

    assert result.module_path == "pkg.service"
    assert result.module_docstring == "Order service module."
    assert result.symbols[0].symbol_type is SymbolType.MODULE
    assert result.symbols[0].start_line == 1


def test_imports_include_aliases_and_relative_levels(parser: PythonAstParser) -> None:
    result = parser.parse(source=SOURCE, file_path="pkg/service.py", repository_id="repo")

    imports = {
        (item.module_name, item.imported_name, item.alias, item.relative_level)
        for item in result.imports
    }
    assert ("json", None, None, 0) in imports
    assert ("os.path", None, "osp", 0) in imports
    assert ("decimal", "Decimal", "D", 0) in imports
    assert ("models", "Order", None, 1) in imports
    assert ("shared", "util", None, 2) in imports


def test_class_metadata(parser: PythonAstParser) -> None:
    result = parser.parse(source=SOURCE, file_path="pkg/service.py", repository_id="repo")
    symbol = _by_qualified_name(result)["pkg.service.OrderService"]

    assert symbol.symbol_type is SymbolType.CLASS
    assert symbol.parent_symbol == "pkg.service"
    assert symbol.signature == "class OrderService(BaseService, Generic[T])"
    assert symbol.decorators == ("decorator",)
    assert symbol.docstring == "Coordinates order operations."
    assert symbol.start_line < symbol.end_line


def test_async_method_and_signature(parser: PythonAstParser) -> None:
    result = parser.parse(source=SOURCE, file_path="pkg/service.py", repository_id="repo")
    symbol = _by_qualified_name(result)["pkg.service.OrderService.calculate"]

    assert symbol.symbol_type is SymbolType.METHOD
    assert symbol.is_async is True
    assert symbol.return_annotation == "Decimal"
    assert symbol.signature.startswith("async def calculate(")
    assert "currency: str = 'CNY'" in symbol.signature
    assert symbol.parameters[0].name == "self"
    assert symbol.parameters[1].name == "amount"
    assert symbol.parameters[1].annotation == "float"
    assert any(parameter.kind == "keyword_only" for parameter in symbol.parameters)
    assert any(parameter.kind == "var_keyword" for parameter in symbol.parameters)


def test_nested_function_and_class(parser: PythonAstParser) -> None:
    result = parser.parse(source=SOURCE, file_path="pkg/service.py", repository_id="repo")
    symbols = _by_qualified_name(result)

    assert (
        symbols["pkg.service.OrderService.calculate.normalize"].symbol_type is SymbolType.FUNCTION
    )
    assert symbols["pkg.service.OrderService.calculate.normalize"].parent_symbol == (
        "pkg.service.OrderService.calculate"
    )
    nested = symbols["pkg.service.OrderService.calculate.Nested"]
    assert nested.symbol_type is SymbolType.CLASS
    inner = symbols["pkg.service.OrderService.calculate.Nested.inner"]
    assert inner.symbol_type is SymbolType.METHOD


def test_positional_only_parameters(parser: PythonAstParser) -> None:
    source = (
        "def divide(a: int, b: int, /, *, scale: int = 1) -> float:\n    return a / b * scale\n"
    )

    result = parser.parse(source=source, file_path="maths.py", repository_id="repo")
    function = _by_qualified_name(result)["maths.divide"]

    assert "/" in function.signature
    assert [parameter.kind for parameter in function.parameters] == [
        "positional_only",
        "positional_only",
        "keyword_only",
    ]


def test_multiline_signature_is_normalized(parser: PythonAstParser) -> None:
    source = """def calculate(
    amount: int,
    *,
    tax: float = 0.1,
) -> float:
    return amount * (1 + tax)
"""

    result = parser.parse(source=source, file_path="calc.py", repository_id="repo")
    function = _by_qualified_name(result)["calc.calculate"]

    assert "\n" not in function.signature
    assert function.signature == "def calculate(amount: int, *, tax: float = 0.1) -> float"


def test_empty_file_has_module_symbol(parser: PythonAstParser) -> None:
    result = parser.parse(source="", file_path="pkg/__init__.py", repository_id="repo")

    assert result.module_path == "pkg"
    assert len(result.symbols) == 1
    assert result.symbols[0].start_line == 1
    assert result.symbols[0].end_line == 1


def test_syntax_error_includes_file_and_line(parser: PythonAstParser) -> None:
    with pytest.raises(RepositoryParseError) as exc_info:
        parser.parse(
            source="def broken(:\n    pass\n", file_path="pkg/broken.py", repository_id="repo"
        )

    assert exc_info.value.details["file_path"] == "pkg/broken.py"
    assert exc_info.value.details["line"] == 1


def test_unicode_docstring_and_symbol(parser: PythonAstParser) -> None:
    source = (
        '"""订单模块。"""\n\n'
        'def 计算金额(amount: int) -> int:\n    """返回金额。"""\n    return amount\n'
    )

    result = parser.parse(source=source, file_path="orders.py", repository_id="repo")

    assert result.module_docstring == "订单模块。"
    assert _by_qualified_name(result)["orders.计算金额"].docstring == "返回金额。"


def test_symbol_ids_are_stable_across_parses(parser: PythonAstParser) -> None:
    first = parser.parse(source=SOURCE, file_path="pkg/service.py", repository_id="repo")
    second = parser.parse(source=SOURCE, file_path="pkg/service.py", repository_id="repo")

    assert [symbol.symbol_id for symbol in first.symbols] == [
        symbol.symbol_id for symbol in second.symbols
    ]
    assert len({symbol.symbol_id for symbol in first.symbols}) == len(first.symbols)


def test_imports_are_sorted_by_source_line(parser: PythonAstParser) -> None:
    result = parser.parse(source=SOURCE, file_path="pkg/service.py", repository_id="repo")
    lines = [item.source_line for item in result.imports]

    assert lines == sorted(lines)
