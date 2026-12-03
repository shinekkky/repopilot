"""Safe, non-executing repository scanner."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field

from app.repository.exceptions import RepositoryPathError
from app.repository.file_classifier import (
    FileCategory,
    Language,
    classify_repository_file,
    language_for_path,
)
from app.repository.filters import RepositoryPathFilter, resolve_within_root


class ScanStatus(StrEnum):
    """Outcome of reading one repository file."""

    OK = "ok"
    BINARY = "binary"
    SKIPPED_TOO_LARGE = "skipped_too_large"
    ERROR = "error"


class ScanWarning(BaseModel):
    """Non-fatal issue encountered while scanning."""

    model_config = ConfigDict(frozen=True)

    code: str
    message: str
    relative_path: str | None = None


class ScannedFile(BaseModel):
    """One supported file discovered in a repository.

    ``absolute_path`` and ``content`` are internal scan data. API schemas must
    map only the public fields and never serialize this model directly.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    relative_path: str
    absolute_path: Path
    extension: str
    language: Language
    classification: FileCategory
    file_size: int
    last_modified: datetime
    content_hash: str | None
    is_binary: bool
    scan_status: ScanStatus
    error_message: str | None = None
    content: str | None = Field(default=None, repr=False)


class ScanOptions(BaseModel):
    """Bounded scanner configuration."""

    model_config = ConfigDict(frozen=True)

    max_files: int = Field(default=5000, ge=1, le=100_000)
    max_file_bytes: int = Field(default=1_000_000, ge=1, le=100_000_000)
    max_scan_depth: int = Field(default=40, ge=0, le=500)
    include_hidden: bool = False
    extra_excluded_directories: frozenset[str] = frozenset()
    included_suffixes: frozenset[str] | None = None


class ScanResult(BaseModel):
    """Complete result of a repository scan."""

    model_config = ConfigDict(frozen=True)

    root_path: Path
    files: list[ScannedFile]
    warnings: list[ScanWarning]
    files_scanned: int
    files_filtered: int
    symlinks_skipped: int
    directories_visited: int
    truncated: bool
    duration_ms: float


class _ScanLimitReached(RuntimeError):
    """Internal sentinel used to stop a scan at max_files."""


