"""RepoPilot command-line interface."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

import typer
import uvicorn

from app import __version__
from app.agent.service import AgentService
from app.api.schemas.repository import SymbolResponse
from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager
from app.core.exceptions import RepoPilotError
from app.patch.service import PatchService
from app.repository.scanner import ScanOptions
from app.services.repository_service import RepositoryService
from app.testing.models import TestFramework
from app.testing.service import TestingService
from app.tools.factory import build_agent_tool_registry
from app.workspace.service import WorkspaceService

cli = typer.Typer(
    name="repopilot",
    help="RepoPilot autonomous software engineering agent",
    no_args_is_help=True,
    add_completion=False,
)

repo_cli = typer.Typer(
    name="repo",
    help="Scan, inspect, search, and build repository context",
    no_args_is_help=True,
)

agent_cli = typer.Typer(
    name="agent",
    help="Run repository analysis agent tasks",
    no_args_is_help=True,
)

workspace_cli = typer.Typer(
    name="workspace",
    help="Create and inspect isolated workspaces",
    no_args_is_help=True,
)

patch_cli = typer.Typer(
    name="patch",
    help="Preview, validate, approve, apply, and roll back patches",
    no_args_is_help=True,
)

testing_cli = typer.Typer(
    name="testing",
    help="Discover and run workspace tests in a secure sandbox",
    no_args_is_help=True,
)


@contextmanager
def _database() -> Iterator[tuple[DatabaseManager, Settings]]:
    settings = get_settings()
    database = DatabaseManager(settings)
    database.initialize()
    try:
        yield database, settings
    finally:
        database.dispose()


def _print_json(payload: object) -> None:
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


@contextmanager
def _cli_errors() -> Iterator[None]:
    try:
        yield
    except RepoPilotError as exc:
        _print_json({"error": exc.to_dict()})
        raise typer.Exit(code=1) from exc


def _infer_mode(framework: str, target: str | None) -> str:
    """Infer a test execution mode from a user-supplied target."""

    if target is None:
        return "all"
    if "::" in target:
        return "node"
    if target.endswith(".py"):
        return "file"
    if framework == "unittest" and "." in target and not target.endswith("/"):
        return "module"
    return "directory"


@cli.command()
def version() -> None:
    """Print the installed RepoPilot version."""

    typer.echo(f"RepoPilot {__version__}")


@cli.command(name="config")
def show_config() -> None:
    """Print the redacted effective configuration."""

    settings = get_settings()
    typer.echo(json.dumps(settings.safe_summary(), indent=2, ensure_ascii=False))


@cli.command()
def serve(
    host: Annotated[str | None, typer.Option(help="Bind host override")] = None,
    port: Annotated[int | None, typer.Option(help="Bind port override")] = None,
    reload: Annotated[bool, typer.Option(help="Enable development auto-reload")] = False,
) -> None:
    """Start the RepoPilot HTTP API."""

    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=host or settings.api_host,
        port=port or settings.api_port,
        reload=reload,
        log_config=None,
    )


@repo_cli.command("scan")
def scan_repository(
    path: Annotated[str, typer.Argument(help="Local repository path")],
    max_files: Annotated[int | None, typer.Option(help="Maximum indexed files")] = None,
    max_file_bytes: Annotated[int | None, typer.Option(help="Maximum file size")] = None,
    max_scan_depth: Annotated[int | None, typer.Option(help="Maximum directory depth")] = None,
) -> None:
    """Scan and incrementally index a repository."""

    if max_files is not None and max_files < 1:
        raise typer.BadParameter("max-files must be at least 1")
    if max_file_bytes is not None and max_file_bytes < 1:
        raise typer.BadParameter("max-file-bytes must be at least 1")
    if max_scan_depth is not None and max_scan_depth < 0:
        raise typer.BadParameter("max-scan-depth must be non-negative")
    with _cli_errors(), _database() as (database, settings):
        options = ScanOptions(
            max_files=max_files or settings.repository_max_files,
            max_file_bytes=max_file_bytes or settings.repository_max_file_bytes,
            max_scan_depth=(
                settings.repository_max_scan_depth if max_scan_depth is None else max_scan_depth
            ),
        )
        with database.session_scope() as session:
            service = RepositoryService(session, database, settings)
            result = service.scan(path, options=options)
        _print_json(result.model_dump(mode="json"))


@repo_cli.command("symbols")
def list_symbols(
    repository_id: Annotated[str, typer.Argument(help="Repository ID")],
    name: Annotated[str | None, typer.Option(help="Filter by symbol name")] = None,
    file_path: Annotated[str | None, typer.Option(help="Filter by relative file path")] = None,
    symbol_type: Annotated[str | None, typer.Option(help="Filter by symbol type")] = None,
    limit: Annotated[int, typer.Option(help="Maximum symbols")] = 200,
) -> None:
    """List indexed repository symbols."""

    if not 1 <= limit <= 1000:
        raise typer.BadParameter("limit must be between 1 and 1000")
    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = RepositoryService(session, database, settings)
            symbols, total = service.list_symbols(
                repository_id,
                name=name,
                file_path=file_path,
                symbol_type=symbol_type,
                limit=limit,
            )
            payload = [
                SymbolResponse.model_validate(symbol).model_dump(mode="json") for symbol in symbols
            ]
        _print_json({"repository_id": repository_id, "total": total, "symbols": payload})


@repo_cli.command("search")
def search_repository(
    repository_id: Annotated[str, typer.Argument(help="Repository ID")],
    query: Annotated[str, typer.Argument(help="Natural language or code query")],
    limit: Annotated[int, typer.Option(help="Maximum results")] = 10,
) -> None:
    """Search repository symbols and code with explainable ranking."""

    if not 1 <= limit <= 100:
        raise typer.BadParameter("limit must be between 1 and 100")
    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = RepositoryService(session, database, settings)
            result = service.search(repository_id, query, limit=limit)
        _print_json(result.model_dump(mode="json"))


@repo_cli.command("dependencies")
def show_dependencies(
    repository_id: Annotated[str, typer.Argument(help="Repository ID")],
    module: Annotated[str | None, typer.Option(help="Module name to traverse")] = None,
    file_path: Annotated[str | None, typer.Option(help="Relative Python file path")] = None,
    depth: Annotated[int, typer.Option(help="Traversal depth")] = 1,
    direction: Annotated[str, typer.Option(help="out, in, or both")] = "out",
) -> None:
    """Show the static Python import dependency graph."""

    if direction not in {"out", "in", "both"}:
        raise typer.BadParameter("direction must be out, in, or both")
    if not 0 <= depth <= 25:
        raise typer.BadParameter("depth must be between 0 and 25")
    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = RepositoryService(session, database, settings)
            result = service.dependency_graph(
                repository_id,
                module=module,
                file_path=file_path,
                depth=depth,
                direction=direction,  # type: ignore[arg-type]
            )
        _print_json(result.model_dump(mode="json"))


@repo_cli.command("summary")
def repository_summary(
    repository_id: Annotated[str, typer.Argument(help="Repository ID")],
) -> None:
    """Show repository index summary and language distribution."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = RepositoryService(session, database, settings)
            summary = service.summary(repository_id)
        _print_json(summary)


