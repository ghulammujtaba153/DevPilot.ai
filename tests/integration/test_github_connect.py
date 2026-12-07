"""Dashboard "Connect GitHub": signed state, proof of installation access, linking, sync, disconnect."""

from __future__ import annotations

import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.db.models import GitHubInstallation, Organization, Repository
from app.main import create_app
from app.services import github_connect as gh
from tests.conftest import issue_payload, make_tenant, signed

INSTALL_ID = 777
OTHER_ID = 778


class FakeGitHub:
    """Just enough of GitHub's REST + OAuth endpoints."""

    def __init__(self):
        self.user_installations = {"gho_owner": [INSTALL_ID], "gho_stranger": [], "gho_multi": [INSTALL_ID, OTHER_ID]}
        self.codes = {"good": "gho_owner", "stranger": "gho_stranger", "multi": "gho_multi", "multi2": "gho_multi"}
        self.repos = [{"id": 9001, "full_name": "octo-org/api", "default_branch": "main", "private": True},
                      {"id": 9002, "full_name": "octo-org/web", "default_branch": "develop", "private": False}]
        self.revoked: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.url.host == "github.test" and path == "/login/oauth/access_token":
            code = parse_qs(req.content.decode())["code"][0]
            tok = self.codes.pop(code, None)  # codes are single-use
            return httpx.Response(200, json={"access_token": tok} if tok else {"error": "bad_verification_code"})
        if path == "/app":
            return httpx.Response(200, json={"slug": "devpilot-test"})
        if path == "/user/installations":
            tok = req.headers["authorization"].split()[-1]
            accounts = {INSTALL_ID: ("octo-org", "Organization"), OTHER_ID: ("octocat", "User")}
            return httpx.Response(200, json={"installations": [
                {"id": i, "account": {"login": accounts[i][0], "type": accounts[i][1]}}
                for i in self.user_installations[tok]]})
        if path.startswith("/applications/") and req.method == "DELETE":
            self.revoked.append(path)
            return httpx.Response(204)
        if path == f"/app/installations/{INSTALL_ID}":
            account = {"login": "octo-org", "type": "Organization"}
            return httpx.Response(200, json={"id": INSTALL_ID, "account": account})
        if path == f"/app/installations/{OTHER_ID}":
            return httpx.Response(200, json={"id": OTHER_ID, "account": {"login": "octocat", "type": "User"}})
        if path == f"/app/installations/{OTHER_ID}/access_tokens":
            return httpx.Response(201, json={"token": "ghs_other", "expires_at": "2099-01-01T00:00:00Z"})
        if path == f"/app/installations/{INSTALL_ID}/access_tokens":
            return httpx.Response(201, json={"token": "ghs_inst", "expires_at": "2099-01-01T00:00:00Z"})
        if path == "/installation/repositories":
            if req.headers["authorization"].endswith("ghs_other"):
                return httpx.Response(200, json={"repositories": [
                    {"id": 9100, "full_name": "octocat/hello", "default_branch": "main", "private": False}]})
            return httpx.Response(200, json={"repositories": self.repos})
        return httpx.Response(404)


@pytest.fixture
def fake():
    return FakeGitHub()


@pytest.fixture
def gh_settings(settings):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    settings.github_app_id = "12345"
    settings.github_private_key = SecretStr(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()).decode())
    settings.github_client_id = "Iv1.client"
    settings.github_client_secret = SecretStr("client-secret")
    settings.github_api_url = "https://api.github.test"
    settings.github_web_url = "https://github.test"
    gh._slug_cache.clear()
    return settings


@pytest.fixture
def client(gh_settings, session_factory, fake):
    app = create_app(gh_settings, session_factory)
    app.state.github_http = httpx.Client(transport=httpx.MockTransport(fake))
    return TestClient(app)


def bearer(t):
    return {"authorization": f"Bearer {t['token']}"}


def start(client, tenant):
    r = client.post(f"/organizations/{tenant['org'].id}/github/connect", headers=bearer(tenant))
    assert r.status_code == 200, r.text
    url = urlparse(r.json()["install_url"])
    assert url.netloc == "github.test" and url.path == "/apps/devpilot-test/installations/new"
    assert parse_qs(url.query)["state"][0] == r.json()["state"]
    auth = urlparse(r.json()["authorize_url"])
    assert auth.path == "/login/oauth/authorize" and parse_qs(auth.query)["client_id"] == ["Iv1.client"]
    return r.json()["state"]


def link(client, tenant, state, code="good", installation_id=INSTALL_ID):
    body = {"code": code, "state": state}
    if installation_id is not None:
        body["installation_id"] = installation_id
    return client.post("/github/link", json=body, headers=bearer(tenant))


