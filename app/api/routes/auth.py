"""Email + password accounts: sign up (creates your own organization), log in, log out.

A successful sign-up or login returns a normal API token (a "web session" token), so every other endpoint
keeps using the same bearer authentication. Logging out revokes that token.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import Principal, current_principal, get_db, get_settings_dep
from app.config import Settings
from app.core.security import generate_api_token, hash_api_token, hash_password, verify_password
from app.db.models import ApiToken, Organization, OrganizationMember, User
from app.db.models.base import utcnow
from app.services.audit import security_event

router = APIRouter(prefix="/auth")
SESSION_TOKEN_NAME = "web session"
MAX_SESSIONS = 10  # oldest web sessions are revoked beyond this
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class SignupIn(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=EMAIL)
    password: str = Field(min_length=8, max_length=200)
    display_name: str | None = Field(default=None, max_length=200)
    organization_name: str = Field(min_length=1, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class SessionOut(BaseModel):
    token: str  # bearer token for this browser session
    user_id: uuid.UUID
    organization_id: uuid.UUID | None = None


class AuthConfigOut(BaseModel):
    signup_enabled: bool


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _limit(request: Request, key: str) -> None:
    if not request.app.state.webhook_limiter.allow(key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many attempts; wait a minute and try again")


def issue_session_token(db: Session, user: User) -> str:
    """Create a web-session token, revoking the oldest sessions beyond MAX_SESSIONS."""
    active = db.scalars(select(ApiToken).where(ApiToken.user_id == user.id, ApiToken.name == SESSION_TOKEN_NAME,
                                               ApiToken.revoked_at.is_(None)).order_by(ApiToken.created_at.desc())).all()
    for old in active[MAX_SESSIONS - 1:]:
        old.revoked_at = utcnow()
    token = generate_api_token()
    db.add(ApiToken(user_id=user.id, token_hash=hash_api_token(token), name=SESSION_TOKEN_NAME))
    return token


def validate_new_password(password: str, email: str) -> None:
    if len(password) < 8:
        raise HTTPException(422, "password must be at least 8 characters")
    if password.strip().lower() == email.strip().lower():
        raise HTTPException(422, "password must not be your email address")


@router.get("/config", response_model=AuthConfigOut)
def auth_config(settings: Settings = Depends(get_settings_dep)):
    return AuthConfigOut(signup_enabled=settings.allow_signup)


@router.post("/signup", response_model=SessionOut, status_code=201)
def signup(body: SignupIn, request: Request, db: Session = Depends(get_db),
           settings: Settings = Depends(get_settings_dep)):
    if not settings.allow_signup:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "sign-up is disabled on this server; ask an admin for an invite")
    ip = _client_ip(request)
    _limit(request, f"signup:{ip}")
    email = body.email.strip().lower()
    validate_new_password(body.password, email)
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "an account with this email already exists; log in instead")
    user = User(email=email, display_name=(body.display_name or "").strip() or None,
                password_hash=hash_password(body.password))
    org = Organization(name=body.organization_name.strip())
    db.add_all([user, org])
    db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="owner"))
    token = issue_session_token(db, user)
    security_event(db, action="user.signup", decision="allow", actor=f"user:{user.id}", organization_id=org.id,
                   data={"ip": ip})
    db.commit()
    return SessionOut(token=token, user_id=user.id, organization_id=org.id)


@router.post("/login", response_model=SessionOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    email = body.email.strip().lower()
    _limit(request, f"login-ip:{ip}")
    _limit(request, f"login-email:{email}")
    user = db.scalar(select(User).where(User.email == email))
    # Always run the hash check (dummy hash for unknown users) so timing doesn't reveal registered emails.
    if not verify_password(body.password, user.password_hash if user else None) or user is None:
        security_event(db, action="user.login", decision="deny", actor=f"ip:{ip}", reason_code="bad_credentials")
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "incorrect email or password")
    token = issue_session_token(db, user)
    security_event(db, action="user.login", decision="allow", actor=f"user:{user.id}", data={"ip": ip})
    db.commit()
    return SessionOut(token=token, user_id=user.id)


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    """Revoke the web-session token used for this request. Personal API tokens (pasted to sign in) are left
    alone: logging out of a browser must not break scripts using that token. Revoke those under /me/tokens."""
    _, _, token = request.headers.get("authorization", "").partition(" ")
    row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_api_token(token.strip())))
    if row is not None and row.revoked_at is None and row.name == SESSION_TOKEN_NAME:
        row.revoked_at = utcnow()
        security_event(db, action="user.logout", decision="allow", actor=f"user:{principal.user.id}",
                       data={"token_id": str(row.id)})
        db.commit()
    return Response(status_code=204)
