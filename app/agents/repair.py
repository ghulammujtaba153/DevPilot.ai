"""Repair agent: resolves specific failures without expanding scope (FR-014)."""

from __future__ import annotations

from app.agents.coder import propose_edits
from app.agents.common import AgentContext
from app.agents.schemas import ImplementationPlan
from app.sandbox.policies import Workspace


def build_failure_context(test_failures: str, blocking: list[dict], deterministic_errors: list[str]) -> str:
    parts = []
    if test_failures:
        parts.append("## Failing checks\n" + test_failures)
    if blocking:
        parts.append("## Blocking review findings\n" + "\n".join(
            f"- [{f.get('category')}] {f.get('path')}:{f.get('line_start')} {f.get('message')}"
            + (f" (suggestion: {f.get('suggestion')})" if f.get("suggestion") else "")
            for f in blocking))
    if deterministic_errors:
        parts.append("## Edit application errors\n" + "\n".join(f"- {e}" for e in deterministic_errors))
    return "\n\n".join(parts)


def propose_repair(ctx: AgentContext, ws: Workspace, *, title: str, body: str, issue_ref: str,
                   plan: ImplementationPlan, failure_context: str):
    return propose_edits(ctx, ws, title=title, body=body, issue_ref=issue_ref, plan=plan,
                         failure_context=failure_context, capability="failure_diagnosis")