@agent_cli.command("run")
def run_agent_task(
    repository_id: Annotated[str, typer.Option(help="Indexed repository ID")],
    task: Annotated[str, typer.Option(help="Repository analysis task description")],
) -> None:
    """Run a repository analysis task through the agent loop."""

    with _cli_errors(), _database() as (database, settings):
        registry = build_agent_tool_registry()
        registry.freeze()
        service = AgentService(registry, database, settings)
        result = service.submit(task, repository_id=repository_id)
        _print_json(
            {
                "task_id": result.task_id,
                "status": result.status.value,
                "final_answer": result.final_answer,
                "iterations": result.iterations,
                "tool_calls": result.tool_calls,
                "duration_ms": result.duration_ms,
                "tool_call_summary": [
                    summary.model_dump(mode="json") for summary in result.tool_call_summary
                ],
                "termination_reason": result.termination_reason,
                "error": result.error,
            }
        )


@workspace_cli.command("create")
def create_workspace(
    repository_id: Annotated[str, typer.Option(help="Indexed repository ID")],
) -> None:
    """Snapshot a repository into a new isolated workspace."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = WorkspaceService(session, database, settings)
            record = service.create(repository_id)
        _print_json(record.model_dump(mode="json"))


@workspace_cli.command("inspect")
def inspect_workspace(
    workspace_id: Annotated[str, typer.Option(help="Workspace ID")],
) -> None:
    """Show workspace metadata."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = WorkspaceService(session, database, settings)
            record = service.get(workspace_id)
        _print_json(record.model_dump(mode="json"))


