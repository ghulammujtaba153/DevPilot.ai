"""Request dependencies: DB session, authentication, tenant authorization."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.security import hash_api_token
from app.db.models import ApiToken, OrganizationMember, User

ROLE_RANK = {"viewer": 0, "member": 1, "admin": 2, "owner": 3}


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


@dataclass
class Principal:
    user: User
    memberships: dict[uuid.UUID, str]  # organization_id -> role

    def role_in(self, org_id: uuid.UUID) -> str | None:
        return self.memberships.get(org_id)

    @property
    def org_ids(self) -> list[uuid.UUID]:
        return list(self.memberships)


def current_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
    limiter = request.app.state.user_limiter
    row = db.scalar(
        select(ApiToken).where(ApiToken.token_hash == hash_api_token(token.strip()), ApiToken.revoked_at.is_(None))
    )
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token")
    if not limiter.allow(f"user:{row.user_id}"):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded")
    user = db.get(User, row.user_id)
    members = db.execute(
        select(OrganizationMember.organization_id, OrganizationMember.role).where(
            OrganizationMember.user_id == user.id
        )
    ).all()
    return Principal(user=user, memberships={m.organization_id: m.role for m in members})


def require_role(principal: Principal, org_id: uuid.UUID, minimum: str) -> None:
    """404 (not 403) when not a member, so resource existence isn't leaked across tenants."""
    role = principal.role_in(org_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    if ROLE_RANK[role] < ROLE_RANK[minimum]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"requires role '{minimum}'")
