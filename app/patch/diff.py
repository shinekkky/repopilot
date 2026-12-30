"""Standard unified-diff rendering for patch previews."""

from __future__ import annotations

import difflib

from app.patch.models import PatchOperation


def _change_diff(
    operation: PatchOperation,
    path: str,
    before_content: str,
    after_content: str,
) -> str:
    """Render one file change as a unified diff fragment."""

    if operation is PatchOperation.CREATE:
        fromfile, tofile = "/dev/null", f"b/{path}"
        before, after = "", after_content
    elif operation is PatchOperation.DELETE:
        fromfile, tofile = f"a/{path}", "/dev/null"
        before, after = before_content, ""
    else:  # MODIFY
        fromfile, tofile = f"a/{path}", f"b/{path}"
        before, after = before_content, after_content

    lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=fromfile,
        tofile=tofile,
        lineterm="\n",
    )
    return "".join(lines)


def render_unified_diff(
    changes: list[tuple[PatchOperation, str, str, str]],
) -> str:
    """Render a multi-file patch as one unified diff document.

    Each entry is ``(operation, path, before_content, after_content)``. Fragments
    are concatenated in order; each already ends with a newline.
    """

    return "".join(
        _change_diff(operation, path, before, after) for operation, path, before, after in changes
    )
