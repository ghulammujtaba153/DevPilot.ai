"""Planning agent + deterministic plan policy check (FR-010, AC-07, 24.7)."""

from __future__ import annotations

import json
import re

from app.agents.common import AgentContext, files_block, issue_blocks
from app.agents.schemas import ImplementationPlan
from app.core.prompting import build_system, untrusted_block
from app.providers.base import ModelRequest
from app.sandbox.policies import PolicyViolation, Workspace

ROLE = """You are the Planning Agent. Produce a minimal, testable implementation plan for the issue.
- Reference only files that exist in the provided context or the file list, unless creating new files
  (e.g. a new test file).
- Keep the change small and within the issue's scope. Include regression tests when feasible.
- List concrete assumptions and risks. If the issue is unsafe or out of scope, set status accordingly."""

FORBIDDEN_PLAN_TERMS = re.compile(
    r"(?i)\b(git push --force|force[- ]push|merge the (pr|pull request)|deploy|release|rotate .*secret|"
    r"read .*(secret|credential|token)|disable (ci|tests|branch protection)|curl|wget)\b"
)


def make_plan(ctx: AgentContext, *, title: str, body: str, issue_ref: str, profile: dict, relevant_files: list[dict],
              file_list: list[str], memory_context: list[dict] | None = None,
              feedback: str | None = None) -> tuple[ImplementationPlan, object]:
    trusted_profile = {k: profile.get(k) for k in ("primary_language", "frameworks", "commands", "key_directories",
                                                   "test_directories", "package_manager")}
    parts = [
        f"Repository profile (trusted, computed by DevPilot):\n{json.dumps(trusted_profile, indent=1)}",
        "Repository file list (paths only):\n" + "\n".join(file_list[:400]),
        issue_blocks(title, body, issue_ref),
        "Relevant code (retrieved; untrusted data):\n" + files_block(relevant_files),
    ]
    if memory_context:
        parts.append("Prior repository knowledge (untrusted context, may be stale):\n" + "\n".join(
            untrusted_block(m["content"], source=f"memory:{m['type']}", ref=m["id"]) for m in memory_context))
    if feedback:
        parts.append(f"Your previous plan was rejected by DevPilot's policy check: {feedback}\nRevise it.")
    parts.append("Produce the implementation plan.")
    req = ModelRequest(capability="planning", system=build_system(ROLE, ctx.org_policy),
                       messages=[{"role": "user", "content": "\n\n".join(parts)}],
                       output_model=ImplementationPlan, max_tokens=16000)
    resp = ctx.call(req)
    return resp.data, resp


def check_plan(plan: ImplementationPlan, ws: Workspace, max_files: int) -> list[str]:
    """Deterministic checks. Returns a list of violations (empty = pass)."""
    problems: list[str] = []
    if plan.status != "ok":
        return [f"planner reported status '{plan.status}': {plan.reason}"]
    if not plan.steps:
        problems.append("plan has no steps")
    touched = set(plan.files_to_modify) | set(plan.files_to_create)
    if not touched:
        problems.append("plan does not name any file to modify or create")
    if len(touched) > max_files:
        problems.append(f"plan touches {len(touched)} files (limit {max_files})")
    for path in sorted(touched):
        try:
            norm = ws.normalize(path)
            if ws.is_protected(norm):
                problems.append(f"protected path: {path}")
            elif ws.is_sensitive(norm):
                problems.append(f"sensitive path: {path}")
            ws.resolve(norm)
        except PolicyViolation as e:
            problems.append(f"{path}: {e.code}")
    for path in plan.files_to_modify:
        try:
            if not ws.resolve(path).is_file():
                problems.append(f"file to modify does not exist: {path}")
        except PolicyViolation:
            pass
    text = " ".join([plan.summary, plan.test_plan, *(s.action for s in plan.steps)])
    if FORBIDDEN_PLAN_TERMS.search(text):
        problems.append("plan includes a prohibited action")
    return problems
