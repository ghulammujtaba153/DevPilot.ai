"""Task worker (NFR-04/05/08, AC-13).

- Consumes the transactional outbox; on Postgres uses FOR UPDATE SKIP LOCKED so many workers
  can run in parallel without double-claiming.
- Claims a task with a conditional UPDATE (status='queued') + lease; the lease is extended by a
  heartbeat while the graph runs.
- A recovery sweep re-queues tasks whose lease expired (worker crash) up to a bounded number of
  attempts, then marks them failed as interrupted - nothing is silently lost.
"""

from __future__ import annotations

import argparse
import os
import socket
import threading
import uuid
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger, log_event
from app.db.models import OutboxEvent, Repository, Task
from app.db.models.base import utcnow
from app.graph.runtime import TaskRuntime
from app.graph.workflow import build_graph, checkpointer_for, initial_state, recursion_limit
from app.services.credentials import MissingCredentials
from app.services.task_control import MAX_RUN_ATTEMPTS
from app.services.task_lifecycle import ACTIVE, TERMINAL, TaskStatus, add_event, transition

log = get_logger("devpilot.worker")
RuntimeFactory = Callable[[uuid.UUID], TaskRuntime]


def default_runtime_factory(settings: Settings, session_factory: sessionmaker[Session]) -> RuntimeFactory:
    from app.integrations.github.port import GitHubAppAccess
    from app.sandbox.manager import SandboxManager
    from app.services.credentials import build_gateway_for_org

    access = GitHubAppAccess(settings)
    sandboxes = SandboxManager(settings)

    def make(task_id: uuid.UUID) -> TaskRuntime:
        # Each task uses ITS organization's own model keys + routing (multi-tenant BYOK).
        with session_factory() as s:
            task = s.get(Task, task_id)
            gateway = build_gateway_for_org(s, settings, task.organization_id)
            add_event(s, task, "credentials_resolved", "model credentials resolved",
                      {"sources": gateway.credential_sources})
            s.commit()
        return TaskRuntime(task_id=task_id, settings=settings, session_factory=session_factory,
                           gateway=gateway, sandboxes=sandboxes, repo_access=access)

    return make


