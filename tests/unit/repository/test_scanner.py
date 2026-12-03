"""Repository scanner security and boundary tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from app.repository.exceptions import RepositoryPathError
from app.repository.file_classifier import FileCategory
from app.repository.scanner import RepositoryScanner, ScanOptions, ScanStatus

pytestmark = pytest.mark.security


def test_scan_normal_repository(make_repo: object) -> None:
    root = make_repo(
        {
            "pkg/service.py": "def run() -> None:\n    pass\n",
            "README.md": "# Demo\n",
            "config/app.yaml": "debug: true\n",
            "asset.json": b"abc\x00def",
            ".env": "SECRET=value",
            ".venv/lib.py": "ignored",
            "image.png": b"png",
        }
    )

    result = RepositoryScanner().scan(root)

    by_path = {file.relative_path: file for file in result.files}
    assert set(by_path) == {"pkg/service.py", "README.md", "config/app.yaml", "asset.json"}
    assert by_path["pkg/service.py"].scan_status is ScanStatus.OK
    assert by_path["pkg/service.py"].content.replace("\r\n", "\n") == (
        "def run() -> None:\n    pass\n"
    )
    assert by_path["pkg/service.py"].language == "python"
    assert len(by_path["pkg/service.py"].content_hash or "") == 64
    assert by_path["asset.json"].scan_status is ScanStatus.BINARY
    assert by_path["asset.json"].is_binary is True
    assert result.files_filtered >= 2
    assert result.duration_ms >= 0


def test_scan_empty_repository(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()

    result = RepositoryScanner().scan(root)

    assert result.files == []
    assert result.truncated is False


def test_scan_missing_path(tmp_path: Path) -> None:
    with pytest.raises(RepositoryPathError, match="does not exist"):
        RepositoryScanner().scan(tmp_path / "missing")


def test_scan_rejects_file_path(tmp_path: Path) -> None:
    file_path = tmp_path / "file.py"
    file_path.write_text("x = 1\n", encoding="utf-8")

    with pytest.raises(RepositoryPathError, match="directory"):
        RepositoryScanner().scan(file_path)


def test_scan_rejects_filesystem_root() -> None:
    with pytest.raises(RepositoryPathError, match="filesystem root"):
        RepositoryScanner.resolve_root(Path(Path.cwd().anchor))


def test_scan_skips_sensitive_files_without_reading_them(
    make_repo: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = make_repo({".env": "SECRET=value", "app.py": "x = 1\n"})
    original_read_bytes = Path.read_bytes

    def guarded_read_bytes(path: Path) -> bytes:
        if path.name.startswith(".env"):
            raise AssertionError("sensitive file content must not be read")
        return original_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", guarded_read_bytes)

    result = RepositoryScanner().scan(root)

    assert [file.relative_path for file in result.files] == ["app.py"]


def test_scan_skips_symlinks(make_repo: object) -> None:
    root = make_repo({"target.py": "x = 1\n"})
    link = root / "link.py"
    try:
        link.symlink_to(root / "target.py")
    except OSError:
        pytest.skip("Symbolic links are not available in this environment")

    result = RepositoryScanner().scan(root)

    assert [file.relative_path for file in result.files] == ["target.py"]
    assert result.symlinks_skipped == 1
    assert any(warning.code == "symlink_skipped" for warning in result.warnings)


def test_scan_size_limit(make_repo: object) -> None:
    root = make_repo({"large.py": "x" * 200})

    result = RepositoryScanner(options=ScanOptions(max_file_bytes=50)).scan(root)

    assert result.files[0].scan_status is ScanStatus.SKIPPED_TOO_LARGE
    assert result.files[0].content is None
    assert any(warning.code == "file_too_large" for warning in result.warnings)


def test_scan_invalid_utf8(make_repo: object) -> None:
    root = make_repo({"bad.py": b"def run(:\n\xff\xfe"})

    result = RepositoryScanner().scan(root)

    assert result.files[0].scan_status is ScanStatus.ERROR
    assert "UTF-8" in (result.files[0].error_message or "")
    assert any(warning.code == "file_decode_failed" for warning in result.warnings)


def test_scan_max_files_sets_truncated(make_repo: object) -> None:
    root = make_repo({"a.py": "a = 1\n", "b.py": "b = 2\n", "c.py": "c = 3\n"})

    result = RepositoryScanner(options=ScanOptions(max_files=2)).scan(root)

    assert len(result.files) == 2
    assert result.truncated is True
    assert any(warning.code == "file_limit_reached" for warning in result.warnings)


def test_scan_max_depth(make_repo: object) -> None:
    root = make_repo({"root.py": "x = 1\n", "nested/deep.py": "y = 2\n"})

    result = RepositoryScanner(options=ScanOptions(max_scan_depth=0)).scan(root)

    assert [file.relative_path for file in result.files] == ["root.py"]
    assert any(warning.code == "max_depth_reached" for warning in result.warnings)


def test_scan_hidden_directory_option(make_repo: object) -> None:
    root = make_repo({".hidden/module.py": "x = 1\n", "visible.py": "y = 2\n"})

    default_result = RepositoryScanner().scan(root)
    included_result = RepositoryScanner(options=ScanOptions(include_hidden=True)).scan(root)

    assert [file.relative_path for file in default_result.files] == ["visible.py"]
    assert {file.relative_path for file in included_result.files} == {
        ".hidden/module.py",
        "visible.py",
    }


def test_scan_extra_excluded_directory(make_repo: object) -> None:
    root = make_repo({"generated/code.py": "x = 1\n", "src/app.py": "y = 2\n"})

    result = RepositoryScanner(
        options=ScanOptions(extra_excluded_directories=frozenset({"generated"}))
    ).scan(root)

    assert [file.relative_path for file in result.files] == ["src/app.py"]


def test_scan_unreadable_directory_is_non_fatal(
    make_repo: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = make_repo({"locked/secret.py": "x = 1\n", "ok.py": "y = 2\n"})
    original_scandir = os.scandir

    def guarded_scandir(path: str | os.PathLike[str]) -> object:
        if Path(path).name == "locked":
            raise PermissionError("denied")
        return original_scandir(path)

    monkeypatch.setattr("app.repository.scanner.os.scandir", guarded_scandir)

    result = RepositoryScanner().scan(root)

    assert [file.relative_path for file in result.files] == ["ok.py"]
    assert any(warning.code == "directory_unreadable" for warning in result.warnings)


def test_scan_unreadable_file_is_recorded(
    make_repo: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = make_repo({"denied.py": "x = 1\n"})
    original_read_bytes = Path.read_bytes

    def guarded_read_bytes(path: Path) -> bytes:
        if path.name == "denied.py":
            raise PermissionError("denied")
        return original_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", guarded_read_bytes)

    result = RepositoryScanner().scan(root)

    assert result.files[0].scan_status is ScanStatus.ERROR
    assert any(warning.code == "file_read_failed" for warning in result.warnings)


def test_scan_does_not_execute_repository_code(make_repo: object, tmp_path: Path) -> None:
    marker = tmp_path / "executed.txt"
    root = make_repo(
        {
            "setup.py": f"from pathlib import Path\nPath({str(marker)!r}).write_text('run')\n",
        }
    )

    result = RepositoryScanner().scan(root)

    assert result.files[0].classification is FileCategory.BUILD_SCRIPT
    assert marker.exists() is False


def test_scan_options_reject_invalid_bounds() -> None:
    with pytest.raises(ValueError):
        ScanOptions(max_files=0)
