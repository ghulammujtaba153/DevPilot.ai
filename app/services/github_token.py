"""GitHub connections that use the organization's OWN GitHub token (bring-your-own-key).

No server-wide GitHub App, webhook secret or public URL is needed:
- an org admin pastes a GitHub personal access token for a user account or GitHub organization;
- DevPilot checks it, stores it encrypted (AES-GCM, bound to the DevPilot org + connection), shows only a hint;
- repositories of that account the token can push to are synced;
- the worker polls those repositories for open issues carrying the trigger label (instead of webhooks);
- tasks clone, push their own branch and open the pull request with that token. Never merges.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.logging import get_logger
from app.db.models import GitHubInstallation, Organization, Repository, Task
from app.db.models.base import utcnow
from app.integrations.github.webhooks import GHInstallationRef, GHIssue, GHLabel, GHRepo, GHUser, IssuesEvent
from app.services import github_connect as gh
from app.services.audit import security_event
from app.services.credentials import keyring
from app.services.task_lifecycle import ACTIVE, TaskStatus

log = get_logger("devpilot.github_poll")

_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_TOKEN = re.compile(r"^[\x21-\x7e]{20,255}$")
MAX_REPOS = 500


class TokenError(gh.ConnectError):
    pass


# ---------------------------------------------------------------- token storage
def _aad(conn: GitHubInstallation) -> str:
    return f"devpilot-github-token|{conn.organization_id}|{conn.id}"


def token_hint(token: str) -> str:
    prefix = token.split("_", 1)[0] + "_" if "_" in token[:12] else token[:4]
    return f"{prefix}…{token[-4:]}"


def store_token(settings: Settings, conn: GitHubInstallation, token: str) -> None:
    conn.token_ciphertext = keyring(settings).encrypt(token, _aad(conn))
    conn.token_hint = token_hint(token)


def read_token(settings: Settings, conn: GitHubInstallation) -> str:
    if not conn.token_ciphertext:
        raise TokenError("this GitHub connection has no token; reconnect it on the GitHub page", 409)
    return keyring(settings).decrypt(conn.token_ciphertext, _aad(conn))


def available(settings: Settings) -> bool:
    return keyring(settings).configured


# ---------------------------------------------------------------- GitHub calls with the token
def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def _get(settings: Settings, http: httpx.Client, token: str, path: str, **params) -> httpx.Response:
    r = http.get(f"{settings.github_api_url}{path}", headers=_headers(token), params=params or None)
    if r.status_code == 401:
        raise TokenError("GitHub rejected this token (wrong, expired or revoked)", 400)
    return r


def _pages(settings: Settings, http: httpx.Client, token: str, path: str, **params) -> list[dict]:
    out: list[dict] = []
    for page in range(1, MAX_REPOS // 100 + 1):
        r = _get(settings, http, token, path, per_page=100, page=page, **params)
        if r.status_code != 200:
            raise TokenError(f"GitHub {path} failed (HTTP {r.status_code})", 502)
        items = r.json()
        out += items
        if len(items) < 100:
            break
    return out


def _writable_repos(settings: Settings, http: httpx.Client, token: str, login: str, account: str,
                    account_type: str) -> list[dict]:
    if account.lower() == login.lower():
        repos = _pages(settings, http, token, "/user/repos", affiliation="owner")
    elif account_type == "Organization":
        repos = _pages(settings, http, token, f"/orgs/{account}/repos", type="all")
    else:
        repos = [r for r in _pages(settings, http, token, "/user/repos", affiliation="collaborator")
                 if (r.get("owner") or {}).get("login", "").lower() == account.lower()]
    return [r for r in repos if (r.get("permissions") or {}).get("push") and not r.get("archived")]


# ---------------------------------------------------------------- connect / sync / disconnect
def connect(session: Session, settings: Settings, http: httpx.Client, *, org_id: uuid.UUID, account: str,
            token: str, user_id: uuid.UUID) -> GitHubInstallation:
    if not available(settings):
        raise TokenError("credential storage is not configured on this server "
                         "(operator: set DEVPILOT_CREDENTIALS_ENCRYPTION_KEYS)", 503)
    account = account.strip().lstrip("@")
    token = token.strip()
    if not _LOGIN.match(account):
        raise TokenError("enter a GitHub username or organization name, e.g. octocat", 422)
    if not _TOKEN.match(token):
        raise TokenError("that doesn't look like a GitHub token (ghp_… or github_pat_…)", 422)
    actor = f"user:{user_id}"

    me = _get(settings, http, token, "/user")
    if me.status_code != 200:
        raise TokenError(f"GitHub token check failed (HTTP {me.status_code})", 502)
    login = me.json().get("login", "")
    target = _get(settings, http, token, f"/users/{account}")
    if target.status_code == 404:
        raise TokenError(f"GitHub account “{account}” was not found", 404)
    if target.status_code != 200:
        raise TokenError(f"GitHub account lookup failed (HTTP {target.status_code})", 502)
    account = target.json().get("login") or account
    account_type = target.json().get("type") or "User"

    repos = _writable_repos(settings, http, token, login, account, account_type)
    if not repos:
        security_event(session, action="github.token.connect", decision="deny", actor=actor, organization_id=org_id,
                       reason_code="no_writable_repositories", data={"account": account})
        raise TokenError(f"this token can't write to any repository of “{account}”. Classic tokens need the "
                         "“repo” scope; fine-grained tokens need Contents and Pull requests: Read and write, "
                         "Issues: Read, for that account's repositories", 403)

    conn = session.scalar(select(GitHubInstallation).where(
        GitHubInstallation.organization_id == org_id, GitHubInstallation.auth_type == "token",
        GitHubInstallation.account_login == account))
    if conn is None:
        conn = GitHubInstallation(organization_id=org_id, auth_type="token", account_login=account)
        session.add(conn)
        session.flush()
    conn.account_type, conn.token_login = account_type, login
    conn.deleted_at = conn.suspended_at = None
    store_token(settings, conn, token)
    gh.apply_repositories(session, conn, repos)
    security_event(session, action="github.token.connect", decision="allow", actor=actor, organization_id=org_id,
                   data={"account": account, "token_user": login, "repositories": len(repos)})
    return conn


def sync(session: Session, settings: Settings, http: httpx.Client, conn: GitHubInstallation) -> list[Repository]:
    token = read_token(settings, conn)
    try:
        repos = _writable_repos(settings, http, token, conn.token_login or "", conn.account_login or "",
                                conn.account_type or "User")
    except TokenError as e:
        if e.status == 400:  # token no longer valid
            conn.suspended_at = utcnow()
        raise
    conn.suspended_at = None
    return gh.apply_repositories(session, conn, repos)


def wipe(conn: GitHubInstallation) -> None:
    conn.token_ciphertext = None
    conn.token_hint = None


# ---------------------------------------------------------------- polling for labeled issues
def _labeled_at(settings: Settings, http: httpx.Client, token: str, full_name: str, number: int,
                label: str) -> tuple[datetime | None, str | None]:
    """When the trigger label was last added to this issue, and by whom."""
    events = _pages(settings, http, token, f"/repos/{full_name}/issues/{number}/events")
    last = None
    for ev in events:
        if ev.get("event") == "labeled" and (ev.get("label") or {}).get("name", "").lower() == label.lower():
            last = ev
    if last is None:
        return None, None
    return datetime.fromisoformat(last["created_at"].replace("Z", "+00:00")), (last.get("actor") or {}).get("login")


def _as_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


def _new_labeling(session: Session, settings: Settings, http: httpx.Client, token: str, repo: Repository,
                  item: dict, label: str, kind: str) -> tuple[str, str | None] | None:
    """(delivery id, labeler) when this issue/PR got `label` after its last task of this kind, else None."""
    number = item["number"]
    open_states = ACTIVE | {TaskStatus.QUEUED, TaskStatus.PR_CREATED}
    if session.scalar(select(Task.id).where(Task.repository_id == repo.id, Task.issue_number == number,
                                            Task.kind == kind, Task.status.in_(open_states))) is not None:
        return None
    labeled_at, by = _labeled_at(settings, http, token, repo.full_name, number, label)
    if labeled_at is None:
        return None
    latest = session.scalar(select(Task.created_at).where(
        Task.repository_id == repo.id, Task.issue_number == number, Task.kind == kind)
        .order_by(Task.created_at.desc()).limit(1))
    if latest is not None and _as_aware(latest) >= labeled_at:
        return None  # already handled this labeling; re-add the label to run again
    prefix = "poll" if kind == "issue" else "poll-review"
    delivery = f"{prefix}-{repo.github_repo_id}-{number}-{int(labeled_at.timestamp())}"
    if session.scalar(select(Task.id).where(Task.github_delivery_id == delivery)) is not None:
        return None
    return delivery, by


def poll_connection(session: Session, settings: Settings, http: httpx.Client, conn: GitHubInstallation) -> int:
    """Create tasks for open issues carrying the repository's trigger label, and PR review tasks for open pull
    requests carrying its review label, labeled since their last task. Returns tasks created."""
    from app.services import repo_settings
    from app.services.manual_tasks import create_review_task
    from app.services.webhook_intake import _create_task  # shared with webhooks: same task shape

    org = session.get(Organization, conn.organization_id)
    if org is None or org.suspended or settings.global_kill_switch:
        return 0
    token = read_token(settings, conn)
    created = 0
    repos = session.scalars(select(Repository).where(Repository.installation_id == conn.id,
                                                     Repository.enabled.is_(True), Repository.removed_at.is_(None)))
    for repo in list(repos):
        wanted = [("issue", repo_settings.trigger_label(repo, settings))]
        if repo_settings.pr_reviews_enabled(repo):
            wanted.append(("pr_review", repo_settings.review_label(repo)))
        for kind, label in wanted:
            r = _get(settings, http, token, f"/repos/{repo.full_name}/issues", labels=label, state="open",
                     per_page=50)
            if r.status_code != 200:
                log.warning("issue poll failed for %s: HTTP %s", repo.full_name, r.status_code)
                continue
            for item in r.json():
                is_pr = item.get("pull_request") is not None
                if is_pr != (kind == "pr_review"):
                    continue
                found = _new_labeling(session, settings, http, token, repo, item, label, kind)
                if found is None:
                    continue
                delivery, by = found
                if kind == "issue":
                    ev = IssuesEvent(action="labeled", issue=GHIssue(**item),
                                     repository=GHRepo(id=repo.github_repo_id, full_name=repo.full_name,
                                                       default_branch=repo.default_branch, private=repo.private),
                                     installation=GHInstallationRef(id=0), label=GHLabel(name=label),
                                     sender=GHUser(login=by) if by else None)
                    _create_task(session, settings, ev, repo, delivery)
                else:
                    create_review_task(session, settings, repo, number=item["number"], title=item.get("title") or "",
                                       body=item.get("body") or "", url=item.get("html_url"), requested_by=by,
                                       delivery_id=delivery, source="label")
                created += 1
    conn.last_polled_at = utcnow()
    return created


def poll_due(session: Session, settings: Settings, http: httpx.Client, now: datetime | None = None) -> int:
    """Poll every token connection whose interval has elapsed (called from the worker loop)."""
    now = now or utcnow()
    cutoff = now - timedelta(seconds=settings.github_poll_seconds)
    total = 0
    conns = session.scalars(select(GitHubInstallation).where(
        GitHubInstallation.auth_type == "token", GitHubInstallation.deleted_at.is_(None),
        GitHubInstallation.suspended_at.is_(None), GitHubInstallation.token_ciphertext.is_not(None)))
    for conn in list(conns):
        if conn.last_polled_at is not None and _as_aware(conn.last_polled_at) > cutoff:
            continue
        try:
            total += poll_connection(session, settings, http, conn)
        except TokenError as e:
            conn.last_polled_at = now
            if e.status == 400:
                conn.suspended_at = now  # token revoked/expired: shown on the GitHub page
            log.warning("GitHub poll for %s stopped: %s", conn.account_login, e)
        except httpx.HTTPError as e:
            conn.last_polled_at = now
            log.warning("GitHub poll for %s failed: %s", conn.account_login, type(e).__name__)
        session.commit()
    return total
