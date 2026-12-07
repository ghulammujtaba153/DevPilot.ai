"""Scoped memory stores (spec 25.3). Every record carries tenant ownership and provenance."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, JSONType, Timestamped, UUIDPk, utcnow


class _MemoryCommon(UUIDPk, Timestamped):
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)  # task|repository_scan|human|...
    source_ref: Mapped[str | None] = mapped_column(String(500))
    trust: Mapped[str] = mapped_column(String(20), default="untrusted", nullable=False)
    sensitivity: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    # candidate | active | stale | rejected | deleted
    status: Mapped[str] = mapped_column(String(20), default="candidate", nullable=False)
    data: Mapped[dict] = mapped_column("metadata", JSONType, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserMemory(_MemoryCommon, Base):
    __tablename__ = "user_memories"
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    memory_type: Mapped[str] = mapped_column(String(50), nullable=False)
    visibility: Mapped[str] = mapped_column(String(20), default="private", nullable=False)


class OrganizationMemory(_MemoryCommon, Base):
    __tablename__ = "organization_memories"
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    approval_status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class RepositoryMemory(_MemoryCommon, Base):
    __tablename__ = "repository_memories"
    __table_args__ = (Index("ix_repo_mem_scope", "organization_id", "repository_id", "status"),)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    memory_type: Mapped[str] = mapped_column(String(50), nullable=False)  # profile|convention|command|module_map
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    source_paths: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)


class TaskMemory(_MemoryCommon, Base):
    __tablename__ = "task_memories"
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    changed_paths: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    test_evidence: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)


class ProceduralMemory(_MemoryCommon, Base):
    __tablename__ = "procedural_memories"
    repository_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    scope: Mapped[str] = mapped_column(String(20), nullable=False)  # organization|repository
    steps: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    validation_status: Mapped[str] = mapped_column(String(20), default="unvalidated", nullable=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    review_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MemoryEmbedding(UUIDPk, Timestamped, Base):
    """Embedding vectors. Stored as JSON until pgvector is enabled (phase 2)."""

    __tablename__ = "memory_embeddings"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    repository_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    memory_table: Mapped[str] = mapped_column(String(50), nullable=False)
    memory_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False)
    embedding_version: Mapped[str] = mapped_column(String(20), default="1", nullable=False)
    vector: Mapped[list] = mapped_column(JSONType, nullable=False)


class MemoryFeedback(UUIDPk, Timestamped, Base):
    __tablename__ = "memory_feedback"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    memory_table: Mapped[str] = mapped_column(String(50), nullable=False)
    memory_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # correction|useful|reject|approve
    comment: Mapped[str | None] = mapped_column(Text)


class MemoryAccessLog(UUIDPk, Timestamped, Base):
    """Append-only audit of memory reads/writes/denials."""

    __tablename__ = "memory_access_logs"
    organization_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    repository_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    task_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    operation: Mapped[str] = mapped_column(String(20), nullable=False)  # read|write|update|delete|deny
    memory_table: Mapped[str | None] = mapped_column(String(50))
    memory_ids: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
