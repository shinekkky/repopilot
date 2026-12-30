"""Patch HTTP routes.

Approval, application, and rollback are explicit user operations. The agent
never calls these routes; it only creates proposals and reads their status.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.dependencies import AppDatabase, AppSettings, DatabaseSession
from app.api.schemas.patch import (
    PatchCreateRequest,
    PatchPreview,
    PatchRecord,
    PatchValidationReport,
)
from app.patch.service import PatchService
from app.services.factory import build_patch_service

router = APIRouter(prefix="/patches", tags=["patches"])


def get_patch_service(
    session: DatabaseSession,
    database: AppDatabase,
    settings: AppSettings,
) -> PatchService:
    """Build the patch use-case service for a request."""

    return build_patch_service(session, database, settings)


PatchServiceDep = Annotated[PatchService, Depends(get_patch_service)]


@router.post(
    "",
    response_model=PatchPreview,
    status_code=status.HTTP_200_OK,
    summary="Create a pending-approval patch",
)
def create_patch(payload: PatchCreateRequest, service: PatchServiceDep) -> PatchPreview:
    """Record a patch proposal with its unified diff. Nothing is applied yet."""

    return service.create(payload.workspace_id, payload.description, payload.changes)


@router.get(
    "/{patch_id}",
    response_model=PatchRecord,
    summary="Get patch status",
)
def get_patch(patch_id: str, service: PatchServiceDep) -> PatchRecord:
    """Return the current lifecycle status of a patch."""

    return service.get(patch_id)


@router.get(
    "/{patch_id}/preview",
    response_model=PatchPreview,
    summary="Preview a patch's unified diff",
)
def preview_patch(patch_id: str, service: PatchServiceDep) -> PatchPreview:
    """Return the stored unified diff without applying it."""

    return service.preview(patch_id)


@router.post(
    "/{patch_id}/validate",
    response_model=PatchValidationReport,
    summary="Validate a patch against current workspace state",
)
def validate_patch(patch_id: str, service: PatchServiceDep) -> PatchValidationReport:
    """Re-validate hashes and paths without mutating anything."""

    return service.validate(patch_id)


@router.post(
    "/{patch_id}/approve",
    response_model=PatchRecord,
    summary="Approve a pending patch",
)
def approve_patch(patch_id: str, service: PatchServiceDep) -> PatchRecord:
    """Approve a patch. Only an approved patch may be applied."""

    return service.approve(patch_id)


@router.post(
    "/{patch_id}/reject",
    response_model=PatchRecord,
    summary="Reject a pending patch",
)
def reject_patch(patch_id: str, service: PatchServiceDep) -> PatchRecord:
    """Reject a pending patch."""

    return service.reject(patch_id)


@router.post(
    "/{patch_id}/apply",
    response_model=PatchRecord,
    summary="Apply an approved patch",
)
def apply_patch(patch_id: str, service: PatchServiceDep) -> PatchRecord:
    """Apply an approved patch to its workspace."""

    return service.apply(patch_id)


@router.post(
    "/{patch_id}/rollback",
    response_model=PatchRecord,
    summary="Roll back an applied patch",
)
def rollback_patch(patch_id: str, service: PatchServiceDep) -> PatchRecord:
    """Restore the workspace to its pre-application state."""

    return service.rollback(patch_id)
