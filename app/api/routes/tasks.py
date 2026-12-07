from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import Principal, current_principal, get_db, get_settings_dep, require_role
from app.config import Settings
from app.db.models import Repository, Task, TaskEvent
from app.services.task_control import TaskControlError, request_cancel, request_retry

router = APIRouter(prefix="/tasks")


class TaskOut(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    repository_id: uuid.UUID
    repository: str
    kind: str = "issue"  # issue | pr_review
    issue_number: int
    issue_title: str
    issue_url: str | None = None
    requested_by: str | None = None
    status: str
    status_reason: str | None
    base_sha: str | None
    head_sha: str | None
    branch_name: str | None
    pr_url: str | None
    repair_attempt: int
    created_at: datetime
    completed_at: datetime | None
    summary: dict


class EventOut(BaseModel):
    id: uuid.UUID
    event_type: str
    message: str
    metadata: dict
    created_at: datetime


def _load_task(db: Session, principal: Principal, task_id: uuid.UUID, minimum: str = "viewer") -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "not found")
    require_role(principal, task.organization_id, minimum)
    return task


def _to_out(db: Session, task: Task) -> TaskOut:
    repo = db.get(Repository, task.repository_id)
    r = task.result or {}
    summary = {
        k: r[k]
        for k in ("final_report", "test_results", "review", "review_verdict", "changed_files", "diff_stats",
                  "review_url")
        if k in r
    }
    return TaskOut(
        id=task.id,
        organization_id=task.organization_id,
        repository_id=task.repository_id,
        repository=repo.full_name if repo else "",
        kind=task.kind,
        issue_number=task.issue_number,
        issue_title=task.issue_title,
        issue_url=task.issue_url,
        requested_by=task.requested_by,
        status=task.status,
        status_reason=task.status_reason,
        base_sha=task.base_sha,
        head_sha=task.head_sha,
        branch_name=task.branch_name,
        pr_url=task.pr_url,
        repair_attempt=task.repair_attempt,
        created_at=task.created_at,
        completed_at=task.completed_at,
        summary=summary,
    )


@router.get("", response_model=list[TaskOut])
def list_tasks(
    organization_id: uuid.UUID | None = Query(default=None),
    repository_id: uuid.UUID | None = Query(default=None),
    status: list[str] | None = Query(default=None, description="Repeat to match any of several statuses"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    principal: Principal = Depends(current_principal),
):
    """Newest first, scoped to the caller's organizations (or one of them)."""
    if organization_id is not None:
        require_role(principal, organization_id, "viewer")
        org_ids = [organization_id]
    else:
        org_ids = principal.org_ids
    if not org_ids:
        return []
    q = select(Task).where(Task.organization_id.in_(org_ids))
    if repository_id is not None:
        q = q.where(Task.repository_id == repository_id)
    if status:
        q = q.where(Task.status.in_(status))
    rows = db.scalars(q.order_by(Task.created_at.desc(), Task.id).limit(limit).offset(offset)).all()
    return [_to_out(db, t) for t in rows]


@router.get("/{task_id}", response_model=TaskOut)
def get_task(task_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    return _to_out(db, _load_task(db, principal, task_id))


@router.get("/{task_id}/events", response_model=list[EventOut])
def get_task_events(
    task_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)
):
    task = _load_task(db, principal, task_id)
    rows = db.scalars(
        select(TaskEvent)
        .where(TaskEvent.task_id == task.id, TaskEvent.organization_id == task.organization_id)
        .order_by(TaskEvent.created_at)
    )
    return [
        EventOut(id=e.id, event_type=e.event_type, message=e.message, metadata=e.data, created_at=e.created_at)
        for e in rows
    ]


@router.post("/{task_id}/cancel", response_model=TaskOut)
def cancel_task(task_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    task = _load_task(db, principal, task_id, minimum="member")
    try:
        request_cancel(db, task, actor=f"user:{principal.user.id}")
    except TaskControlError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return _to_out(db, task)


@router.post("/{task_id}/retry", response_model=TaskOut)
def retry_task(
    task_id: uuid.UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(current_principal),
    settings: Settings = Depends(get_settings_dep),
):
    task = _load_task(db, principal, task_id, minimum="member")
    try:
        request_retry(db, settings, task, actor=f"user:{principal.user.id}")
    except TaskControlError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return _to_out(db, task)
