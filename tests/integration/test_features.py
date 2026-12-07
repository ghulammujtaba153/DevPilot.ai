"""Dashboard features: repository settings, run from the dashboard, PR review mode, notifications."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.crypto import generate_key
from app.db.models import Notification, OrganizationMember, Repository, Task, User
from app.db.models.base import utcnow
from app.graph.runtime import TaskRuntime
from app.integrations.github.port import GitHubAppAccess
from app.main import create_app
from app.providers.fake_provider import FakeProvider
from app.providers.gateway import ModelGateway
from app.sandbox.manager import SandboxManager
from app.services import github_token
from app.services.github_access import commentable_lines
from app.workers.worker import Worker
from tests.conftest import make_tenant

TOKEN = "ghp_" + "f" * 36
REPO = "octocat/shop"

DIFF = """diff --git a/shop/cart.py b/shop/cart.py
index 1111111..2222222 100644
--- a/shop/cart.py
+++ b/shop/cart.py
@@ -10,4 +10,6 @@ def total(items):
     subtotal = sum(i.price for i in items)
-    return subtotal
+    if subtotal < 0:
+        raise ValueError("negative")
+    return round(subtotal, 2)

"""


class FakeGitHub:
    def __init__(self):
        self.reviews: list[dict] = []
        self.created_issues: list[dict] = []
        self.reject_inline = False
        self.labels = {"devpilot": "2026-12-01T10:00:00Z", "devpilot-review": "2026-12-01T10:00:00Z"}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.headers.get("authorization", "").split()[-1] != TOKEN:
            return httpx.Response(401)
        p, m = req.url.path, req.method
        if p == "/user":
            return httpx.Response(200, json={"login": "octocat"})
        if p == "/users/octocat":
            return httpx.Response(200, json={"login": "octocat", "type": "User"})
        if p == "/user/repos":
            return httpx.Response(200, json=[{"id": 701, "full_name": REPO, "default_branch": "main",
                                              "permissions": {"push": True}}])
        base = f"/repos/{REPO}"
        if p == f"{base}/issues" and m == "POST":
            data = json.loads(req.content)
            issue = {"number": 42, "title": data["title"], "body": data["body"], "state": "open",
                     "html_url": f"https://github.com/{REPO}/issues/42", "labels": []}
            self.created_issues.append(issue)
            return httpx.Response(201, json=issue)
        if p == f"{base}/issues":
            label = req.url.params.get("labels")
            items = [{"number": 7, "title": "Fix rounding", "state": "open", "labels": [{"name": "devpilot"}],
                      "html_url": f"https://github.com/{REPO}/issues/7"},
                     {"number": 5, "title": "Add totals", "state": "open", "labels": [{"name": "devpilot-review"}],
                      "pull_request": {"url": "x"}, "html_url": f"https://github.com/{REPO}/pull/5"}]
            if label:
                items = [i for i in items if any(x["name"] == label for x in i["labels"])]
            return httpx.Response(200, json=items)
        if p.startswith(f"{base}/issues/") and p.endswith("/events"):
            return httpx.Response(200, json=[{"event": "labeled", "label": {"name": k}, "created_at": v,
                                              "actor": {"login": "octocat"}} for k, v in self.labels.items()])
        if p == f"{base}/issues/7":
            return httpx.Response(200, json={"number": 7, "title": "Fix rounding", "body": "Totals off",
                                             "state": "open", "html_url": f"https://github.com/{REPO}/issues/7"})
        if p == f"{base}/issues/9":
            return httpx.Response(200, json={"number": 9, "title": "Old", "state": "closed"})
        if p == f"{base}/issues/5":
            return httpx.Response(200, json={"number": 5, "title": "PR", "state": "open", "pull_request": {}})
        if p == f"{base}/pulls" and m == "GET":
            return httpx.Response(200, json=[{"number": 5, "title": "Add totals", "html_url": "u", "draft": False,
                                              "head": {"ref": "feat"}, "base": {"ref": "main"}}])
        if p == f"{base}/pulls/5" and m == "GET":
            if "diff" in req.headers.get("accept", ""):
                return httpx.Response(200, text=DIFF)
            return httpx.Response(200, json={"number": 5, "title": "Add totals", "body": "Adds rounding",
                                             "state": "open", "html_url": f"https://github.com/{REPO}/pull/5",
                                             "head": {"sha": "headsha", "ref": "feat"},
                                             "base": {"sha": "basesha", "ref": "main"}})
        if p == f"{base}/pulls/6":
            return httpx.Response(200, json={"number": 6, "state": "closed"})
        if p == f"{base}/pulls/5/reviews" and m == "POST":
            data = json.loads(req.content)
            if self.reject_inline and data.get("comments"):
                return httpx.Response(422, json={"message": "Unprocessable"})
            self.reviews.append(data)
            return httpx.Response(200, json={"id": 1, "html_url": f"https://github.com/{REPO}/pull/5#review-1"})
        return httpx.Response(404)


@pytest.fixture
def fake():
    return FakeGitHub()


@pytest.fixture
def http(fake):
    return httpx.Client(transport=httpx.MockTransport(fake))


@pytest.fixture
def fs(settings):
    settings.credentials_encryption_keys = SecretStr(generate_key())
    settings.github_api_url = "https://api.github.test"
    settings.model_routing = {"independent_review": "fake:fake-reviewer"}
    return settings


@pytest.fixture
def client(fs, session_factory, http):
    app = create_app(fs, session_factory)
    app.state.github_http = http
    return TestClient(app)


def bearer(t):
    return {"authorization": f"Bearer {t['token']}"}


@pytest.fixture
def repo_id(client, session, tenant_a):
    r = client.post(f"/organizations/{tenant_a['org'].id}/github/connect-token",
                    json={"account": "octocat", "token": TOKEN}, headers=bearer(tenant_a))
    assert r.status_code == 200, r.text
    return str(session.query(Repository).filter_by(full_name=REPO).one().id)


def add_member(session, tenant, role="member"):
    from app.core.security import generate_api_token, hash_api_token
    from app.db.models import ApiToken

    u = User(email=f"{role}-{uuid.uuid4().hex[:6]}@example.test")
    session.add(u)
    session.flush()
    session.add(OrganizationMember(organization_id=tenant["org"].id, user_id=u.id, role=role))
    tok = generate_api_token()
    session.add(ApiToken(user_id=u.id, token_hash=hash_api_token(tok)))
    session.commit()
    return {"token": tok, "user": u, "org": tenant["org"]}


# ---------------------------------------------------------------- repository settings
def test_repo_settings_roundtrip_and_validation(client, session, tenant_a, repo_id):
    url = f"/repositories/{repo_id}/settings"
    s = client.get(url, headers=bearer(tenant_a)).json()
    assert s["trigger_label"] == "devpilot" and s["review_label"] == "devpilot-review" and s["pr_reviews_enabled"]
    assert s["commands"] == {"test": None, "lint": None, "typecheck": None} and ".git/" in s["platform_protected_paths"]
    r = client.patch(url, headers=bearer(tenant_a), json={
        "trigger_label": "ai-fix", "commands": {"test": "python -m pytest -q tests"},
        "protected_paths": ["migrations/", "config\\prod.yml"], "pr_reviews_enabled": False})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["trigger_label"] == "ai-fix" and s["commands"]["test"] == "python -m pytest -q tests"
    assert s["protected_paths"] == ["config/prod.yml", "migrations/"] and s["pr_reviews_enabled"] is False
    repo = session.get(Repository, uuid.UUID(repo_id))
    session.refresh(repo)
    assert repo.config["commands"]["test"] == ["python", "-m", "pytest", "-q", "tests"]
    for bad in ({"commands": {"test": "rm -rf /"}}, {"commands": {"lint": "npm publish"}},
                {"protected_paths": ["../outside"]}, {"protected_paths": ["/etc/passwd"]},
                {"trigger_label": "devpilot-review"}, {"trigger_label": "bad\nlabel"}, {"unknown": 1}):
        assert client.patch(url, headers=bearer(tenant_a), json=bad).status_code == 422, bad
    # reset to defaults
    s = client.patch(url, headers=bearer(tenant_a), json={"trigger_label": "", "commands": {"test": ""}}).json()
    assert s["trigger_label"] == "devpilot" and s["commands"]["test"] is None
    member = add_member(session, tenant_a)
    assert client.get(url, headers=bearer(member)).status_code == 200
    assert client.patch(url, headers=bearer(member), json={"enabled": False}).status_code == 403


def test_other_org_cannot_see_repo(client, tenant_b, repo_id):
    assert client.get(f"/repositories/{repo_id}/settings", headers=bearer(tenant_b)).status_code == 404
    assert client.post(f"/repositories/{repo_id}/tasks", json={"issue_number": 7},
                       headers=bearer(tenant_b)).status_code == 404


# ---------------------------------------------------------------- run from the dashboard
def test_run_existing_issue_and_new_issue(client, session, tenant_a, repo_id, fake):
    issues = client.get(f"/repositories/{repo_id}/issues", headers=bearer(tenant_a)).json()
    assert [i["number"] for i in issues] == [7]  # pull requests are not listed as issues
    r = client.post(f"/repositories/{repo_id}/tasks", json={"issue_number": 7}, headers=bearer(tenant_a))
    assert r.status_code == 201, r.text
    task = session.get(Task, uuid.UUID(r.json()["task_id"]))
    assert task.kind == "issue" and task.issue_title == "Fix rounding" and task.status == "queued"
    assert task.requested_by.endswith("(dashboard)")
    assert client.post(f"/repositories/{repo_id}/tasks", json={"issue_number": 7},
                       headers=bearer(tenant_a)).status_code == 409  # already running
    assert client.post(f"/repositories/{repo_id}/tasks", json={"issue_number": 9},
                       headers=bearer(tenant_a)).status_code == 409  # closed
    assert client.post(f"/repositories/{repo_id}/tasks", json={"issue_number": 5},
                       headers=bearer(tenant_a)).status_code == 422  # a PR
    for bad in ({}, {"issue_number": 7, "title": "x"}):
        assert client.post(f"/repositories/{repo_id}/tasks", json=bad, headers=bearer(tenant_a)).status_code == 422
    r = client.post(f"/repositories/{repo_id}/tasks", json={"title": "Add coupon support", "body": "Codes like X10"},
                    headers=bearer(tenant_a))
    assert r.status_code == 201 and r.json()["issue_number"] == 42 and fake.created_issues[0]["title"] == \
        "Add coupon support"


def test_disabled_repo_and_viewer(client, session, tenant_a, repo_id):
    viewer = add_member(session, tenant_a, role="viewer")
    assert client.post(f"/repositories/{repo_id}/tasks", json={"issue_number": 7},
                       headers=bearer(viewer)).status_code == 403
    client.patch(f"/repositories/{repo_id}/settings", json={"enabled": False}, headers=bearer(tenant_a))
    r = client.post(f"/repositories/{repo_id}/tasks", json={"issue_number": 7}, headers=bearer(tenant_a))
    assert r.status_code == 409 and "disabled" in r.json()["detail"]


# ---------------------------------------------------------------- PR review mode
def test_start_review_rules(client, tenant_a, repo_id):
    pulls = client.get(f"/repositories/{repo_id}/pulls", headers=bearer(tenant_a)).json()
    assert pulls[0]["number"] == 5 and pulls[0]["head"] == "feat"
    assert client.post(f"/repositories/{repo_id}/reviews", json={"pr_number": 6},
                       headers=bearer(tenant_a)).status_code == 409  # closed
    r = client.post(f"/repositories/{repo_id}/reviews", json={"pr_number": 5}, headers=bearer(tenant_a))
    assert r.status_code == 201 and r.json()["kind"] == "pr_review"
    assert client.post(f"/repositories/{repo_id}/reviews", json={"pr_number": 5},
                       headers=bearer(tenant_a)).status_code == 409  # already reviewing
    client.patch(f"/repositories/{repo_id}/settings", json={"pr_reviews_enabled": False}, headers=bearer(tenant_a))
    assert client.post(f"/repositories/{repo_id}/reviews", json={"pr_number": 5},
                       headers=bearer(tenant_a)).status_code == 409


def _worker(fs, session_factory, http, provider):
    sandboxes = SandboxManager(fs)

    def factory(task_id):
        return TaskRuntime(task_id=task_id, settings=fs, session_factory=session_factory,
                           gateway=ModelGateway(settings=fs, providers={"fake": provider}),
                           sandboxes=sandboxes, repo_access=GitHubAppAccess(fs))

    w = Worker(fs, session_factory, factory, worker_id="test-worker")
    w._github_http = http
    return w


REVIEW = {"verdict": "request_changes", "issue_addressed": True, "summary": "Rounding hides a bug.", "findings": [
    {"severity": "major", "category": "correctness", "path": "shop/cart.py", "line_start": 13, "line_end": 13,
     "message": "Rounding here loses cents for large carts.", "suggestion": "Use Decimal."},
    {"severity": "minor", "category": "tests", "path": "tests/test_cart.py", "line_start": 1, "line_end": 1,
     "message": "No test for negative totals.", "suggestion": ""}]}


def test_worker_posts_comment_only_review_and_notifies(client, session, session_factory, fs, http, fake,
                                                       tenant_a, repo_id):
    member = add_member(session, tenant_a)
    client.put("/me/notification-preferences", json={"prefs": {"review_posted": False}}, headers=bearer(member))
    task_id = client.post(f"/repositories/{repo_id}/reviews", json={"pr_number": 5},
                          headers=bearer(tenant_a)).json()["task_id"]
    provider = FakeProvider().script("independent_review", REVIEW)
    w = _worker(fs, session_factory, http, provider)
    assert w.run_once() == "completed"

    review = fake.reviews[0]
    assert review["event"] == "COMMENT" and review["commit_id"] == "headsha"  # never APPROVE / REQUEST_CHANGES
    assert [c["path"] for c in review["comments"]] == ["shop/cart.py"] and review["comments"][0]["line"] == 13
    assert "No test for negative totals" in review["body"]  # not on a diff line: goes into the summary
    session.expire_all()
    task = session.get(Task, uuid.UUID(task_id))
    assert task.status == "completed" and task.pr_url.endswith("/pull/5") and task.head_sha == "headsha"
    assert task.result["review_url"].endswith("#review-1") and task.result["review_verdict"] == "request_changes"
    out = client.get(f"/tasks/{task_id}", headers=bearer(tenant_a)).json()
    assert out["kind"] == "pr_review" and out["summary"]["review_url"]
    # notifications: the admin gets one, the member turned this kind off
    mine = client.get("/notifications", headers=bearer(tenant_a)).json()
    assert mine["unread"] == 1 and mine["items"][0]["kind"] == "review_posted"
    assert mine["items"][0]["link"] == f"/tasks/{task_id}"
    assert client.get("/notifications", headers=bearer(member)).json()["unread"] == 0


def test_review_falls_back_to_summary_when_inline_rejected(client, session_factory, fs, http, fake, tenant_a, repo_id):
    fake.reject_inline = True
    client.post(f"/repositories/{repo_id}/reviews", json={"pr_number": 5}, headers=bearer(tenant_a))
    w = _worker(fs, session_factory, http, FakeProvider().script("independent_review", REVIEW))
    assert w.run_once() == "completed"
    assert fake.reviews[0].get("comments") is None and "Rounding hides a bug" in fake.reviews[0]["body"]


def test_poll_uses_repo_labels_and_creates_review_tasks(client, session, fs, http, fake, tenant_a, repo_id):
    assert github_token.poll_due(session, fs, http) == 2  # issue #7 (devpilot) + PR #5 (devpilot-review)
    kinds = {(t.kind, t.issue_number) for t in session.query(Task).all()}
    assert kinds == {("issue", 7), ("pr_review", 5)}
    # custom trigger label: the default label no longer triggers
    client.patch(f"/repositories/{repo_id}/settings", json={"trigger_label": "ai-fix", "pr_reviews_enabled": False},
                 headers=bearer(tenant_a))
    for t in session.query(Task).all():
        t.status = "completed"
    session.commit()
    fake.labels = {"devpilot": "2030-01-01T00:00:00Z", "devpilot-review": "2030-01-01T00:00:00Z"}
    later = utcnow() + timedelta(hours=1)
    assert github_token.poll_due(session, fs, http, now=later) == 0


def test_commentable_lines():
    assert commentable_lines(DIFF) == {"shop/cart.py": {10, 11, 12, 13}}


# ---------------------------------------------------------------- notifications
def test_notifications_read_and_isolation(client, session, tenant_a, tenant_b, repo_id):
    from app.services.task_lifecycle import transition

    task_id = client.post(f"/repositories/{repo_id}/tasks", json={"issue_number": 7},
                          headers=bearer(tenant_a)).json()["task_id"]
    task = session.get(Task, uuid.UUID(task_id))
    transition(session, task, "failed", "tests kept failing")
    session.commit()
    n = client.get("/notifications", headers=bearer(tenant_a)).json()
    assert n["unread"] == 1 and n["items"][0]["kind"] == "task_failed" and "tests kept failing" in n["items"][0]["body"]
    assert client.get("/notifications", headers=bearer(tenant_b)).json()["unread"] == 0
    # tenant_b cannot mark tenant_a's notification read
    client.post("/notifications/read", json={"ids": [n["items"][0]["id"]]}, headers=bearer(tenant_b))
    assert client.get("/notifications", headers=bearer(tenant_a)).json()["unread"] == 1
    assert client.post("/notifications/read", json={}, headers=bearer(tenant_a)).status_code == 204
    assert client.get("/notifications", headers=bearer(tenant_a)).json()["unread"] == 0
    assert session.query(Notification).count() == 1
    prefs = client.get("/me/notification-preferences", headers=bearer(tenant_a)).json()
    assert {p["key"] for p in prefs} == {"pr_created", "review_posted", "task_failed", "task_needs_attention"}
    prefs = client.put("/me/notification-preferences", json={"prefs": {"task_failed": False, "nope": True}},
                       headers=bearer(tenant_a)).json()
    assert {p["key"]: p["enabled"] for p in prefs}["task_failed"] is False


def test_other_tenants_tasks_do_not_notify(session, tenant_a, tenant_b):
    from app.services.task_lifecycle import transition

    t = Task(organization_id=tenant_b["org"].id, repository_id=tenant_b["repo"].id, github_delivery_id="x1",
             issue_number=1, issue_title="t", status="queued")
    session.add(t)
    session.flush()
    transition(session, t, "failed", "boom")
    session.commit()
    users = {n.user_id for n in session.query(Notification).all()}
    assert users == {tenant_b["user"].id}


def test_make_tenant_still_works(session):
    assert make_tenant(session, "Solo", 9999, 9998, "solo/x")["repo"].full_name == "solo/x"
