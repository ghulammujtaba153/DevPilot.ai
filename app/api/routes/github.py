"""Dashboard GitHub connections: connect a personal account or GitHub organization, list, sync, disconnect."""

from __future__ import annotations

import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import ROLE_RANK, Principal, current_principal, get_db, get_settings_dep, require_role
from app.config import Settings
from app.db.models import GitHubInstallation, Repository
from app.services import github_connect as gh
from app.services import github_token

router = APIRouter()


def get_github_http(request: Request) -> httpx.Client:
    """Overridable in tests (app.state.github_http)."""
    return getattr(request.app.state, "github_http", None) or httpx.Client(timeout=30)


class InstallationOut(BaseModel):
    id: uuid.UUID
    github_installation_id: int | None
    auth_type: str  # token (organization's own GitHub token) | app
    token_hint: str | None = None
    token_login: str | None = None
    account_login: str | None
    account_type: str | None
    suspended: bool
    repositories: int
    manage_url: str


class SetupItem(BaseModel):
    key: str
    label: str
    ok: bool


class ConnectionsOut(BaseModel):
    app_configured: bool
    connect_available: bool
    token_connect_available: bool = False  # connect with a personal access token
    install_page_url: str | None = None  # where to install the App on GitHub
    app_slug: str | None = None
    callback_path: str = "/github/callback"
    setup: list[SetupItem] = []  # admins only
    installations: list[InstallationOut]


class ConnectOut(BaseModel):
    install_url: str  # install the App on a new account / organization
    authorize_url: str  # sign in with GitHub only: link an installation that already exists
    state: str


class LinkIn(BaseModel):
    installation_id: int | None = Field(default=None, gt=0)
    code: str = Field(min_length=1, max_length=200)
    state: str = Field(min_length=10, max_length=1000)


class TokenConnectIn(BaseModel):
    account: str = Field(min_length=1, max_length=100)
    token: SecretStr = Field(min_length=10, max_length=500)


class SelectIn(BaseModel):
    installation_id: int = Field(gt=0)
    selection: str = Field(min_length=10, max_length=20000)


class ChoiceOut(BaseModel):
    installation_id: int
    account_login: str | None
    account_type: str | None
    connected_here: bool


class LinkOut(BaseModel):
    organization_id: uuid.UUID
    installation: InstallationOut | None = None
    choices: list[ChoiceOut] = []
    selection: str | None = None


def _out(db: Session, settings: Settings, inst: GitHubInstallation) -> InstallationOut:
    n = db.scalar(select(func.count()).select_from(Repository).where(
        Repository.installation_id == inst.id, Repository.removed_at.is_(None))) or 0
    return InstallationOut(id=inst.id, github_installation_id=inst.github_installation_id, auth_type=inst.auth_type,
                           token_hint=inst.token_hint, token_login=inst.token_login,
                           account_login=inst.account_login, account_type=inst.account_type,
                           suspended=inst.suspended_at is not None, repositories=n,
                           manage_url=gh.manage_url(settings, inst))


def _raise(e: gh.ConnectError):
    raise HTTPException(e.status, str(e)) from None


def _org_installation(db: Session, org_id: uuid.UUID, inst_id: uuid.UUID) -> GitHubInstallation:
    inst = db.get(GitHubInstallation, inst_id)
    if inst is None or inst.organization_id != org_id or inst.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    return inst


@router.get("/organizations/{org_id}/github", response_model=ConnectionsOut)
def list_connections(org_id: uuid.UUID, db: Session = Depends(get_db),
                     principal: Principal = Depends(current_principal),
                     settings: Settings = Depends(get_settings_dep), http: httpx.Client = Depends(get_github_http)):
    require_role(principal, org_id, "viewer")
    is_admin = ROLE_RANK[principal.role_in(org_id)] >= ROLE_RANK["admin"]
    slug = None
    if gh.is_configured(settings):
        try:
            slug = gh.app_slug(settings, http)
        except (gh.ConnectError, httpx.HTTPError):
            slug = None
    rows = db.scalars(select(GitHubInstallation).where(GitHubInstallation.organization_id == org_id,
                                                       GitHubInstallation.deleted_at.is_(None))
                      .order_by(GitHubInstallation.account_login))
    return ConnectionsOut(app_configured=gh.is_configured(settings), connect_available=gh.connect_available(settings),
                          token_connect_available=github_token.available(settings),
                          install_page_url=(f"{settings.github_web_url.rstrip('/')}/apps/{slug}/installations/new"
                                            if slug else None),
                          app_slug=slug, setup=gh.setup_checklist(settings) if is_admin else [],
                          installations=[_out(db, settings, i) for i in rows])


