"""PR review mode: review an existing pull request and post a comment-only GitHub review.

DevPilot never approves, requests changes, pushes to, or merges a pull request it reviews.
"""

from __future__ import annotations

import httpx
from sqlalchemy.orm import Session

from app.agents import reviewer
from app.agents.schemas import ReviewFinding, ReviewReport
from app.core.logging import get_logger
from app.db.models import Repository
from app.graph.runtime import TaskBudgetExceeded, TaskCancelled, TaskRuntime
from app.providers.base import ModelRefusal, ProviderError
from app.providers.gateway import BudgetExceeded
from app.services.github_access import AccessError, commentable_lines, repo_api
from app.services.task_lifecycle import TaskStatus as S

log = get_logger("devpilot.pr_review")
MAX_INLINE = 30
_ICON = {"blocking": "🛑", "major": "⚠️", "minor": "💡", "info": "ℹ️"}


def _finding_md(f: ReviewFinding) -> str:
    text = f"{_ICON.get(f.severity, '')} **{f.severity}** · {f.category}\n\n{f.message}"
    if f.suggestion:
        text += f"\n\n**Suggestion:** {f.suggestion}"
    return text


def _summary_md(report: ReviewReport, rest: list[ReviewFinding], inline: int) -> str:
    verdict = "Looks good" if report.verdict == "approve" else "Changes suggested"
    lines = ["### 🤖 DevPilot review", "", f"**{verdict}** — {report.summary}", ""]
    counts = {}
    for f in report.findings:
        counts[f.severity] = counts.get(f.severity, 0) + 1
    if counts:
        lines.append("Findings: " + ", ".join(f"{n} {k}" for k, n in counts.items())
                     + (f" ({inline} as inline comments)" if inline else ""))
    for f in rest:
        where = f"`{f.path}:{f.line_start}`" if f.path else "general"
        lines += ["", f"- {_ICON.get(f.severity, '')} **{f.severity}** ({f.category}, {where}): {f.message}"]
        if f.suggestion:
            lines.append(f"  - Suggestion: {f.suggestion}")
    lines += ["", "<sub>Automated review by DevPilot. It only comments — it never approves or merges.</sub>"]
    return "\n".join(lines)[:60000]


def _place(findings: list[ReviewFinding], diff: str) -> tuple[list[dict], list[ReviewFinding]]:
    lines = commentable_lines(diff)
    inline, rest = [], []
    for f in findings:
        allowed = lines.get(f.path, set())
        line = f.line_end if f.line_end in allowed else f.line_start if f.line_start in allowed else None
        if line and len(inline) < MAX_INLINE:
            inline.append({"path": f.path, "line": line, "side": "RIGHT", "body": _finding_md(f)})
        else:
            rest.append(f)
    return inline, rest


def _diff_stats(diff: str) -> dict:
    files = sum(1 for ln in diff.splitlines() if ln.startswith("diff --git"))
    added = sum(1 for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    return {"files": files, "added": added, "removed": removed}


def run(rt: TaskRuntime, http: httpx.Client) -> None:
    try:
        _run(rt, http)
    except TaskCancelled as e:
        rt.set_status(S.CANCELLED, str(e))
    except (AccessError, TaskBudgetExceeded, BudgetExceeded) as e:
        rt.set_status(S.NEEDS_HUMAN_ATTENTION, str(e))
    except ModelRefusal as e:
        rt.set_status(S.NEEDS_HUMAN_ATTENTION, f"model declined the review ({e.category or 'n/a'})")
    except ProviderError as e:
        rt.set_status(S.FAILED, f"provider error during review: {e}")


def _run(rt: TaskRuntime, http: httpx.Client) -> None:
    rt.guard()
    rt.set_status(S.REVIEWING, "reviewing pull request")
    with rt.db() as s:
        s: Session
        t = rt.task(s)
        repo = s.get(Repository, t.repository_id)
        api, number, full_name = repo_api(s, rt.settings, repo, http), t.issue_number, repo.full_name
    pr = api.get_pull(number)
    if pr.get("state") != "open":
        rt.set_status(S.NEEDS_HUMAN_ATTENTION, f"pull request #{number} is no longer open")
        return
    diff = api.pull_diff(number)
    rt.update_task(pr_url=pr.get("html_url"), pr_number=number, head_sha=(pr.get("head") or {}).get("sha"),
                   base_sha=(pr.get("base") or {}).get("sha"), base_branch=(pr.get("base") or {}).get("ref"),
                   branch_name=(pr.get("head") or {}).get("ref"))
    rt.event("pr_fetched", f"PR #{number}: {len(diff)} characters of diff", _diff_stats(diff))

    with rt.node("pr_review", {"pr": number, "diff_chars": len(diff)}) as out:
        report, _ = reviewer.review_patch(rt.agent_ctx, title=pr.get("title") or "", body=pr.get("body") or "",
                                          issue_ref=f"{full_name}#{number}", diff=diff, test_results=[])
        out.update(verdict=report.verdict, findings=len(report.findings))

    rt.guard()  # last check before writing to GitHub
    inline, rest = _place(report.findings, diff)
    body = _summary_md(report, rest, len(inline))
    posted = api.post_review(number, body=body, comments=inline, commit_id=(pr.get("head") or {}).get("sha"))
    rt.save_result(review=report.model_dump(), review_url=posted.get("html_url"), final_report=body,
                   changed_files=sorted(commentable_lines(diff)), diff_stats=_diff_stats(diff),
                   review_verdict=report.verdict)
    rt.event("review_posted", f"comment-only review posted ({len(inline)} inline comments)",
             {"url": posted.get("html_url"), "verdict": report.verdict})
    rt.set_status(S.COMPLETED, "review posted on GitHub")
