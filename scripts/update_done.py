"""Render Done.html from docs/tasks.json.

Usage:
    python scripts/update_done.py                 # re-render only
    python scripts/update_done.py T01 T02 ...     # mark tasks done, then render
"""

from __future__ import annotations

import html
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "docs" / "tasks.json"
OUT = ROOT / "Done.html"

LABELS = {"done": "Done", "todo": "Remaining", "blocked": "Needs you", "in_progress": "In progress"}


def main(argv: list[str]) -> None:
    data = json.loads(TASKS.read_text(encoding="utf-8"))
    ids = set(argv)
    for phase in data["phases"]:
        for t in phase["tasks"]:
            if t["id"] in ids:
                t["status"] = "done"
                t["completed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    if ids:
        TASKS.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    all_tasks = [t for p in data["phases"] for t in p["tasks"]]
    done = sum(t["status"] == "done" for t in all_tasks)
    blocked = sum(t["status"] == "blocked" for t in all_tasks)
    remaining = len(all_tasks) - done
    pct = round(100 * done / len(all_tasks)) if all_tasks else 0

    sections = []
    for phase in data["phases"]:
        pd = sum(t["status"] == "done" for t in phase["tasks"])
        rows = "".join(
            f'<tr class="{t["status"]}"><td class="id">{t["id"]}</td>'
            f'<td>{html.escape(t["title"])}</td><td class="refs">{html.escape(t.get("refs", ""))}</td>'
            f'<td><span class="pill {t["status"]}">{LABELS.get(t["status"], t["status"])}</span></td>'
            f'<td class="when">{t.get("completed_at", "")}</td></tr>'
            for t in phase["tasks"]
        )
        sections.append(
            f'<section><h2>{html.escape(phase["name"])} <small>{pd}/{len(phase["tasks"])}</small></h2>'
            f"<table><thead><tr><th>ID</th><th>Task</th><th>Spec ref</th><th>Status</th><th>Completed</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></section>"
        )

    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DevPilot AI - Task Progress</title>
<style>
:root{{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--muted:#6b6b66;--line:#e4e4df;--done:#1f7a4d;--todo:#8a8a83;--blocked:#b4541a}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151514;--card:#1e1e1c;--ink:#ecece8;--muted:#9a9a93;--line:#30302d;--done:#4fbf86;--todo:#8a8a83;--blocked:#e08a4f}}}}
*{{box-sizing:border-box}}body{{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--ink)}}
main{{max-width:1040px;margin:0 auto;padding:32px 20px 64px}}h1{{margin:0 0 4px;font-size:26px}}.sub{{color:var(--muted);margin:0 0 24px}}
.stats{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px}}
.stat{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}}.stat b{{display:block;font-size:26px}}.stat span{{color:var(--muted);font-size:13px}}
.bar{{height:10px;background:var(--line);border-radius:99px;overflow:hidden;margin-bottom:28px}}.bar i{{display:block;height:100%;background:var(--done);width:{pct}%}}
section{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:4px 16px 8px;margin-bottom:16px}}
h2{{font-size:16px;margin:12px 0}}h2 small{{color:var(--muted);font-weight:500}}
table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:8px 6px;border-top:1px solid var(--line);vertical-align:top}}
th{{font-size:12px;color:var(--muted);font-weight:600;border-top:none}}td.id{{font-family:ui-monospace,Consolas,monospace;width:52px}}
td.refs,td.when{{color:var(--muted);font-size:13px;white-space:nowrap}}tr.done td:nth-child(2){{color:var(--muted)}}
.pill{{font-size:12px;padding:2px 8px;border-radius:99px;border:1px solid currentColor;white-space:nowrap}}
.pill.done{{color:var(--done)}}.pill.todo,.pill.in_progress{{color:var(--todo)}}.pill.blocked{{color:var(--blocked)}}
@media (max-width:700px){{.stats{{grid-template-columns:repeat(2,1fr)}}td.refs,td.when,th:nth-child(3),th:nth-child(5){{display:none}}}}
</style></head><body><main>
<h1>DevPilot AI &mdash; Task Progress</h1>
<p class="sub">Generated from docs/tasks.json &middot; last updated {datetime.now().strftime("%Y-%m-%d %H:%M")}</p>
<div class="stats">
<div class="stat"><b>{done}</b><span>Completed</span></div>
<div class="stat"><b>{remaining}</b><span>Remaining</span></div>
<div class="stat"><b>{blocked}</b><span>Need your input</span></div>
<div class="stat"><b>{pct}%</b><span>Overall progress</span></div>
</div>
<div class="bar"><i></i></div>
{"".join(sections)}
</main></body></html>
"""
    OUT.write_text(page, encoding="utf-8")
    print(f"Done.html: {done}/{len(all_tasks)} done ({pct}%), {blocked} blocked")


if __name__ == "__main__":
    main(sys.argv[1:])
