"""Scoped memory service (spec 25).

Invariants:
- Every read is authorized at request time against current tenant/repository state, and logged.
- Tenant/repository filters are applied in SQL *before* ranking (and re-checked after).
- Retrieved memory is returned as untrusted context; it never grants permissions.
- Writes are redacted, provenance-tagged, scoped; organization policy needs human approval.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.core.prompting import detect_injection
from app.core.redaction import contains_secret, redact
from app.db.models import (
    GitHubInstallation,
    MemoryAccessLog,
    MemoryEmbedding,
    Organization,
    OrganizationMemory,
    Repository,
    RepositoryMemory,
    Task,
    TaskMemory,
)
from app.db.models.base import utcnow

TABLES = {"repository_memories": RepositoryMemory, "organization_memories": OrganizationMemory,
          "task_memories": TaskMemory}
TASK_MEMORY_TTL = timedelta(days=180)


class MemoryAccessDenied(Exception):
    pass


def _log(session: Session, *, org_id, repo_id, task_id, actor, op, table, ids, decision, reason=None):
    session.add(MemoryAccessLog(organization_id=org_id, repository_id=repo_id, task_id=task_id, actor=actor,
                                operation=op, memory_table=table, memory_ids=[str(i) for i in ids],
                                decision=decision, reason=reason))


def authorize_repository(session: Session, organization_id: uuid.UUID, repository_id: uuid.UUID) -> Repository:
    org = session.get(Organization, organization_id)
    repo = session.get(Repository, repository_id)
    if org is None or org.suspended:
        raise MemoryAccessDenied("organization unavailable")
    if repo is None or repo.organization_id != organization_id or not repo.enabled or repo.removed_at:
        raise MemoryAccessDenied("repository not accessible to organization")
    inst = session.get(GitHubInstallation, repo.installation_id)
    if inst is None or inst.deleted_at or inst.suspended_at:
        raise MemoryAccessDenied("installation revoked or suspended")
    return repo


def _terms(text: str) -> set[str]:
    return {t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text or "")}


def retrieve(session: Session, *, organization_id: uuid.UUID, repository_id: uuid.UUID, task_id: uuid.UUID | None,
             query: str, current_commit: str | None = None, limit: int = 8, char_budget: int = 6000,
             actor: str = "worker") -> list[dict]:
    try:
        authorize_repository(session, organization_id, repository_id)
    except MemoryAccessDenied as e:
        _log(session, org_id=organization_id, repo_id=repository_id, task_id=task_id, actor=actor, op="deny",
             table=None, ids=[], decision="deny", reason=str(e))
        raise
    now = utcnow()
    not_expired = lambda m: or_(m.expires_at.is_(None), m.expires_at > now)  # noqa: E731
    rows: list[tuple[str, object]] = []
    rows += [("organization", m) for m in session.scalars(
        select(OrganizationMemory).where(OrganizationMemory.organization_id == organization_id,
                                         OrganizationMemory.status == "active",
                                         OrganizationMemory.approval_status == "approved",
                                         not_expired(OrganizationMemory)))]
    rows += [("repository", m) for m in session.scalars(
        select(RepositoryMemory).where(RepositoryMemory.organization_id == organization_id,
                                       RepositoryMemory.repository_id == repository_id,
                                       RepositoryMemory.status == "active", not_expired(RepositoryMemory)))]
    rows += [("task", m) for m in session.scalars(
        select(TaskMemory).where(TaskMemory.organization_id == organization_id,
                                 TaskMemory.repository_id == repository_id, TaskMemory.status == "active",
                                 not_expired(TaskMemory)).order_by(TaskMemory.created_at.desc()).limit(200))]
    # Defense in depth: re-check scope after retrieval.
    rows = [(k, m) for k, m in rows if m.organization_id == organization_id
            and getattr(m, "repository_id", repository_id) == repository_id]

    q = _terms(query)
    scored = []
    for kind, m in rows:
        overlap = len(q & _terms(m.content))
        base = {"organization": 3.0, "repository": 2.0, "task": 0.0}[kind]
        score = base + overlap
        if kind == "task" and overlap == 0:
            continue
        scored.append((score, kind, m))
    scored.sort(key=lambda s: -s[0])

    out, used = [], 0
    for _, kind, m in scored[:limit]:
        content = redact(m.content)
        if used + len(content) > char_budget:
            break
        used += len(content)
        stale = kind == "repository" and current_commit and m.commit_sha and m.commit_sha != current_commit
        out.append({"id": str(m.id), "type": kind, "content": content, "source_type": m.source_type,
                    "source_ref": m.source_ref, "trust": "untrusted", "freshness": "stale" if stale else "current",
                    "created_at": m.created_at.isoformat() if m.created_at else None})
    _log(session, org_id=organization_id, repo_id=repository_id, task_id=task_id, actor=actor, op="read",
         table="mixed", ids=[o["id"] for o in out], decision="allow")
    return out


def _clean(content: str) -> tuple[str, str]:
    """Returns (redacted content, status). Suspicious content stays a candidate pending review."""
    content = redact(content)
    if contains_secret(content):
        raise ValueError("content still contains secret-like material after redaction")
    status = "candidate" if detect_injection(content).suspicious else "active"
    return content, status


def record_repository_profile(session: Session, *, task: Task, profile: dict, commit_sha: str) -> RepositoryMemory:
    """Low-risk, evidence-backed repository fact: auto-promoted under policy, versioned by commit."""
    summary = (f"Stack: {profile.get('primary_language')}; frameworks: {', '.join(profile.get('frameworks', []))}; "
               f"commands: {profile.get('commands')}; test dirs: {', '.join(profile.get('test_directories', [])[:5])}")
    content, status = _clean(summary)
    session.execute(update(RepositoryMemory).where(
        RepositoryMemory.repository_id == task.repository_id, RepositoryMemory.memory_type == "profile",
        RepositoryMemory.status == "active").values(status="stale"))
    m = RepositoryMemory(organization_id=task.organization_id, repository_id=task.repository_id,
                         memory_type="profile", content=content, source_type="repository_scan",
                         source_ref=f"task:{task.id}", commit_sha=commit_sha, status=status, confidence=0.9,
                         source_paths=[e["path"] for e in profile.get("evidence", [])][:20])
    session.add(m)
    _log(session, org_id=task.organization_id, repo_id=task.repository_id, task_id=task.id, actor="worker",
         op="write", table="repository_memories", ids=[], decision="allow")
    return m


def record_task_episode(session: Session, *, task: Task, outcome: str, summary: str, changed_paths: list[str],
                        test_results: list[dict]) -> TaskMemory:
    content, status = _clean(f"Issue #{task.issue_number} '{task.issue_title}': {outcome}. {summary}")
    m = TaskMemory(organization_id=task.organization_id, repository_id=task.repository_id, task_id=task.id,
                   outcome=outcome, content=content, source_type="task", source_ref=f"task:{task.id}",
                   status=status, changed_paths=changed_paths[:50],
                   test_evidence=[{k: r.get(k) for k in ("kind", "command", "outcome")} for r in test_results],
                   expires_at=utcnow() + TASK_MEMORY_TTL)
    session.add(m)
    _log(session, org_id=task.organization_id, repo_id=task.repository_id, task_id=task.id, actor="worker",
         op="write", table="task_memories", ids=[], decision="allow")
    return m


def propose_organization_memory(session: Session, *, organization_id, category: str, content: str,
                                actor: str) -> OrganizationMemory:
    """Organization policy is never auto-approved."""
    content, _ = _clean(content)
    m = OrganizationMemory(organization_id=organization_id, category=category, content=content,
                           source_type="human" if actor.startswith("user:") else "task", source_ref=actor,
                           status="candidate", approval_status="pending")
    session.add(m)
    return m


def approve_organization_memory(session: Session, memory: OrganizationMemory, approver_id: uuid.UUID,
                                approver_role: str) -> None:
    if approver_role not in ("admin", "owner"):
        raise MemoryAccessDenied("only organization admins can approve organization memory")
    memory.approval_status, memory.status, memory.approved_by = "approved", "active", approver_id
    _log(session, org_id=memory.organization_id, repo_id=None, task_id=None, actor=f"user:{approver_id}",
         op="update", table="organization_memories", ids=[memory.id], decision="allow", reason="approved")


def delete_memory(session: Session, *, organization_id: uuid.UUID, table: str, memory_id: uuid.UUID,
                  actor: str) -> None:
    model = TABLES[table]
    m = session.get(model, memory_id)
    if m is None or m.organization_id != organization_id:
        _log(session, org_id=organization_id, repo_id=None, task_id=None, actor=actor, op="deny", table=table,
             ids=[memory_id], decision="deny", reason="not found in organization")
        raise MemoryAccessDenied("not found")
    m.status, m.content = "deleted", "[deleted]"
    session.query(MemoryEmbedding).filter(MemoryEmbedding.memory_id == memory_id,
                                          MemoryEmbedding.organization_id == organization_id).delete()
    _log(session, org_id=organization_id, repo_id=getattr(m, "repository_id", None), task_id=None, actor=actor,
         op="delete", table=table, ids=[memory_id], decision="allow")


def invalidate_repository(session: Session, repository_id: uuid.UUID) -> None:
    """On uninstall/removal: make all derived memory unavailable (deletion propagates to embeddings)."""
    for model in (RepositoryMemory, TaskMemory):
        session.execute(update(model).where(model.repository_id == repository_id).values(status="deleted",
                                                                                         content="[deleted]"))
    session.query(MemoryEmbedding).filter(MemoryEmbedding.repository_id == repository_id).delete()
