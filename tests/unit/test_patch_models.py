"""Unit tests for patch input and status models."""

from __future__ import annotations

import pytest
from app.patch.models import PatchChangeInput, PatchOperation, PatchStatus
from pydantic import ValidationError

pytestmark = pytest.mark.unit


def test_patch_status_values() -> None:
    assert {status.value for status in PatchStatus} == {
        "pending_approval",
        "approved",
        "rejected",
        "applied",
        "failed",
        "rolled_back",
    }


def test_create_change_requires_content() -> None:
    with pytest.raises(ValidationError):
        PatchChangeInput(operation=PatchOperation.CREATE, path="a.py", content=None)


def test_delete_change_forbids_content() -> None:
    with pytest.raises(ValidationError):
        PatchChangeInput(operation=PatchOperation.DELETE, path="a.py", content="x")


def test_modify_change_requires_content() -> None:
    with pytest.raises(ValidationError):
        PatchChangeInput(operation=PatchOperation.MODIFY, path="a.py", content=None)


def test_change_rejects_blank_path() -> None:
    with pytest.raises(ValidationError):
        PatchChangeInput(operation=PatchOperation.CREATE, path="   ", content="x")


def test_change_accepts_operation_from_string() -> None:
    change = PatchChangeInput(operation="create", path="a.py", content="x")

    assert change.operation is PatchOperation.CREATE
