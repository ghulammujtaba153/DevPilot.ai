"""GitHub REST calls for one connected repository, using that repository's own connection credentials
(the organization's GitHub token, or an operator GitHub App installation when one is configured).

Used by the dashboard features (run a task, review a pull request) and by the PR review runner.
Tokens are never returned to the browser or logged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import GitHubInstallation, Repository

API_VERSION = "2022-11-28"


class AccessError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class RepoAPI:
    settings: Settings
    http: httpx.Client
    full_name: str
    token: str

    def _h(self, accept: str = "application/vnd.github+json") -> dict:
        return {"Authorization": f"Bearer {self.token}", "Accept": accept, "X-GitHub-Api-Version": API_VERSION}

    def _url(self, path: str) -> str:
        return f"{self.settings.github_api_url}/repos/{self.full_name}{path}"

    def _ok(self, r: httpx.Response, what: str, ok=(200,)) -> httpx.Response:
        if r.status_code in ok:
            return r
        if r.status_code in (401,):
            raise AccessError("GitHub rejected this repository's credentials; reconnect it on the GitHub page", 400)
        if r.status_code in (403, 404):
            raise AccessError(f"GitHub refused to {what} (HTTP {r.status_code}); the token may lack permission", 403)
        raise AccessError(f"GitHub could not {what} (HTTP {r.status_code})", 502)

    # ---- issues
    def open_issues(self, limit: int = 50) -> list[dict]:
        r = self._ok(self.http.get(self._url("/issues"), headers=self._h(),
                                   params={"state": "open", "per_page": min(limit, 100), "sort": "updated"}),
                     "list issues")
        return [i for i in r.json() if i.get("pull_request") is None]

    def get_issue(self, number: int) -> dict:
        r = self.http.get(self._url(f"/issues/{number}"), headers=self._h())
        if r.status_code == 404:
            raise AccessError(f"issue #{number} was not found", 404)
        issue = self._ok(r, "read the issue").json()
        if issue.get("pull_request") is not None:
            raise AccessError(f"#{number} is a pull request; use “Review a pull request” instead", 422)
        return issue

    def create_issue(self, title: str, body: str) -> dict:
        r = self.http.post(self._url("/issues"), headers=self._h(), json={"title": title, "body": body})
        if r.status_code in (403, 404):
            raise AccessError("GitHub refused to create the issue: the token needs permission to write issues "
                              "(classic: repo scope; fine-grained: Issues: Read and write)", 403)
        return self._ok(r, "create the issue", ok=(201,)).json()

    # ---- pull requests
    def open_pulls(self, limit: int = 50) -> list[dict]:
        r = self._ok(self.http.get(self._url("/pulls"), headers=self._h(),
                                   params={"state": "open", "per_page": min(limit, 100), "sort": "updated"}),
                     "list pull requests")
        return r.json()

    def get_pull(self, number: int) -> dict:
        r = self.http.get(self._url(f"/pulls/{number}"), headers=self._h())
        if r.status_code == 404:
            raise AccessError(f"pull request #{number} was not found", 404)
        return self._ok(r, "read the pull request").json()

    def pull_diff(self, number: int) -> str:
        r = self._ok(self.http.get(self._url(f"/pulls/{number}"), headers=self._h("application/vnd.github.v3.diff")),
                     "read the pull request diff")
        return r.text

    def post_review(self, number: int, *, body: str, comments: list[dict], commit_id: str | None) -> dict:
        """Comment-only review: DevPilot never approves or requests changes, and never merges."""
        payload: dict = {"event": "COMMENT", "body": body}
        if commit_id:
            payload["commit_id"] = commit_id
        if comments:
            r = self.http.post(self._url(f"/pulls/{number}/reviews"), headers=self._h(),
                               json={**payload, "comments": comments})
            if r.status_code == 200:
                return r.json()
            if r.status_code != 422:  # 422: a comment position GitHub won't accept -> fall back to body only
                self._ok(r, "post the review")
        r = self.http.post(self._url(f"/pulls/{number}/reviews"), headers=self._h(), json=payload)
        if r.status_code in (403, 404):
            raise AccessError("GitHub refused to post the review: the token needs Pull requests: Read and write", 403)
        return self._ok(r, "post the review").json()


def repo_api(session: Session, settings: Settings, repo: Repository, http: httpx.Client) -> RepoAPI:
    conn = session.get(GitHubInstallation, repo.installation_id)
    if conn is None or conn.deleted_at is not None or repo.removed_at is not None:
        raise AccessError("this repository is not connected; connect its GitHub account on the GitHub page", 409)
    if conn.auth_type == "token":
        from app.services.github_token import read_token

        return RepoAPI(settings, http, repo.full_name, read_token(settings, conn))
    from app.integrations.github.app_auth import GitHubAuthError, TokenBroker

    try:
        tok = TokenBroker(settings).installation_token(
            conn.github_installation_id, repo.github_repo_id,
            {"metadata": "read", "issues": "read", "contents": "read", "pull_requests": "write"})
    except (GitHubAuthError, RuntimeError) as e:
        raise AccessError(f"GitHub App access failed: {e}", 502) from None
    return RepoAPI(settings, http, repo.full_name, tok.token)


# ---------------------------------------------------------------- diff helpers for inline review comments
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def commentable_lines(diff: str) -> dict[str, set[int]]:
    """New-file line numbers that appear in the diff (added or context), per path: the only lines GitHub
    accepts for a RIGHT-side review comment."""
    lines: dict[str, set[int]] = {}
    path, n = None, 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            path = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
            continue
        m = _HUNK.match(raw)
        if m:
            n = int(m.group(1))
            continue
        if path is None or raw.startswith(("--- ", "diff --git", "index ")):
            continue
        if raw.startswith("+"):
            lines.setdefault(path, set()).add(n)
            n += 1
        elif raw.startswith(" "):
            lines.setdefault(path, set()).add(n)
            n += 1
        # "-" lines don't advance the new-file counter
    return lines
