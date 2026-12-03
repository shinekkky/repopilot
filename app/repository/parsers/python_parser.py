"""Python AST parser using only the standard library."""

from __future__ import annotations

import ast

from app.repository.exceptions import RepositoryParseError
from app.repository.parsers.base import (
    ImportInfo,
    ParameterInfo,
    ParsedSymbol,
    ParseResult,
    SourceParser,
    SymbolType,
    make_symbol_id,
    module_path_for_file,
)


def _unparse(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    try:
        return ast.unparse(node)
    except (ValueError, TypeError):
        return "<unparseable>"


def _format_parameter(arg: ast.arg, *, default: str | None, kind: str) -> tuple[str, ParameterInfo]:
    annotation = _unparse(arg.annotation)
    text = arg.arg
    if annotation:
        text = f"{text}: {annotation}"
    if default is not None:
        text = f"{text} = {default}"
    return text, ParameterInfo(
        name=arg.arg,
        annotation=annotation,
        default=default,
        kind=kind,  # type: ignore[arg-type]
    )


def _function_parameters(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[list[str], tuple[ParameterInfo, ...]]:
    arguments = node.args
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults: list[str | None] = [None] * (len(positional) - len(arguments.defaults)) + [
        _unparse(default) for default in arguments.defaults
    ]

    rendered: list[str] = []
    parameters: list[ParameterInfo] = []
    positional_only_count = len(arguments.posonlyargs)

    for index, arg in enumerate(positional):
        kind = "positional_only" if index < positional_only_count else "positional_or_keyword"
        text, parameter = _format_parameter(arg, default=defaults[index], kind=kind)
        rendered.append(text)
        parameters.append(parameter)

    if arguments.posonlyargs:
        rendered.append("/")

    if arguments.vararg is not None:
        text, parameter = _format_parameter(arguments.vararg, default=None, kind="var_positional")
        rendered.append(f"*{text}")
        parameters.append(parameter)
    elif arguments.kwonlyargs:
        rendered.append("*")

    for arg, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
        text, parameter = _format_parameter(
            arg,
            default=_unparse(default),
            kind="keyword_only",
        )
        rendered.append(text)
        parameters.append(parameter)

    if arguments.kwarg is not None:
        text, parameter = _format_parameter(arguments.kwarg, default=None, kind="var_keyword")
        rendered.append(f"**{text}")
        parameters.append(parameter)

    return rendered, tuple(parameters)


def _function_signature(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[str, tuple[ParameterInfo, ...]]:
    rendered_parameters, parameters = _function_parameters(node)
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    signature = f"{prefix} {node.name}({', '.join(rendered_parameters)})"
    return_annotation = _unparse(node.returns)
    if return_annotation:
        signature = f"{signature} -> {return_annotation}"
    return signature, parameters


class PythonAstParser(SourceParser):
    """Extract modules, classes, functions, methods, and imports from Python."""

    language = "python"

    def parse(
        self,
        *,
        source: str,
        file_path: str,
        repository_id: str,
    ) -> ParseResult:
        try:
            tree = ast.parse(source, filename=file_path, type_comments=True)
        except SyntaxError as exc:
            raise RepositoryParseError(
                exc.msg or "Python syntax error",
                file_path=file_path,
                line=exc.lineno,
                column=exc.offset,
            ) from exc
        except (ValueError, TypeError) as exc:
            raise RepositoryParseError(
                f"Python source could not be parsed ({type(exc).__name__})",
                file_path=file_path,
            ) from exc

        module_path = module_path_for_file(file_path)
        source_lines = source.splitlines()
        module_end_line = max(1, len(source_lines))
        module_symbol = ParsedSymbol(
            symbol_id=make_symbol_id(
                repository_id=repository_id,
                file_path=file_path,
                qualified_name=module_path,
                symbol_type=SymbolType.MODULE,
                start_line=1,
            ),
            symbol_name=module_path.rsplit(".", maxsplit=1)[-1],
            symbol_type=SymbolType.MODULE,
            file_path=file_path,
            qualified_name=module_path,
            start_line=1,
            end_line=module_end_line,
            signature=f"module {module_path}",
            docstring=ast.get_docstring(tree, clean=True),
            source_code=source,
        )
        symbols: list[ParsedSymbol] = [module_symbol]

        for node in tree.body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                self._collect_definition(
                    node=node,
                    source=source,
                    file_path=file_path,
                    repository_id=repository_id,
                    parent_qualified_name=module_path,
                    parent_symbol=module_path,
                    parent_type=SymbolType.MODULE,
                    symbols=symbols,
                )

        imports = self._collect_imports(tree, source)
        return ParseResult(
            file_path=file_path,
            module_path=module_path,
            module_docstring=ast.get_docstring(tree, clean=True),
            language=self.language,
            symbols=tuple(symbols),
            imports=imports,
        )

    def _collect_definition(
        self,
        *,
        node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
        source: str,
        file_path: str,
        repository_id: str,
        parent_qualified_name: str,
        parent_symbol: str | None,
        parent_type: SymbolType,
        symbols: list[ParsedSymbol],
    ) -> None:
        qualified_name = f"{parent_qualified_name}.{node.name}"
        source_code = ast.get_source_segment(source, node) or ""
        start_line = max(1, node.lineno)
        end_line = max(start_line, getattr(node, "end_lineno", start_line))
        decorators = tuple(_unparse(decorator) or "" for decorator in node.decorator_list)

        if isinstance(node, ast.ClassDef):
            symbol_type = SymbolType.CLASS
            bases = ", ".join(_unparse(base) or "" for base in node.bases)
            signature = f"class {node.name}" + (f"({bases})" if bases else "")
            symbol = ParsedSymbol(
                symbol_id=make_symbol_id(
                    repository_id=repository_id,
                    file_path=file_path,
                    qualified_name=qualified_name,
                    symbol_type=symbol_type,
                    start_line=start_line,
                ),
                symbol_name=node.name,
                symbol_type=symbol_type,
                file_path=file_path,
                qualified_name=qualified_name,
                start_line=start_line,
                end_line=end_line,
                signature=signature,
                docstring=ast.get_docstring(node, clean=True),
                parent_symbol=parent_symbol,
                language=self.language,
                decorators=decorators,
                source_code=source_code,
            )
            symbols.append(symbol)
            child_parent_type = SymbolType.CLASS
        else:
            symbol_type = (
                SymbolType.METHOD if parent_type is SymbolType.CLASS else SymbolType.FUNCTION
            )
            signature, parameters = _function_signature(node)
            symbol = ParsedSymbol(
                symbol_id=make_symbol_id(
                    repository_id=repository_id,
                    file_path=file_path,
                    qualified_name=qualified_name,
                    symbol_type=symbol_type,
                    start_line=start_line,
                ),
                symbol_name=node.name,
                symbol_type=symbol_type,
                file_path=file_path,
                qualified_name=qualified_name,
                start_line=start_line,
                end_line=end_line,
                signature=signature,
                docstring=ast.get_docstring(node, clean=True),
                parent_symbol=parent_symbol,
                language=self.language,
                is_async=isinstance(node, ast.AsyncFunctionDef),
                return_annotation=_unparse(node.returns),
                parameters=parameters,
                decorators=decorators,
                source_code=source_code,
            )
            symbols.append(symbol)
            child_parent_type = SymbolType.FUNCTION

        for child in node.body:
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                self._collect_definition(
                    node=child,
                    source=source,
                    file_path=file_path,
                    repository_id=repository_id,
                    parent_qualified_name=qualified_name,
                    parent_symbol=qualified_name,
                    parent_type=child_parent_type,
                    symbols=symbols,
                )

    @staticmethod
    def _collect_imports(tree: ast.Module, source: str) -> tuple[ImportInfo, ...]:
        imports: list[ImportInfo] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                raw = ast.get_source_segment(source, node) or ""
                for alias in node.names:
                    imports.append(
                        ImportInfo(
                            module_name=alias.name,
                            alias=alias.asname,
                            import_type="import",
                            source_line=node.lineno,
                            raw_statement=raw,
                        )
                    )
            elif isinstance(node, ast.ImportFrom):
                raw = ast.get_source_segment(source, node) or ""
                for alias in node.names:
                    imports.append(
                        ImportInfo(
                            module_name=node.module,
                            imported_name=alias.name,
                            alias=alias.asname,
                            relative_level=node.level,
                            import_type="from",
                            source_line=node.lineno,
                            raw_statement=raw,
                        )
                    )
        return tuple(
            sorted(
                imports,
                key=lambda item: (
                    item.source_line,
                    item.module_name or "",
                    item.imported_name or "",
                    item.alias or "",
                ),
            )
        )
