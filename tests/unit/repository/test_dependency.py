"""Static import dependency graph tests."""

from __future__ import annotations

import pytest
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.repository.dependency import DependencyKind, DependencyNodeType
from app.repository.exceptions import RepositoryModuleNotFoundError
from app.services.repository_service import RepositoryService

pytestmark = pytest.mark.integration


@pytest.fixture
def dependency_repository(
    make_repo: object,
    index_repo: object,
) -> str:
    root = make_repo(
        {
            "pkg/__init__.py": "from .core import calculate\n",
            "pkg/core.py": (
                "import json\n"
                "import requests\n"
                "from . import helpers\n"
                "from pkg import models\n"
                "from .missing import unknown\n"
                "from ..beyond import bad\n"
            ),
            "pkg/helpers.py": "VALUE = 1\n",
            "pkg/models.py": "from .core import calculate\n",
            "standalone.py": "import pkg.core\n",
        },
        name="deps",
    )
    return index_repo(root).repository_id


def _graph(
    repository_id: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
    **kwargs: object,
):
    with repository_database.session_scope() as session:
        service = RepositoryService(session, repository_database, test_settings)
        return service.dependency_graph(repository_id, **kwargs)


def test_internal_absolute_and_relative_edges(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    graph = _graph(
        dependency_repository,
        repository_database,
        test_settings,
        module="pkg.core",
        depth=1,
    )

    targets = {(edge.source, edge.target, edge.import_type) for edge in graph.edges}
    assert ("pkg.core", "pkg.helpers", "relative_imports") in targets
    assert ("pkg.core", "pkg.models", "imports") in targets
    assert ("pkg.core", "pkg", "relative_imports") in targets


def test_external_dependencies_are_classified(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    graph = _graph(
        dependency_repository,
        repository_database,
        test_settings,
        module="pkg.core",
        depth=1,
    )
    kinds = {node.label: node.dependency_kind for node in graph.nodes}

    assert kinds["json"] is DependencyKind.STDLIB
    assert kinds["requests"] is DependencyKind.THIRD_PARTY
    assert graph.unresolved_external


def test_cycle_detection(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    graph = _graph(
        dependency_repository, repository_database, test_settings, module="pkg.core", depth=3
    )

    assert any(set(cycle) == {"pkg.core", "pkg.models"} for cycle in graph.cycles)


def test_graph_queries_degree_and_depth(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    from app.repository.dependency import DependencyAnalyzer
    from app.repository.models import ImportRecord, RepositoryFile
    from sqlalchemy import select

    with repository_database.session_scope() as session:
        files = list(
            session.scalars(
                select(RepositoryFile).where(RepositoryFile.repository_id == dependency_repository)
            )
        )
        imports = list(
            session.scalars(
                select(ImportRecord).where(ImportRecord.repository_id == dependency_repository)
            )
        )
        graph = DependencyAnalyzer().analyze(
            repository_id=dependency_repository,
            files=files,
            imports=imports,
        )
        direct = graph.direct_dependencies("pkg.core")
        dependents = graph.direct_dependents("pkg.core")
        out_degree = graph.out_degree("pkg.core")
        in_degree = graph.in_degree("pkg.core")
        maximum_depth = graph.max_dependency_depth("standalone")

    assert {edge.target for edge in direct} >= {"pkg.helpers", "pkg.models", "external:json"}
    assert {edge.source for edge in dependents} >= {"pkg", "pkg.models", "standalone"}
    assert out_degree == len(direct)
    assert in_degree == len(dependents)
    assert maximum_depth >= 2


def test_incoming_outgoing_and_bidirectional_subsets(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    outgoing = _graph(
        dependency_repository,
        repository_database,
        test_settings,
        module="pkg.core",
        depth=1,
        direction="out",
    )
    incoming = _graph(
        dependency_repository,
        repository_database,
        test_settings,
        module="pkg.core",
        depth=1,
        direction="in",
    )
    both = _graph(
        dependency_repository,
        repository_database,
        test_settings,
        module="pkg.core",
        depth=1,
        direction="both",
    )

    assert "standalone" in {node.id for node in incoming.nodes}
    assert "pkg.helpers" not in {node.id for node in incoming.nodes}
    assert {node.id for node in outgoing.nodes} < {node.id for node in both.nodes}


def test_file_path_resolves_module(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    graph = _graph(
        dependency_repository,
        repository_database,
        test_settings,
        file_path="pkg/core.py",
        depth=1,
    )

    assert any(node.id == "pkg.core" for node in graph.nodes)


def test_unknown_module_raises_domain_not_found(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    with pytest.raises(RepositoryModuleNotFoundError):
        _graph(
            dependency_repository,
            repository_database,
            test_settings,
            module="does.not.exist",
        )


def test_unresolved_relative_import_is_marked(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    graph = _graph(
        dependency_repository,
        repository_database,
        test_settings,
        module="pkg.core",
        depth=1,
    )
    unresolved = [node for node in graph.nodes if node.dependency_kind is DependencyKind.UNRESOLVED]

    assert unresolved
    assert all(node.is_external for node in unresolved)


def test_same_named_modules_in_different_packages_are_distinct(
    make_repo: object,
    index_repo: object,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    root = make_repo(
        {
            "a/utils.py": "VALUE = 1\n",
            "b/utils.py": "VALUE = 2\n",
            "main.py": "import a.utils\nimport b.utils\n",
        },
        name="same_names",
    )
    repository_id = index_repo(root).repository_id

    graph = _graph(repository_id, repository_database, test_settings, module="main", depth=1)

    module_nodes = {
        node.id for node in graph.nodes if node.node_type is not DependencyNodeType.EXTERNAL
    }
    assert {"a.utils", "b.utils"}.issubset(module_nodes)


def test_package_init_is_package_node(
    dependency_repository: str,
    repository_database: DatabaseManager,
    test_settings: Settings,
) -> None:
    graph = _graph(dependency_repository, repository_database, test_settings)

    package = next(node for node in graph.nodes if node.id == "pkg")
    assert package.node_type is DependencyNodeType.PACKAGE
    assert package.file_path == "pkg/__init__.py"
