"""Static Python import dependency analyzer."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.repository.dependency.graph import DependencyGraph, GraphBuilder
from app.repository.dependency.models import (
    DependencyEdge,
    DependencyKind,
    DependencyNode,
    DependencyNodeType,
)
from app.repository.models import ImportRecord, RepositoryFile
from app.repository.parsers.base import module_path_for_file


@dataclass(frozen=True, slots=True)
class _ModuleInfo:
    module_name: str
    file_path: str
    is_package: bool


class DependencyAnalyzer:
    """Build a static import graph from indexed files and imports.

    This is deliberately not presented as a runtime call graph. Dynamic imports,
    plugin loading, and attribute access are outside static import analysis.
    """

    def analyze(
        self,
        *,
        repository_id: str,
        files: list[RepositoryFile],
        imports: list[ImportRecord],
    ) -> DependencyGraph:
        """Build and return a queryable static dependency graph."""

        modules = self._build_module_map(files)
        modules_by_name = {info.module_name: info for info in modules.values()}
        imports_by_file: dict[int, list[ImportRecord]] = {}
        for record in imports:
            imports_by_file.setdefault(record.file_id, []).append(record)

        nodes: dict[str, DependencyNode] = {}
        for info in modules.values():
            nodes[info.module_name] = DependencyNode(
                id=info.module_name,
                label=info.module_name,
                node_type=(
                    DependencyNodeType.PACKAGE if info.is_package else DependencyNodeType.MODULE
                ),
                file_path=info.file_path,
                is_external=False,
                dependency_kind=DependencyKind.INTERNAL,
            )

        edges: dict[tuple[str, str], dict[str, Any]] = {}
        for file_record in files:
            source_info = modules.get(file_record.id)
            if source_info is None:
                continue
            for import_record in imports_by_file.get(file_record.id, []):
                target = self._resolve_import(
                    source=source_info,
                    record=import_record,
                    modules_by_name=modules_by_name,
                )
                if target is None:
                    continue
                target_id, dependency_kind = target
                if dependency_kind is not DependencyKind.INTERNAL:
                    nodes.setdefault(
                        target_id,
                        DependencyNode(
                            id=target_id,
                            label=target_id.removeprefix("external:"),
                            node_type=DependencyNodeType.EXTERNAL,
                            is_external=True,
                            dependency_kind=dependency_kind,
                        ),
                    )
                self._accumulate_edge(
                    edges=edges,
                    source=source_info.module_name,
                    target=target_id,
                    dependency_kind=dependency_kind,
                    record=import_record,
                )

        edge_models = [
            DependencyEdge(
                source=source,
                target=target,
                import_type=self._edge_import_type(data["import_types"]),
                dependency_kind=data["dependency_kind"],
                resolved=data["dependency_kind"] is not DependencyKind.UNRESOLVED,
                imported_names=tuple(sorted(name for name in data["imported_names"] if name)),
                source_lines=tuple(sorted(data["source_lines"])),
                relative_levels=tuple(sorted(data["relative_levels"])),
            )
            for (source, target), data in edges.items()
        ]
        return GraphBuilder.build(
            repository_id=repository_id,
            nodes=nodes.values(),
            edges=edge_models,
        )

    @staticmethod
    def _build_module_map(files: list[RepositoryFile]) -> dict[int, _ModuleInfo]:
        modules: dict[int, _ModuleInfo] = {}
        for file_record in files:
            if file_record.language != "python" or not file_record.relative_path.endswith(".py"):
                continue
            path = Path(file_record.relative_path)
            modules[file_record.id] = _ModuleInfo(
                module_name=module_path_for_file(file_record.relative_path),
                file_path=file_record.relative_path,
                is_package=path.name == "__init__.py",
            )
        return modules

    def _resolve_import(
        self,
        *,
        source: _ModuleInfo,
        record: ImportRecord,
        modules_by_name: dict[str, _ModuleInfo],
    ) -> tuple[str, DependencyKind] | None:
        if record.import_type == "import":
            if not record.module_name:
                return None
            return self._resolve_absolute_target(record.module_name, modules_by_name)

        if record.relative_level > 0:
            return self._resolve_relative_import(
                source=source,
                record=record,
                modules_by_name=modules_by_name,
            )

        return self._resolve_from_import(
            module_name=record.module_name,
            imported_name=record.imported_name,
            modules_by_name=modules_by_name,
        )

    def _resolve_relative_import(
        self,
        *,
        source: _ModuleInfo,
        record: ImportRecord,
        modules_by_name: dict[str, _ModuleInfo],
    ) -> tuple[str, DependencyKind] | None:
        base = self._relative_base(
            module_name=source.module_name,
            is_package=source.is_package,
            level=record.relative_level,
        )
        if base is None:
            return self._unresolved_target(record, source)

        if record.module_name:
            candidate = f"{base}.{record.module_name}" if base else record.module_name
            if candidate in modules_by_name:
                return candidate, DependencyKind.INTERNAL
            if base and base in modules_by_name:
                return base, DependencyKind.INTERNAL
            return self._unresolved_target(record, source)

        if record.imported_name:
            candidate = f"{base}.{record.imported_name}" if base else record.imported_name
            if candidate in modules_by_name:
                return candidate, DependencyKind.INTERNAL
            if base and base in modules_by_name:
                return base, DependencyKind.INTERNAL
            return self._unresolved_target(record, source)

        return self._unresolved_target(record, source)

    def _resolve_from_import(
        self,
        *,
        module_name: str | None,
        imported_name: str | None,
        modules_by_name: dict[str, _ModuleInfo],
    ) -> tuple[str, DependencyKind] | None:
        if not module_name:
            return ("external:unresolved-import", DependencyKind.UNRESOLVED)

        if imported_name:
            candidate = f"{module_name}.{imported_name}"
            if candidate in modules_by_name:
                return candidate, DependencyKind.INTERNAL
        if module_name in modules_by_name:
            return module_name, DependencyKind.INTERNAL
        return self._classify_external(module_name)

    def _resolve_absolute_target(
        self,
        module_name: str,
        modules_by_name: dict[str, _ModuleInfo],
    ) -> tuple[str, DependencyKind]:
        if module_name in modules_by_name:
            return module_name, DependencyKind.INTERNAL
        top_level = module_name.split(".", maxsplit=1)[0]
        if any(
            candidate == top_level or candidate.startswith(f"{top_level}.")
            for candidate in modules_by_name
        ):
            return f"external:unresolved:{module_name}", DependencyKind.UNRESOLVED
        return self._classify_external(module_name)

    @staticmethod
    def _classify_external(module_name: str) -> tuple[str, DependencyKind]:
        top_level = module_name.split(".", maxsplit=1)[0]
        if top_level in sys.stdlib_module_names:
            return f"external:{module_name}", DependencyKind.STDLIB
        return f"external:{module_name}", DependencyKind.THIRD_PARTY

    @staticmethod
    def _unresolved_target(
        record: ImportRecord,
        source: _ModuleInfo,
    ) -> tuple[str, DependencyKind]:
        raw = record.raw_statement.strip().replace("\n", " ")
        label = f"{source.file_path}:{raw or 'relative import'}"
        return f"external:unresolved:{label}", DependencyKind.UNRESOLVED

    @staticmethod
    def _relative_base(*, module_name: str, is_package: bool, level: int) -> str | None:
        if level <= 0:
            return ""
        parts = module_name.split(".")
        package_parts = parts if is_package else parts[:-1]
        keep = len(package_parts) - (level - 1)
        if keep <= 0:
            return None
        return ".".join(package_parts[:keep])

    @staticmethod
    def _accumulate_edge(
        *,
        edges: dict[tuple[str, str], dict[str, Any]],
        source: str,
        target: str,
        dependency_kind: DependencyKind,
        record: ImportRecord,
    ) -> None:
        key = (source, target)
        data = edges.setdefault(
            key,
            {
                "dependency_kind": dependency_kind,
                "import_types": set(),
                "imported_names": set(),
                "source_lines": set(),
                "relative_levels": set(),
            },
        )
        if dependency_kind is DependencyKind.UNRESOLVED:
            data["dependency_kind"] = DependencyKind.UNRESOLVED
        data["import_types"].add("relative_imports" if record.relative_level > 0 else "imports")
        if record.imported_name:
            data["imported_names"].add(record.imported_name)
        data["source_lines"].add(record.source_line)
        data["relative_levels"].add(record.relative_level)

    @staticmethod
    def _edge_import_type(import_types: set[str]) -> str:
        if len(import_types) == 1:
            return next(iter(import_types))
        return "mixed"
