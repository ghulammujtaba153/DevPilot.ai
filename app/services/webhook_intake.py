"""Webhook intake: filtering, idempotency, atomic task + outbox persistence.

Called after signature verification. Never runs agent work (NFR-07).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    GitHubInstallation,
    Organization,
    OutboxEvent,
    Repository,
    Task,
    WebhookDelivery,
)
from app.db.models.base import utcnow
from app.integrations.github.webhooks import (
    InstallationEvent,
    InstallationRepositoriesEvent,
    IssuesEvent,
)
from app.memory.service import invalidate_repository
from app.services import repo_settings
from app.services.audit import security_event
from app.services.task_lifecycle import ACTIVE, TaskStatus, add_event


@dataclass
class IntakeResult:
    status: str  # accepted | ignored | rejected | duplicate
    reason: str
    task_id: uuid.UUID | None = None


def handle_delivery(
    session: Session, settings: Settings, *, event_type: str, delivery_id: str, payload: dict
) -> IntakeResult:
    """Process one verified delivery. Commits the session exactly once."""
    if session.get(WebhookDelivery, delivery_id) is not None:
        return IntakeResult("duplicate", "delivery already processed")

    action = payload.get("action") if isinstance(payload, dict) else None
    try:
        try:
            result = _dispatch(session, settings, event_type, payload, delivery_id)
        except ValidationError as exc:
            session.rollback()
            result = IntakeResult("rejected", f"payload schema invalid: {exc.error_count()} errors")

        session.add(
            WebhookDelivery(
                delivery_id=delivery_id,
                event_type=event_type,
                action=action,
                processing_status=result.status,
                reason=result.reason,
                task_id=result.task_id,
            )
        )
        session.commit()  # delivery + task + outbox commit atomically
    except IntegrityError:
        session.rollback()
        # A concurrent request committed the same delivery (or the same task) first.
        return IntakeResult("duplicate", "concurrent duplicate delivery")
    return result


def _dispatch(
    session: Session, settings: Settings, event_type: str, payload: dict, delivery_id: str
) -> IntakeResult:
    if event_type == "ping":
        return IntakeResult("ignored", "ping")
    if event_type == "installation":
        return _handle_installation(session, InstallationEvent.model_validate(payload))
    if event_type == "installation_repositories":
        return _handle_installation_repos(session, InstallationRepositoriesEvent.model_validate(payload))
    if event_type == "issues":
        return _handle_issue(session, settings, IssuesEvent.model_validate(payload), delivery_id)
    return IntakeResult("ignored", f"unsupported event type '{event_type}'")


# ---------------------------------------------------------------- installation
def _get_or_create_installation(session: Session, inst) -> GitHubInstallation:
    row = session.scalar(
        select(GitHubInstallation).where(GitHubInstallation.github_installation_id == inst.id)
    )
    if row is None:
        org = Organization(name=(inst.account.login if inst.account else f"installation-{inst.id}"))
        session.add(org)
        session.flush()
        row = GitHubInstallation(
            organization_id=org.id,
            github_installation_id=inst.id,
            account_login=inst.account.login if inst.account else None,
        )
        session.add(row)
        session.flush()
    return row


def _upsert_repo(session: Session, inst: GitHubInstallation, repo) -> None:
    existing = session.scalar(select(Repository).where(Repository.github_repo_id == repo.id))
    if existing is not None:
        if existing.installation_id != inst.id or existing.organization_id != inst.organization_id:
            # Never silently move a repository between tenants.
            security_event(
                session,
                action="repository.rebind",
                decision="deny",
                reason_code="installation_mismatch",
                organization_id=inst.organization_id,
                data={"github_repo_id": repo.id},
            )
            return
        existing.removed_at = None
        existing.enabled = True
        existing.full_name = repo.full_name
        return
    session.add(
        Repository(
            organization_id=inst.organization_id,
            installation_id=inst.id,
            github_repo_id=repo.id,
            full_name=repo.full_name,
            private=repo.private,
        )
    )


def _handle_installation(session: Session, ev: InstallationEvent) -> IntakeResult:
    inst = _get_or_create_installation(session, ev.installation)
    if ev.action == "created":
        for r in ev.repositories or []:
            _upsert_repo(session, inst, r)
        return IntakeResult("accepted", "installation created")
    if ev.action == "deleted":
        inst.deleted_at = utcnow()
        for repo in session.scalars(select(Repository).where(Repository.installation_id == inst.id)):
            repo.enabled = False
            repo.removed_at = utcnow()
            invalidate_repository(session, repo.id)
        return IntakeResult("accepted", "installation deleted")
    if ev.action == "suspend":
        inst.suspended_at = utcnow()
        return IntakeResult("accepted", "installation suspended")
    if ev.action == "unsuspend":
        inst.suspended_at = None
        return IntakeResult("accepted", "installation unsuspended")
    return IntakeResult("ignored", f"installation action '{ev.action}' not handled")


def _handle_installation_repos(session: Session, ev: InstallationRepositoriesEvent) -> IntakeResult:
    inst = _get_or_create_installation(session, ev.installation)
    for r in ev.repositories_added:
        _upsert_repo(session, inst, r)
    for r in ev.repositories_removed:
        repo = session.scalar(
            select(Repository).where(
                Repository.github_repo_id == r.id, Repository.installation_id == inst.id
            )
        )
        if repo is not None:
            repo.enabled = False
            repo.removed_at = utcnow()
            invalidate_repository(session, repo.id)
    return IntakeResult("accepted", "installation repositories updated")


# ---------------------------------------------------------------- issues
def _has_label(ev: IssuesEvent, label: str) -> bool:
    return any(lbl.name.lower() == label.lower() for lbl in ev.issue.labels)


def _label_check(ev: IssuesEvent, trigger: str) -> IntakeResult | None:
    if ev.action == "labeled":
        if ev.label is None or ev.label.name.lower() != trigger.lower():
            return IntakeResult("ignored", "label is not the trigger label")
    elif not _has_label(ev, trigger):
        return IntakeResult("ignored", f"issue does not carry trigger label '{trigger}'")
    return None


def _handle_issue(session: Session, settings: Settings, ev: IssuesEvent, delivery_id: str) -> IntakeResult:
    if ev.action not in settings.github_issue_actions:
        return IntakeResult("ignored", f"issue action '{ev.action}' is not configured")
    if ev.issue.pull_request is not None:
        return IntakeResult("ignored", "event refers to a pull request, not an issue")
    if ev.issue.state != "open":
        return IntakeResult("ignored", "issue is not open")
    # Cheap pre-filter before touching the database: neither the default nor any trigger label present.
    if ev.action != "labeled" and not ev.issue.labels:
        return IntakeResult("ignored", f"issue does not carry trigger label '{settings.github_trigger_label}'")

    if settings.global_kill_switch:
        return IntakeResult("rejected", "global kill switch is active")

    inst = session.scalar(
        select(GitHubInstallation).where(GitHubInstallation.github_installation_id == ev.installation.id)
    )
    if inst is None or inst.deleted_at is not None:
        return IntakeResult("rejected", "unknown installation")
    if inst.suspended_at is not None:
        return IntakeResult("rejected", "installation is suspended")

    repo = session.scalar(select(Repository).where(Repository.github_repo_id == ev.repository.id))
    if repo is None or repo.installation_id != inst.id:
        security_event(
            session,
            action="webhook.repository_scope",
            decision="deny",
            reason_code="repository_not_in_installation",
            organization_id=inst.organization_id,
            data={"github_repo_id": ev.repository.id, "installation": ev.installation.id},
        )
        return IntakeResult("rejected", "repository is not connected to this installation")
    if not repo.enabled:
        return IntakeResult("rejected", "repository is disabled")
    rejected = _label_check(ev, repo_settings.trigger_label(repo, settings))  # per-repository trigger label
    if rejected is not None:
        return rejected

    org = session.get(Organization, repo.organization_id)
    if org is None or org.suspended:
        return IntakeResult("rejected", "organization is suspended")

    active = session.scalar(
        select(Task.id).where(
            Task.repository_id == repo.id,
            Task.issue_number == ev.issue.number,
            Task.status.in_(ACTIVE | {TaskStatus.QUEUED, TaskStatus.PR_CREATED}),
        )
    )
    if active is not None:
        return IntakeResult("ignored", "an active task already exists for this issue", active)

    return _create_task(session, settings, ev, repo, delivery_id)


def _create_task(
    session: Session, settings: Settings, ev: IssuesEvent, repo: Repository, delivery_id: str
) -> IntakeResult:
    task = Task(
        organization_id=repo.organization_id,
        repository_id=repo.id,
        github_delivery_id=delivery_id,
        issue_number=ev.issue.number,
        issue_title=ev.issue.title,
        issue_body=ev.issue.body or "",
        issue_url=ev.issue.html_url,
        requested_by=ev.sender.login if ev.sender else None,
        base_branch=repo.default_branch,
        status=TaskStatus.QUEUED,
        max_repair_attempts=settings.max_repair_attempts,
    )
    session.add(task)
    session.flush()
    add_event(session, task, "task_created", f"Issue #{ev.issue.number} accepted", {"action": ev.action})
    session.add(
        OutboxEvent(
            aggregate_id=task.id,
            event_type="task.created",
            payload={"task_id": str(task.id), "organization_id": str(task.organization_id)},
        )
    )
    return IntakeResult("accepted", "task created", task.id)


process = handle_delivery
