"""Append-only security audit events (spec 24.8)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.logging import get_context
from app.core.redaction import redact_obj
from app.db.models import SecurityEvent

POLICY_VERSION = "2026.12.1"


def security_event(
    session: Session,
    *,
    action: str,
    decision: str,
    actor: str = "system",
    reason_code: str | None = None,
    organization_id=None,
    repository_id=None,
    task_id=None,
    data: dict | None = None,
) -> SecurityEvent:
    ev = SecurityEvent(
        organization_id=organization_id,
        repository_id=repository_id,
        task_id=task_id,
        actor=actor,
        action=action,
        decision=decision,
        reason_code=reason_code,
        policy_version=POLICY_VERSION,
        correlation_id=get_context().get("correlation_id"),
        data=redact_obj(data or {}),
    )
    session.add(ev)
    return ev
