"""GitHub connections with the organization's own token: no server-wide GitHub App, no webhooks."""

from __future__ import annotations

import uuid
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.crypto import generate_key
from app.db.models import GitHubInstallation, Repository, SecurityEvent, Task
from app.db.models.base import utcnow
from app.integrations.github.port import GitHubAppAccess
from app.main import create_app
from app.services import github_token
from tests.conftest import make_tenant

TOKEN = "ghp_" + "a" * 36
OTHER = "ghp_" + "b" * 36


class FakeGitHub:
    def __init__(self):
        self.users = {TOKEN: "octocat", OTHER: "someone"}
        self.issues: list[dict] = []
        self.labeled_at = "2026-12-01T10:00:00Z"
        self.seen_tokens: set[str] = set()

    def __call__(self, req: httpx.Request) -> httpx.Response:
        tok = req.headers.get("authorization", "").split()[-1]
        self.seen_tokens.add(tok)
        if tok not in self.users:
            return httpx.Response(401)
        p = req.url.path
        if p == "/user":
            return httpx.Response(200, json={"login": self.users[tok]})
        if p == "/users/octocat":
            return httpx.Response(200, json={"login": "octocat", "type": "User"})
        if p == "/users/octo-org":
            return httpx.Response(200, json={"login": "octo-org", "type": "Organization"})
        if p.startswith("/users/"):
            return httpx.Response(404)
        if p == "/user/repos":
            if self.users[tok] != "octocat":
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[
                {"id": 501, "full_name": "octocat/shop", "default_branch": "main", "private": True,
                 "permissions": {"push": True}},
                {"id": 502, "full_name": "octocat/readonly", "permissions": {"push": False}},
                {"id": 503, "full_name": "octocat/old", "permissions": {"push": True}, "archived": True}])
        if p == "/orgs/octo-org/repos":
            return httpx.Response(200, json=[{"id": 601, "full_name": "octo-org/api", "default_branch": "dev",
                                              "permissions": {"push": True}}])
        if p == "/repos/octocat/shop/issues":
            return httpx.Response(200, json=self.issues)
        if p.startswith("/repos/octocat/shop/issues/") and p.endswith("/events"):
            return httpx.Response(200, json=[
                {"event": "labeled", "label": {"name": "bug"}, "created_at": "2026-11-01T00:00:00Z"},
                {"event": "labeled", "label": {"name": "devpilot"}, "created_at": self.labeled_at,
                 "actor": {"login": "octocat"}}])
        return httpx.Response(404)


@pytest.fixture
def fake():
    return FakeGitHub()


@pytest.fixture
def http(fake):
    return httpx.Client(transport=httpx.MockTransport(fake))


@pytest.fixture
def tk_settings(settings):
    settings.credentials_encryption_keys = SecretStr(generate_key())
    settings.github_api_url = "https://api.github.test"
    settings.github_app_id = ""  # no server-wide GitHub App at all
    return settings


@pytest.fixture
def client(tk_settings, session_factory, http):
    app = create_app(tk_settings, session_factory)
    app.state.github_http = http
    return TestClient(app)


def bearer(t):
    return {"authorization": f"Bearer {t['token']}"}


def connect(client, tenant, account="octocat", token=TOKEN):
    return client.post(f"/organizations/{tenant['org'].id}/github/connect-token",
                       json={"account": account, "token": token}, headers=bearer(tenant))


def test_connect_stores_token_encrypted_and_syncs_writable_repos(client, session, tenant_a):
    listing = client.get(f"/organizations/{tenant_a['org'].id}/github", headers=bearer(tenant_a)).json()
    assert listing["token_connect_available"] is True and listing["app_configured"] is False
    r = connect(client, tenant_a)
    assert r.status_code == 200, r.text
    inst = r.json()["installation"]
    assert inst["auth_type"] == "token" and inst["account_login"] == "octocat" and inst["repositories"] == 1
    assert inst["token_hint"] == "ghp_…aaaa" and TOKEN not in r.text
    conn = session.get(GitHubInstallation, uuid.UUID(inst["id"]))
    assert conn.token_ciphertext and TOKEN not in conn.token_ciphertext and conn.github_installation_id is None
    names = [x["full_name"] for x in client.get("/repositories", headers=bearer(tenant_a)).json()]
    assert "octocat/shop" in names and "octocat/readonly" not in names and "octocat/old" not in names
    assert TOKEN not in client.get(f"/organizations/{tenant_a['org'].id}/github", headers=bearer(tenant_a)).text


def test_connect_organization_account(client, tenant_a):
    r = connect(client, tenant_a, account="octo-org")
    assert r.status_code == 200 and r.json()["installation"]["account_type"] == "Organization"


def test_connect_errors(client, session, tenant_a):
    assert connect(client, tenant_a, token="ghp_" + "z" * 36).status_code == 400  # rejected by GitHub
    assert connect(client, tenant_a, token="short").status_code == 422
    assert connect(client, tenant_a, account="no-such-user").status_code == 404
    r = connect(client, tenant_a, token=OTHER)  # valid token, but no write access to octocat's repos
    assert r.status_code == 403 and "can't write" in r.json()["detail"]
    viewer = make_tenant(session, "ViewTok", 3005, 7005, "view/repo5", role="viewer")
    assert connect(client, viewer).status_code == 403


