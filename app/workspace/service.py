"""Isolated workspace use cases.

``WorkspaceService`` owns snapshot creation, file listing, reading, and
lifecycle management. It never mutates the original repository: ``create``
copies indexed text files into a new directory under ``settings.workspace_root``
and every later operation is confined to that directory by
:mod:`app.workspace.paths`.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat as stat_module
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import WorkspaceLimitError, WorkspaceNotFoundError
from app.repository.exceptions import RepositoryNotFoundError
from app.repository.models import Repository, RepositoryFile
from app.workspace.models import (
    Workspace,
    WorkspaceFile,
    WorkspaceFileContent,
    WorkspaceFileRecord,
    WorkspaceRecord,
    WorkspaceStatus,
)
from app.workspace.paths import (
    INTERNAL_DIRECTORY,
    ensure_not_sensitive,
    is_sensitive_relative_path,
    normalize_relative_path,
    resolve_workspace_file,
)


def sha256_bytes(data: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of ``data``."""

    return hashlib.sha256(data).hexdigest()


class WorkspaceService:
    """Workspace use cases independent of HTTP and CLI presentation."""

    def __init__(
        self,
        session: Session,
        database: DatabaseManager,
        settings: Settings,
    ) -> None:
        self.session = session
        self.database = database
        self.settings = settings

    def create(self, repository_id: str) -> WorkspaceRecord:
        """Snapshot an indexed repository into a new isolated workspace.

        Only indexed, non-binary, non-sensitive, in-size text files are copied.
        The original repository is only read; nothing is written back to it.
        """

        repository = self.session.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError("Repository was not found")

        source_root = Path(repository.root_path).resolve()
        if not source_root.is_dir():
            raise RepositoryNotFoundError("Repository root directory no longer exists")

        self.settings.workspace_root.mkdir(parents=True, exist_ok=True)
        workspace_id = uuid4().hex
        workspace_dir = self.settings.workspace_root / workspace_id
        workspace_dir.mkdir(parents=True, exist_ok=False)

        files = list(
            self.session.scalars(
                select(RepositoryFile)
                .where(RepositoryFile.repository_id == repository_id)
                .order_by(RepositoryFile.relative_path)
            )
        )

        count = 0
        total_bytes = 0
        snapshot_rows: list[WorkspaceFile] = []
        try:
            for file_row in files:
                relative_path = normalize_relative_path(file_row.relative_path)
                source_path = self._safe_source_path(source_root, relative_path)
                if source_path is None:
                    continue

                try:
                    stat = source_path.stat()
                except OSError:
                    continue
                if not stat_module.S_ISREG(stat.st_mode):
                    continue
                if stat.st_size > self.settings.workspace_max_file_bytes:
                    continue

                data = source_path.read_bytes()
                if b"\x00" in data:
                    continue
                if is_sensitive_relative_path(relative_path):
                    continue

                self._enforce_capacity(count, total_bytes, stat.st_size)
                destination = workspace_dir / Path(*relative_path.split("/"))
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)

                snapshot_rows.append(
                    WorkspaceFile(
                        workspace_id=workspace_id,
                        relative_path=relative_path,
                        content_hash=sha256_bytes(data),
                        file_size=stat.st_size,
                    )
                )
                count += 1
                total_bytes += stat.st_size
        except Exception:
            shutil.rmtree(workspace_dir, ignore_errors=True)
            raise

        workspace = Workspace(
            id=workspace_id,
            repository_id=repository_id,
            status=WorkspaceStatus.ACTIVE,
            file_count=count,
            total_bytes=total_bytes,
        )
        self.session.add(workspace)
        for row in snapshot_rows:
            self.session.add(row)
        self.session.flush()

        return _workspace_record(workspace)

    def get(self, workspace_id: str) -> WorkspaceRecord:
        """Return workspace metadata or raise a domain 404."""

        return _workspace_record(self._get_row(workspace_id))

    def get_directory(self, workspace_id: str) -> Path:
        """Return the resolved on-disk directory for a workspace."""

        self._get_row(workspace_id)
        directory = (self.settings.workspace_root / workspace_id).resolve()
        if not directory.is_dir():
            raise WorkspaceNotFoundError("Workspace directory no longer exists")
        return directory

    def list_files(self, workspace_id: str) -> list[WorkspaceFileRecord]:
        """List current workspace files with live SHA-256 hashes, sorted by path."""

        workspace_dir = self.get_directory(workspace_id)
        records: list[WorkspaceFileRecord] = []
        for relative_path, path in _iter_workspace_files(workspace_dir):
            try:
                stat = path.stat()
                data = path.read_bytes()
            except OSError:
                continue
            records.append(
                WorkspaceFileRecord(
                    relative_path=relative_path,
                    file_size=stat.st_size,
                    content_hash=sha256_bytes(data),
                    is_binary=b"\x00" in data,
                )
            )
        return records

    def read_file(self, workspace_id: str, relative_path: str) -> WorkspaceFileContent:
        """Read one text file from a workspace with path and content safety."""

        workspace_dir = self.get_directory(workspace_id)
        ensure_not_sensitive(normalize_relative_path(relative_path))
        path = resolve_workspace_file(workspace_dir, relative_path, must_exist=True)
        data = path.read_bytes()
        if b"\x00" in data:
            raise WorkspaceNotFoundError("Workspace file is binary and cannot be read as text")
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceNotFoundError("Workspace file is not valid UTF-8") from exc
        normalized = normalize_relative_path(relative_path)
        return WorkspaceFileContent(
            workspace_id=workspace_id,
            path=normalized,
            content=content,
            content_hash=sha256_bytes(data),
            file_size=len(data),
            line_count=content.count("\n") + (1 if content else 0),
        )

    def delete(self, workspace_id: str) -> None:
        """Archive a workspace and remove its on-disk directory."""

        workspace = self._get_row(workspace_id)
        workspace.status = WorkspaceStatus.DELETED
        directory = (self.settings.workspace_root / workspace_id).resolve()
        shutil.rmtree(directory, ignore_errors=True)
        self.session.flush()

    def _get_row(self, workspace_id: str) -> Workspace:
        workspace = self.session.get(Workspace, workspace_id)
        if workspace is None:
            raise WorkspaceNotFoundError("Workspace was not found")
        return workspace

    def _safe_source_path(self, source_root: Path, relative_path: str) -> Path | None:
        candidate = (source_root / Path(*relative_path.split("/"))).resolve(strict=False)
        try:
            candidate.relative_to(source_root)
        except ValueError:
            return None
        if candidate.is_symlink() or not candidate.is_file():
            return None
        return candidate

    def _enforce_capacity(self, count: int, total_bytes: int, incoming: int) -> None:
        if count + 1 > self.settings.workspace_max_files:
            raise WorkspaceLimitError(
                "Workspace exceeds the maximum file count",
                details={"max_files": self.settings.workspace_max_files},
            )
        if total_bytes + incoming > self.settings.workspace_max_total_bytes:
            raise WorkspaceLimitError(
                "Workspace exceeds the maximum total size",
                details={"max_total_bytes": self.settings.workspace_max_total_bytes},
            )


def _workspace_record(workspace: Workspace) -> WorkspaceRecord:
    return WorkspaceRecord(
        workspace_id=workspace.id,
        repository_id=workspace.repository_id,
        status=workspace.status,
        file_count=workspace.file_count,
        total_bytes=workspace.total_bytes,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


def _iter_workspace_files(workspace_dir: Path) -> list[tuple[str, Path]]:
    """Walk a workspace directory, skipping symlinks and internal state."""

    results: list[tuple[str, Path]] = []

    def walk(directory: Path, prefix: str) -> None:
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name.casefold())
        except OSError:
            return
        for entry in entries:
            try:
                is_symlink = entry.is_symlink()
            except OSError:
                continue
            if is_symlink:
                continue
            name = entry.name
            relative = f"{prefix}{name}" if not prefix else f"{prefix}/{name}"
            if entry.is_dir(follow_symlinks=False):
                if name == INTERNAL_DIRECTORY:
                    continue
                walk(Path(entry.path), relative)
            elif entry.is_file(follow_symlinks=False):
                results.append((relative, Path(entry.path)))

    walk(workspace_dir, "")
    return results