def test_connect_links_installation_and_syncs_repos(client, tenant_a, session, fake):
    r = link(client, tenant_a, start(client, tenant_a))
    assert r.status_code == 200, r.text
    inst = r.json()["installation"]
    assert r.json()["organization_id"] == str(tenant_a["org"].id)
    assert (inst["account_login"], inst["account_type"], inst["repositories"]) == ("octo-org", "Organization", 2)
    assert inst["manage_url"].endswith(f"/organizations/octo-org/settings/installations/{INSTALL_ID}")
    repos = {r.full_name: r for r in session.query(Repository).filter_by(organization_id=tenant_a["org"].id)}
    assert {"octo-org/api", "octo-org/web"} <= set(repos) and repos["octo-org/web"].default_branch == "develop"
    assert fake.revoked, "the one-off user token must be revoked"
    listing = client.get(f"/organizations/{tenant_a['org'].id}/github", headers=bearer(tenant_a)).json()
    assert listing["connect_available"] is True
    assert "octo-org" in [i["account_login"] for i in listing["installations"]]


def test_linked_repo_accepts_issue_webhooks(client, tenant_a, session):
    link(client, tenant_a, start(client, tenant_a))
    body, sig = signed(issue_payload(installation_id=INSTALL_ID, repo_id=9001, full_name="octo-org/api"))
    r = client.post("/webhooks/github", content=body, headers={"x-hub-signature-256": sig, "x-github-event": "issues",
                                                              "x-github-delivery": "gc-1"})
    assert r.status_code == 202 and r.json()["status"] == "accepted"


def test_user_without_access_to_installation_is_refused(client, tenant_a, session):
    r = link(client, tenant_a, start(client, tenant_a), code="stranger")
    assert r.status_code == 403 and "does not have access" in r.json()["detail"]
    assert session.query(GitHubInstallation).filter_by(github_installation_id=INSTALL_ID).count() == 0


def test_bad_or_reused_code(client, tenant_a):
    state = start(client, tenant_a)
    assert link(client, tenant_a, state).status_code == 200
    assert link(client, tenant_a, state).status_code == 400  # code already used
    assert link(client, tenant_a, start(client, tenant_a), code="nope").status_code == 400


def test_state_must_be_genuine_fresh_and_same_user(client, gh_settings, tenant_a, tenant_b):
    state = start(client, tenant_a)
    body, sig = state.split(".")
    assert link(client, tenant_a, body + "." + sig[:-2] + "AA").status_code == 400  # tampered
    expired = gh.make_state(gh_settings, tenant_a["org"].id, tenant_a["user"].id, now=time.time() - 3600)
    assert link(client, tenant_a, expired).status_code == 400
    # tenant_b replaying tenant_a's state: not an admin of that org -> 404 (existence not leaked)
    assert link(client, tenant_b, state).status_code == 404


def test_state_from_another_admin_of_same_org_is_refused(client, gh_settings, session, tenant_a):
    from app.core.security import generate_api_token, hash_api_token
    from app.db.models import ApiToken, OrganizationMember, User

    other = User(email="other-admin@example.com")
    session.add(other)
    session.flush()
    session.add(OrganizationMember(organization_id=tenant_a["org"].id, user_id=other.id, role="admin"))
    tok = generate_api_token()
    session.add(ApiToken(user_id=other.id, token_hash=hash_api_token(tok)))
    session.commit()
    r = link(client, {"token": tok}, start(client, tenant_a))
    assert r.status_code == 403 and "different user" in r.json()["detail"]


def test_installation_used_by_another_org_is_not_stolen(client, session, tenant_a):
    owner = make_tenant(session, "OctoOwner", INSTALL_ID, 9001, "octo-org/api")  # has members
    r = link(client, tenant_a, start(client, tenant_a))
    assert r.status_code == 409
    inst = session.query(GitHubInstallation).filter_by(github_installation_id=INSTALL_ID).one()
    session.refresh(inst)
    assert inst.organization_id == owner["org"].id


def test_placeholder_org_from_installation_webhook_is_adopted(client, session, tenant_a):
    payload = {"action": "created", "installation": {"id": INSTALL_ID, "account": {"login": "octo-org"}},
               "repositories": [{"id": 9001, "full_name": "octo-org/api", "private": True}]}
    body, sig = signed(payload)
    client.post("/webhooks/github", content=body,
                headers={"x-hub-signature-256": sig, "x-github-event": "installation", "x-github-delivery": "i-1"})
    placeholder = session.query(GitHubInstallation).filter_by(github_installation_id=INSTALL_ID).one().organization_id
    assert placeholder != tenant_a["org"].id
    assert link(client, tenant_a, start(client, tenant_a)).status_code == 200
    session.expire_all()
    inst = session.query(GitHubInstallation).filter_by(github_installation_id=INSTALL_ID).one()
    assert inst.organization_id == tenant_a["org"].id
    assert session.get(Organization, placeholder) is None
    assert session.query(Repository).filter_by(github_repo_id=9001).one().organization_id == tenant_a["org"].id


