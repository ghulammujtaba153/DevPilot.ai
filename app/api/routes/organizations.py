from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import Principal, current_principal, get_db, require_role
from app.db.models import Repository
from app.services.usage import organization_usage

router = APIRouter()


class RepositoryOut(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    installation_id: uuid.UUID
    full_name: str
    default_branch: str
    enabled: bool


@router.get("/repositories", response_model=list[RepositoryOut])
def list_repositories(
    organization_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: Principal = Depends(current_principal),
):
    if organization_id is not None:
        require_role(principal, organization_id, "viewer")
        org_ids = [organization_id]
    else:
        org_ids = principal.org_ids
    if not org_ids:
        return []
    rows = db.scalars(
        select(Repository)
        .where(Repository.organization_id.in_(org_ids), Repository.removed_at.is_(None))
        .order_by(Repository.full_name)
    )
    return [
        RepositoryOut(
            id=r.id, organization_id=r.organization_id, installation_id=r.installation_id, full_name=r.full_name,
            default_branch=r.default_branch, enabled=r.enabled,
        )
        for r in rows
    ]


@router.get("/organizations/{org_id}/usage")
def get_usage(
    org_id: uuid.UUID,
    since: datetime | None = None,
    db: Session = Depends(get_db),
    principal: Principal = Depends(current_principal),
):
    require_role(principal, org_id, "admin")
    return organization_usage(db, org_id, since=since)
