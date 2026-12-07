"""Task status state machine with explicit transition validation (spec section 18)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import Task, TaskEvent
from app.db.models.base import utcnow


class TaskStatus:
    QUEUED = "queued"
    RUNNING = "running"
    ANALYZING = "analyzing"
    PLANNING = "planning"
    IMPLEMENTING = "implementing"
    TESTING = "testing"
    REVIEWING = "reviewing"
    REPAIRING = "repairing"
    PR_CREATED = "pr_created"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NEEDS_HUMAN_ATTENTION = "needs_human_attention"


S = TaskStatus
ACTIVE = {S.RUNNING, S.ANALYZING, S.PLANNING, S.IMPLEMENTING, S.TESTING, S.REVIEWING, S.REPAIRING}
TERMINAL = {S.COMPLETED, S.FAILED, S.CANCELLED, S.NEEDS_HUMAN_ATTENTION}
STOPS = {S.FAILED, S.CANCELLED, S.NEEDS_HUMAN_ATTENTION}
ALL_STATUSES = ACTIVE | TERMINAL | {S.QUEUED, S.PR_CREATED}
RETRYABLE = {S.FAILED, S.NEEDS_HUMAN_ATTENTION, S.CANCELLED}

_ALLOWED: dict[str, set[str]] = {
    S.QUEUED: {S.RUNNING} | STOPS,
    S.RUNNING: {S.ANALYZING} | STOPS,
    S.ANALYZING: {S.PLANNING} | STOPS,
    S.PLANNING: {S.PLANNING, S.IMPLEMENTING} | STOPS,
    S.IMPLEMENTING: {S.TESTING, S.REPAIRING} | STOPS,
    S.TESTING: {S.REVIEWING, S.REPAIRING} | STOPS,
    S.REVIEWING: {S.REPAIRING, S.PR_CREATED} | STOPS,
    S.REPAIRING: {S.IMPLEMENTING, S.TESTING} | STOPS,
    S.PR_CREATED: {S.COMPLETED},
    S.COMPLETED: set(),
    S.FAILED: {S.QUEUED},
    S.CANCELLED: {S.QUEUED},
    S.NEEDS_HUMAN_ATTENTION: {S.QUEUED},
}
# Interrupted active work may be safely re-queued by the recovery sweep.
for _s in ACTIVE:
    _ALLOWED[_s].add(S.QUEUED)


class InvalidTransition(Exception):
    pass


# PR review tasks skip planning/implementation: running -> reviewing -> completed (no PR is created).
_REVIEW_ONLY = {(S.RUNNING, S.REVIEWING), (S.REVIEWING, S.COMPLETED)}


def can_transition(current: str, new: str, kind: str = "issue") -> bool:
    if kind == "pr_review" and (current, new) in _REVIEW_ONLY:
        return True
    return new in _ALLOWED.get(current, set())


def add_event(
    session: Session, task: Task, event_type: str, message: str = "", data: dict | None = None, agent_run_id=None
) -> TaskEvent:
    from app.core.redaction import redact, redact_obj

    ev = TaskEvent(
        task_id=task.id,
        organization_id=task.organization_id,
        agent_run_id=agent_run_id,
        event_type=event_type,
        message=redact(message),
        data=redact_obj(data or {}),
    )
    session.add(ev)
    return ev


def transition(session: Session, task: Task, new_status: str, reason: str | None = None, actor: str = "system") -> None:
    current = task.status
    if not can_transition(current, new_status, getattr(task, "kind", None) or "issue"):
        raise InvalidTransition(f"{current} -> {new_status} is not allowed")
    # Evidence requirements: a PR state needs a PR; completion needs a PR state first.
    if new_status == S.PR_CREATED and not (task.pr_url and task.head_sha):
        raise InvalidTransition("pr_created requires pr_url and head_sha evidence")
    task.status = new_status
    task.status_reason = reason
    now = utcnow()
    if new_status == S.RUNNING and task.started_at is None:
        task.started_at = now
    if new_status in TERMINAL:
        task.completed_at = now
    if new_status == S.QUEUED:
        task.completed_at = None
    add_event(
        session,
        task,
        "status_changed",
        reason or "",
        {"from": current, "to": new_status, "actor": actor},
    )
    from app.services.notifications import on_transition  # local import: notifications imports models only

    on_transition(session, task, new_status, reason)