class Worker:
    def __init__(self, settings: Settings, session_factory: sessionmaker[Session],
                 runtime_factory: RuntimeFactory | None = None, worker_id: str | None = None):
        self.settings = settings
        self.session_factory = session_factory
        self.runtime_factory = runtime_factory or default_runtime_factory(settings, session_factory)
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self._stop = threading.Event()
        self._github_http = None  # created on first poll

    def _http(self):
        import httpx

        if self._github_http is None:
            self._github_http = httpx.Client(timeout=30)
        return self._github_http

    # ------------------------------------------------------------ GitHub token connections
    def poll_github(self) -> int:
        """Look for newly labeled issues in repositories connected with an organization's own token
        (those connections have no webhooks). Each connection is checked every github_poll_seconds."""

        from app.services.github_token import poll_due

        with self.session_factory() as s:
            n = poll_due(s, self.settings, self._http())
            s.commit()
        if n:
            log_event(log, "github poll created tasks", count=n)
        return n

    # ------------------------------------------------------------ claiming
    def claim_next(self) -> uuid.UUID | None:
        if self.settings.global_kill_switch:
            return None
        with self.session_factory() as s:
            q = select(OutboxEvent).where(OutboxEvent.published_at.is_(None)).order_by(OutboxEvent.created_at).limit(5)
            if self.settings.is_postgres:
                q = q.with_for_update(skip_locked=True)
            events = s.scalars(q).all()
            claimed = None
            for ev in events:
                ev.attempts += 1
                ev.published_at = utcnow()  # consumed; the task row is the source of truth
                if claimed is None and self._claim_task(s, ev.aggregate_id):
                    claimed = ev.aggregate_id
            s.commit()
            return claimed

    def _claim_task(self, s: Session, task_id: uuid.UUID) -> bool:
        lease = utcnow() + timedelta(seconds=self.settings.worker_lease_seconds)
        res = s.execute(
            update(Task)
            .where(Task.id == task_id, Task.status == TaskStatus.QUEUED, Task.cancel_requested.is_(False))
            .values(status=TaskStatus.RUNNING, lease_owner=self.worker_id, lease_expires_at=lease,
                    run_attempt=Task.run_attempt + 1, started_at=utcnow(), completed_at=None)
            .execution_options(synchronize_session=False)
        )
        if res.rowcount != 1:
            return False
        task = s.get(Task, task_id)
        s.refresh(task)
        add_event(s, task, "status_changed", "claimed by worker",
                  {"from": "queued", "to": "running", "actor": self.worker_id, "attempt": task.run_attempt})
        return True

    def _heartbeat(self, task_id: uuid.UUID, done: threading.Event) -> None:
        interval = max(self.settings.worker_lease_seconds / 3, 1)
        while not done.wait(interval):
            with self.session_factory() as s:
                s.execute(update(Task).where(Task.id == task_id, Task.lease_owner == self.worker_id).values(
                    lease_expires_at=utcnow() + timedelta(seconds=self.settings.worker_lease_seconds)))
                s.commit()

    # ------------------------------------------------------------ execution
    def run_task(self, task_id: uuid.UUID) -> str:
        with self.session_factory() as s:
            task = s.get(Task, task_id)
            repo = s.get(Repository, task.repository_id)
            state = initial_state(task, repo.full_name, self.settings)
            thread_id = f"{task.id}:{task.run_attempt}"
            kind = task.kind
        done = threading.Event()
        hb = threading.Thread(target=self._heartbeat, args=(task_id, done), daemon=True)
        hb.start()
        rt = None
        try:
            rt = self.runtime_factory(task_id)
            if kind == "pr_review":  # review an existing pull request: no workspace, no branch, no PR
                from app.services import pr_review

                pr_review.run(rt, self._http())
            else:
                with checkpointer_for(self.settings) as saver:
                    graph = build_graph(rt, saver)
                    graph.invoke(state, {"configurable": {"thread_id": thread_id},
                                         "recursion_limit": recursion_limit(self.settings)})
        except MissingCredentials as e:
            log_event(log, "task stopped: missing credentials", task_id=str(task_id), providers=e.providers)
            self._force_stop(task_id, TaskStatus.NEEDS_HUMAN_ATTENTION, str(e))
        except Exception as e:  # graph/runtime construction failures
            log.exception("task run crashed")
            self._force_stop(task_id, TaskStatus.FAILED, f"worker error: {type(e).__name__}")
        finally:
            done.set()
            if rt is not None:
                rt.cleanup()
            with self.session_factory() as s:
                t = s.get(Task, task_id)
                if t.status not in TERMINAL:
                    # The graph must always end terminal; anything else is a bug - stop safely.
                    transition(s, t, TaskStatus.FAILED, "workflow ended without a terminal state", actor="worker")
                t.lease_owner, t.lease_expires_at = None, None
                s.commit()
                status = t.status
        log_event(log, "task finished", task_id=str(task_id), status=status)
        return status

    def _force_stop(self, task_id: uuid.UUID, status: str, reason: str) -> None:
        with self.session_factory() as s:
            t = s.get(Task, task_id)
            if t.status not in TERMINAL:
                transition(s, t, status, reason, actor="worker")
            s.commit()

    # ------------------------------------------------------------ recovery
    def recover_stale(self) -> int:
        """Re-queue (bounded) or fail tasks whose worker lease expired."""
        n = 0
        with self.session_factory() as s:
            stale = s.scalars(select(Task).where(Task.status.in_(ACTIVE), Task.lease_expires_at < utcnow())).all()
            for t in stale:
                if t.cancel_requested:
                    transition(s, t, TaskStatus.CANCELLED, "cancelled while worker was unavailable", actor="recovery")
                elif t.run_attempt < MAX_RUN_ATTEMPTS and not self.settings.global_kill_switch:
                    transition(s, t, TaskStatus.QUEUED, f"interrupted (lease expired, owner {t.lease_owner}); "
                                                        "re-queued", actor="recovery")
                    s.add(OutboxEvent(aggregate_id=t.id, event_type="task.recovered", payload={"task_id": str(t.id)}))
                else:
                    transition(s, t, TaskStatus.FAILED, "interrupted: worker lost and retry limit reached",
                               actor="recovery")
                t.lease_owner, t.lease_expires_at = None, None
                n += 1
            s.commit()
        return n

    def run_once(self) -> str | None:
        self.recover_stale()
        task_id = self.claim_next()
        return self.run_task(task_id) if task_id else None

    def run_forever(self) -> None:
        log_event(log, "worker started", worker_id=self.worker_id)
        while not self._stop.is_set():
            try:
                self.poll_github()
            except Exception:
                log.exception("github poll error")
            try:
                if self.run_once() is None:
                    self._stop.wait(self.settings.worker_poll_seconds)
            except Exception:
                log.exception("worker loop error")
                self._stop.wait(self.settings.worker_poll_seconds)

    def stop(self) -> None:
        self._stop.set()


def main() -> None:
    parser = argparse.ArgumentParser(description="DevPilot task worker")
    parser.add_argument("--once", action="store_true", help="process at most one task and exit")
    args = parser.parse_args()
    configure_logging()
    from app.db.session import get_sessionmaker

    worker = Worker(get_settings(), get_sessionmaker())
    if args.once:
        print(worker.run_once())
    else:
        worker.run_forever()


if __name__ == "__main__":
    main()