def test_sync_and_disconnect(client, session, tenant_a, fake):
    inst_id = link(client, tenant_a, start(client, tenant_a)).json()["installation"]["id"]
    org = tenant_a["org"].id
    fake.repos = fake.repos[:1]  # user removed octo-org/web from the installation on GitHub
    r = client.post(f"/organizations/{org}/github/installations/{inst_id}/sync", headers=bearer(tenant_a))
    assert r.status_code == 200 and r.json()["repositories"] == 1
    names = [x["full_name"] for x in client.get("/repositories", headers=bearer(tenant_a)).json()]
    assert "octo-org/web" not in names and "octo-org/api" in names
    r = client.delete(f"/organizations/{org}/github/installations/{inst_id}", headers=bearer(tenant_a))
    assert r.status_code == 204
    listed = client.get(f"/organizations/{org}/github", headers=bearer(tenant_a)).json()["installations"]
    assert "octo-org" not in [i["account_login"] for i in listed]
    names = [x["full_name"] for x in client.get("/repositories", headers=bearer(tenant_a)).json()]
    assert "octo-org/api" not in names


def test_roles_and_configuration(client, gh_settings, session, tenant_a):
    viewer = make_tenant(session, "ViewCo", 3003, 7003, "view/repo", role="viewer")
    org = viewer["org"].id
    r = client.get(f"/organizations/{org}/github", headers=bearer(viewer))
    assert r.status_code == 200 and r.json()["setup"] == []  # checklist is admin-only
    assert client.post(f"/organizations/{org}/github/connect", headers=bearer(viewer)).status_code == 403
    gh_settings.github_client_secret = SecretStr("")
    r = client.post(f"/organizations/{tenant_a['org'].id}/github/connect", headers=bearer(tenant_a))
    assert r.status_code == 503 and "DEVPILOT_GITHUB_CLIENT_ID" in r.json()["detail"]
    listing = client.get(f"/organizations/{tenant_a['org'].id}/github", headers=bearer(tenant_a)).json()
    assert listing["connect_available"] is False and listing["app_slug"] == "devpilot-test"
    assert {i["key"]: i["ok"] for i in listing["setup"]} == {
        "app_id": True, "private_key": True, "webhook_secret": True, "client_id": True, "client_secret": False}


def test_sign_in_only_links_the_single_existing_installation(client, tenant_a):
    """App already installed: GitHub sign-in (no installation_id) is enough to link it."""
    r = link(client, tenant_a, start(client, tenant_a), installation_id=None)
    assert r.status_code == 200, r.text
    assert r.json()["installation"]["account_login"] == "octo-org" and r.json()["choices"] == []


def test_sign_in_only_with_no_installations(client, tenant_a):
    r = link(client, tenant_a, start(client, tenant_a), code="stranger", installation_id=None)
    assert r.status_code == 404 and "Connect GitHub account" in r.json()["detail"]


def test_several_installations_offer_a_choice(client, tenant_a, tenant_b, session):
    r = link(client, tenant_a, start(client, tenant_a), code="multi", installation_id=None)
    assert r.status_code == 200 and r.json()["installation"] is None
    assert {c["account_login"] for c in r.json()["choices"]} == {"octo-org", "octocat"}
    sel = r.json()["selection"]
    pick = lambda who, iid, selection=sel: client.post(  # noqa: E731
        "/github/link/select", json={"installation_id": iid, "selection": selection}, headers=bearer(who))
    assert pick(tenant_a, 999).status_code == 403  # not one the user can access
    assert pick(tenant_a, OTHER_ID, sel[:-3] + "AAA").status_code == 400  # tampered
    assert pick(tenant_b, OTHER_ID).status_code == 404  # another org's admin cannot use it
    r = pick(tenant_a, OTHER_ID)
    assert r.status_code == 200 and r.json()["installation"]["account_login"] == "octocat"
    assert r.json()["installation"]["account_type"] == "User" and r.json()["installation"]["repositories"] == 1


def test_disconnected_installation_can_be_reconnected_elsewhere(client, session, tenant_a):
    owner = make_tenant(session, "OldOwner", INSTALL_ID, 9001, "octo-org/api")
    inst = session.query(GitHubInstallation).filter_by(github_installation_id=INSTALL_ID).one()
    r = client.delete(f"/organizations/{owner['org'].id}/github/installations/{inst.id}", headers=bearer(owner))
    assert r.status_code == 204
    r = link(client, tenant_a, start(client, tenant_a), installation_id=None)
    assert r.status_code == 200, r.text
    session.expire_all()
    assert session.get(Organization, owner["org"].id) is not None  # a real org is never deleted
    moved = session.query(GitHubInstallation).filter_by(github_installation_id=INSTALL_ID).one()
    assert moved.organization_id == tenant_a["org"].id