@workspace_cli.command("files")
def list_workspace_files(
    workspace_id: Annotated[str, typer.Option(help="Workspace ID")],
) -> None:
    """List current workspace files with content hashes."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = WorkspaceService(session, database, settings)
            files = service.list_files(workspace_id)
        _print_json(
            {
                "workspace_id": workspace_id,
                "total": len(files),
                "files": [file.model_dump(mode="json") for file in files],
            }
        )


@patch_cli.command("preview")
def preview_patch(
    patch_id: Annotated[str, typer.Option(help="Patch ID")],
) -> None:
    """Show a patch's unified diff without applying it."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = PatchService(session, database, settings)
            preview = service.preview(patch_id)
        _print_json(preview.model_dump(mode="json"))


@patch_cli.command("validate")
def validate_patch(
    patch_id: Annotated[str, typer.Option(help="Patch ID")],
) -> None:
    """Validate a patch against the current workspace state."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = PatchService(session, database, settings)
            report = service.validate(patch_id)
        _print_json(report.model_dump(mode="json"))


@patch_cli.command("approve")
def approve_patch(
    patch_id: Annotated[str, typer.Option(help="Patch ID")],
) -> None:
    """Approve a pending patch."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = PatchService(session, database, settings)
            record = service.approve(patch_id)
        _print_json(record.model_dump(mode="json"))


@patch_cli.command("apply")
def apply_patch(
    patch_id: Annotated[str, typer.Option(help="Patch ID")],
) -> None:
    """Apply an approved patch to its workspace."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = PatchService(session, database, settings)
            record = service.apply(patch_id)
        _print_json(record.model_dump(mode="json"))


@patch_cli.command("rollback")
def rollback_patch(
    patch_id: Annotated[str, typer.Option(help="Patch ID")],
) -> None:
    """Roll back an applied patch."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = PatchService(session, database, settings)
            record = service.rollback(patch_id)
        _print_json(record.model_dump(mode="json"))


@testing_cli.command("discover")
def discover_tests(
    workspace_id: Annotated[str, typer.Option(help="Workspace ID")],
) -> None:
    """Discover pytest/unittest tests in a workspace without executing code."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = TestingService(session, database, settings)
            report = service.discover(workspace_id)
        _print_json(report.model_dump(mode="json"))


@testing_cli.command("run")
def run_tests(
    workspace_id: Annotated[str, typer.Option(help="Workspace ID")],
    framework: Annotated[str, typer.Option(help="pytest or unittest")] = "pytest",
    target: Annotated[
        str | None, typer.Option(help="Test file, directory, node ID, or module")
    ] = None,
    patch_id: Annotated[str | None, typer.Option(help="Patch ID to associate")] = None,
) -> None:
    """Run tests in a secure sandbox and persist the result."""

    if framework not in {"pytest", "unittest"}:
        raise typer.BadParameter("framework must be pytest or unittest")
    mode = _infer_mode(framework, target)
    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = TestingService(session, database, settings)
            record = service.run(
                workspace_id,
                TestFramework(framework),
                mode=mode,
                target=target,
                patch_id=patch_id,
            )
        _print_json(record.model_dump(mode="json"))


@testing_cli.command("status")
def test_run_status(
    run_id: Annotated[str, typer.Option(help="Test run ID")],
) -> None:
    """Show metadata for a persisted test run."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = TestingService(session, database, settings)
            record = service.get(run_id)
        _print_json(record.model_dump(mode="json"))


@testing_cli.command("logs")
def test_run_logs(
    run_id: Annotated[str, typer.Option(help="Test run ID")],
) -> None:
    """Show the captured stdout/stderr for a test run."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = TestingService(session, database, settings)
            logs = service.get_logs(run_id)
        _print_json(logs.model_dump(mode="json"))


@testing_cli.command("analyze")
def analyze_test_run(
    run_id: Annotated[str, typer.Option(help="Test run ID")],
) -> None:
    """Analyze a test run's failures and correlate them with patch files."""

    with _cli_errors(), _database() as (database, settings):
        with database.session_scope() as session:
            service = TestingService(session, database, settings)
            report = service.analyze(run_id)
        _print_json(report.model_dump(mode="json"))


cli.add_typer(repo_cli, name="repo")
cli.add_typer(agent_cli, name="agent")
cli.add_typer(workspace_cli, name="workspace")
cli.add_typer(patch_cli, name="patch")
cli.add_typer(testing_cli, name="testing")


def main() -> None:
    """Console-script entry point."""

    cli()


if __name__ == "__main__":
    main()
