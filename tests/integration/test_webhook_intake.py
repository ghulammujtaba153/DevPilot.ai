"""T07: FR-003/004/005, AC-03, AC-04."""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import func, select

from app.db.models import GitHubInstallation, OutboxEvent, Repository, Task, TaskEvent, WebhookDelivery
from app.services import webhook_intake
from app.services.webhook_intake import process
from tests.conftest import issue_payload


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_labeled_issue_creates_task_and_outbox(session, settings, tenant_a):
    r = process(session, settings, event_type="issues", delivery_id="d-1", payload=issue_payload())
    assert r.status == "accepted" and r.task_id
    task = session.get(Task, r.task_id)
    assert task.status == "queued" and task.issue_number == 123
    assert task.organization_id == tenant_a["org"].id
    assert count(session, OutboxEvent) == 1
    assert session.get(WebhookDelivery, "d-1").processing_status == "accepted"
    assert session.scalar(select(TaskEvent.event_type).where(TaskEvent.task_id == task.id)) == "task_created"


def test_duplicate_delivery_does_not_duplicate_task(session, settings, tenant_a):
    process(session, settings, event_type="issues", delivery_id="d-1", payload=issue_payload())
    r2 = process(session, settings, event_type="issues", delivery_id="d-1", payload=issue_payload())
    assert r2.status == "duplicate"
    assert count(session, Task) == 1 and count(session, OutboxEvent) == 1


def test_concurrent_duplicate_deliveries(settings, tmp_path):
    """AC-03: racing deliveries with the same ID (separate connections) produce exactly one task."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db.models import Base
    from tests.conftest import make_tenant

    eng = create_engine(f"sqlite+pysqlite:///{tmp_path / 'race.db'}", connect_args={"timeout": 30})
    Base.metadata.create_all(eng)
    session_factory = sessionmaker(bind=eng, expire_on_commit=False)
    with session_factory() as s0:
        make_tenant(s0, "Acme", 1001, 5001, "acme/backend-api")
    results = []
    barrier = threading.Barrier(5)

    def go():
        s = session_factory()
        barrier.wait()
        try:
            results.append(process(s, settings, event_type="issues", delivery_id="race", payload=issue_payload()))
        finally:
            s.close()

    threads = [threading.Thread(target=go) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    s = session_factory()
    assert count(s, Task) == 1
    assert sorted(r.status for r in results).count("accepted") == 1


def test_second_delivery_for_same_active_issue_ignored(session, settings, tenant_a):
    process(session, settings, event_type="issues", delivery_id="d-1", payload=issue_payload())
    reopened = issue_payload(action="reopened", label=None)
    r = process(session, settings, event_type="issues", delivery_id="d-2", payload=reopened)
    assert r.status == "ignored" and "active task" in r.reason
    assert count(session, Task) == 1


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"action": "edited"}, "not configured"),
        ({"action": "labeled", "label": "bug"}, "not the trigger label"),
        ({"action": "opened", "label": None, "labels": ("bug",)}, "does not carry trigger label"),
    ],
)
def test_unsupported_actions_ignored_with_reason(session, settings, tenant_a, kwargs, reason):
    r = process(session, settings, event_type="issues", delivery_id="d-x", payload=issue_payload(**kwargs))
    assert r.status == "ignored" and reason in r.reason
    assert count(session, Task) == 0
    assert session.get(WebhookDelivery, "d-x").reason == r.reason


def test_spoofed_repository_rejected(session, settings, tenant_a, tenant_b):
    # Tenant A's installation claims Tenant B's repository.
    p = issue_payload(installation_id=1001, repo_id=6002, full_name="globex/web")
    r = process(session, settings, event_type="issues", delivery_id="d-s", payload=p)
    assert r.status == "rejected"
    assert count(session, Task) == 0


def test_unknown_installation_rejected(session, settings, tenant_a):
    r = process(session, settings, event_type="issues", delivery_id="d-u", payload=issue_payload(installation_id=999))
    assert r.status == "rejected"


def test_malformed_payload_rejected(session, settings, tenant_a):
    r = process(session, settings, event_type="issues", delivery_id="d-m", payload={"action": "labeled", "issue": "x"})
    assert r.status == "rejected"
    assert count(session, Task) == 0


def test_kill_switch_blocks_new_tasks(session, settings, tenant_a):
    settings.global_kill_switch = True
    r = process(session, settings, event_type="issues", delivery_id="d-k", payload=issue_payload())
    assert r.status == "rejected" and count(session, Task) == 0


def test_suspended_org_blocks_new_tasks(session, settings, tenant_a):
    tenant_a["org"].suspended = True
    session.commit()
    r = process(session, settings, event_type="issues", delivery_id="d-o", payload=issue_payload())
    assert r.status == "rejected"


def test_task_and_outbox_atomic_on_failure(session, settings, tenant_a, monkeypatch):
    """AC-04: if the transaction fails after task creation, neither task nor outbox is persisted."""
    original = webhook_intake._create_task

    def boom(*a, **kw):
        original(*a, **kw)
        session.flush()
        raise RuntimeError("injected failure after task + outbox insert")

    monkeypatch.setattr(webhook_intake, "_create_task", boom)
    with pytest.raises(RuntimeError):
        process(session, settings, event_type="issues", delivery_id="d-f", payload=issue_payload())
    session.rollback()
    assert count(session, Task) == 0
    assert count(session, OutboxEvent) == 0
    assert session.get(WebhookDelivery, "d-f") is None


def test_installation_lifecycle(session, settings):
    created = {
        "action": "created",
        "installation": {"id": 77, "account": {"login": "initech"}},
        "repositories": [{"id": 900, "full_name": "initech/tps", "private": True}],
    }
    r = process(session, settings, event_type="installation", delivery_id="i-1", payload=created)
    assert r.status == "accepted"
    inst = session.scalar(select(GitHubInstallation).where(GitHubInstallation.github_installation_id == 77))
    repo = session.scalar(select(Repository).where(Repository.github_repo_id == 900))
    assert inst.organization_id == repo.organization_id
    removed = {
        "action": "removed",
        "installation": {"id": 77},
        "repositories_removed": [{"id": 900, "full_name": "initech/tps"}],
    }
    process(session, settings, event_type="installation_repositories", delivery_id="i-2", payload=removed)
    session.refresh(repo)
    assert repo.enabled is False