class RepositoryScanner:
    """Traverse a repository without executing any code from it."""

    def __init__(
        self,
        *,
        options: ScanOptions | None = None,
        path_filter: RepositoryPathFilter | None = None,
    ) -> None:
        self.options = options or ScanOptions()
        self.path_filter = path_filter or RepositoryPathFilter(
            included_suffixes=self.options.included_suffixes,
            extra_excluded_directories=set(self.options.extra_excluded_directories),
            include_hidden=self.options.include_hidden,
        )

    @staticmethod
    def resolve_root(root_path: str | Path) -> Path:
        """Resolve and validate a repository root without exposing it publicly."""

        candidate = Path(root_path).expanduser()
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, OSError) as exc:
            raise RepositoryPathError(
                "Repository path does not exist or is not accessible"
            ) from exc
        if not resolved.is_dir():
            raise RepositoryPathError("Repository path must be an existing directory")
        if resolved == Path(resolved.anchor):
            raise RepositoryPathError("Refusing to scan a filesystem root")
        return resolved

    def scan(self, root_path: str | Path) -> ScanResult:
        """Scan a repository and return supported files with non-fatal warnings."""

        started_at = perf_counter()
        root = self.resolve_root(root_path)
        files: list[ScannedFile] = []
        warnings: list[ScanWarning] = []
        counters = {
            "files_filtered": 0,
            "symlinks_skipped": 0,
            "directories_visited": 0,
        }
        state = {"truncated": False}

        try:
            self._walk_directory(
                root=root,
                directory=root,
                depth=0,
                files=files,
                warnings=warnings,
                counters=counters,
                state=state,
            )
        except _ScanLimitReached:
            state["truncated"] = True
            warnings.append(
                ScanWarning(
                    code="file_limit_reached",
                    message=f"Scan stopped after reaching max_files={self.options.max_files}",
                )
            )

        return ScanResult(
            root_path=root,
            files=files,
            warnings=warnings,
            files_scanned=len(files),
            files_filtered=counters["files_filtered"],
            symlinks_skipped=counters["symlinks_skipped"],
            directories_visited=counters["directories_visited"],
            truncated=state["truncated"],
            duration_ms=round((perf_counter() - started_at) * 1000, 3),
        )

    def _walk_directory(
        self,
        *,
        root: Path,
        directory: Path,
        depth: int,
        files: list[ScannedFile],
        warnings: list[ScanWarning],
        counters: dict[str, int],
        state: dict[str, bool],
    ) -> None:
        counters["directories_visited"] += 1
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name.casefold())
        except OSError as exc:
            relative = self._relative(directory, root)
            warnings.append(
                ScanWarning(
                    code="directory_unreadable",
                    message=f"Unable to read directory ({type(exc).__name__})",
                    relative_path=relative,
                )
            )
            return

        for entry in entries:
            relative = self._relative(Path(entry.path), root)
            try:
                is_symlink = entry.is_symlink()
            except OSError as exc:
                warnings.append(
                    ScanWarning(
                        code="entry_unreadable",
                        message=f"Unable to inspect entry ({type(exc).__name__})",
                        relative_path=relative,
                    )
                )
                continue

            if is_symlink:
                counters["symlinks_skipped"] += 1
                warnings.append(
                    ScanWarning(
                        code="symlink_skipped",
                        message="Symbolic links are not followed during repository scans",
                        relative_path=relative,
                    )
                )
                continue

            try:
                if entry.is_dir(follow_symlinks=False):
                    if self.path_filter.should_exclude_directory(entry.name):
                        continue
                    if depth + 1 > self.options.max_scan_depth:
                        warnings.append(
                            ScanWarning(
                                code="max_depth_reached",
                                message=("Directory skipped because max_scan_depth was reached"),
                                relative_path=relative,
                            )
                        )
                        continue
                    self._walk_directory(
                        root=root,
                        directory=Path(entry.path),
                        depth=depth + 1,
                        files=files,
                        warnings=warnings,
                        counters=counters,
                        state=state,
                    )
                    continue

                if not entry.is_file(follow_symlinks=False):
                    continue
                if not self.path_filter.is_supported_file(entry.name):
                    counters["files_filtered"] += 1
                    continue
                if len(files) >= self.options.max_files:
                    raise _ScanLimitReached

                candidate = Path(entry.path)
                safe_path = resolve_within_root(root, candidate)
                files.append(
                    self._read_file(
                        root=root,
                        path=safe_path,
                        relative_path=relative,
                        warnings=warnings,
                    )
                )
            except _ScanLimitReached:
                raise
            except RepositoryPathError:
                raise
            except OSError as exc:
                warnings.append(
                    ScanWarning(
                        code="entry_unreadable",
                        message=f"Unable to inspect entry ({type(exc).__name__})",
                        relative_path=relative,
                    )
                )

    def _read_file(
        self,
        *,
        root: Path,
        path: Path,
        relative_path: str,
        warnings: list[ScanWarning],
    ) -> ScannedFile:
        classification = classify_repository_file(relative_path)
        extension = path.suffix.casefold()
        language = language_for_path(path)

        try:
            stat = path.stat()
        except OSError as exc:
            warnings.append(
                ScanWarning(
                    code="file_stat_failed",
                    message=f"Unable to stat file ({type(exc).__name__})",
                    relative_path=relative_path,
                )
            )
            return ScannedFile(
                relative_path=relative_path,
                absolute_path=path,
                extension=extension,
                language=language,
                classification=classification.category,
                file_size=0,
                last_modified=datetime.fromtimestamp(0, tz=UTC),
                content_hash=None,
                is_binary=False,
                scan_status=ScanStatus.ERROR,
                error_message=f"Unable to stat file ({type(exc).__name__})",
            )

        last_modified = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
        if stat.st_size > self.options.max_file_bytes:
            warnings.append(
                ScanWarning(
                    code="file_too_large",
                    message=(
                        f"File skipped because it exceeds max_file_bytes="
                        f"{self.options.max_file_bytes}"
                    ),
                    relative_path=relative_path,
                )
            )
            return ScannedFile(
                relative_path=relative_path,
                absolute_path=path,
                extension=extension,
                language=language,
                classification=classification.category,
                file_size=stat.st_size,
                last_modified=last_modified,
                content_hash=None,
                is_binary=False,
                scan_status=ScanStatus.SKIPPED_TOO_LARGE,
                error_message="File exceeds the configured size limit",
            )

        try:
            data = path.read_bytes()
        except OSError as exc:
            warnings.append(
                ScanWarning(
                    code="file_read_failed",
                    message=f"Unable to read file ({type(exc).__name__})",
                    relative_path=relative_path,
                )
            )
            return ScannedFile(
                relative_path=relative_path,
                absolute_path=path,
                extension=extension,
                language=language,
                classification=classification.category,
                file_size=stat.st_size,
                last_modified=last_modified,
                content_hash=None,
                is_binary=False,
                scan_status=ScanStatus.ERROR,
                error_message=f"Unable to read file ({type(exc).__name__})",
            )

        content_hash = hashlib.sha256(data).hexdigest()
        is_binary = b"\x00" in data
        if is_binary:
            return ScannedFile(
                relative_path=relative_path,
                absolute_path=path,
                extension=extension,
                language=language,
                classification=classification.category,
                file_size=stat.st_size,
                last_modified=last_modified,
                content_hash=content_hash,
                is_binary=True,
                scan_status=ScanStatus.BINARY,
            )

        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            warnings.append(
                ScanWarning(
                    code="file_decode_failed",
                    message="File is not valid UTF-8 and was not indexed",
                    relative_path=relative_path,
                )
            )
            return ScannedFile(
                relative_path=relative_path,
                absolute_path=path,
                extension=extension,
                language=language,
                classification=classification.category,
                file_size=stat.st_size,
                last_modified=last_modified,
                content_hash=content_hash,
                is_binary=False,
                scan_status=ScanStatus.ERROR,
                error_message=f"UTF-8 decode error at byte {exc.start}",
            )

        return ScannedFile(
            relative_path=relative_path,
            absolute_path=path,
            extension=extension,
            language=language,
            classification=classification.category,
            file_size=stat.st_size,
            last_modified=last_modified,
            content_hash=content_hash,
            is_binary=False,
            scan_status=ScanStatus.OK,
            content=content,
        )

    @staticmethod
    def _relative(path: Path, root: Path) -> str:
        try:
            return path.relative_to(root).as_posix()
        except ValueError:
            return "."
