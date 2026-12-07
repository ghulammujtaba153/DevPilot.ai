"""Start tasks from the dashboard (no GitHub label needed) and create PR review tasks."""

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Organization, OutboxEvent, Repository, Task
from app.integrations.github.webhooks import GHInstallationRef, GHIssue, GHRepo, GHUser, IssuesEvent
from app.services import repo_settings
from app.services.github_access import AccessError, repo_api
from app.services.task_lifecycle import ACTIVE, TaskStatus, add_event

OPEN_STATES = ACTIVE | {TaskStatus.QUEUED, TaskStatus.PR_CREATED}


def _preflight(session: Session, settings: Settings, repo: Repository) -> None:
    if settings.global_kill_switch:
        raise AccessError("DevPilot is paused by the operator (kill switch)", 503)
    org = session.get(Organization, repo.organization_id)
    if org is None or org.suspended:
        raise AccessError("this organization is suspended", 403)
    if not repo.enabled or repo.removed_at is not None:
        raise AccessError("this repository is disabled; enable it in its settings first", 409)


def active_task(session: Session, repo: Repository, number: int, kind: str) -> Task | None:
    return session.scalar(select(Task).where(Task.repository_id == repo.id, Task.issue_number == number,
                                             Task.kind == kind, Task.status.in_(OPEN_STATES)))


def start_issue_task(session: Session, settings: Settings, http: httpx.Client, repo: Repository, *,
                     requested_by: str, issue_number: int | None = None, title: str | None = None,
                     body: str | None = None) -> Task:
    """Run DevPilot on an existing open issue, or on a new issue it creates on GitHub first."""
    from app.services.webhook_intake import _create_task

    _preflight(session, settings, repo)
    api = repo_api(session, settings, repo, http)
    if issue_number is not None:
        issue = api.get_issue(issue_number)
        if issue.get("state") != "open":
            raise AccessError(f"issue #{issue_number} is closed", 409)
    else:
        issue = api.create_issue((title or "").strip(), (body or "").strip())
    existing = active_task(session, repo, issue["number"], "issue")
    if existing is not None:
        raise AccessError(f"DevPilot is already working on #{issue['number']}", 409)
    ev = IssuesEvent(action="manual", issue=GHIssue(**issue),
                     repository=GHRepo(id=repo.github_repo_id, full_name=repo.full_name,
                                       default_branch=repo.default_branch, private=repo.private),
                     installation=GHInstallationRef(id=0), sender=GHUser(login=requested_by[:200]))
    res = _create_task(session, settings, ev, repo, f"manual-{uuid.uuid4().hex}")
    return session.get(Task, res.task_id)


def create_review_task(session: Session, settings: Settings, repo: Repository, *, number: int, title: str,
                       body: str, url: str | None, requested_by: str | None, delivery_id: str,
                       source: str) -> Task:
    task = Task(organization_id=repo.organization_id, repository_id=repo.id, github_delivery_id=delivery_id,
                kind="pr_review", issue_number=number, issue_title=title[:1000], issue_body=(body or "")[:65536],
                issue_url=url, requested_by=(requested_by or "")[:200] or None, status=TaskStatus.QUEUED,
                max_repair_attempts=0)
    session.add(task)
    session.flush()
    add_event(session, task, "task_created", f"Review of pull request #{number} requested", {"source": source})
    session.add(OutboxEvent(aggregate_id=task.id, event_type="task.created",
                            payload={"task_id": str(task.id), "organization_id": str(task.organization_id)}))
    return task


def start_review_task(session: Session, settings: Settings, http: httpx.Client, repo: Repository, *,
                      pr_number: int, requested_by: str) -> Task:
    _preflight(session, settings, repo)
    if not repo_settings.pr_reviews_enabled(repo):
        raise AccessError("pull request reviews are turned off for this repository (see its settings)", 409)
    pr = repo_api(session, settings, repo, http).get_pull(pr_number)
    if pr.get("state") != "open":
        raise AccessError(f"pull request #{pr_number} is not open", 409)
    if active_task(session, repo, pr_number, "pr_review") is not None:
        raise AccessError(f"DevPilot is already reviewing pull request #{pr_number}", 409)
    return create_review_task(session, settings, repo, number=pr_number, title=pr.get("title") or "",
                              body=pr.get("body") or "", url=pr.get("html_url"), requested_by=requested_by,
                              delivery_id=f"review-{uuid.uuid4().hex}", source="dashboard")
