"""T09 + AC-02 (HTTP level) + AC-14 tenant isolation at the API."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.db.models import Task, UsageRecord
from app.main import create_app
from tests.conftest import issue_payload, signed


@pytest.fixture
def client(settings, session_factory):
    return TestClient(create_app(settings, session_factory))


def post_webhook(client, payload, delivery="d-1", event="issues", sig=None):
    body, good = signed(payload)
    return client.post(
        "/webhooks/github",
        content=body,
        headers={
            "x-hub-signature-256": sig if sig is not None else good,
            "x-github-event": event,
            "x-github-delivery": delivery,
            "content-type": "application/json",
        },
    )


def auth(t):
    return {"authorization": f"Bearer {t['token']}"}


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["database"] == "ok"


def test_webhook_valid_signature_accepted(client, tenant_a):
    r = post_webhook(client, issue_payload())
    assert r.status_code == 202 and r.json()["status"] == "accepted"


def test_webhook_invalid_signature_rejected(client, tenant_a, session):
    r = post_webhook(client, issue_payload(), sig="sha256=" + "0" * 64)
    assert r.status_code == 401
    assert session.query(Task).count() == 0


def test_webhook_missing_signature_rejected(client, tenant_a):
    body, _ = signed(issue_payload())
    r = client.post("/webhooks/github", content=body, headers={"x-github-event": "issues", "x-github-delivery": "x"})
    assert r.status_code == 401


def test_webhook_oversized_body_rejected(client, settings, tenant_a):
    settings.max_webhook_body_bytes = 100
    r = post_webhook(client, issue_payload(body="x" * 500))
    assert r.status_code == 413


def test_webhook_malformed_json(client, tenant_a):
    from app.core.security import compute_github_signature

    body = b"{not json"
    r = client.post(
        "/webhooks/github", content=body,
        headers={"x-hub-signature-256": compute_github_signature("test-webhook-secret", body),
                 "x-github-event": "issues", "x-github-delivery": "m"},
    )
    assert r.status_code == 400


def test_api_requires_auth(client, tenant_a):
    assert client.get(f"/tasks/{uuid.uuid4()}").status_code == 401
    assert client.get("/repositories", headers={"authorization": "Bearer nope"}).status_code == 401


def test_task_status_and_events(client, tenant_a):
    task_id = post_webhook(client, issue_payload()).json()["task_id"]
    r = client.get(f"/tasks/{task_id}", headers=auth(tenant_a))
    assert r.status_code == 200 and r.json()["status"] == "queued"
    ev = client.get(f"/tasks/{task_id}/events", headers=auth(tenant_a)).json()
    assert ev[0]["event_type"] == "task_created"


def test_list_tasks_filters_and_order(client, tenant_a):
    first = post_webhook(client, issue_payload(), delivery="l-1").json()["task_id"]
    second = post_webhook(client, issue_payload(number=43), delivery="l-2").json()["task_id"]
    client.post(f"/tasks/{first}/cancel", headers=auth(tenant_a))
    rows = client.get("/tasks", headers=auth(tenant_a)).json()
    assert [r["id"] for r in rows] == [second, first] and rows[0]["repository"] == "acme/backend-api"
    org = tenant_a["org"].id
    r = client.get(f"/tasks?organization_id={org}&status=cancelled", headers=auth(tenant_a)).json()
    assert [t["id"] for t in r] == [first]
    r = client.get("/tasks?status=queued&status=cancelled&limit=1", headers=auth(tenant_a)).json()
    assert len(r) == 1


def test_list_tasks_tenant_scoped(client, tenant_a, tenant_b):
    post_webhook(client, issue_payload())  # Acme task
    assert client.get("/tasks", headers=auth(tenant_b)).json() == []
    assert client.get(f"/tasks?organization_id={tenant_a['org'].id}", headers=auth(tenant_b)).status_code == 404
    assert client.get("/tasks").status_code == 401


def test_cancel_and_retry(client, tenant_a):
    task_id = post_webhook(client, issue_payload()).json()["task_id"]
    r = client.post(f"/tasks/{task_id}/cancel", headers=auth(tenant_a))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert client.post(f"/tasks/{task_id}/cancel", headers=auth(tenant_a)).status_code == 409
    r = client.post(f"/tasks/{task_id}/retry", headers=auth(tenant_a))
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert client.post(f"/tasks/{task_id}/retry", headers=auth(tenant_a)).status_code == 409


def test_policy_stopped_task_not_retryable(client, tenant_a, session):
    task_id = post_webhook(client, issue_payload()).json()["task_id"]
    t = session.get(Task, uuid.UUID(task_id))
    t.status, t.status_reason = "needs_human_attention", "policy: prompt injection requested secret access"
    session.commit()
    assert client.post(f"/tasks/{task_id}/retry", headers=auth(tenant_a)).status_code == 409


# ---------------------------------------------------------- AC-14 tenant isolation


def test_tenant_cannot_read_other_tenant_task(client, tenant_a, tenant_b):
    task_id = post_webhook(client, issue_payload()).json()["task_id"]  # Acme task
    for path in (f"/tasks/{task_id}", f"/tasks/{task_id}/events"):
        assert client.get(path, headers=auth(tenant_b)).status_code == 404
    for path in (f"/tasks/{task_id}/cancel", f"/tasks/{task_id}/retry"):
        assert client.post(path, headers=auth(tenant_b)).status_code == 404


def test_repositories_scoped_to_membership(client, tenant_a, tenant_b):
    names = [r["full_name"] for r in client.get("/repositories", headers=auth(tenant_a)).json()]
    assert names == ["acme/backend-api"]
    # Client-supplied org id for another tenant is not trusted.
    r = client.get(f"/repositories?organization_id={tenant_b['org'].id}", headers=auth(tenant_a))
    assert r.status_code == 404


def test_usage_scoped_and_admin_only(client, tenant_a, tenant_b, session):
    session.add(UsageRecord(organization_id=tenant_a["org"].id, provider="anthropic", model="claude-opus-5-5",
                            input_tokens=1000, output_tokens=200, cost_usd=0.01))
    session.commit()
    r = client.get(f"/organizations/{tenant_a['org'].id}/usage", headers=auth(tenant_a))
    assert r.status_code == 200 and r.json()["total"]["input_tokens"] == 1000
    assert client.get(f"/organizations/{tenant_a['org'].id}/usage", headers=auth(tenant_b)).status_code == 404


def test_viewer_cannot_cancel(client, session, tenant_a):
    from tests.conftest import make_tenant

    viewer = make_tenant(session, "ViewerCo", 3003, 7003, "viewer/repo", role="viewer")
    p = issue_payload(installation_id=3003, repo_id=7003, full_name="viewer/repo")
    task_id = post_webhook(client, p, delivery="v-1").json()["task_id"]
    assert client.get(f"/tasks/{task_id}", headers=auth(viewer)).status_code == 200
    assert client.post(f"/tasks/{task_id}/cancel", headers=auth(viewer)).status_code == 403
