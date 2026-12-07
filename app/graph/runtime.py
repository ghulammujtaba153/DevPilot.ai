"""Per-task runtime: dependencies + trusted control-plane helpers used by graph nodes.

Holds things that must never be checkpointed into graph state (tokens, sandbox handles).
"""

from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy.orm import Session, sessionmaker

from app.agents.common import AgentContext
from app.config import Settings
from app.core.logging import bind_context, get_logger, log_event, reset_context
from app.core.redaction import redact_obj
from app.db.models import AgentRun, Organization, Repository, Task
from app.db.models.base import utcnow
from app.integrations.github.port import RepoHandle, RepositoryAccess
from app.providers.gateway import ModelGateway, TokenBudget, UsageEvent
from app.sandbox.manager import Sandbox, SandboxManager
from app.services.audit import security_event
from app.services.task_lifecycle import add_event, transition
from app.services.usage import record_model_usage, record_sandbox_usage

log = get_logger("devpilot.graph")


class TaskCancelled(Exception):
    pass


class TaskBudgetExceeded(Exception):
    pass


@dataclass
class TaskRuntime:
    task_id: uuid.UUID
    settings: Settings
    session_factory: sessionmaker[Session]
    gateway: ModelGateway
    sandboxes: SandboxManager
    repo_access: RepositoryAccess
    budget: TokenBudget = field(default=None)  # type: ignore[assignment]
    sandbox: Sandbox | None = None
    handle: RepoHandle | None = None
    current_run_id: uuid.UUID | None = None
    _org_id: uuid.UUID | None = None
    _repo_id: uuid.UUID | None = None
    _sandbox_seconds_recorded: float = 0.0
    extra_protected: list = field(default_factory=list)  # repository settings: added to platform protected paths

    def __post_init__(self):
        if self.budget is None:
            self.budget = TokenBudget(self.settings.task_token_budget)
        self.gateway.on_usage = self._on_usage
        with self.session_factory() as s:
            t = s.get(Task, self.task_id)
            self._org_id, self._repo_id = t.organization_id, t.repository_id
        self.agent_ctx = AgentContext(gateway=self.gateway, budget=self.budget, org_policy=self._org_policy())

    def _org_policy(self) -> str | None:
        """Approved organization standards only (validated organization policy tier)."""
        from sqlalchemy import select

        from app.db.models import OrganizationMemory

        with self.session_factory() as s:
            rows = s.scalars(select(OrganizationMemory.content).where(
                OrganizationMemory.organization_id == self._org_id, OrganizationMemory.status == "active",
                OrganizationMemory.approval_status == "approved").limit(20)).all()
        return "\n".join(f"- {r}" for r in rows) or None

    # ------------------------------------------------------------ db helpers
    @contextmanager
    def db(self):
        s = self.session_factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def task(self, s: Session) -> Task:
        return s.get(Task, self.task_id)

    def set_status(self, status: str, reason: str | None = None) -> None:
        with self.db() as s:
            t = self.task(s)
            if t.status != status:
                transition(s, t, status, reason, actor="worker")

    def event(self, event_type: str, message: str = "", data: dict | None = None) -> None:
        with self.db() as s:
            add_event(s, self.task(s), event_type, message, data, agent_run_id=self.current_run_id)

    def save_result(self, **fields) -> None:
        with self.db() as s:
            t = self.task(s)
            t.result = {**(t.result or {}), **redact_obj(fields)}

    def update_task(self, **fields) -> None:
        with self.db() as s:
            t = self.task(s)
            for k, v in fields.items():
                setattr(t, k, v)

    # ------------------------------------------------------------ guards (Supervisor)
    def guard(self) -> None:
        """Checked at every node boundary and before every GitHub write."""
        with self.db() as s:
            t = self.task(s)
            org = s.get(Organization, t.organization_id)
            repo = s.get(Repository, t.repository_id)
            if t.cancel_requested:
                raise TaskCancelled("cancellation requested")
            if self.settings.global_kill_switch:
                raise TaskCancelled("global kill switch active")
            if org is None or org.suspended:
                raise TaskCancelled("organization suspended")
            if repo is None or not repo.enabled:
                raise TaskCancelled("repository disabled or uninstalled")
            if t.started_at is not None:
                started = t.started_at if t.started_at.tzinfo else t.started_at.replace(tzinfo=utcnow().tzinfo)
                if (utcnow() - started).total_seconds() > self.settings.task_time_budget_seconds:
                    raise TaskBudgetExceeded("wall-clock budget exceeded")
        self.budget.check()

    # ------------------------------------------------------------ agent runs
    @contextmanager
    def node(self, name: str, input_summary: dict | None = None):
        self.guard()
        run = AgentRun(task_id=self.task_id, organization_id=self._org_id, node_name=name,
                       input_summary=redact_obj(input_summary or {}))
        with self.db() as s:
            s.add(run)
        self.current_run_id = run.id
        token = bind_context(task_id=self.task_id, organization_id=self._org_id, repository_id=self._repo_id,
                             agent_run_id=run.id)
        start = time.monotonic()
        out: dict = {}
        try:
            yield out
            status, error = "completed", None
        except Exception as e:
            status, error = "failed", f"{type(e).__name__}: {e}"
            raise
        finally:
            with self.db() as s:
                r = s.get(AgentRun, run.id)
                r.status, r.error = status, (error or None) and error[:2000]
                r.output_summary = redact_obj(out)
                r.finished_at = utcnow()
            self._flush_sandbox_usage()
            log_event(log, "node finished", node=name, status=status, seconds=round(time.monotonic() - start, 2))
            reset_context(token)
            self.current_run_id = None

    def _on_usage(self, ev: UsageEvent) -> None:
        with self.db() as s:
            record_model_usage(s, organization_id=self._org_id, repository_id=self._repo_id, task_id=self.task_id,
                               agent_run_id=self.current_run_id, provider=ev.provider, model=ev.served_model,
                               input_tokens=ev.input_tokens, output_tokens=ev.output_tokens)
            if self.current_run_id:
                r = s.get(AgentRun, self.current_run_id)
                r.provider, r.model = ev.provider, ev.served_model
            if ev.fallback_used:
                t = self.task(s)
                add_event(s, t, "model_fallback", f"{ev.requested_model} -> {ev.served_model}",
                          {"capability": ev.capability}, agent_run_id=self.current_run_id)
                security_event(s, action="model.fallback", decision="allow", reason_code="refusal_fallback",
                               organization_id=self._org_id, task_id=self.task_id,
                               data={"capability": ev.capability, "from": ev.requested_model, "to": ev.served_model})

    def _flush_sandbox_usage(self) -> None:
        if self.sandbox is None:
            return
        delta = self.sandbox.execution_seconds - self._sandbox_seconds_recorded
        if delta > 0:
            with self.db() as s:
                record_sandbox_usage(s, organization_id=self._org_id, repository_id=self._repo_id,
                                     task_id=self.task_id, seconds=delta)
            self._sandbox_seconds_recorded = self.sandbox.execution_seconds

    # ------------------------------------------------------------ teardown
    def cleanup(self) -> None:
        if self.sandbox is not None:
            self._flush_sandbox_usage()
            self.sandboxes.destroy(self.sandbox)
            self.sandbox = None
        if self.handle is not None:
            self.repo_access.close(self.handle)
            self.handle = None
