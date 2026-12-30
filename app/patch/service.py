"""Approval-gated patch creation, validation, application, and rollback.

Every mutation funnels through :class:`PatchService`, which enforces the
approval workflow and records an audit trail. Application is best-effort
atomic: all affected files are backed up first, and any mid-apply failure
restores them before marking the patch ``FAILED``.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import (
    PatchApplyError,
    PatchApprovalRequiredError,
    PatchConflictError,
    PatchNotFoundError,
    PatchStateError,
    PatchValidationError,
    WorkspaceFileError,
    WorkspacePathError,
)
from app.patch.diff import render_unified_diff
from app.patch.models import (
    Patch,
    PatchAuditRecord,
    PatchChangeInput,
    PatchChangeRecord,
    PatchFileChange,
    PatchIssue,
    PatchOperation,
    PatchPreview,
    PatchRecord,
    PatchStatus,
    PatchValidationReport,
)
from app.workspace.paths import (
    INTERNAL_DIRECTORY,
    ensure_not_sensitive,
    is_sensitive_relative_path,
    normalize_relative_path,
    resolve_workspace_file,
)
from app.workspace.service import WorkspaceService


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class PatchService:
    """Patch use cases independent of HTTP and CLI presentation."""

    def __init__(
        self,
        session: Session,
        database: DatabaseManager,
        settings: Settings,
    ) -> None:
        self.session = session
        self.database = database
        self.settings = settings
        self._workspace = WorkspaceService(session, database, settings)

    # ------------------------------------------------------------------
    # Creation and inspection
    # ------------------------------------------------------------------

    def create(
        self,
        workspace_id: str,
        description: str | None,
        changes: list[PatchChangeInput],
    ) -> PatchPreview:
        """Record a new ``PENDING_APPROVAL`` patch against current workspace state."""

        if not changes:
            raise PatchValidationError("Patch must contain at least one change")
        if len(changes) > self.settings.patch_max_files:
            raise PatchValidationError(
                "Patch exceeds the maximum number of file changes",
                details={"max_files": self.settings.patch_max_files},
            )

        workspace_dir = self._workspace.get_directory(workspace_id)

        diff_entries: list[tuple[PatchOperation, str, str, str]] = []
        change_rows: list[PatchFileChange] = []
        seen_paths: set[str] = set()
        total_bytes = 0

        for change in changes:
            path = normalize_relative_path(change.path)
            ensure_not_sensitive(path)
            if path in seen_paths:
                raise PatchValidationError(
                    "Patch contains duplicate file paths",
                    details={"path": path},
                )
            seen_paths.add(path)

            content = change.content
            if content is not None and "\x00" in content:
                raise PatchValidationError(
                    "Patch content must not be binary",
                    details={"path": path},
                )

            size = len(content.encode("utf-8")) if content is not None else 0
            if size > self.settings.patch_max_file_bytes:
                raise PatchValidationError(
                    "Change content exceeds the maximum file size",
                    details={"path": path, "max_file_bytes": self.settings.patch_max_file_bytes},
                )
            total_bytes += size
            if total_bytes > self.settings.patch_max_total_bytes:
                raise PatchValidationError(
                    "Patch exceeds the maximum total size",
                    details={"max_total_bytes": self.settings.patch_max_total_bytes},
                )

            before_hash: str | None
            before_text: str
            after_hash: str | None
            after_text: str

            if change.operation is PatchOperation.CREATE:
                target = resolve_workspace_file(workspace_dir, path, must_exist=False)
                if target.exists():
                    raise PatchValidationError(
                        "Cannot create a file that already exists",
                        details={"path": path},
                    )
                before_hash, before_text, after_text = None, "", content or ""
                after_hash = _sha256(after_text.encode("utf-8"))
            else:
                before_hash, before_text = self._read_before(workspace_dir, path)
                if change.operation is PatchOperation.DELETE:
                    after_hash, after_text = None, ""
                else:
                    after_text = content or ""
                    after_hash = _sha256(after_text.encode("utf-8"))

            diff_entries.append((change.operation, path, before_text, after_text))
            change_rows.append(
                PatchFileChange(
                    operation=change.operation.value,
                    relative_path=path,
                    before_hash=before_hash,
                    after_hash=after_hash,
                    content=(after_text if change.operation is not PatchOperation.DELETE else None),
                )
            )

        patch = Patch(
            id=uuid4().hex,
            workspace_id=workspace_id,
            status=PatchStatus.PENDING_APPROVAL,
            description=description,
            change_count=len(change_rows),
            diff=render_unified_diff(diff_entries),
        )
        self.session.add(patch)
        self.session.flush()
        for row in change_rows:
            row.patch_id = patch.id
            self.session.add(row)
        self.session.add(
            PatchAuditRecord(
                patch_id=patch.id,
                action="created",
                from_status=None,
                to_status=PatchStatus.PENDING_APPROVAL.value,
            )
        )
        self.session.flush()
        return self.preview(patch.id)

    def get(self, patch_id: str) -> PatchRecord:
        """Return patch metadata or raise a domain 404."""

        return _patch_record(self._get_row(patch_id))

    def preview(self, patch_id: str) -> PatchPreview:
        """Return the stored unified diff and per-file change summary."""

        patch = self._get_row(patch_id)
        changes = tuple(
            PatchChangeRecord(
                operation=change.operation,
                path=change.relative_path,
                before_hash=change.before_hash,
                after_hash=change.after_hash,
            )
            for change in patch.changes
        )
        return PatchPreview(
            patch_id=patch.id,
            workspace_id=patch.workspace_id,
            status=patch.status,
            description=patch.description,
            change_count=patch.change_count,
            diff=patch.diff,
            changes=changes,
            created_at=patch.created_at,
            updated_at=patch.updated_at,
        )

    def validate(self, patch_id: str) -> PatchValidationReport:
        """Re-validate a patch against the current workspace state."""

        patch = self._get_row(patch_id)
        workspace_dir = self._workspace.get_directory(patch.workspace_id)
        issues = self._validation_issues(workspace_dir, patch.changes)
        return PatchValidationReport(
            patch_id=patch.id,
            valid=not issues,
            issues=tuple(issues),
        )

    # ------------------------------------------------------------------
    # Approval (user-only operations)
    # ------------------------------------------------------------------

    def approve(self, patch_id: str) -> PatchRecord:
        """Approve a pending patch for application."""

        patch = self._get_row(patch_id)
        if patch.status != PatchStatus.PENDING_APPROVAL.value:
            raise PatchStateError(f"Only a pending patch can be approved, not '{patch.status}'")
        return self._transition(patch, PatchStatus.APPROVED, "approved")

    def reject(self, patch_id: str) -> PatchRecord:
        """Reject a pending patch."""

        patch = self._get_row(patch_id)
        if patch.status != PatchStatus.PENDING_APPROVAL.value:
            raise PatchStateError(f"Only a pending patch can be rejected, not '{patch.status}'")
        return self._transition(patch, PatchStatus.REJECTED, "rejected")

    # ------------------------------------------------------------------
    # Application and rollback
    # ------------------------------------------------------------------

    def apply(self, patch_id: str) -> PatchRecord:
        """Apply an approved patch to its workspace with best-effort atomicity."""

        patch = self._get_row(patch_id)
        if patch.status == PatchStatus.PENDING_APPROVAL.value:
            raise PatchApprovalRequiredError("Patch must be approved before it can be applied")
        if patch.status != PatchStatus.APPROVED.value:
            raise PatchStateError(f"Cannot apply a patch in status '{patch.status}'")

        workspace_dir = self._workspace.get_directory(patch.workspace_id)
        changes = list(patch.changes)
        issues = self._validation_issues(workspace_dir, changes)
        if issues:
            issue = issues[0]
            raise PatchConflictError(
                f"Patch no longer applies: {issue.message}",
                details={"path": issue.path, "code": issue.code},
            )

        try:
            self._backup(changes, workspace_dir, patch.id)
            self._apply_changes(changes, workspace_dir)
        except Exception as exc:
            # Compensate on the real filesystem, then persist the FAILED status.
            # Returning (rather than raising) lets the caller's transaction commit
            # the terminal status while the exception would have rolled it back.
            self._restore_changes(changes, workspace_dir, patch.id)
            return self._transition(
                patch,
                PatchStatus.FAILED,
                "apply_failed",
                detail=type(exc).__name__,
            )

        return self._transition(patch, PatchStatus.APPLIED, "applied")

    def rollback(self, patch_id: str) -> PatchRecord:
        """Restore the workspace to its pre-application state."""

        patch = self._get_row(patch_id)
        if patch.status != PatchStatus.APPLIED.value:
            raise PatchStateError(f"Cannot roll back a patch in status '{patch.status}'")

        workspace_dir = self._workspace.get_directory(patch.workspace_id)
        changes = list(patch.changes)
        for change in changes:
            self._verify_after_state(workspace_dir, change)

        try:
            self._restore_changes(changes, workspace_dir, patch.id)
        except Exception as exc:
            raise PatchApplyError("Rollback could not restore the previous content") from exc

        return self._transition(patch, PatchStatus.ROLLED_BACK, "rolled_back")

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _get_row(self, patch_id: str) -> Patch:
        patch = self.session.get(Patch, patch_id)
        if patch is None:
            raise PatchNotFoundError("Patch was not found")
        return patch

    def _transition(
        self,
        patch: Patch,
        target: PatchStatus,
        action: str,
        *,
        detail: str | None = None,
    ) -> PatchRecord:
        previous = patch.status
        patch.status = target.value
        self.session.add(
            PatchAuditRecord(
                patch_id=patch.id,
                action=action,
                from_status=previous,
                to_status=target.value,
                detail=detail,
            )
        )
        self.session.flush()
        return _patch_record(patch)

    def _read_before(self, workspace_dir: Path, path: str) -> tuple[str, str]:
        """Return the current file's SHA-256 and decoded text content."""

        resolved = resolve_workspace_file(workspace_dir, path, must_exist=True)
        data = resolved.read_bytes()
        if b"\x00" in data:
            raise PatchValidationError("Cannot patch a binary file", details={"path": path})
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PatchValidationError(
                "Cannot patch a non-UTF-8 file",
                details={"path": path},
            ) from exc
        return _sha256(data), text

    def _validation_issues(
        self,
        workspace_dir: Path,
        changes: list[PatchFileChange],
    ) -> list[PatchIssue]:
        issues: list[PatchIssue] = []
        for change in changes:
            try:
                resolved = resolve_workspace_file(
                    workspace_dir,
                    change.relative_path,
                    must_exist=(change.operation != PatchOperation.CREATE.value),
                )
            except (WorkspacePathError, WorkspaceFileError, PatchValidationError) as exc:
                issues.append(
                    PatchIssue(code="path_error", message=exc.message, path=change.relative_path)
                )
                continue
            except Exception:  # file missing maps to a path issue
                issues.append(
                    PatchIssue(
                        code="path_error",
                        message="File is not accessible",
                        path=change.relative_path,
                    )
                )
                continue

            if is_sensitive_relative_path(change.relative_path):
                issues.append(
                    PatchIssue(
                        code="sensitive_path",
                        message="Sensitive files are not allowed",
                        path=change.relative_path,
                    )
                )
                continue

            if change.operation == PatchOperation.CREATE.value:
                if resolved.exists():
                    issues.append(
                        PatchIssue(
                            code="path_conflict",
                            message="File already exists",
                            path=change.relative_path,
                        )
                    )
                continue

            data = resolved.read_bytes()
            current_hash = _sha256(data)
            if current_hash != change.before_hash:
                issues.append(
                    PatchIssue(
                        code="hash_mismatch",
                        message="File content changed since the patch was created",
                        path=change.relative_path,
                    )
                )
        return issues

    def _verify_after_state(self, workspace_dir: Path, change: PatchFileChange) -> None:
        operation = change.operation
        if operation == PatchOperation.DELETE.value:
            target = resolve_workspace_file(workspace_dir, change.relative_path, must_exist=False)
            if target.exists():
                raise PatchConflictError(
                    "File has been recreated since the patch was applied",
                    details={"path": change.relative_path},
                )
            return

        target = resolve_workspace_file(workspace_dir, change.relative_path, must_exist=True)
        current_hash = _sha256(target.read_bytes())
        if current_hash != change.after_hash:
            raise PatchConflictError(
                "File has been modified since the patch was applied",
                details={"path": change.relative_path},
            )

    def _backup_path(self, workspace_dir: Path, patch_id: str, path: str) -> Path:
        return workspace_dir / INTERNAL_DIRECTORY / "backups" / patch_id / Path(*path.split("/"))

    def _backup(self, changes: list[PatchFileChange], workspace_dir: Path, patch_id: str) -> None:
        for change in changes:
            if change.operation == PatchOperation.CREATE.value:
                continue
            source = resolve_workspace_file(workspace_dir, change.relative_path, must_exist=True)
            destination = self._backup_path(workspace_dir, patch_id, change.relative_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)

    def _apply_changes(self, changes: list[PatchFileChange], workspace_dir: Path) -> None:
        for change in changes:
            target = resolve_workspace_file(
                workspace_dir,
                change.relative_path,
                must_exist=False,
            )
            if change.operation == PatchOperation.DELETE.value:
                target.unlink(missing_ok=False)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((change.content or "").encode("utf-8"))

    def _restore_changes(
        self,
        changes: list[PatchFileChange],
        workspace_dir: Path,
        patch_id: str,
    ) -> None:
        for change in changes:
            target = resolve_workspace_file(
                workspace_dir,
                change.relative_path,
                must_exist=False,
            )
            if change.operation == PatchOperation.CREATE.value:
                target.unlink(missing_ok=True)
                continue
            backup = self._backup_path(workspace_dir, patch_id, change.relative_path)
            if not backup.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(backup, target)


def _patch_record(patch: Patch) -> PatchRecord:
    return PatchRecord(
        patch_id=patch.id,
        workspace_id=patch.workspace_id,
        status=patch.status,
        description=patch.description,
        change_count=patch.change_count,
        created_at=patch.created_at,
        updated_at=patch.updated_at,
    )
