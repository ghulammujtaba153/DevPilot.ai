"""Self-service account endpoints: who am I, and my own API tokens."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import Principal, current_principal, get_db
from app.core.security import generate_api_token, hash_api_token, hash_password, verify_password
from app.db.models import ApiToken, Organization
from app.db.models.base import utcnow
from app.services.audit import security_event

router = APIRouter(prefix="/me")
MAX_ACTIVE_TOKENS = 20


class Membership(BaseModel):
    organization_id: uuid.UUID
    name: str
    role: str


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str | None
    has_password: bool
    organizations: list[Membership]


class TokenOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    revoked_at: datetime | None


class TokenCreated(TokenOut):
    token: str  # shown exactly once


class PasswordIn(BaseModel):
    current_password: str | None = Field(default=None, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


class ProfileIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)


class TokenIn(BaseModel):
    name: str = Field(default="token", min_length=1, max_length=100)


@router.get("", response_model=MeOut)
def me(db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    orgs = db.scalars(select(Organization).where(Organization.id.in_(principal.org_ids))).all() if principal.org_ids \
        else []
    return MeOut(id=principal.user.id, email=principal.user.email, display_name=principal.user.display_name,
                 has_password=principal.user.password_hash is not None,
                 organizations=[Membership(organization_id=o.id, name=o.name, role=principal.role_in(o.id))
                                for o in sorted(orgs, key=lambda o: o.name)])


@router.get("/tokens", response_model=list[TokenOut])
def list_tokens(db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    rows = db.scalars(select(ApiToken).where(ApiToken.user_id == principal.user.id)
                      .order_by(ApiToken.created_at.desc()))
    return [TokenOut(id=t.id, name=t.name, created_at=t.created_at, revoked_at=t.revoked_at) for t in rows]


@router.post("/tokens", response_model=TokenCreated, status_code=201)
def create_token(body: TokenIn, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    active = db.scalars(select(ApiToken.id).where(ApiToken.user_id == principal.user.id,
                                                  ApiToken.revoked_at.is_(None))).all()
    if len(active) >= MAX_ACTIVE_TOKENS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"at most {MAX_ACTIVE_TOKENS} active tokens; revoke one first")
    token = generate_api_token()
    row = ApiToken(user_id=principal.user.id, token_hash=hash_api_token(token), name=body.name)
    db.add(row)
    db.flush()
    security_event(db, action="user.token.create", decision="allow", actor=f"user:{principal.user.id}",
                   data={"token_id": str(row.id), "name": body.name})
    db.commit()
    return TokenCreated(id=row.id, name=row.name, created_at=row.created_at, revoked_at=None, token=token)


@router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(token_id: uuid.UUID, db: Session = Depends(get_db),
                 principal: Principal = Depends(current_principal)):
    row = db.get(ApiToken, token_id)
    if row is None or row.user_id != principal.user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        security_event(db, action="user.token.revoke", decision="allow", actor=f"user:{principal.user.id}",
                       data={"token_id": str(row.id)})
        db.commit()
    return Response(status_code=204)


@router.put("/password", status_code=204)
def set_password(body: PasswordIn, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    """Set a password (accounts created by invite/operator) or change it (requires the current one)."""
    from app.api.routes.auth import validate_new_password

    user = principal.user
    if user.password_hash is not None and not verify_password(body.current_password or "", user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "current password is incorrect")
    validate_new_password(body.new_password, user.email)
    user.password_hash = hash_password(body.new_password)
    security_event(db, action="user.password.set", decision="allow", actor=f"user:{user.id}")
    db.commit()
    return Response(status_code=204)


@router.patch("", response_model=MeOut)
def update_profile(body: ProfileIn, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    principal.user.display_name = (body.display_name or "").strip() or None
    db.commit()
    return me(db, principal)
