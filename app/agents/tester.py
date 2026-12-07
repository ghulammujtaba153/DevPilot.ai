"""Testing agent: runs configured checks and records factual results (FR-012, AC-09).

No model is involved: results come only from the runner. A check that did not run is
recorded as not_configured / skipped / error - never as passed.
"""

from __future__ import annotations

from app.sandbox.manager import Sandbox
from app.sandbox.policies import PolicyViolation, check_command

CHECK_ORDER = ("test", "lint", "typecheck")
LOG_EXCERPT_CHARS = 6000


def run_checks(sandbox: Sandbox, commands: dict, required: tuple[str, ...] = ("test",)) -> list[dict]:
    results: list[dict] = []
    for kind in CHECK_ORDER:
        argv = commands.get(kind)
        if not argv:
            results.append({"kind": kind, "command": None, "outcome": "not_configured", "required": kind in required})
            continue
        try:
            check_command(argv)
        except PolicyViolation as e:
            results.append({"kind": kind, "command": argv, "outcome": "skipped", "reason": f"policy: {e.code}",
                            "required": kind in required})
            continue
        res = sandbox.run(argv)
        if res.error:
            outcome = "error"
        elif res.timed_out:
            outcome = "timeout"
        else:
            outcome = "passed" if res.exit_code == 0 else "failed"
        output = (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip()
        results.append({
            "kind": kind,
            "command": argv,
            "outcome": outcome,
            "exit_code": res.exit_code,
            "duration_seconds": res.duration_seconds,
            "output_excerpt": output[-LOG_EXCERPT_CHARS:],
            "truncated": res.truncated or len(output) > LOG_EXCERPT_CHARS,
            "error": res.error,
            "required": kind in required,
            "isolated": sandbox.runner.isolated,
        })
    return results


def checks_passed(results: list[dict]) -> bool:
    """All checks that ran must pass, and every required check must have actually run and passed."""
    for r in results:
        if r["outcome"] in ("failed", "timeout", "error"):
            return False
        if r.get("required") and r["outcome"] != "passed":
            return False
    return True


def failure_summary(results: list[dict]) -> str:
    out = []
    for r in results:
        if r["outcome"] in ("failed", "timeout", "error"):
            out.append(f"$ {' '.join(r['command'] or [])}\n[{r['outcome']}, exit={r.get('exit_code')}]\n"
                       f"{r.get('output_excerpt', '')[-3000:]}")
        elif r.get("required") and r["outcome"] != "passed":
            out.append(f"required check '{r['kind']}' did not run: {r['outcome']}")
    return "\n\n".join(out)
