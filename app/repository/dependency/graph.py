"""NetworkX-backed static import graph queries."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from typing import Literal

import networkx as nx

from app.repository.dependency.models import (
    DependencyEdge,
    DependencyGraphData,
    DependencyKind,
    DependencyNode,
    DependencyNodeType,
)
from app.repository.exceptions import RepositoryModuleNotFoundError

DependencyDirection = Literal["out", "in", "both"]


class DependencyGraph:
    """Query static import relationships without claiming a runtime call graph."""

    def __init__(self, data: DependencyGraphData) -> None:
        self._data = data
        self._nodes = {node.id: node for node in data.nodes}
        self._graph = nx.DiGraph()
        for node in data.nodes:
            self._graph.add_node(node.id)
        for edge in data.edges:
            self._graph.add_edge(edge.source, edge.target, edge=edge)
        self._file_to_module = {
            node.file_path: node.id
            for node in data.nodes
            if node.node_type is not DependencyNodeType.EXTERNAL and node.file_path
        }

    @property
    def data(self) -> DependencyGraphData:
        """Return the complete graph payload."""

        return self._data

    def module_for_file(self, file_path: str) -> str | None:
        """Resolve a repository-relative Python file to a module node."""

        return self._file_to_module.get(file_path)

    def direct_dependencies(self, module: str) -> list[DependencyEdge]:
        """Return outgoing static import edges for a module."""

        self._require_node(module)
        return sorted(
            (
                self._graph.edges[module, target]["edge"]
                for target in self._graph.successors(module)
            ),
            key=lambda edge: edge.target,
        )

    def direct_dependents(self, module: str) -> list[DependencyEdge]:
        """Return incoming static import edges for a module."""

        self._require_node(module)
        return sorted(
            (
                self._graph.edges[source, module]["edge"]
                for source in self._graph.predecessors(module)
            ),
            key=lambda edge: edge.source,
        )

    def in_degree(self, module: str) -> int:
        """Return the module's static import in-degree."""

        self._require_node(module)
        return int(self._graph.in_degree(module))

    def out_degree(self, module: str) -> int:
        """Return the module's static import out-degree."""

        self._require_node(module)
        return int(self._graph.out_degree(module))

    def max_dependency_depth(self, module: str) -> int:
        """Return the maximum reachable static dependency depth."""

        self._require_node(module)
        distances = nx.single_source_shortest_path_length(self._graph, module)
        return max(distances.values(), default=0)

    def subset(
        self,
        *,
        module: str | None = None,
        file_path: str | None = None,
        depth: int = 1,
        direction: DependencyDirection = "out",
    ) -> DependencyGraphData:
        """Return the full graph or a bounded traversal around one module."""

        if depth < 0:
            raise ValueError("depth must be non-negative")
        if module is None and file_path is None:
            return self._data

        start = module or self.module_for_file(file_path or "")
        if start is None:
            raise RepositoryModuleNotFoundError(
                "Module was not found in the indexed dependency graph",
                details={"file_path": file_path or ""},
            )
        self._require_node(start)

        included = {start}
        graph = self._graph
        reverse = self._graph.reverse(copy=False)
        if direction == "out":
            included = self._bounded_reachable(start, graph, depth)
        elif direction == "in":
            included = self._bounded_reachable(start, reverse, depth)
        else:
            included = self._bounded_reachable(start, graph, depth) | self._bounded_reachable(
                start,
                reverse,
                depth,
            )

        nodes = tuple(
            sorted((self._nodes[node_id] for node_id in included), key=lambda node: node.id)
        )
        edges = tuple(
            sorted(
                (
                    edge
                    for edge in self._data.edges
                    if edge.source in included and edge.target in included
                ),
                key=lambda edge: (edge.source, edge.target),
            )
        )
        cycles = self._cycles_for(edges)
        unresolved = tuple(
            sorted(node.id for node in nodes if node.dependency_kind is DependencyKind.UNRESOLVED)
        )
        return DependencyGraphData(
            repository_id=self._data.repository_id,
            nodes=nodes,
            edges=edges,
            cycles=cycles,
            unresolved_external=unresolved,
            internal_module_count=sum(not node.is_external for node in nodes),
            external_dependency_count=sum(node.is_external for node in nodes),
        )

    @staticmethod
    def _bounded_reachable(start: str, graph: nx.DiGraph, depth: int) -> set[str]:
        included = {start}
        queue: deque[tuple[str, int]] = deque([(start, 0)])
        while queue:
            node, distance = queue.popleft()
            if distance >= depth:
                continue
            for neighbor in graph.successors(node):
                if neighbor not in included:
                    included.add(neighbor)
                    queue.append((neighbor, distance + 1))
        return included

    def _require_node(self, module: str) -> None:
        if module not in self._nodes:
            raise RepositoryModuleNotFoundError(
                "Module was not found in the indexed dependency graph",
                details={"module": module},
            )

    @staticmethod
    def _cycles_for(edges: Iterable[DependencyEdge]) -> tuple[tuple[str, ...], ...]:
        graph = nx.DiGraph()
        for edge in edges:
            graph.add_edge(edge.source, edge.target)
        internal_nodes = {
            node
            for edge in edges
            for node in (edge.source, edge.target)
            if not node.startswith("external:")
        }
        cycles = [
            tuple(cycle)
            for cycle in nx.simple_cycles(graph.subgraph(internal_nodes))
            if len(cycle) > 1 or any(edge.source == edge.target for edge in edges)
        ]
        return tuple(sorted(cycles))


class GraphBuilder:
    """Create a queryable dependency graph from validated nodes and edges."""

    @staticmethod
    def build(
        *,
        repository_id: str,
        nodes: Iterable[DependencyNode],
        edges: Iterable[DependencyEdge],
    ) -> DependencyGraph:
        node_list = tuple(sorted(nodes, key=lambda node: node.id))
        edge_list = tuple(sorted(edges, key=lambda edge: (edge.source, edge.target)))
        data = DependencyGraphData(
            repository_id=repository_id,
            nodes=node_list,
            edges=edge_list,
            cycles=DependencyGraph._cycles_for(edge_list),
            unresolved_external=tuple(
                sorted(
                    node.id
                    for node in node_list
                    if node.dependency_kind is DependencyKind.UNRESOLVED
                )
            ),
            internal_module_count=sum(not node.is_external for node in node_list),
            external_dependency_count=sum(node.is_external for node in node_list),
        )
        return DependencyGraph(data)
