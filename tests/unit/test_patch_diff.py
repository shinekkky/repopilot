"""Unit tests for unified-diff rendering."""

from __future__ import annotations

import pytest
from app.patch.diff import render_unified_diff
from app.patch.models import PatchOperation

pytestmark = pytest.mark.unit


def test_modify_diff_has_standard_headers() -> None:
    diff = render_unified_diff(
        [(PatchOperation.MODIFY, "app/main.py", "a = 1\nb = 2\n", "a = 1\nb = 3\n")]
    )

    assert "--- a/app/main.py" in diff
    assert "+++ b/app/main.py" in diff
    assert "@@" in diff
    assert " a = 1" in diff
    assert "-b = 2" in diff
    assert "+b = 3" in diff


def test_create_diff_uses_dev_null() -> None:
    diff = render_unified_diff([(PatchOperation.CREATE, "new.py", "", "print('hi')\n")])

    assert "--- /dev/null" in diff
    assert "+++ b/new.py" in diff
    assert "+print('hi')" in diff


def test_delete_diff_uses_dev_null() -> None:
    diff = render_unified_diff([(PatchOperation.DELETE, "old.py", "print('x')\n", "")])

    assert "--- a/old.py" in diff
    assert "+++ /dev/null" in diff
    assert "-print('x')" in diff


def test_multi_file_diff_is_concatenated() -> None:
    diff = render_unified_diff(
        [
            (PatchOperation.CREATE, "a.py", "", "x = 1\n"),
            (PatchOperation.CREATE, "b.py", "", "y = 2\n"),
        ]
    )

    assert "+++ b/a.py" in diff
    assert "+++ b/b.py" in diff
