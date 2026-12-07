"""Usage accounting and organization reporting (FR-018, FR-022)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Repository, UsageRecord

# USD per 1M tokens (input, output). Estimates - update from provider price lists.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "fake": (0.0, 0.0),
}


def estimate_cost(model: str | None, input_tokens: int, output_tokens: int) -> Decimal:
    price = PRICES.get(model or "")
    if price is None:
        return Decimal("0")
    return Decimal(str(round(input_tokens / 1e6 * price[0] + output_tokens / 1e6 * price[1], 6)))


def record_model_usage(
    session: Session, *, organization_id, repository_id, task_id, agent_run_id, provider, model,
    input_tokens: int, output_tokens: int,
) -> UsageRecord:
    rec = UsageRecord(
        organization_id=organization_id,
        repository_id=repository_id,
        task_id=task_id,
        agent_run_id=agent_run_id,
        kind="model",
        provider=provider,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=estimate_cost(model, input_tokens, output_tokens),
    )
    session.add(rec)
    return rec


def record_sandbox_usage(session: Session, *, organization_id, repository_id, task_id, seconds: float) -> UsageRecord:
    rec = UsageRecord(
        organization_id=organization_id,
        repository_id=repository_id,
        task_id=task_id,
        kind="sandbox",
        execution_seconds=round(seconds, 3),
    )
    session.add(rec)
    return rec


def organization_usage(session: Session, org_id: uuid.UUID, since: datetime | None = None) -> dict:
    base = select(UsageRecord).where(UsageRecord.organization_id == org_id)
    if since is not None:
        base = base.where(UsageRecord.created_at >= since)
    sub = base.subquery()

    def agg(*group):
        cols = [
            func.coalesce(func.sum(sub.c.input_tokens), 0),
            func.coalesce(func.sum(sub.c.output_tokens), 0),
            func.coalesce(func.sum(sub.c.cost_usd), 0),
            func.coalesce(func.sum(sub.c.execution_seconds), 0),
            func.count(func.distinct(sub.c.task_id)),
        ]
        return session.execute(select(*group, *cols).group_by(*group) if group else select(*cols)).all()

    def fmt(row, offset=0):
        return {
            "input_tokens": int(row[offset]),
            "output_tokens": int(row[offset + 1]),
            "cost_usd": float(row[offset + 2]),
            "execution_seconds": float(row[offset + 3]),
            "tasks": int(row[offset + 4]),
        }

    total = agg()[0]
    repo_names = dict(
        session.execute(select(Repository.id, Repository.full_name).where(Repository.organization_id == org_id)).all()
    )
    return {
        "organization_id": str(org_id),
        "since": since.isoformat() if since else None,
        "total": fmt(total),
        "by_repository": [
            {"repository_id": str(r[0]), "repository": repo_names.get(r[0]), **fmt(r, 1)}
            for r in agg(sub.c.repository_id)
            if r[0] is not None
        ],
        "by_model": [
            {"provider": r[0], "model": r[1], **fmt(r, 2)}
            for r in agg(sub.c.provider, sub.c.model)
            if r[1] is not None
        ],
        "by_task": [{"task_id": str(r[0]), **fmt(r, 1)} for r in agg(sub.c.task_id) if r[0] is not None],
    }
