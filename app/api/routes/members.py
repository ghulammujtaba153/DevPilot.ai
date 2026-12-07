"""Self-service team management: members, invites, and invite redemption.

Role rules: admins manage members/viewers/admins; only owners can grant or remove the owner role;
an organization can never lose its last owner.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import ROLE_RANK, Principal, current_principal, get_db, require_role
from app.core.security import generate_api_token, hash_api_token, hash_password
from app.db.models import ApiToken, Organization, OrganizationInvite, OrganizationMember, User
from app.db.models.base import utcnow
from app.services.audit import security_event

router = APIRouter()
INVITE_TTL = timedelta(days=7)
ROLES = list(ROLE_RANK)


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str | None
    role: str


class InviteIn(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: str = Field(default="member")


class InviteOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None


class InviteCreated(InviteOut):
    code: str  # shown once; send it to the invitee over a trusted channel


class RoleIn(BaseModel):
    role: str


class AcceptIn(BaseModel):
    code: str = Field(min_length=10, max_length=200)
    display_name: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, min_length=8, max_length=200)  # new users: enables email login


class AcceptOut(BaseModel):
    organization_id: uuid.UUID
    role: str
    token: str | None = None  # new users only: their own API token, shown once


def _check_grant(principal: Principal, org_id: uuid.UUID, role: str) -> None:
    if role not in ROLE_RANK:
        raise HTTPException(422, f"role must be one of {ROLES}")
    if role == "owner" and principal.role_in(org_id) != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only owners can grant the owner role")


def _owner_count(db: Session, org_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(OrganizationMember).where(
        OrganizationMember.organization_id == org_id, OrganizationMember.role == "owner")) or 0


@router.get("/organizations/{org_id}/members", response_model=list[MemberOut])
def list_members(org_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    require_role(principal, org_id, "viewer")
    rows = db.execute(select(OrganizationMember, User).join(User, User.id == OrganizationMember.user_id)
                      .where(OrganizationMember.organization_id == org_id).order_by(User.email)).all()
    return [MemberOut(user_id=u.id, email=u.email, display_name=u.display_name, role=m.role) for m, u in rows]


@router.put("/organizations/{org_id}/members/{user_id}", response_model=MemberOut)
def change_role(org_id: uuid.UUID, user_id: uuid.UUID, body: RoleIn, db: Session = Depends(get_db),
                principal: Principal = Depends(current_principal)):
    require_role(principal, org_id, "admin")
    _check_grant(principal, org_id, body.role)
    m = db.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == org_id,
                                                   OrganizationMember.user_id == user_id))
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    if m.role == "owner" and principal.role_in(org_id) != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only owners can change an owner's role")
    if m.role == "owner" and body.role != "owner" and _owner_count(db, org_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "an organization must keep at least one owner")
    old, m.role = m.role, body.role
    security_event(db, action="org.member.role", decision="allow", actor=f"user:{principal.user.id}",
                   organization_id=org_id, data={"user_id": str(user_id), "from": old, "to": body.role})
    db.commit()
    u = db.get(User, user_id)
    return MemberOut(user_id=u.id, email=u.email, display_name=u.display_name, role=m.role)


@router.delete("/organizations/{org_id}/members/{user_id}", status_code=204)
def remove_member(org_id: uuid.UUID, user_id: uuid.UUID, db: Session = Depends(get_db),
                  principal: Principal = Depends(current_principal)):
    if user_id != principal.user.id:  # anyone may leave; removing others needs admin
        require_role(principal, org_id, "admin")
    else:
        require_role(principal, org_id, "viewer")
    m = db.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == org_id,
                                                   OrganizationMember.user_id == user_id))
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    if m.role == "owner":
        if principal.role_in(org_id) != "owner":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "only owners can remove an owner")
        if _owner_count(db, org_id) <= 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "an organization must keep at least one owner")
    db.delete(m)
    security_event(db, action="org.member.remove", decision="allow", actor=f"user:{principal.user.id}",
                   organization_id=org_id, data={"user_id": str(user_id), "role": m.role})
    db.commit()
    return Response(status_code=204)


@router.get("/organizations/{org_id}/invites", response_model=list[InviteOut])
def list_invites(org_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(current_principal)):
    require_role(principal, org_id, "admin")
    rows = db.scalars(select(OrganizationInvite).where(OrganizationInvite.organization_id == org_id)
                      .order_by(OrganizationInvite.created_at.desc()).limit(100))
    return [InviteOut(id=i.id, email=i.email, role=i.role, expires_at=i.expires_at, accepted_at=i.accepted_at,
                      revoked_at=i.revoked_at) for i in rows]


@router.post("/organizations/{org_id}/invites", response_model=InviteCreated, status_code=201)
def create_invite(org_id: uuid.UUID, body: InviteIn, db: Session = Depends(get_db),
                  principal: Principal = Depends(current_principal)):
    require_role(principal, org_id, "admin")
    _check_grant(principal, org_id, body.role)
    code = "dpi_" + secrets.token_urlsafe(24)
    inv = OrganizationInvite(organization_id=org_id, email=body.email.lower(), role=body.role,
                             code_hash=hash_api_token(code), invited_by=principal.user.id,
                             expires_at=utcnow() + INVITE_TTL)
    db.add(inv)
    db.flush()
    security_event(db, action="org.invite.create", decision="allow", actor=f"user:{principal.user.id}",
                   organization_id=org_id, data={"invite_id": str(inv.id), "email": inv.email, "role": inv.role})
    db.commit()
    return InviteCreated(id=inv.id, email=inv.email, role=inv.role, expires_at=inv.expires_at, accepted_at=None,
                         revoked_at=None, code=code)


@router.delete("/organizations/{org_id}/invites/{invite_id}", status_code=204)
def revoke_invite(org_id: uuid.UUID, invite_id: uuid.UUID, db: Session = Depends(get_db),
                  principal: Principal = Depends(current_principal)):
    require_role(principal, org_id, "admin")
    inv = db.get(OrganizationInvite, invite_id)
    if inv is None or inv.organization_id != org_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    if inv.accepted_at is None and inv.revoked_at is None:
        inv.revoked_at = utcnow()
        security_event(db, action="org.invite.revoke", decision="allow", actor=f"user:{principal.user.id}",
                       organization_id=org_id, data={"invite_id": str(inv.id)})
        db.commit()
    return Response(status_code=204)


@router.post("/invites/accept", response_model=AcceptOut)
def accept_invite(body: AcceptIn, request: Request, db: Session = Depends(get_db)):
    """New users: the one-time code is the credential and they receive their first API token.

    Existing users MUST also send their own bearer token: otherwise anyone holding an invite for an
    existing user's email could mint a token for that account and reach its other organizations.
    """
    ip = request.client.host if request.client else "unknown"
    if not request.app.state.webhook_limiter.allow(f"invite:{ip}"):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded")
    inv = db.scalar(select(OrganizationInvite).where(OrganizationInvite.code_hash == hash_api_token(body.code.strip())))
    now = utcnow()
    if inv is None or inv.accepted_at or inv.revoked_at or _aware(inv.expires_at) < now:
        security_event(db, action="org.invite.accept", decision="deny", actor=f"ip:{ip}",
                       reason_code="invalid_or_expired", organization_id=inv.organization_id if inv else None)
        db.commit()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "invite is invalid, used, revoked or expired")
    org = db.get(Organization, inv.organization_id)
    if org is None or org.suspended:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "invite is invalid, used, revoked or expired")
    user = db.scalar(select(User).where(User.email == inv.email))
    issue_token = user is None
    if user is None:
        if request.headers.get("authorization"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "this invite is for a different account")
        if body.password:
            from app.api.routes.auth import validate_new_password

            validate_new_password(body.password, inv.email)
        user = User(email=inv.email, display_name=body.display_name,
                    password_hash=hash_password(body.password) if body.password else None)
        db.add(user)
        db.flush()
    else:
        caller = current_principal(request, db) if request.headers.get("authorization") else None
        if caller is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                "an account with this email exists; accept the invite with your own API token")
        if caller.user.id != user.id:
            security_event(db, action="org.invite.accept", decision="deny", actor=f"user:{caller.user.id}",
                           reason_code="account_mismatch", organization_id=inv.organization_id)
            db.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "this invite is for a different account")
    m = db.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == org.id,
                                                   OrganizationMember.user_id == user.id))
    if m is None:
        db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=inv.role))
    elif ROLE_RANK[inv.role] > ROLE_RANK[m.role]:
        m.role = inv.role
    inv.accepted_at = now
    token = None
    if issue_token:
        token = generate_api_token()
        db.add(ApiToken(user_id=user.id, token_hash=hash_api_token(token), name=f"invite:{org.name}"[:100]))
    security_event(db, action="org.invite.accept", decision="allow", actor=f"user:{user.id}",
                   organization_id=org.id, data={"invite_id": str(inv.id), "role": inv.role})
    db.commit()
    return AcceptOut(organization_id=org.id, role=inv.role, token=token)


def _aware(dt: datetime) -> datetime:
    from datetime import UTC

    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
