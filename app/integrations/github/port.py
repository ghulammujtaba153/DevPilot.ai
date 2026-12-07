"""Repository access port used by the workflow, with the GitHub App implementation.

The workflow never touches tokens directly: it asks the port for a clone URL + short-lived
token scoped to this one repository, and the port revokes the token when the task ends.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.config import Settings
from app.integrations.github.app_auth import InstallationToken, TokenBroker
from app.integrations.github.client import GitHubClient


@dataclass
class RepoHandle:
    full_name: str
    clone_url: str
    base_branch: str
    base_sha: str
    token: str | None
    protected_branches: set[str]


class RepositoryAccess(Protocol):
    def open(self, *, installation_id: int | None, github_repo_id: int, full_name: str, base_branch: str,
             token: str | None = None) -> RepoHandle: ...

    def find_open_pull(self, handle: RepoHandle, branch: str) -> dict | None: ...

    def create_pull_request(self, handle: RepoHandle, *, title: str, body: str, head: str, base: str) -> dict: ...

    def recheck_access(self, handle: RepoHandle) -> bool: ...

    def close(self, handle: RepoHandle) -> None: ...


class GitHubAppAccess:
    def __init__(self, settings: Settings, broker: TokenBroker | None = None):
        self.settings = settings
        self.broker = broker or TokenBroker(settings)
        self._tokens: dict[str, tuple[InstallationToken, int | None, int]] = {}

    def _client(self, handle: RepoHandle) -> GitHubClient:
        tok, inst, repo_id = self._tokens[handle.full_name]
        if inst is not None:  # App token: refreshed if near expiry. Org-owned tokens are used as-is.
            tok = self.broker.installation_token(inst, repo_id)
        self._tokens[handle.full_name] = (tok, inst, repo_id)
        return GitHubClient(tok, self.settings.github_api_url)

    def open(self, *, installation_id: int | None, github_repo_id: int, full_name: str, base_branch: str,
             token: str | None = None) -> RepoHandle:
        """token: the organization's own GitHub token (token connections); otherwise an App installation token."""
        if token is not None:
            tok = InstallationToken(token=token, expires_at=float("inf"), repository_ids=(github_repo_id,),
                                    permissions={})
            installation_id = None
        else:
            if installation_id is None:
                raise PermissionError("repository has no GitHub credentials")
            tok = self.broker.installation_token(installation_id, github_repo_id)
        self._tokens[full_name] = (tok, installation_id, github_repo_id)
        client = GitHubClient(tok, self.settings.github_api_url)
        repo = client.get_repository(full_name)
        if repo.get("id") != github_repo_id:
            raise PermissionError("repository identity mismatch")
        base_branch = base_branch or repo.get("default_branch", "main")
        sha = client.get_branch_sha(full_name, base_branch)
        return RepoHandle(full_name=full_name, clone_url=f"https://github.com/{full_name}.git",
                          base_branch=base_branch, base_sha=sha, token=tok.token,
                          protected_branches={base_branch, repo.get("default_branch", "main")})

    def find_open_pull(self, handle: RepoHandle, branch: str) -> dict | None:
        owner = handle.full_name.split("/", 1)[0]
        return self._client(handle).find_open_pull_for_branch(handle.full_name, owner, branch)

    def create_pull_request(self, handle: RepoHandle, *, title: str, body: str, head: str, base: str) -> dict:
        return self._client(handle).create_pull_request(handle.full_name, title=title, body=body, head=head, base=base)

    def recheck_access(self, handle: RepoHandle) -> bool:
        try:
            self._client(handle).get_repository(handle.full_name)
            return True
        except Exception:
            return False

    def close(self, handle: RepoHandle) -> None:
        entry = self._tokens.pop(handle.full_name, None)
        if entry and entry[1] is not None:  # never revoke an organization's own token
            try:
                self.broker.revoke(entry[0])
            except Exception:
                pass
