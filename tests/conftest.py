from __future__ import annotations

import json
import os
import uuid

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("DEVPILOT_ENVIRONMENT", "test")
os.environ.setdefault("DEVPILOT_GITHUB_WEBHOOK_SECRET", "test-webhook-secret")

from app.config import Settings  # noqa: E402
from app.core.security import compute_github_signature, generate_api_token, hash_api_token  # noqa: E402
from app.db.models import (  # noqa: E402
    ApiToken,
    Base,
    GitHubInstallation,
    Organization,
    OrganizationMember,
    Repository,
    User,
)

WEBHOOK_SECRET = "test-webhook-secret"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_url="sqlite+pysqlite://",
        github_webhook_secret=WEBHOOK_SECRET,
        sandbox_backend="local",
        workspace_root=tmp_path / "ws",
        _env_file=None,
    )


@pytest.fixture
def engine():
    eng = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(eng, "connect")
    def _fk(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def session(session_factory):
    s = session_factory()
    yield s
    s.close()


def make_tenant(session, name: str, installation_id: int, repo_id: int, full_name: str, role: str = "admin"):
    """Create org + user + membership + token + installation + repository."""
    org = Organization(name=name)
    user = User(email=f"{name.lower()}-{uuid.uuid4().hex[:6]}@example.test", display_name=name)
    session.add_all([org, user])
    session.flush()
    session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role))
    token = generate_api_token()
    session.add(ApiToken(user_id=user.id, token_hash=hash_api_token(token)))
    inst = GitHubInstallation(organization_id=org.id, github_installation_id=installation_id, account_login=name)
    session.add(inst)
    session.flush()
    repo = Repository(
        organization_id=org.id,
        installation_id=inst.id,
        github_repo_id=repo_id,
        full_name=full_name,
        default_branch="main",
    )
    session.add(repo)
    session.commit()
    return {"org": org, "user": user, "token": token, "installation": inst, "repo": repo}


@pytest.fixture
def tenant_a(session):
    return make_tenant(session, "Acme", 1001, 5001, "acme/backend-api")


@pytest.fixture
def tenant_b(session):
    return make_tenant(session, "Globex", 2002, 6002, "globex/web")


def issue_payload(
    *, installation_id=1001, repo_id=5001, full_name="acme/backend-api", number=123, action="labeled",
    label="devpilot", labels=("devpilot",), title="Fix invalid email validation", body="Login returns 500 on bad email",
):
    payload = {
        "action": action,
        "issue": {
            "number": number,
            "title": title,
            "body": body,
            "html_url": f"https://github.com/{full_name}/issues/{number}",
            "labels": [{"name": n} for n in labels],
            "user": {"login": "dev1", "id": 1},
            "state": "open",
        },
        "repository": {"id": repo_id, "full_name": full_name, "default_branch": "main", "private": True},
        "installation": {"id": installation_id},
        "sender": {"login": "dev1", "id": 1},
    }
    if label is not None:
        payload["label"] = {"name": label}
    return payload


def signed(payload: dict, secret: str = WEBHOOK_SECRET) -> tuple[bytes, str]:
    body = json.dumps(payload).encode()
    return body, compute_github_signature(secret, body)
