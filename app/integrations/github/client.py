"""Narrow GitHub REST adapter. Only the operations DevPilot is allowed to perform exist here.

There is intentionally NO merge, delete, settings, collaborator, release or deployment method (FR-017).
"""

from __future__ import annotations

import time

import httpx

from app.integrations.github.app_auth import InstallationToken


class GitHubAPIError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GitHubClient:
    def __init__(self, token: InstallationToken, base_url: str = "https://api.github.com",
                 http: httpx.Client | None = None):
        self._token = token
        self.http = http or httpx.Client(base_url=base_url, timeout=30)

    def _req(self, method: str, path: str, **kw) -> httpx.Response:
        headers = {
            "Authorization": f"token {self._token.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        for attempt in range(3):
            resp = self.http.request(method, path, headers=headers, **kw)
            if resp.status_code in (502, 503, 504) or (
                resp.status_code == 403 and resp.headers.get("x-ratelimit-remaining") == "0"
            ):
                time.sleep(min(2 ** attempt, 8))
                continue
            return resp
        return resp

    def _json(self, resp: httpx.Response, ok=(200,)) -> dict:
        if resp.status_code not in ok:
            raise GitHubAPIError(f"GitHub API {resp.request.method} {resp.request.url.path} -> {resp.status_code}",
                                 resp.status_code)
        return resp.json()

    # ---- read
    def get_repository(self, full_name: str) -> dict:
        return self._json(self._req("GET", f"/repos/{full_name}"))

    def get_branch_sha(self, full_name: str, branch: str) -> str:
        data = self._json(self._req("GET", f"/repos/{full_name}/branches/{branch}"))
        return data["commit"]["sha"]

    def get_branch_protection_flag(self, full_name: str, branch: str) -> bool:
        data = self._json(self._req("GET", f"/repos/{full_name}/branches/{branch}"))
        return bool(data.get("protected"))

    def get_issue(self, full_name: str, number: int) -> dict:
        return self._json(self._req("GET", f"/repos/{full_name}/issues/{number}"))

    def find_open_pull_for_branch(self, full_name: str, owner: str, branch: str) -> dict | None:
        data = self._json(self._req("GET", f"/repos/{full_name}/pulls",
                                    params={"head": f"{owner}:{branch}", "state": "open"}))
        return data[0] if data else None

    # ---- write (gated by publication policy before being called)
    def create_pull_request(self, full_name: str, *, title: str, body: str, head: str, base: str,
                            draft: bool = False) -> dict:
        return self._json(
            self._req("POST", f"/repos/{full_name}/pulls",
                      json={"title": title, "body": body, "head": head, "base": base, "draft": draft,
                            "maintainer_can_modify": True}),
            ok=(201,),
        )

    def comment_on_issue(self, full_name: str, number: int, body: str) -> dict:
        return self._json(self._req("POST", f"/repos/{full_name}/issues/{number}/comments", json={"body": body}),
                          ok=(201,))
