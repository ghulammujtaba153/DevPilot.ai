"""In-app notifications for the signed-in user, and their preferences."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.dependencies import Principal, current_principal, get_db
from app.db.models import Notification
from app.db.models.base import utcnow
from app.services import notifications as svc

router = APIRouter()


class NotificationOut(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    task_id: uuid.UUID | None
    kind: str
    title: str
    body: str
    link: str | None
    read: bool
    created_at: datetime


class NotificationsOut(BaseModel):
    unread: int
    items: list[NotificationOut]


class ReadIn(BaseModel):
    ids: list[uuid.UUID] | None = Field(default=None, max_length=500)  # None: all


class PrefOut(BaseModel):
    key: str
    label: str
    enabled: bool


class PrefsIn(BaseModel):
    prefs: dict[str, bool]


def _mine(principal: Principal, organization_id: uuid.UUID | None):
    q = [Notification.user_id == principal.user.id, Notification.organization_id.in_(principal.org_ids)]
    if organization_id is not None:
        q.append(Notification.organization_id == organization_id)
    return q


@router.get("/notifications", response_model=NotificationsOut)
def list_notifications(organization_id: uuid.UUID | None = None, unread_only: bool = False,
                       limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db),
                       principal: Principal = Depends(current_principal)):
    where = _mine(principal, organization_id)
    unread = db.scalar(select(func.count()).select_from(Notification)
                       .where(*where, Notification.read_at.is_(None))) or 0
    q = select(Notification).where(*where)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    rows = db.scalars(q.order_by(Notification.created_at.desc()).limit(limit)).all()
    return NotificationsOut(unread=unread, items=[NotificationOut(
        id=n.id, organization_id=n.organization_id, task_id=n.task_id, kind=n.kind, title=n.title, body=n.body,
        link=n.link, read=n.read_at is not None, created_at=n.created_at) for n in rows])


@router.post("/notifications/read", status_code=204)
def mark_read(body: ReadIn, organization_id: uuid.UUID | None = None, db: Session = Depends(get_db),
              principal: Principal = Depends(current_principal)):
    where = [*_mine(principal, organization_id), Notification.read_at.is_(None)]
    if body.ids is not None:
        where.append(Notification.id.in_(body.ids))
    db.execute(update(Notification).where(*where).values(read_at=utcnow()))
    db.commit()


@router.get("/me/notification-preferences", response_model=list[PrefOut])
def get_prefs(principal: Principal = Depends(current_principal)):
    return svc.prefs_view(principal.user)


@router.put("/me/notification-preferences", response_model=list[PrefOut])
def put_prefs(body: PrefsIn, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    user = principal.user  # attached to this request's session
    svc.update_prefs(user, body.prefs)
    db.commit()
    return svc.prefs_view(user)
