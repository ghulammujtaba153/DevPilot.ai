from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, JSONType, Timestamped, UUIDPk


class Organization(UUIDPk, Timestamped, Base):
    __tablename__ = "organizations"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    plan: Mapped[str] = mapped_column(String(50), default="pilot", nullable=False)
    suspended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # tenant kill switch
    settings: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)


class User(UUIDPk, Timestamped, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(200))
    password_hash: Mapped[str | None] = mapped_column(String(300))  # None: token/invite-only account
    # In-app notification preferences: {kind: bool}; a missing kind means "on".
    notification_prefs: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)


class OrganizationMember(UUIDPk, Timestamped, Base):
    __tablename__ = "organization_members"
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="member")  # owner|admin|member|viewer


class ApiToken(UUIDPk, Timestamped, Base):
    """Hashed bearer tokens for API access (interim auth until an IdP is chosen)."""

    __tablename__ = "api_tokens"
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), default="default", nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GitHubInstallation(UUIDPk, Timestamped, Base):
    __tablename__ = "github_installations"
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    # A "GitHub connection". auth_type "token": the organization's own GitHub token (encrypted, BYOK);
    # auth_type "app": an installation of an operator-run GitHub App (optional).
    github_installation_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, nullable=True)
    auth_type: Mapped[str] = mapped_column(String(20), default="app", server_default="app", nullable=False)
    token_ciphertext: Mapped[str | None] = mapped_column(Text)  # AES-GCM, bound to org + connection id
    token_hint: Mapped[str | None] = mapped_column(String(20))
    token_login: Mapped[str | None] = mapped_column(String(200))  # GitHub user the token belongs to
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    account_login: Mapped[str | None] = mapped_column(String(200))
    account_type: Mapped[str | None] = mapped_column(String(20))  # User | Organization
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Repository(UUIDPk, Timestamped, Base):
    __tablename__ = "repositories"
    __table_args__ = (Index("ix_repositories_org_full_name", "organization_id", "full_name"),)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    installation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("github_installations.id", ondelete="CASCADE"), nullable=False
    )
    github_repo_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(300), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(200), default="main", nullable=False)
    private: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Validated customer config: test/lint/typecheck commands, protected paths, etc.
    config: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderCredential(UUIDPk, Timestamped, Base):
    """An organization's own model-provider API key (bring-your-own-key).

    Only ciphertext is stored (AES-GCM, bound to org + provider); the plaintext is never returned by
    the API, logged, or written into graph state. `key_hint` is a non-reversible display hint.
    """

    __tablename__ = "provider_credentials"
    __table_args__ = (UniqueConstraint("organization_id", "provider"),)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(30), nullable=False)  # anthropic | openai | qwen
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    key_hint: Mapped[str] = mapped_column(String(40), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="unverified", nullable=False)  # verified|unverified|failed
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OrganizationInvite(UUIDPk, Timestamped, Base):
    """One-time invite code (only its hash is stored). Redeeming it creates the membership and
    the invitee's own first API token - admins never see or hold another user's token."""

    __tablename__ = "organization_invites"
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
