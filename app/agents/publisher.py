"""Publication gate, PR body and PR publisher (FR-016, FR-017, AC-11, AC-12, 24.7).

The publisher can push a devpilot/* branch and open a PR. It cannot merge: no such
code path exists in the GitHub adapter, and the App does not request merge permissions.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass

from app.config import Settings
from app.core.redaction import find_secrets, redact
from app.integrations.github.repositories import DiffSummary

GENERATED_PATTERNS = ["*.min.js", "*.map", "dist/*", "build/*", "*.pyc", "__pycache__/*", "node_modules/*",
                      "*.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock"]


def _finding(category: str, path: str, message: str, severity: str = "blocking") -> dict:
    return {"severity": severity, "category": category, "path": path, "line_start": 0, "line_end": 0,
            "message": message, "suggestion": "", "source": "deterministic"}


def diff_safety_findings(diff: DiffSummary, settings: Settings, planned_paths: set[str],
                         protected: list[str]) -> list[dict]:
    """Deterministic diff inspection. Runs on the real diff, independent of any model."""
    out: list[dict] = []
    if not diff.files:
        out.append(_finding("scope", "", "patch is empty"))
    if len(diff.files) > settings.max_changed_files:
        out.append(_finding("scope", "", f"patch changes {len(diff.files)} files (limit {settings.max_changed_files})"))
    if diff.added + diff.removed > settings.max_diff_lines:
        n_lines = diff.added + diff.removed
        out.append(_finding("scope", "", f"patch is {n_lines} lines (limit {settings.max_diff_lines})"))
    for f in diff.files:
        p = f["path"]
        if f["binary"]:
            out.append(_finding("scope", p, "binary file in patch"))
        if p not in planned_paths:
            out.append(_finding("scope", p, "file changed outside the approved plan"))
        if any(fnmatch.fnmatch(p, pat) or (pat.endswith("/") and p.startswith(pat)) for pat in protected):
            out.append(_finding("security", p, "protected path modified"))
        if any(fnmatch.fnmatch(p, pat) for pat in GENERATED_PATTERNS) and p not in planned_paths:
            out.append(_finding("scope", p, "generated/lock file modified"))
    added_text = "\n".join(line[1:] for line in diff.patch.splitlines()
                           if line.startswith("+") and not line.startswith("+++"))
    secrets = find_secrets(added_text)
    if secrets:
        kinds = sorted({s.kind for s in secrets})
        out.append(_finding("secret_exposure", "", f"patch adds secret-like content ({', '.join(kinds)})"))
    return out


@dataclass
class GateDecision:
    allowed: bool
    reasons: list[str]


def publication_gate(*, checks_ok: bool, blocking: list[dict], diff: DiffSummary | None, cancel_requested: bool,
                     kill_switch: bool, org_suspended: bool, repo_enabled: bool) -> GateDecision:
    reasons = []
    if not checks_ok:
        reasons.append("validation checks did not pass")
    if blocking:
        reasons.append(f"{len(blocking)} blocking review finding(s) unresolved")
    if diff is None or not diff.files:
        reasons.append("no patch to publish")
    if cancel_requested:
        reasons.append("task cancellation requested")
    if kill_switch:
        reasons.append("global kill switch active")
    if org_suspended:
        reasons.append("organization suspended")
    if not repo_enabled:
        reasons.append("repository disabled or uninstalled")
    return GateDecision(not reasons, reasons)


def _fmt_cmd(cmd) -> str:
    return " ".join(cmd) if cmd else "-"


def build_pr_body(*, task_id: str, issue_number: int, plan: dict, diff: DiffSummary, test_results: list[dict],
                  review: dict, repair_attempts: int, base_sha: str, isolated: bool) -> str:
    """Factual PR description generated only from persisted evidence."""
    label = {"passed": "PASSED", "failed": "FAILED", "not_configured": "NOT CONFIGURED", "skipped": "SKIPPED",
             "timeout": "TIMED OUT", "error": "ERROR"}
    lines = [
        f"Resolves #{issue_number}",
        "",
        "## Summary",
        redact(plan.get("summary", "")).strip() or "_No summary._",
        "",
        "## Changed files",
        *[f"- `{f['path']}` ({f['status']}, +{f['added']}/-{f['removed']})" for f in diff.files],
        "",
        "## Validation",
        "| Check | Command | Result |",
        "|---|---|---|",
        *[f"| {r['kind']} | `{_fmt_cmd(r.get('command'))}` | {label.get(r['outcome'], r['outcome'].upper())} |"
          for r in test_results],
    ]
    if not isolated:
        lines += ["", "> Checks ran in a local development runner, not the isolated sandbox."]
    findings = review.get("findings", [])
    nb = [f for f in findings if f.get("severity") != "blocking"]
    lines += [
        "",
        "## Independent review",
        f"- Verdict: **{review.get('verdict', 'n/a')}**",
        f"- Blocking findings: {sum(1 for f in findings if f.get('severity') == 'blocking')}",
        f"- Non-blocking findings: {len(nb)}",
        *[f"  - [{f['severity']}] `{f.get('path') or '-'}`"
          f"{':' + str(f['line_start']) if f.get('line_start') else ''} {redact(f['message'])}" for f in nb[:10]],
    ]
    assumptions = plan.get("assumptions") or []
    risks = plan.get("risks") or []
    if assumptions or risks:
        lines += ["", "## Assumptions and known limitations",
                  *[f"- Assumption: {redact(a)}" for a in assumptions], *[f"- Risk: {redact(r)}" for r in risks]]
    lines += [
        "",
        "---",
        f"Generated by DevPilot AI · task `{task_id}` · base `{base_sha[:12]}` · repair attempts: {repair_attempts}",
        "",
        "**DevPilot did not merge this pull request.** Please review the changes and merge if acceptable.",
    ]
    return "\n".join(lines)
