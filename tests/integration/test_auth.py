"""Email + password accounts: sign up, log in, log out, set/change password, invite with password."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.security import hash_password, verify_password
from app.main import create_app


@pytest.fixture
def client(settings, session_factory):
    return TestClient(create_app(settings, session_factory))


def bearer(token):
    return {"authorization": f"Bearer {token}"}


def signup(client, email="new@example.com", password="correct horse 1", org="Newco"):
    return client.post("/auth/signup", json={"email": email, "password": password, "display_name": "New",
                                             "organization_name": org})


def test_password_hashing():
    h = hash_password("s3cret-pass")
    assert h.startswith("scrypt$") and "s3cret" not in h
    assert verify_password("s3cret-pass", h)
    assert not verify_password("wrong", h)
    assert not verify_password("anything", None)
    assert not verify_password("anything", "garbage")


def test_signup_creates_owner_org_and_session(client):
    r = signup(client, email="New@Example.com")
    assert r.status_code == 201
    me = client.get("/me", headers=bearer(r.json()["token"])).json()
    assert me["email"] == "new@example.com" and me["has_password"] is True
    assert me["organizations"] == [{"organization_id": r.json()["organization_id"], "name": "Newco", "role": "owner"}]


def test_signup_validation_and_duplicates(client):
    assert signup(client).status_code == 201
    assert signup(client, email="NEW@example.com").status_code == 409
    assert signup(client, email="b@example.com", password="short").status_code == 422
    assert signup(client, email="c@example.com", org="").status_code == 422
    assert signup(client, email="not-an-email").status_code == 422


def test_signup_can_be_disabled(client, settings):
    settings.allow_signup = False
    assert client.get("/auth/config").json() == {"signup_enabled": False}
    assert signup(client).status_code == 403


def test_login_and_logout(client):
    signup(client)
    assert client.post("/auth/login", json={"email": "new@example.com", "password": "nope"}).status_code == 401
    assert client.post("/auth/login", json={"email": "ghost@example.com", "password": "x"}).status_code == 401
    r = client.post("/auth/login", json={"email": " NEW@example.com ", "password": "correct horse 1"})
    assert r.status_code == 200
    token = r.json()["token"]
    assert client.get("/me", headers=bearer(token)).status_code == 200
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 204
    assert client.get("/me", headers=bearer(token)).status_code == 401


def test_logout_keeps_personal_api_tokens(client, tenant_a):
    assert client.post("/auth/logout", headers=bearer(tenant_a["token"])).status_code == 204
    assert client.get("/me", headers=bearer(tenant_a["token"])).status_code == 200


def test_token_only_user_cannot_password_login_until_set(client, tenant_a):
    email = tenant_a["user"].email
    assert client.post("/auth/login", json={"email": email, "password": "whatever123"}).status_code == 401
    assert client.get("/me", headers=bearer(tenant_a["token"])).json()["has_password"] is False
    assert client.put("/me/password", json={"new_password": "brand-new-pass"},
                      headers=bearer(tenant_a["token"])).status_code == 204
    assert client.post("/auth/login", json={"email": email, "password": "brand-new-pass"}).status_code == 200
    # Changing it now requires the current password.
    r = client.put("/me/password", json={"new_password": "another-pass1"}, headers=bearer(tenant_a["token"]))
    assert r.status_code == 403
    r = client.put("/me/password", json={"current_password": "brand-new-pass", "new_password": "another-pass1"},
                   headers=bearer(tenant_a["token"]))
    assert r.status_code == 204


def test_invite_accept_with_password(client, tenant_a):
    code = client.post(f"/organizations/{tenant_a['org'].id}/invites", json={"email": "joiner@example.com"},
                       headers=bearer(tenant_a["token"])).json()["code"]
    r = client.post("/invites/accept", json={"code": code, "display_name": "Jo", "password": "joiner-pass-1"})
    assert r.status_code == 200 and r.json()["token"]
    r = client.post("/auth/login", json={"email": "joiner@example.com", "password": "joiner-pass-1"})
    assert r.status_code == 200


def test_profile_update(client):
    token = signup(client).json()["token"]
    r = client.patch("/me", json={"display_name": "  Renamed "}, headers=bearer(token))
    assert r.status_code == 200 and r.json()["display_name"] == "Renamed"