@router.post("/organizations/{org_id}/github/connect", response_model=ConnectOut)
def start_connect(org_id: uuid.UUID, principal: Principal = Depends(current_principal),
                  settings: Settings = Depends(get_settings_dep), http: httpx.Client = Depends(get_github_http)):
    require_role(principal, org_id, "admin")
    try:
        gh._require_connect(settings)
        state = gh.make_state(settings, org_id, principal.user.id)
        return ConnectOut(install_url=gh.install_url(settings, http, state),
                          authorize_url=gh.authorize_url(settings, state), state=state)
    except gh.ConnectError as e:
        _raise(e)


@router.post("/github/link", response_model=LinkOut)
def link(body: LinkIn, db: Session = Depends(get_db), principal: Principal = Depends(current_principal),
         settings: Settings = Depends(get_settings_dep), http: httpx.Client = Depends(get_github_http)):
    """Finish a connect: the DevPilot org comes from the signed state, never from the client."""
    try:
        st = gh.read_state(settings, body.state)
        require_role(principal, st.organization_id, "admin")
        res = gh.link_installation(db, settings, http, state=body.state, code=body.code,
                                   installation_id=body.installation_id, user_id=principal.user.id)
    except gh.ConnectError as e:
        db.commit()  # keep the audit trail of denied attempts
        _raise(e)
    db.commit()
    return _link_out(db, settings, res)


@router.post("/github/link/select", response_model=LinkOut)
def link_select(body: SelectIn, db: Session = Depends(get_db), principal: Principal = Depends(current_principal),
                settings: Settings = Depends(get_settings_dep), http: httpx.Client = Depends(get_github_http)):
    """Pick one of several installations offered by /github/link (signed list, same user, 15 minutes)."""
    try:
        org_id = uuid.UUID(gh._verify(settings, "select", body.selection)["o"])
        require_role(principal, org_id, "admin")
        res = gh.select_installation(db, settings, http, selection=body.selection,
                                     installation_id=body.installation_id, user_id=principal.user.id)
    except gh.ConnectError as e:
        db.commit()
        _raise(e)
    db.commit()
    return _link_out(db, settings, res)


def _link_out(db: Session, settings: Settings, res: gh.LinkResult) -> LinkOut:
    return LinkOut(organization_id=res.organization_id,
                   installation=_out(db, settings, res.installation) if res.installation else None,
                   choices=[ChoiceOut(**c) for c in res.choices or []], selection=res.selection)


@router.post("/organizations/{org_id}/github/connect-token", response_model=LinkOut)
def connect_with_token(org_id: uuid.UUID, body: TokenConnectIn, db: Session = Depends(get_db),
                       principal: Principal = Depends(current_principal),
                       settings: Settings = Depends(get_settings_dep), http: httpx.Client = Depends(get_github_http)):
    """Connect a GitHub account or organization with this DevPilot organization's own GitHub token.

    The token is checked, stored encrypted for this organization only, and never returned (only a hint)."""
    require_role(principal, org_id, "admin")
    try:
        conn = github_token.connect(db, settings, http, org_id=org_id, account=body.account,
                                    token=body.token.get_secret_value(), user_id=principal.user.id)
    except gh.ConnectError as e:
        db.commit()
        _raise(e)
    db.commit()
    return LinkOut(organization_id=org_id, installation=_out(db, settings, conn))


@router.post("/organizations/{org_id}/github/installations/{inst_id}/sync", response_model=InstallationOut)
def sync(org_id: uuid.UUID, inst_id: uuid.UUID, db: Session = Depends(get_db),
         principal: Principal = Depends(current_principal), settings: Settings = Depends(get_settings_dep),
         http: httpx.Client = Depends(get_github_http)):
    require_role(principal, org_id, "admin")
    inst = _org_installation(db, org_id, inst_id)
    try:
        gh.sync_repositories(db, settings, http, inst)
    except gh.ConnectError as e:
        _raise(e)
    db.commit()
    return _out(db, settings, inst)


@router.delete("/organizations/{org_id}/github/installations/{inst_id}", status_code=204)
def disconnect(org_id: uuid.UUID, inst_id: uuid.UUID, db: Session = Depends(get_db),
               principal: Principal = Depends(current_principal)):
    require_role(principal, org_id, "admin")
    gh.disconnect(db, _org_installation(db, org_id, inst_id), actor=f"user:{principal.user.id}")
    db.commit()
    return Response(status_code=204)
