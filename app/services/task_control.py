"""Cancel / retry under policy."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Organization, OutboxEvent, Task
from app.services.task_lifecycle import ACTIVE, RETRYABLE, TERMINAL, TaskStatus, add_event, transition

MAX_RUN_ATTEMPTS = 3


class TaskControlError(Exception):
    pass


def request_cancel(session: Session, task: Task, actor: str) -> None:
    if task.status in TERMINAL or task.status == TaskStatus.PR_CREATED:
        raise TaskControlError(f"task is already {task.status}")
    task.cancel_requested = True
    add_event(session, task, "cancel_requested", "", {"actor": actor})
    if task.status == TaskStatus.QUEUED:
        transition(session, task, TaskStatus.CANCELLED, "cancelled before start", actor=actor)
    # Active tasks: the worker observes cancel_requested between nodes and before any
    # GitHub write, terminates the sandbox and transitions to cancelled.
    elif task.status not in ACTIVE:
        raise TaskControlError(f"cannot cancel from {task.status}")


def request_retry(session: Session, settings: Settings, task: Task, actor: str) -> None:
    if task.status not in RETRYABLE:
        raise TaskControlError(f"task in status '{task.status}' is not retryable")
    if task.run_attempt >= MAX_RUN_ATTEMPTS:
        raise TaskControlError("retry limit reached")
    if settings.global_kill_switch:
        raise TaskControlError("global kill switch is active")
    org = session.get(Organization, task.organization_id)
    if org is None or org.suspended:
        raise TaskControlError("organization is suspended")
    if (task.status_reason or "").startswith("policy:"):
        # Unsafe policy decisions are never retried automatically or by a plain retry.
        raise TaskControlError("task was stopped by a security policy and cannot be retried")
    task.cancel_requested = False
    task.repair_attempt = 0
    task.lease_owner = None
    task.lease_expires_at = None
    transition(session, task, TaskStatus.QUEUED, "retry requested", actor=actor)
    session.add(OutboxEvent(aggregate_id=task.id, event_type="task.retry", payload={"task_id": str(task.id)}))
