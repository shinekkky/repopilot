"""Dependency graph DTOs."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class DependencyNodeType(StrEnum):
    """Types of nodes in the static import graph."""

    MODULE = "module"
    PACKAGE = "package"
    EXTERNAL = "external"


class DependencyKind(StrEnum):
    """Resolution category for a static dependency."""

    INTERNAL = "internal"
    STDLIB = "stdlib"
    THIRD_PARTY = "third_party"
    UNRESOLVED = "unresolved"


class DependencyNode(BaseModel):
    """One Python module, package, or external dependency."""

    model_config = ConfigDict(frozen=True)

    id: str
    label: str
    node_type: DependencyNodeType
    file_path: str | None = None
    is_external: bool = False
    dependency_kind: DependencyKind = DependencyKind.INTERNAL


class DependencyEdge(BaseModel):
    """Aggregated static import edge between two graph nodes."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    import_type: str
    dependency_kind: DependencyKind
    resolved: bool
    imported_names: tuple[str, ...] = ()
    source_lines: tuple[int, ...] = ()
    relative_levels: tuple[int, ...] = ()


class DependencyGraphData(BaseModel):
    """Serializable dependency graph payload."""

    model_config = ConfigDict(frozen=True)

    repository_id: str
    nodes: tuple[DependencyNode, ...]
    edges: tuple[DependencyEdge, ...]
    cycles: tuple[tuple[str, ...], ...]
    unresolved_external: tuple[str, ...] = ()
    internal_module_count: int = Field(ge=0)
    external_dependency_count: int = Field(ge=0)
