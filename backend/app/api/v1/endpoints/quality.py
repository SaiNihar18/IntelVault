from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_workspace_permission
from app.core.permissions import Permission
from app.models.workspace_membership import WorkspaceMembership
from app.schemas.quality import QualityReport
from app.services import quality_service

router = APIRouter(prefix="/workspaces/{workspace_id}/quality", tags=["quality"])


@router.get("", response_model=QualityReport)
async def get_quality_report(
    workspace_id: UUID,
    days: int = Query(30, ge=7, le=90),
    _: WorkspaceMembership = Depends(require_workspace_permission(Permission.quality_view)),
    session: AsyncSession = Depends(get_db),
) -> QualityReport:
    """Usage, latency, answer behaviour, feedback and drift for the workspace (owners only)."""
    return QualityReport.model_validate(await quality_service.workspace_quality(session, workspace_id, days=days))
