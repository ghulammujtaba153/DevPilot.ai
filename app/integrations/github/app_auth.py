"""GitHub App authentication and short-lived installation token broker (FR-006, 24.4).

Tokens are minted just-in-time, scoped to a single repository and the minimum
permissions, cached in memory only, and never persisted or passed to the sandbox/model.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime

import httpx
import jwt

from app.config import Settings

# Least privilege for the MVP. Never request administration/actions/secrets/deployments.
DEFAULT_PERMISSIONS = {
    "metadata": "read",
    "issues": "read",
    "contents": "write",
    "pull_requests": "write",
}
READ_ONLY_PERMISSIONS = {"metadata": "read", "issues": "read", "contents": "read"}
FORBIDDEN_PERMISSIONS = {"administration", "actions", "secrets", "deployments", "environments", "members",
                         "organization_administration", "workflows"}


class GitHubAuthError(Exception):
    pass


@dataclass(frozen=True)
class InstallationToken:
    token: str
    expires_at: float  # epoch seconds
    repository_ids: tuple[int, ...]
    permissions: dict

    def __repr__(self) -> str:  # never print the token
        return f"InstallationToken(expires_at={self.expires_at}, repos={self.repository_ids})"


def create_app_jwt(app_id: str, private_key_pem: str, now: float | None = None) -> str:
    now = int(now or time.time())
    payload = {"iat": now - 60, "exp": now + 9 * 60, "iss": str(app_id)}
    return jwt.encode(payload, private_key_pem, algorithm="RS256")


class TokenBroker:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        self.settings = settings
        self.http = http or httpx.Client(base_url=settings.github_api_url, timeout=30)
        self._cache: dict[tuple, InstallationToken] = {}
        self._lock = threading.Lock()

    def _headers(self) -> dict:
        app_jwt = create_app_jwt(self.settings.github_app_id, self.settings.github_private_key_pem())
        return {"Authorization": f"Bearer {app_jwt}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"}

    def installation_token(
        self, installation_id: int, repository_id: int, permissions: dict | None = None
    ) -> InstallationToken:
        permissions = dict(permissions or DEFAULT_PERMISSIONS)
        bad = FORBIDDEN_PERMISSIONS.intersection(permissions)
        if bad:
            raise GitHubAuthError(f"refusing to request forbidden permissions: {sorted(bad)}")
        key = (installation_id, repository_id, tuple(sorted(permissions.items())))
        with self._lock:
            cached = self._cache.get(key)
            if cached and cached.expires_at - time.time() > 120:
                return cached
        resp = self.http.post(
            f"/app/installations/{installation_id}/access_tokens",
            headers=self._headers(),
            json={"repository_ids": [repository_id], "permissions": permissions},
        )
        if resp.status_code != 201:
            raise GitHubAuthError(f"installation token request failed: HTTP {resp.status_code}")
        data = resp.json()
        expires = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00")).timestamp()
        tok = InstallationToken(
            token=data["token"],
            expires_at=expires,
            repository_ids=(repository_id,),
            permissions=data.get("permissions", permissions),
        )
        with self._lock:
            self._cache[key] = tok
        return tok

    def revoke(self, token: InstallationToken) -> None:
        """Revoke a token when a task finishes (spec 13: revoke temporary credentials)."""
        try:
            self.http.delete("/installation/token", headers={"Authorization": f"token {token.token}"})
        finally:
            with self._lock:
                for k, v in list(self._cache.items()):
                    if v.token == token.token:
                        del self._cache[k]
