"""Multi-tenant self-service: org-owned provider keys, routing, team invites, personal tokens."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.crypto import DecryptionError, Keyring, generate_key
from app.db.models import ApiToken, OrganizationInvite, OrganizationMember, ProviderCredential, SecurityEvent, Task
from app.db.models.base import utcnow
from app.main import create_app
from app.providers.verify import VerifyResult
from app.services import credentials as creds
from app.services.task_control import request_retry
from app.services.task_lifecycle import TaskStatus
from app.services.webhook_intake import handle_delivery
from app.workers.worker import Worker
from tests.conftest import issue_payload, make_tenant

ANT_KEY = "sk-ant-api03-" + "A" * 40
OAI_KEY = "sk-proj-" + "B" * 40


@pytest.fixture
def settings(settings):
    settings.credentials_encryption_keys = SecretStr(generate_key())
    settings.allow_platform_credentials = False
    return settings


class FakeVerifier:
    def __init__(self):
        self.result = VerifyResult(True, "verified")
        self.calls = []

    def __call__(self, provider, api_key, base_url=None):
        self.calls.append((provider, base_url))
        return self.result


@pytest.fixture
def verifier():
    return FakeVerifier()


@pytest.fixture
def client(settings, session_factory, verifier):
    app = create_app(settings, session_factory)
    app.state.credential_verifier = verifier
    return TestClient(app)


def h(t):
    return {"authorization": f"Bearer {t['token'] if isinstance(t, dict) else t}"}


def put_key(client, tenant, provider="anthropic", key=ANT_KEY, **extra):
    return client.put(f"/organizations/{tenant['org'].id}/credentials/{provider}",
                      json={"api_key": key, **extra}, headers=h(tenant))


# ------------------------------------------------------------------ crypto
def test_keyring_roundtrip_and_binding():
    ring = Keyring(generate_key())
    ct = ring.encrypt("secret-value", "devpilot-credential|org-a|anthropic")
    assert "secret-value" not in ct
    assert ring.decrypt(ct, "devpilot-credential|org-a|anthropic") == "secret-value"
    with pytest.raises(DecryptionError):  # ciphertext moved to another tenant / provider slot
        ring.decrypt(ct, "devpilot-credential|org-b|anthropic")


def test_key_rotation(session, settings, tenant_a):
    old = settings.credentials_encryption_keys.get_secret_value()
    creds.upsert_credential(session, settings, org_id=tenant_a["org"].id, provider="anthropic", api_key=ANT_KEY,
                            base_url=None, user_id=None, status="unverified", actor="test")
    session.commit()
    settings.credentials_encryption_keys = SecretStr(f"{generate_key()},{old}")  # new primary, old still decrypts
    cred = creds.get_credential(session, tenant_a["org"].id, "anthropic")
    assert creds.decrypt_credential(settings, cred) == ANT_KEY
    assert creds.reencrypt_all(session, settings) == 1
    settings.credentials_encryption_keys = SecretStr(settings.credentials_encryption_keys.get_secret_value()
                                                     .split(",")[0])  # old key retired
    assert creds.decrypt_credential(settings, cred) == ANT_KEY


# ------------------------------------------------------------------ credentials API
def test_admin_adds_key_write_only(client, session, tenant_a, verifier):
    r = put_key(client, tenant_a)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["configured"] and body["status"] == "verified" and body["effective_source"] == "organization"
    assert ANT_KEY not in r.text and body["key_hint"].endswith(ANT_KEY[-4:])
    assert verifier.calls == [("anthropic", None)]
    listing = client.get(f"/organizations/{tenant_a['org'].id}/credentials", headers=h(tenant_a)).text
    assert ANT_KEY not in listing
    row = session.query(ProviderCredential).one()
    assert ANT_KEY not in row.ciphertext
    audit = " ".join(str(e.data) for e in session.query(SecurityEvent).all())
    assert "org.credential" in " ".join(e.action for e in session.query(SecurityEvent).all())
    assert ANT_KEY not in audit


def test_rejected_key_is_not_saved(client, session, tenant_a, verifier):
    verifier.result = VerifyResult(False, "rejected")
    r = put_key(client, tenant_a)
    assert r.status_code == 422 and "rejected" in r.json()["detail"]
    assert session.query(ProviderCredential).count() == 0


def test_unreachable_provider_can_save_unverified(client, session, tenant_a, verifier):
    verifier.result = VerifyResult(False, "unreachable")
    assert put_key(client, tenant_a).status_code == 502
    r = put_key(client, tenant_a, verify=False)
    assert r.status_code == 200 and r.json()["status"] == "unverified"


def test_member_cannot_manage_keys_and_other_tenant_gets_404(client, session, tenant_a, tenant_b):
    member = make_tenant(session, "Initech", 3003, 7003, "initech/app", role="member")
    session.add(OrganizationMember(organization_id=tenant_a["org"].id, user_id=member["user"].id, role="member"))
    session.commit()
    r = client.put(f"/organizations/{tenant_a['org'].id}/credentials/anthropic", json={"api_key": ANT_KEY},
                   headers=h(member))
    assert r.status_code == 403
    assert client.get(f"/organizations/{tenant_a['org'].id}/credentials", headers=h(tenant_b)).status_code == 404
    assert put_key(client, {**tenant_b, "org": tenant_a["org"]}).status_code == 404


def test_base_url_allowlist_blocks_ssrf(client, tenant_a):
    r = put_key(client, tenant_a, provider="qwen", key="sk-" + "q" * 30, base_url="http://169.254.169.254/latest")
    assert r.status_code == 422 and "not allowed" in r.json()["detail"]
    r = put_key(client, tenant_a, provider="qwen", key="sk-" + "q" * 30,
                base_url="https://dashscope.aliyuncs.com/compatible-mode/v1/")
    assert r.status_code == 200 and r.json()["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"


def test_invalid_key_and_provider(client, tenant_a):
    assert put_key(client, tenant_a, key="has spaces in it 1234567").status_code == 422
    assert put_key(client, tenant_a, key="short").status_code == 422
    assert put_key(client, tenant_a, provider="evilcorp").status_code == 404


def test_storage_not_configured_returns_503(client, settings, tenant_a):
    settings.credentials_encryption_keys = None
    assert put_key(client, tenant_a).status_code == 503


def test_delete_and_verify(client, session, tenant_a, verifier):
    put_key(client, tenant_a)
    verifier.result = VerifyResult(False, "rejected")
    r = client.post(f"/organizations/{tenant_a['org'].id}/credentials/anthropic/verify", headers=h(tenant_a))
    assert r.status_code == 200 and r.json()["status"] == "failed"
    assert client.delete(f"/organizations/{tenant_a['org'].id}/credentials/anthropic",
                         headers=h(tenant_a)).status_code == 204
    assert session.query(ProviderCredential).count() == 0


# ------------------------------------------------------------------ routing
def test_routing_override_and_validation(client, tenant_a):
    url = f"/organizations/{tenant_a['org'].id}/model-routing"
    assert client.put(url, json={"routing": {"planning": "evil:model"}}, headers=h(tenant_a)).status_code == 422
    assert client.put(url, json={"routing": {"nope": "openai:gpt-5"}}, headers=h(tenant_a)).status_code == 422
    assert client.put(url, json={"routing": {"planning": "openai:bad model"}}, headers=h(tenant_a)).status_code == 422
    r = client.put(url, json={"routing": {"code_generation": "openai:gpt-5.5",
                                          "independent_review": "openai:gpt-5.5"}}, headers=h(tenant_a))
    assert r.status_code == 200
    body = r.json()
    assert body["effective"]["code_generation"] == "openai:gpt-5.5"
    assert body["effective"]["planning"] == "anthropic:claude-opus-5-5"  # platform default kept
    assert body["warnings"]  # same model for coder and reviewer
    listing = client.get(f"/organizations/{tenant_a['org'].id}/credentials", headers=h(tenant_a)).json()
    openai_row = next(c for c in listing if c["provider"] == "openai")
    assert openai_row["required_by_routing"] and openai_row["effective_source"] is None
    r = client.put(url, json={"routing": None}, headers=h(tenant_a))
    assert r.json()["overrides"] == {}


# ------------------------------------------------------------------ resolution + isolation
def test_each_org_uses_only_its_own_key(session, settings, tenant_a, tenant_b):
    creds.upsert_credential(session, settings, org_id=tenant_a["org"].id, provider="anthropic", api_key=ANT_KEY,
                            base_url=None, user_id=None, status="verified", actor="t")
    session.commit()
    _, keys = creds.resolve_keys(session, settings, tenant_a["org"])
    assert keys["anthropic"].api_key == ANT_KEY and keys["anthropic"].source == "organization"
    assert ANT_KEY not in repr(keys)
    with pytest.raises(creds.MissingCredentials):  # B never falls back to A's key
        creds.resolve_keys(session, settings, tenant_b["org"])
    gw = creds.build_gateway_for_org(session, settings, tenant_a["org"].id)
    assert gw.credential_sources == {"anthropic": "organization"} and "anthropic" in gw.providers


def test_copied_ciphertext_does_not_decrypt_for_another_tenant(session, settings, tenant_a, tenant_b):
    a = creds.upsert_credential(session, settings, org_id=tenant_a["org"].id, provider="anthropic",
                                api_key=ANT_KEY, base_url=None, user_id=None, status="verified", actor="t")
    session.add(ProviderCredential(organization_id=tenant_b["org"].id, provider="anthropic",
                                   ciphertext=a.ciphertext, key_hint="x"))
    session.commit()
    with pytest.raises(DecryptionError):
        creds.resolve_keys(session, settings, tenant_b["org"])


def test_platform_fallback_only_when_enabled(session, settings, tenant_a):
    settings.anthropic_api_key = SecretStr("sk-ant-platform-" + "P" * 30)
    with pytest.raises(creds.MissingCredentials):
        creds.resolve_keys(session, settings, tenant_a["org"])
    settings.allow_platform_credentials = True
    _, keys = creds.resolve_keys(session, settings, tenant_a["org"])
    assert keys["anthropic"].source == "platform"


def test_worker_stops_task_cleanly_when_org_has_no_key(session, session_factory, settings, tenant_a):
    handle_delivery(session, settings, event_type="issues", delivery_id="d-cred", payload=issue_payload())
    worker = Worker(settings, session_factory)
    assert worker.run_once() == TaskStatus.NEEDS_HUMAN_ATTENTION
    session.expire_all()
    task = session.query(Task).one()
    assert task.status_reason.startswith("credentials:") and "anthropic" in task.status_reason
    # After an admin adds a key, the task is retryable (not a policy stop).
    creds.upsert_credential(session, settings, org_id=tenant_a["org"].id, provider="anthropic", api_key=ANT_KEY,
                            base_url=None, user_id=None, status="verified", actor="t")
    request_retry(session, settings, task, actor="test")
    session.commit()
    assert task.status == TaskStatus.QUEUED


# ------------------------------------------------------------------ team + invites
def invite(client, tenant, email="new.dev@example.test", role="member"):
    return client.post(f"/organizations/{tenant['org'].id}/invites", json={"email": email, "role": role},
                       headers=h(tenant))


def test_invite_new_user_flow(client, session, tenant_a):
    r = invite(client, tenant_a)
    assert r.status_code == 201
    code = r.json()["code"]
    assert session.query(OrganizationInvite).one().code_hash != code
    acc = client.post("/invites/accept", json={"code": code, "display_name": "New Dev"})
    assert acc.status_code == 200, acc.text
    new_token = acc.json()["token"]
    me = client.get("/me", headers=h(new_token)).json()
    assert me["email"] == "new.dev@example.test" and me["organizations"][0]["role"] == "member"
    assert client.post("/invites/accept", json={"code": code}).status_code == 404  # one-time
    # New member can see the team but not the keys
    assert client.get(f"/organizations/{tenant_a['org'].id}/members", headers=h(new_token)).status_code == 200
    assert client.get(f"/organizations/{tenant_a['org'].id}/credentials", headers=h(new_token)).status_code == 403


def test_invite_for_existing_user_requires_that_users_token(client, session, tenant_a, tenant_b):
    victim_email = tenant_b["user"].email
    code = invite(client, tenant_a, email=victim_email).json()["code"]
    r = client.post("/invites/accept", json={"code": code})  # attacker holding the code, no auth
    assert r.status_code == 401 and "token" not in r.json()
    attacker = make_tenant(session, "Mallory", 4004, 8004, "mallory/x")
    assert client.post("/invites/accept", json={"code": code}, headers=h(attacker)).status_code == 403
    ok = client.post("/invites/accept", json={"code": code}, headers=h(tenant_b))
    assert ok.status_code == 200 and ok.json()["token"] is None
    assert {o["name"] for o in client.get("/me", headers=h(tenant_b)).json()["organizations"]} == {"Acme", "Globex"}


def test_expired_and_revoked_invites(client, session, tenant_a):
    code = invite(client, tenant_a).json()["code"]
    inv = session.query(OrganizationInvite).one()
    inv.expires_at = utcnow() - timedelta(minutes=1)
    session.commit()
    assert client.post("/invites/accept", json={"code": code}).status_code == 404
    r = invite(client, tenant_a, email="other@example.test")
    client.delete(f"/organizations/{tenant_a['org'].id}/invites/{r.json()['id']}", headers=h(tenant_a))
    assert client.post("/invites/accept", json={"code": r.json()["code"]}).status_code == 404


def test_role_rules(client, session, tenant_a):
    # tenant_a's user is an admin: may not grant owner
    assert invite(client, tenant_a, role="owner").status_code == 403
    m = session.query(OrganizationMember).filter_by(user_id=tenant_a["user"].id).one()
    m.role = "owner"
    session.commit()
    # sole owner cannot demote or remove themselves
    url = f"/organizations/{tenant_a['org'].id}/members/{tenant_a['user'].id}"
    assert client.put(url, json={"role": "admin"}, headers=h(tenant_a)).status_code == 409
    assert client.delete(url, headers=h(tenant_a)).status_code == 409


# ------------------------------------------------------------------ personal tokens + console
def test_personal_tokens(client, session, tenant_a, tenant_b):
    r = client.post("/me/tokens", json={"name": "laptop"}, headers=h(tenant_a))
    assert r.status_code == 201
    tok = r.json()["token"]
    assert client.get("/me", headers=h(tok)).status_code == 200
    names = [t["name"] for t in client.get("/me/tokens", headers=h(tenant_a)).json()]
    assert "laptop" in names and "token" not in client.get("/me/tokens", headers=h(tenant_a)).json()[0]
    assert client.delete(f"/me/tokens/{r.json()['id']}", headers=h(tenant_b)).status_code == 404  # not yours
    assert client.delete(f"/me/tokens/{r.json()['id']}", headers=h(tenant_a)).status_code == 204
    assert client.get("/me", headers=h(tok)).status_code == 401
    assert session.query(ApiToken).filter(ApiToken.id == uuid.UUID(r.json()["id"])).one().revoked_at


def test_console_served_with_strict_csp(client):
    r = client.get("/console")
    assert r.status_code == 200 and "DevPilot" in r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert client.get("/console/console.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/console/..%2F..%2Fconfig.py").status_code == 404


# ------------------------------------------------------------------ multiple providers + help catalog
GEMINI_KEY = "AIza" + "G" * 35


def test_provider_catalog_is_public_and_lists_providers(client):
    r = client.get("/providers")
    assert r.status_code == 200
    names = {p["name"] for p in r.json()["providers"]}
    assert {"anthropic", "openai", "gemini", "qwen", "deepseek", "mistral", "xai"} <= names
    gemini = next(p for p in r.json()["providers"] if p["name"] == "gemini")
    assert gemini["key_url"].startswith("https://") and gemini["example_models"]
    assert set(r.json()["capabilities"]) == {"fast_classification", "repository_reasoning", "planning",
                                             "code_generation", "failure_diagnosis", "independent_review"}


def test_org_can_run_on_gemini_and_openai(client, session, settings, tenant_a, verifier):
    assert put_key(client, tenant_a, provider="gemini", key=GEMINI_KEY).status_code == 200
    assert put_key(client, tenant_a, provider="openai", key=OAI_KEY).status_code == 200
    routing = {c: "gemini:gemini-2.5-pro" for c in ["fast_classification", "repository_reasoning", "planning",
                                                    "code_generation", "failure_diagnosis"]}
    routing["independent_review"] = "openai:gpt-5"
    r = client.put(f"/organizations/{tenant_a['org'].id}/model-routing", json={"routing": routing},
                   headers=h(tenant_a))
    assert r.status_code == 200 and not r.json()["warnings"]
    session.expire_all()
    gw = creds.build_gateway_for_org(session, settings, tenant_a["org"].id)
    assert set(gw.providers) == {"gemini", "openai"}  # anthropic not routed -> no key needed
    g = gw.providers["gemini"]
    assert g.name == "gemini" and "generativelanguage.googleapis.com" in str(g.client.base_url)
    assert gw.route("planning") == ("gemini", "gemini-2.5-pro")
    assert gw.route("independent_review") == ("openai", "gpt-5")


def test_missing_key_for_newly_routed_provider_is_reported(client, session, settings, tenant_a):
    client.put(f"/organizations/{tenant_a['org'].id}/model-routing",
               json={"routing": {"planning": "deepseek:deepseek-chat"}}, headers=h(tenant_a))
    put_key(client, tenant_a)  # anthropic only
    session.expire_all()
    with pytest.raises(creds.MissingCredentials) as e:
        creds.resolve_keys(session, settings, session.get(type(tenant_a["org"]), tenant_a["org"].id))
    assert e.value.providers == ["deepseek"]


def test_operator_can_allow_extra_endpoints(client, settings, tenant_a):
    url = "https://my-gateway.example.com/v1"
    assert put_key(client, tenant_a, provider="openai", key=OAI_KEY, base_url=url).status_code == 422
    settings.allowed_provider_base_urls = {"openai": [url]}
    assert put_key(client, tenant_a, provider="openai", key=OAI_KEY, base_url=url).json()["base_url"] == url
