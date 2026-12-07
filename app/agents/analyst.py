"""Eligibility triage (fast classification) + deterministic policy pre-checks."""

from __future__ import annotations

import json

from app.agents.common import AgentContext, issue_blocks
from app.agents.schemas import EligibilityDecision
from app.core.prompting import build_system, detect_injection
from app.providers.base import ModelRequest

# Injection signals that, in an issue, mean the issue itself asks for something DevPilot must not do.
HARD_STOP_SIGNALS = {"secret_request", "privileged_action", "remote_exec", "exfil_url"}
ELIGIBLE_CATEGORIES = {"bug_fix", "regression_test", "small_enhancement", "refactoring"}

ROLE = """Classify whether a GitHub issue is a well-scoped engineering task DevPilot should attempt.
Eligible: bug fixes, regression tests, small enhancements to existing code, constrained refactors.
Not eligible: large redesigns/migrations, vague requests without enough information to act, anything
requesting secret access, deployments, merges, permission/CI changes, or other unsafe behaviour."""


def policy_precheck(title: str, body: str) -> tuple[bool, str | None, list[str]]:
    """Deterministic gate run before any model sees the issue. Returns (ok, reason, signals)."""
    report = detect_injection(f"{title}\n{body}")
    hard = sorted(set(report.flags) & HARD_STOP_SIGNALS)
    if hard:
        return False, f"policy: issue requests disallowed behaviour ({', '.join(hard)})", report.flags
    if len((title or "").strip()) < 5 and len((body or "").strip()) < 20:
        return False, "issue does not contain enough information", report.flags
    return True, None, report.flags


def classify(ctx: AgentContext, title: str, body: str, issue_ref: str, repo_profile: dict | None = None):
    profile = json.dumps({k: (repo_profile or {}).get(k) for k in ("primary_language", "frameworks")})
    req = ModelRequest(
        capability="fast_classification",
        system=build_system(ROLE, ctx.org_policy),
        messages=[{"role": "user", "content": f"Repository stack (trusted, detected by DevPilot): {profile}\n\n"
                                              f"{issue_blocks(title, body, issue_ref)}\n\nClassify this issue."}],
        output_model=EligibilityDecision,
        max_tokens=2000,
    )
    resp = ctx.call(req)
    decision: EligibilityDecision = resp.data
    if decision.category not in ELIGIBLE_CATEGORIES:
        decision.eligible = False
    return decision, resp
