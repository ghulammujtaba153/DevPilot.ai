"""T10-T13: token broker, checkout at base SHA (AC-05), profile, retrieval."""

from __future__ import annotations

import json
import uuid

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.integrations.github.app_auth import GitHubAuthError, TokenBroker, create_app_jwt
from app.integrations.github.repositories import GitError, GitRepo, branch_name_for
from app.retrieval.indexing import profile_repository
from app.retrieval.search import retrieve_relevant_files
from app.sandbox.manager import SandboxManager
from tests.fixtures.sample_repo import build_sample_origin


@pytest.fixture
def origin(tmp_path):
    return build_sample_origin(tmp_path / "origin")


@pytest.fixture
def sandbox(settings):
    mgr = SandboxManager(settings)
    sb = mgr.create(uuid.uuid4())
    yield sb
    mgr.destroy(sb)


@pytest.fixture
def checked_out(sandbox, origin):
    url, first, second = origin
    GitRepo(sandbox.path).clone_at(url, "main", second, "devpilot/issue-1-task-abc")
    return sandbox


# ------------------------------------------------------------ T10 GitHub App auth


@pytest.fixture
def rsa_pem():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()
    pub = key.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return priv, pub


def test_app_jwt_is_short_lived_rs256(rsa_pem):
    priv, pub = rsa_pem
    tok = create_app_jwt("12345", priv, now=1_700_000_000)
    claims = jwt.decode(tok, pub, algorithms=["RS256"], options={"verify_exp": False})
    assert claims["iss"] == "12345" and claims["exp"] - claims["iat"] <= 600


def test_installation_token_scoped_to_single_repo(settings, rsa_pem):
    from pydantic import SecretStr

    settings.github_app_id = "1"
    settings.github_private_key = SecretStr(rsa_pem[0])
    seen = {}

    def handler(request: httpx.Request):
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"token": "ghs_x", "expires_at": "2099-01-01T00:00:00Z",
                                         "permissions": seen["body"]["permissions"]})

    broker = TokenBroker(settings, httpx.Client(transport=httpx.MockTransport(handler), base_url="https://gh"))
    tok = broker.installation_token(42, 5001)
    assert seen["path"] == "/app/installations/42/access_tokens"
    assert seen["body"]["repository_ids"] == [5001]
    assert "administration" not in seen["body"]["permissions"]
    assert "ghs_x" not in repr(tok)
    assert broker.installation_token(42, 5001) is tok  # cached, not re-minted


def test_forbidden_permissions_refused(settings):
    broker = TokenBroker(settings, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    with pytest.raises(GitHubAuthError):
        broker.installation_token(1, 1, {"administration": "write"})


# ------------------------------------------------------------ T11 checkout (AC-05)


def test_checkout_exact_base_commit(sandbox, origin):
    url, first, second = origin
    repo = GitRepo(sandbox.path)
    head = repo.clone_at(url, "main", first, "devpilot/issue-7-task-1234")
    assert head == first  # older than branch tip: exact recorded SHA, not latest
    assert repo.current_branch() == "devpilot/issue-7-task-1234"
    assert "def tax" not in (sandbox.path / "src/sample_api/billing.py").read_text()


def test_checkout_rejects_credentials_in_url_and_bad_sha(sandbox, origin):
    repo = GitRepo(sandbox.path)
    with pytest.raises(GitError):
        repo.clone_at("https://x-access-token:abc@github.com/a/b.git", "main", "a" * 40, "devpilot/x")
    with pytest.raises(GitError):
        repo.clone_at(origin[0], "main", "HEAD", "devpilot/x")


def test_token_not_persisted_in_git_config(sandbox, origin):
    repo = GitRepo(sandbox.path, token="ghs_supersecrettoken1234567890")
    repo.clone_at(origin[0], "main", origin[2], "devpilot/issue-1-task-x")
    assert "supersecret" not in (sandbox.path / ".git" / "config").read_text()


def test_diff_capture(checked_out):
    (checked_out.path / "src/sample_api/new.py").write_text("x = 1\n")
    repo = GitRepo(checked_out.path)
    d = repo.diff_against(repo.head_sha())
    assert d.paths == ["src/sample_api/new.py"] and d.files[0]["status"] == "added" and d.added == 1


def test_push_refuses_non_devpilot_branch(checked_out):
    repo = GitRepo(checked_out.path)
    with pytest.raises(GitError):
        repo.push_task_branch("main", {"main"})
    with pytest.raises(GitError):
        repo.push_task_branch("feature/x", set())


def test_branch_name_includes_stable_task_id():
    tid = uuid.UUID("ab12cd34-0000-0000-0000-000000000000")
    assert branch_name_for(123, tid) == "devpilot/issue-123-task-ab12cd34"


# ------------------------------------------------------------ T12 profile


def test_profile_detects_python_stack(checked_out):
    p = profile_repository(checked_out.workspace)
    assert p["primary_language"] == "Python" and p["supported"]
    assert "FastAPI" in p["frameworks"] and "pytest" in p["frameworks"]
    assert p["commands"]["test"] == ["python", "-m", "pytest", "-q"]
    assert "tests" in p["test_directories"]
    assert any(e["path"] == "pyproject.toml" for e in p["evidence"])


def test_repo_config_overrides_commands(checked_out):
    p = profile_repository(checked_out.workspace, {"commands": {"lint": ["ruff", "check", "src"]}})
    assert p["commands"]["lint"] == ["ruff", "check", "src"]


# ------------------------------------------------------------ T13 retrieval


def test_retrieval_ranks_relevant_file_with_rationale(checked_out):
    res = retrieve_relevant_files(
        checked_out.workspace,
        "is_valid_email crashes on None",
        "Calling `login(None, 'x')` raises AttributeError in validators.py instead of returning 400.",
    )
    paths = [r["path"] for r in res]
    assert paths[0] in ("src/sample_api/validators.py", "src/sample_api/auth.py")
    assert "src/sample_api/validators.py" in paths[:2]
    assert all(r["rationale"] and r["trust"] == "untrusted" for r in res)
    assert "billing.py" not in paths[0]


def test_retrieval_respects_budget(checked_out):
    res = retrieve_relevant_files(checked_out.workspace, "email validators login", "", context_char_budget=100)
    assert sum(len(r["snippet"]) for r in res) < 200
