"""Typed parsing of the GitHub webhook payloads DevPilot consumes.

Payloads are authentic after signature verification but their *text* is still untrusted.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class GHLabel(_Loose):
    name: str


class GHUser(_Loose):
    login: str
    id: int | None = None


class GHIssue(_Loose):
    number: int
    title: str = Field(default="", max_length=1000)
    body: str | None = Field(default=None, max_length=65536)
    html_url: str | None = None
    labels: list[GHLabel] = []
    user: GHUser | None = None
    pull_request: dict | None = None  # present when the "issue" is actually a PR
    state: str = "open"


class GHRepo(_Loose):
    id: int
    full_name: str
    default_branch: str = "main"
    private: bool = True


class GHInstallationRef(_Loose):
    id: int


class IssuesEvent(_Loose):
    action: str
    issue: GHIssue
    repository: GHRepo
    installation: GHInstallationRef
    label: GHLabel | None = None
    sender: GHUser | None = None


class GHInstallationAccount(_Loose):
    login: str


class GHInstallation(_Loose):
    id: int
    account: GHInstallationAccount | None = None


class GHRepoLite(_Loose):
    id: int
    full_name: str
    private: bool = True


class InstallationEvent(_Loose):
    action: str
    installation: GHInstallation
    repositories: list[GHRepoLite] | None = None


class InstallationRepositoriesEvent(_Loose):
    action: str
    installation: GHInstallation
    repositories_added: list[GHRepoLite] = []
    repositories_removed: list[GHRepoLite] = []
