"""Self-service "Connect GitHub": link a GitHub App installation (personal account or GitHub organization)
to a DevPilot organization from the dashboard.

Flow
1. An org admin asks for a connect URL. We return GitHub's install page URL plus a signed, short-lived `state`
   binding (DevPilot org, DevPilot user).
2. The user installs/configures the App on GitHub. With "Request user authorization (OAuth) during installation"
   enabled, GitHub redirects back with `code`, `installation_id` and `setup_action`.
3. We verify the state (same user, not expired), exchange `code` for a GitHub user token, and confirm via
   GET /user/installations that THIS GitHub user can access the installation. Only then is it linked.
   Without step 3 anyone could claim someone else's installation id and run their repositories on our keys.
4. Repositories are synced with an installation token (metadata: read only).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import GitHubInstallation, Organization, OrganizationMember, Repository, Task
from app.db.models.base import utcnow
from app.integrations.github.app_auth import create_app_jwt
from app.memory.service import invalidate_repository
from app.services.audit import security_event

STATE_TTL_SECONDS = 15 * 60
_slug_cache: dict[str, str] = {}


class ConnectError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class ConnectState:
    organization_id: uuid.UUID
    user_id: uuid.UUID
    expires_at: int


# ---------------------------------------------------------------- configuration
def is_configured(settings: Settings) -> bool:
    """The App itself (webhooks, tokens) is configured."""
    try:
        return bool(settings.github_app_id and settings.github_private_key_pem())
    except RuntimeError:
        return False


def connect_available(settings: Settings) -> bool:
    """Self-service connect also needs the App's OAuth client credentials and a signing secret."""
    return (is_configured(settings) and bool(settings.github_client_id)
            and bool(settings.github_client_secret.get_secret_value())
            and bool(settings.github_webhook_secret.get_secret_value()))


def setup_checklist(settings: Settings) -> list[dict]:
    """What the operator still has to configure (booleans only; never values)."""
    try:
        has_key = bool(settings.github_private_key_pem())
    except RuntimeError:
        has_key = False
    return [
        {"key": "app_id", "label": "GitHub App ID (DEVPILOT_GITHUB_APP_ID)", "ok": bool(settings.github_app_id)},
        {"key": "private_key", "label": "App private key (DEVPILOT_GITHUB_PRIVATE_KEY_PATH)", "ok": has_key},
        {"key": "webhook_secret", "label": "Webhook secret (DEVPILOT_GITHUB_WEBHOOK_SECRET)",
         "ok": bool(settings.github_webhook_secret.get_secret_value())},
        {"key": "client_id", "label": "OAuth client ID (DEVPILOT_GITHUB_CLIENT_ID)",
         "ok": bool(settings.github_client_id)},
        {"key": "client_secret", "label": "OAuth client secret (DEVPILOT_GITHUB_CLIENT_SECRET)",
         "ok": bool(settings.github_client_secret.get_secret_value())},
    ]


def _require_connect(settings: Settings) -> None:
    if not connect_available(settings):
        raise ConnectError("Connecting GitHub from the dashboard is not configured on this server "
                           "(operator: set DEVPILOT_GITHUB_CLIENT_ID and DEVPILOT_GITHUB_CLIENT_SECRET)", 503)


# ---------------------------------------------------------------- signed state
def _state_key(settings: Settings) -> bytes:
    # Derived (domain-separated) from a server secret the browser never sees.
    return hashlib.sha256(b"devpilot/github-connect-state/v1|" +
                          settings.github_webhook_secret.get_secret_value().encode()).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _sign(settings: Settings, kind: str, data: dict, now: float | None = None) -> str:
    body = json.dumps({**data, "k": kind, "e": int((now or time.time()) + STATE_TTL_SECONDS),
                       "n": secrets.token_urlsafe(8)}, separators=(",", ":")).encode()
    sig = hmac.new(_state_key(settings), body, hashlib.sha256).digest()
    return f"{_b64(body)}.{_b64(sig)}"


def _verify(settings: Settings, kind: str, token: str, now: float | None = None) -> dict:
    try:
        body_b64, sig_b64 = token.split(".", 1)
        body = _unb64(body_b64)
        expected = hmac.new(_state_key(settings), body, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(sig_b64)):
            raise ValueError("bad signature")
        data = json.loads(body)
        if data.get("k") != kind:
            raise ValueError("wrong token kind")
        int(data["e"])
    except (ValueError, KeyError, TypeError) as e:
        raise ConnectError("invalid connect request; start again from the GitHub page", 400) from e
    if int(data["e"]) < (now or time.time()):
        raise ConnectError("this connect request expired; start again from the GitHub page", 400)
    return data


