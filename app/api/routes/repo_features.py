"""Per-repository dashboard features: settings, run DevPilot on an issue, review a pull request."""

from __future__ import annotations

import uuid
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.dependencies import Principal, current_principal, get_db, get_settings_dep, require_role
from app.api.routes.github import get_github_http
from app.config import Settings
from app.db.models import Repository
from app.services import manual_tasks, repo_settings
from app.services.audit import security_event
from app.services.github_access import AccessError, repo_api

router = APIRouter(prefix="/repositories")


def _repo(db: Session, principal: Principal, repo_id: uuid.UUID, minimum: str) -> Repository:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "not found")
    require_role(principal, repo.organization_id, minimum)
    return repo


def _who(principal: Principal) -> str:
    u = principal.user
    return (u.display_name or u.email.split("@", 1)[0])[:100] + " (dashboard)"


def _raise(e: AccessError):
    raise HTTPException(e.status, str(e)) from None


# ---------------------------------------------------------------- settings
class CommandsIn(BaseModel):
    test: str | None = None
    lint: str | None = None
    typecheck: str | None = None


class SettingsIn(BaseModel):
    model_config = {"extra": "forbid"}
    enabled: bool | None = None
    trigger_label: str | None = Field(default=None, max_length=50)
    review_label: str | None = Field(default=None, max_length=50)
    pr_reviews_enabled: bool | None = None
    commands: CommandsIn | None = None
    protected_paths: list[str] | None = Field(default=None, max_length=50)


class SettingsOut(BaseModel):
    repository_id: uuid.UUID
    full_name: str
    default_branch: str
    enabled: bool
    trigger_label: str
    default_trigger_label: str
    review_label: str
    pr_reviews_enabled: bool
    commands: dict[str, str | None]
    protected_paths: list[str]
    platform_protected_paths: list[str]


def _settings_out(repo: Repository, settings: Settings) -> SettingsOut:
    return SettingsOut(repository_id=repo.id, full_name=repo.full_name, default_branch=repo.default_branch,
                       **repo_settings.view(repo, settings))


@router.get("/{repo_id}/settings", response_model=SettingsOut)
def get_repo_settings(repo_id: uuid.UUID, db: Session = Depends(get_db),
                      principal: Principal = Depends(current_principal),
                      settings: Settings = Depends(get_settings_dep)):
    return _settings_out(_repo(db, principal, repo_id, "viewer"), settings)


@router.patch("/{repo_id}/settings", response_model=SettingsOut)
def update_repo_settings(repo_id: uuid.UUID, body: SettingsIn, db: Session = Depends(get_db),
                         principal: Principal = Depends(current_principal),
                         settings: Settings = Depends(get_settings_dep)):
    repo = _repo(db, principal, repo_id, "admin")
    data = body.model_dump(exclude_unset=True)
    if body.commands is not None:
        data["commands"] = body.commands.model_dump(exclude_unset=True)
    try:
        repo_settings.update(repo, settings, data)
    except repo_settings.SettingsError as e:
        raise HTTPException(422, str(e)) from None
    security_event(db, action="repository.settings", decision="allow", actor=f"user:{principal.user.id}",
                   organization_id=repo.organization_id, repository_id=repo.id, data={"changed": sorted(data)})
    db.commit()
    return _settings_out(repo, settings)


# ---------------------------------------------------------------- pick lists from GitHub
class ItemOut(BaseModel):
    number: int
    title: str
    url: str | None
    author: str | None
    labels: list[str]
    updated_at: datetime | None
    draft: bool = False
    head: str | None = None
    base: str | None = None


def _item(i: dict) -> ItemOut:
    return ItemOut(number=i["number"], title=i.get("title") or "", url=i.get("html_url"),
                   author=(i.get("user") or {}).get("login"), labels=[x.get("name", "") for x in i.get("labels") or []],
                   updated_at=i.get("updated_at"), draft=bool(i.get("draft")),
                   head=(i.get("head") or {}).get("ref"), base=(i.get("base") or {}).get("ref"))


@router.get("/{repo_id}/issues", response_model=list[ItemOut])
def open_issues(repo_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(current_principal),
                settings: Settings = Depends(get_settings_dep), http: httpx.Client = Depends(get_github_http)):
    repo = _repo(db, principal, repo_id, "member")
    try:
        return [_item(i) for i in repo_api(db, settings, repo, http).open_issues()]
    except AccessError as e:
        _raise(e)


@router.get("/{repo_id}/pulls", response_model=list[ItemOut])
def open_pulls(repo_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(current_principal),
               settings: Settings = Depends(get_settings_dep), http: httpx.Client = Depends(get_github_http)):
    repo = _repo(db, principal, repo_id, "member")
    try:
        return [_item(i) for i in repo_api(db, settings, repo, http).open_pulls()]
    except AccessError as e:
        _raise(e)


# ---------------------------------------------------------------- start work
class RunIn(BaseModel):
    issue_number: int | None = Field(default=None, gt=0)
    title: str | None = Field(default=None, max_length=256)
    body: str | None = Field(default=None, max_length=20000)

    @model_validator(mode="after")
    def _one(self):
        if (self.issue_number is None) == (not (self.title or "").strip()):
            raise ValueError("give either issue_number (existing issue) or title (new issue), not both")
        return self


class ReviewIn(BaseModel):
    pr_number: int = Field(gt=0)


class StartedOut(BaseModel):
    task_id: uuid.UUID
    issue_number: int
    kind: str


@router.post("/{repo_id}/tasks", response_model=StartedOut, status_code=201)
def run_task(repo_id: uuid.UUID, body: RunIn, db: Session = Depends(get_db),
             principal: Principal = Depends(current_principal), settings: Settings = Depends(get_settings_dep),
             http: httpx.Client = Depends(get_github_http)):
    """Run DevPilot on an existing issue or a new one, without adding a label on GitHub."""
    repo = _repo(db, principal, repo_id, "member")
    try:
        task = manual_tasks.start_issue_task(db, settings, http, repo, requested_by=_who(principal),
                                             issue_number=body.issue_number, title=body.title, body=body.body)
    except AccessError as e:
        _raise(e)
    db.commit()
    return StartedOut(task_id=task.id, issue_number=task.issue_number, kind=task.kind)


@router.post("/{repo_id}/reviews", response_model=StartedOut, status_code=201)
def review_pull(repo_id: uuid.UUID, body: ReviewIn, db: Session = Depends(get_db),
                principal: Principal = Depends(current_principal), settings: Settings = Depends(get_settings_dep),
                http: httpx.Client = Depends(get_github_http)):
    """Review an open pull request and post a comment-only review on GitHub."""
    repo = _repo(db, principal, repo_id, "member")
    try:
        task = manual_tasks.start_review_task(db, settings, http, repo, pr_number=body.pr_number,
                                              requested_by=_who(principal))
    except AccessError as e:
        _raise(e)
    db.commit()
    return StartedOut(task_id=task.id, issue_number=task.issue_number, kind=task.kind)
