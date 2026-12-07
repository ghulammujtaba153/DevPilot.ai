"""In-app notifications: created when tasks reach a status people care about, per user preferences."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Notification, OrganizationMember, Repository, Task, User

KINDS: dict[str, str] = {
    "pr_created": "A pull request was opened",
    "review_posted": "A pull request review was posted",
    "task_failed": "A task failed",
    "task_needs_attention": "A task needs attention",
}


def prefs_view(user: User) -> list[dict]:
    prefs = user.notification_prefs or {}
    return [{"key": k, "label": label, "enabled": bool(prefs.get(k, True))} for k, label in KINDS.items()]


def update_prefs(user: User, values: dict[str, bool]) -> None:
    prefs = dict(user.notification_prefs or {})
    for k, v in values.items():
        if k in KINDS:
            prefs[k] = bool(v)
    user.notification_prefs = prefs


def _kind_for(task: Task, new_status: str) -> str | None:
    if new_status == "pr_created":
        return "pr_created"
    if new_status == "completed" and task.kind == "pr_review":
        return "review_posted"
    if new_status == "failed":
        return "task_failed"
    if new_status == "needs_human_attention":
        return "task_needs_attention"
    return None


def on_transition(session: Session, task: Task, new_status: str, reason: str | None) -> int:
    """Called by the task state machine. Returns notifications created."""
    kind = _kind_for(task, new_status)
    if kind is None or task.id is None:
        return 0
    repo = session.get(Repository, task.repository_id)
    where = repo.full_name if repo else "repository"
    what = f"PR #{task.issue_number}" if task.kind == "pr_review" else f"#{task.issue_number}"
    title = {
        "pr_created": f"Pull request opened for {what}",
        "review_posted": f"Review posted on {what}",
        "task_failed": f"Task failed: {what}",
        "task_needs_attention": f"Needs attention: {what}",
    }[kind] + (f" · {task.issue_title[:120]}" if task.issue_title else "")
    body = where + (f" — {reason[:300]}" if reason else "")
    users = session.scalars(select(User).join(OrganizationMember, OrganizationMember.user_id == User.id)
                            .where(OrganizationMember.organization_id == task.organization_id)).all()
    n = 0
    for u in users:
        if not (u.notification_prefs or {}).get(kind, True):
            continue
        session.add(Notification(organization_id=task.organization_id, user_id=u.id, task_id=task.id, kind=kind,
                                 title=title[:300], body=body, link=f"/tasks/{task.id}"))
        n += 1
    return n