def test_reconnect_replaces_token_and_disconnect_wipes_it(client, session, tenant_a):
    first = connect(client, tenant_a).json()["installation"]["id"]
    assert connect(client, tenant_a).json()["installation"]["id"] == first  # same account: updated in place
    r = client.delete(f"/organizations/{tenant_a['org'].id}/github/installations/{first}", headers=bearer(tenant_a))
    assert r.status_code == 204
    session.expire_all()
    conn = session.get(GitHubInstallation, uuid.UUID(first))
    assert conn.deleted_at is not None and conn.token_ciphertext is None
    assert connect(client, tenant_a).status_code == 200  # can connect again; repos move back


def test_repo_used_by_another_org_is_not_taken(client, session, tenant_a, tenant_b):
    assert connect(client, tenant_a).status_code == 200
    connect(client, tenant_b)
    repo = session.query(Repository).filter_by(github_repo_id=501).one()
    assert repo.organization_id == tenant_a["org"].id
    assert session.query(SecurityEvent).filter_by(action="repository.rebind", decision="deny").count() >= 1


def test_sync_uses_stored_token(client, tenant_a, fake):
    inst = connect(client, tenant_a).json()["installation"]["id"]
    fake.seen_tokens.clear()
    r = client.post(f"/organizations/{tenant_a['org'].id}/github/installations/{inst}/sync", headers=bearer(tenant_a))
    assert r.status_code == 200 and r.json()["repositories"] == 1 and TOKEN in fake.seen_tokens


def _issue(n=7):
    return {"number": n, "title": "Fix rounding", "body": "Totals are off", "state": "open",
            "html_url": f"https://github.com/octocat/shop/issues/{n}", "labels": [{"name": "devpilot"}]}


def test_poll_creates_one_task_per_labeling(client, session, tk_settings, http, tenant_a, fake):
    connect(client, tenant_a)
    fake.issues = [_issue(), {**_issue(8), "pull_request": {"url": "x"}}]  # PRs are ignored
    assert github_token.poll_due(session, tk_settings, http) == 1
    task = session.query(Task).filter_by(issue_number=7).one()
    assert task.organization_id == tenant_a["org"].id and task.requested_by == "octocat"
    # active task: nothing new; and the interval has not elapsed
    assert github_token.poll_due(session, tk_settings, http) == 0
    later = utcnow() + timedelta(seconds=tk_settings.github_poll_seconds + 1)
    assert github_token.poll_due(session, tk_settings, http, now=later) == 0
    # finished task, label not re-added: still nothing
    task.status = "completed"
    session.commit()
    assert github_token.poll_due(session, tk_settings, http, now=later + timedelta(minutes=2)) == 0
    # label removed and added again later: a new task
    fake.labeled_at = (utcnow() + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert github_token.poll_due(session, tk_settings, http, now=later + timedelta(minutes=10)) == 1


def test_poll_marks_revoked_token_and_respects_kill_switch(client, session, tk_settings, http, tenant_a, fake):
    connect(client, tenant_a)
    fake.issues = [_issue()]
    tk_settings.global_kill_switch = True
    assert github_token.poll_due(session, tk_settings, http) == 0
    tk_settings.global_kill_switch = False
    del fake.users[TOKEN]  # revoked on GitHub
    later = utcnow() + timedelta(hours=1)
    assert github_token.poll_due(session, tk_settings, http, now=later) == 0
    conn = session.query(GitHubInstallation).filter_by(auth_type="token").one()
    assert conn.suspended_at is not None
    listed = client.get(f"/organizations/{tenant_a['org'].id}/github", headers=bearer(tenant_a)).json()
    mine = [i for i in listed["installations"] if i["auth_type"] == "token"]
    assert mine[0]["account_login"] == "octocat" and mine[0]["suspended"] is True


def test_task_repo_access_uses_org_token_and_never_revokes_it(tk_settings):
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, req.headers["authorization"]))
        if req.url.path == "/repos/octocat/shop":
            return httpx.Response(200, json={"id": 501, "default_branch": "main"})
        if req.url.path.startswith("/repos/octocat/shop/branches/"):
            return httpx.Response(200, json={"commit": {"sha": "abc123"}})
        return httpx.Response(404)

    access = GitHubAppAccess(tk_settings)
    import app.integrations.github.port as port

    real = port.GitHubClient
    port.GitHubClient = lambda tok, base: real(tok, base, http=httpx.Client(
        base_url=base, transport=httpx.MockTransport(handler)))
    try:
        h = access.open(installation_id=None, github_repo_id=501, full_name="octocat/shop", base_branch="main",
                        token=TOKEN)
        assert h.token == TOKEN and h.base_sha == "abc123"
        assert access.recheck_access(h) is True
        access.close(h)
    finally:
        port.GitHubClient = real
    assert all(auth == f"token {TOKEN}" for _, _, auth in calls)
    assert not any(m == "DELETE" for m, _, _ in calls)