def make_state(settings: Settings, org_id: uuid.UUID, user_id: uuid.UUID, now: float | None = None) -> str:
    return _sign(settings, "state", {"o": str(org_id), "u": str(user_id)}, now)


def read_state(settings: Settings, state: str, now: float | None = None) -> ConnectState:
    data = _verify(settings, "state", state, now)
    try:
        return ConnectState(uuid.UUID(data["o"]), uuid.UUID(data["u"]), int(data["e"]))
    except (ValueError, KeyError, TypeError) as e:
        raise ConnectError("invalid connect request; start again from the GitHub page", 400) from e


# ---------------------------------------------------------------- GitHub calls
def _app_headers(settings: Settings) -> dict:
    return {"Authorization": f"Bearer {create_app_jwt(settings.github_app_id, settings.github_private_key_pem())}",
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def _check(resp: httpx.Response, what: str, ok=(200,)) -> httpx.Response:
    if resp.status_code not in ok:
        raise ConnectError(f"GitHub {what} failed (HTTP {resp.status_code})", 502)
    return resp


def app_slug(settings: Settings, http: httpx.Client) -> str:
    if settings.github_app_slug:
        return settings.github_app_slug
    if settings.github_app_id not in _slug_cache:
        r = _check(http.get(f"{settings.github_api_url}/app", headers=_app_headers(settings)), "app lookup")
        _slug_cache[settings.github_app_id] = r.json()["slug"]
    return _slug_cache[settings.github_app_id]


def install_url(settings: Settings, http: httpx.Client, state: str) -> str:
    return f"{settings.github_web_url.rstrip('/')}/apps/{app_slug(settings, http)}/installations/new?" + \
        urlencode({"state": state})


def authorize_url(settings: Settings, state: str) -> str:
    """GitHub sign-in only (no install step): for linking an installation that already exists.

    No redirect_uri: GitHub uses the App's Callback URL.
    """
    return f"{settings.github_web_url.rstrip('/')}/login/oauth/authorize?" + \
        urlencode({"client_id": settings.github_client_id, "state": state})


def manage_url(settings: Settings, inst: GitHubInstallation) -> str:
    web = settings.github_web_url.rstrip("/")
    if inst.auth_type == "token":  # repositories of that account
        if inst.account_type == "User":
            return f"{web}/{inst.account_login}?tab=repositories"
        return f"{web}/orgs/{inst.account_login}/repositories"
    if inst.account_type == "Organization" and inst.account_login:
        return f"{web}/organizations/{inst.account_login}/settings/installations/{inst.github_installation_id}"
    return f"{web}/settings/installations/{inst.github_installation_id}"


def _user_token(settings: Settings, http: httpx.Client, code: str) -> str:
    r = http.post(f"{settings.github_web_url.rstrip('/')}/login/oauth/access_token",
                  headers={"Accept": "application/json"},
                  data={"client_id": settings.github_client_id,
                        "client_secret": settings.github_client_secret.get_secret_value(), "code": code})
    token = r.json().get("access_token") if r.status_code == 200 else None
    if not token:
        raise ConnectError("GitHub did not accept the authorization code (it may have been used already); "
                           "start again from the Repositories page", 400)
    return token


def _revoke_user_token(settings: Settings, http: httpx.Client, token: str) -> None:
    try:  # best effort: we only needed it for one check
        basic = base64.b64encode(f"{settings.github_client_id}:"
                                 f"{settings.github_client_secret.get_secret_value()}".encode()).decode()
        http.request("DELETE", f"{settings.github_api_url}/applications/{settings.github_client_id}/token",
                     headers={"Authorization": f"Basic {basic}", "Accept": "application/vnd.github+json"},
                     json={"access_token": token})
    except httpx.HTTPError:
        pass


def _user_installations(settings: Settings, http: httpx.Client, token: str) -> list[dict]:
    """Installations of this App that the signed-in GitHub user can access (GitHub decides, not us)."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    out: list[dict] = []
    for page in range(1, 11):
        r = _check(http.get(f"{settings.github_api_url}/user/installations", headers=headers,
                            params={"per_page": 100, "page": page}), "installation check")
        items = r.json().get("installations", [])
        out += items
        if len(items) < 100:
            break
    return out


def _installation_details(settings: Settings, http: httpx.Client, installation_id: int) -> dict:
    r = http.get(f"{settings.github_api_url}/app/installations/{installation_id}", headers=_app_headers(settings))
    if r.status_code == 404:
        raise ConnectError("the App is not installed there (installation not found)", 404)
    return _check(r, "installation lookup").json()


def _installation_repos(settings: Settings, http: httpx.Client, installation_id: int) -> list[dict]:
    r = _check(http.post(f"{settings.github_api_url}/app/installations/{installation_id}/access_tokens",
                         headers=_app_headers(settings), json={"permissions": {"metadata": "read"}}),
               "installation token", ok=(201,))
    headers = {"Authorization": f"token {r.json()['token']}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    repos: list[dict] = []
    for page in range(1, 51):
        rr = _check(http.get(f"{settings.github_api_url}/installation/repositories", headers=headers,
                             params={"per_page": 100, "page": page}), "repository list")
        items = rr.json().get("repositories", [])
        repos += items
        if len(items) < 100:
            break
    return repos


# ---------------------------------------------------------------- linking
def _member_count(session: Session, org_id: uuid.UUID) -> int:
    return session.scalar(select(func.count()).select_from(OrganizationMember)
                          .where(OrganizationMember.organization_id == org_id)) or 0


def _adopt_or_refuse(session: Session, inst: GitHubInstallation, target_org: uuid.UUID, actor: str) -> None:
    """The installation webhook may have arrived first and auto-created a placeholder organization.

    Adopt it only if that organization is an unused placeholder (no members, no tasks). Never move an
    installation away from an organization people actually use.
    """
    old = inst.organization_id
    if old == target_org:
        return
    if old is not None and inst.deleted_at is None:  # still in use there (disconnected ones may move)
        has_tasks = session.scalar(select(Task.id).where(Task.organization_id == old).limit(1)) is not None
        if _member_count(session, old) > 0 or has_tasks:
            security_event(session, action="github.installation.link", decision="deny", actor=actor,
                           organization_id=target_org, reason_code="linked_to_other_org",
                           data={"github_installation_id": inst.github_installation_id})
            raise ConnectError("this GitHub account is already connected to another DevPilot organization; "
                               "disconnect it there first", 409)
    inst.organization_id = target_org
    for repo in session.scalars(select(Repository).where(Repository.installation_id == inst.id)):
        repo.organization_id = target_org
    session.flush()
    if old is not None and _member_count(session, old) == 0:
        placeholder = session.get(Organization, old)
        has_tasks = session.scalar(select(Task.id).where(Task.organization_id == old).limit(1)) is not None
        if placeholder is not None and not has_tasks:
            session.delete(placeholder)


def sync_repositories(session: Session, settings: Settings, http: httpx.Client,
                      inst: GitHubInstallation) -> list[Repository]:
    """Make our repository list match what the connection can access on GitHub."""
    if inst.auth_type == "token":
        from app.services import github_token  # local import: github_token imports this module

        return github_token.sync(session, settings, http, inst)
    return apply_repositories(session, inst, _installation_repos(settings, http, inst.github_installation_id))


def apply_repositories(session: Session, inst: GitHubInstallation, remote: list[dict]) -> list[Repository]:
    seen: set[int] = set()
    for r in remote:
        seen.add(r["id"])
        repo = session.scalar(select(Repository).where(Repository.github_repo_id == r["id"]))
        if repo is not None and repo.installation_id != inst.id:
            previous = session.get(GitHubInstallation, repo.installation_id)
            if previous is not None and previous.deleted_at is None:
                # Still connected through another (possibly another organization's) connection.
                security_event(session, action="repository.rebind", decision="deny",
                               reason_code="installation_mismatch", organization_id=inst.organization_id,
                               data={"github_repo_id": r["id"]})
                continue
            # Its previous connection was disconnected: it moves to this one.
            repo.installation_id, repo.organization_id = inst.id, inst.organization_id
            repo.removed_at, repo.enabled = None, True
            invalidate_repository(session, repo.id)
        if repo is None:
            repo = Repository(organization_id=inst.organization_id, installation_id=inst.id, github_repo_id=r["id"],
                              full_name=r["full_name"])
            session.add(repo)
        repo.full_name = r["full_name"]
        repo.default_branch = r.get("default_branch") or "main"
        repo.private = bool(r.get("private", True))
        if repo.removed_at is not None:
            repo.removed_at, repo.enabled = None, True
    for repo in session.scalars(select(Repository).where(Repository.installation_id == inst.id,
                                                         Repository.removed_at.is_(None))):
        if repo.github_repo_id not in seen:
            repo.enabled, repo.removed_at = False, utcnow()
            invalidate_repository(session, repo.id)
    session.flush()
    return list(session.scalars(select(Repository).where(Repository.installation_id == inst.id,
                                                         Repository.removed_at.is_(None))
                                .order_by(Repository.full_name)))


@dataclass
class LinkResult:
    organization_id: uuid.UUID
    installation: GitHubInstallation | None = None
    choices: list[dict] | None = None  # several installations: the user picks one
    selection: str | None = None  # signed list of the installation ids the user may pick from


def _choice(session: Session, org_id: uuid.UUID, item: dict) -> dict:
    account = item.get("account") or {}
    inst = session.scalar(select(GitHubInstallation).where(GitHubInstallation.github_installation_id == item["id"]))
    here = inst is not None and inst.organization_id == org_id and inst.deleted_at is None
    return {"installation_id": item["id"], "account_login": account.get("login"),
            "account_type": account.get("type") or item.get("target_type"), "connected_here": here}


def _link(session: Session, settings: Settings, http: httpx.Client, org_id: uuid.UUID, installation_id: int,
          actor: str) -> GitHubInstallation:
    details = _installation_details(settings, http, installation_id)
    inst = session.scalar(select(GitHubInstallation)
                          .where(GitHubInstallation.github_installation_id == installation_id))
    if inst is None:
        inst = GitHubInstallation(organization_id=org_id, github_installation_id=installation_id)
        session.add(inst)
        session.flush()
    else:
        _adopt_or_refuse(session, inst, org_id, actor)
    account = details.get("account") or {}
    inst.account_login = account.get("login") or inst.account_login
    inst.account_type = account.get("type") or details.get("target_type") or inst.account_type
    inst.deleted_at = None
    inst.suspended_at = utcnow() if details.get("suspended_at") else None
    sync_repositories(session, settings, http, inst)
    security_event(session, action="github.installation.link", decision="allow", actor=actor,
                   organization_id=org_id,
                   data={"github_installation_id": installation_id, "account": inst.account_login})
    return inst


def _deny(session: Session, org_id: uuid.UUID, actor: str, installation_id: int) -> ConnectError:
    security_event(session, action="github.installation.link", decision="deny", actor=actor,
                   organization_id=org_id, reason_code="user_cannot_access_installation",
                   data={"github_installation_id": installation_id})
    return ConnectError("your GitHub account does not have access to that installation", 403)


def link_installation(session: Session, settings: Settings, http: httpx.Client, *, state: str, code: str,
                      installation_id: int | None, user_id: uuid.UUID) -> LinkResult:
    """Finish a connect. With installation_id (fresh install) link it; without (sign-in only) link the user's
    only installation, or return the choices when there are several."""
    _require_connect(settings)
    st = read_state(settings, state)
    actor = f"user:{user_id}"
    if st.user_id != user_id:
        raise ConnectError("this connect request was started by a different user", 403)
    token = _user_token(settings, http, code)
    try:
        items = _user_installations(settings, http, token)
    finally:
        _revoke_user_token(settings, http, token)
    ids = [i["id"] for i in items]
    if installation_id is None:
        if not items:
            raise ConnectError("the DevPilot App isn't installed on any GitHub account you can access yet; "
                               "click “Connect GitHub account” to install it", 404)
        if len(items) > 1:
            return LinkResult(st.organization_id, choices=[_choice(session, st.organization_id, i) for i in items],
                              selection=_sign(settings, "select", {"o": str(st.organization_id), "u": str(user_id),
                                                                   "i": ids}))
        installation_id = ids[0]
    elif installation_id not in ids:
        raise _deny(session, st.organization_id, actor, installation_id)
    return LinkResult(st.organization_id, installation=_link(session, settings, http, st.organization_id,
                                                             installation_id, actor))


def select_installation(session: Session, settings: Settings, http: httpx.Client, *, selection: str,
                        installation_id: int, user_id: uuid.UUID) -> LinkResult:
    """Second step when the user had several installations to choose from."""
    _require_connect(settings)
    data = _verify(settings, "select", selection)
    org_id = uuid.UUID(data["o"])
    actor = f"user:{user_id}"
    if data["u"] != str(user_id):
        raise ConnectError("this connect request was started by a different user", 403)
    if installation_id not in data["i"]:
        raise _deny(session, org_id, actor, installation_id)
    return LinkResult(org_id, installation=_link(session, settings, http, org_id, installation_id, actor))


def disconnect(session: Session, inst: GitHubInstallation, actor: str) -> None:
    """Stop using an installation in DevPilot (the App stays installed on GitHub until removed there)."""
    inst.deleted_at = utcnow()
    inst.token_ciphertext = inst.token_hint = None  # an organization's own token is deleted, not kept
    for repo in session.scalars(select(Repository).where(Repository.installation_id == inst.id)):
        repo.enabled, repo.removed_at = False, utcnow()
        invalidate_repository(session, repo.id)
    security_event(session, action="github.installation.disconnect", decision="allow", actor=actor,
                   organization_id=inst.organization_id,
                   data={"github_installation_id": inst.github_installation_id, "account": inst.account_login,
                         "auth_type": inst.auth_type})
