"""Relevant-file retrieval for an issue (FR-009).

Lexical scoring over paths and file contents with explicit per-file rationale and a
bounded context budget. Retrieved content is untrusted data and carries provenance.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import PurePosixPath

from app.core.redaction import redact
from app.sandbox.policies import PolicyViolation, Workspace

TEXT_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt", ".rb", ".php",
             ".cs", ".vue", ".svelte", ".json", ".toml", ".yaml", ".yml", ".md", ".cfg", ".ini", ".sql", ".html",
             ".css", ".txt"}
STOPWORDS = set("""a an the and or but if then else when of to in on for with without from by is are was were be
been being this that these those it its as at into not no can cannot should would could will shall may might
must do does did done have has had i we you they he she them our your their there here what which who whom how
why where please fix bug issue error add support make use using used get set new returns return value values
""".split())
MAX_FILE_BYTES = 200_000


def extract_terms(text: str) -> dict[str, float]:
    """Weighted query terms: identifiers, file names, and plain words."""
    terms: Counter[str] = Counter()
    for m in re.finditer(r"[\w./-]+\.(py|js|ts|tsx|jsx|go|rs|java|rb|json|toml|ya?ml)\b", text):
        terms[PurePosixPath(m.group(0)).name.lower()] += 5
    for m in re.finditer(r"`([^`]{2,80})`", text):
        for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", m.group(1)):
            terms[tok.lower()] += 3
    for tok in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b", text):
        low = tok.lower()
        if low in STOPWORDS:
            continue
        w = 2.0 if ("_" in tok or re.search(r"[a-z][A-Z]", tok)) else 1.0
        terms[low] += w
        for part in re.split(r"_|(?<=[a-z])(?=[A-Z])", tok):  # split snake/camel into parts
            if len(part) > 2 and part.lower() not in STOPWORDS and part.lower() != low:
                terms[part.lower()] += 0.5
    return dict(terms.most_common(40))


def retrieve_relevant_files(
    ws: Workspace, issue_title: str, issue_body: str, *, max_files: int = 12, context_char_budget: int = 60_000,
    snippet_lines: int = 60,
) -> list[dict]:
    terms = extract_terms(f"{issue_title}\n{issue_title}\n{issue_body}")
    if not terms:
        return []
    candidates: list[tuple[float, str, list[str], str]] = []
    doc_freq: Counter[str] = Counter()
    contents: dict[str, str] = {}
    for rel in ws.iter_files():
        if PurePosixPath(rel).suffix.lower() not in TEXT_EXTS or ws.is_sensitive(rel):
            continue
        try:
            txt = ws.read_text(rel, max_bytes=MAX_FILE_BYTES)
        except (PolicyViolation, OSError):
            continue
        contents[rel] = txt
        low = txt.lower()
        for t in terms:
            if t in low:
                doc_freq[t] += 1
    n_docs = max(len(contents), 1)
    for rel, txt in contents.items():
        low, path_low = txt.lower(), rel.lower()
        score, reasons = 0.0, []
        for t, w in terms.items():
            idf = math.log(1 + n_docs / (1 + doc_freq[t]))
            if t in path_low:
                score += 3 * w * idf
                reasons.append(f"path matches '{t}'")
            c = low.count(t)
            if c:
                score += w * idf * (1 + math.log(c))
                if re.search(rf"(def|class|function|const|let|var|func|interface|type)\s+{re.escape(t)}\b", low):
                    score += 4 * w * idf
                    reasons.append(f"defines '{t}'")
                elif len(reasons) < 6:
                    reasons.append(f"mentions '{t}' x{c}")
        if score > 0:
            candidates.append((score, rel, reasons, txt))
    candidates.sort(key=lambda c: -c[0])
    top = candidates[:max_files]

    # Pull in likely test files for the top source files.
    chosen = {c[1] for c in top}
    for _score, rel, _, _ in list(top[: max_files // 2]):
        stem = PurePosixPath(rel).stem
        for other_score, other, reasons, txt in candidates[max_files:]:
            if other not in chosen and stem in PurePosixPath(other).name and "test" in other.lower():
                top.append((other_score, other, ["test companion of " + rel, *reasons], txt))
                chosen.add(other)
                break

    out, budget = [], context_char_budget
    for score, rel, reasons, txt in top:
        snippet = _best_snippet(txt, terms, snippet_lines)
        snippet = redact(snippet)
        if budget <= 0:
            snippet = ""
        elif len(snippet) > budget:
            snippet = snippet[:budget] + "\n[... budget exhausted ...]"
        budget -= len(snippet)
        out.append({
            "path": rel,
            "score": round(score, 3),
            "rationale": "; ".join(dict.fromkeys(reasons))[:400],
            "snippet": snippet,
            "provenance": "repository_file",
            "trust": "untrusted",
        })
    return out


def _best_snippet(txt: str, terms: dict[str, float], window: int) -> str:
    lines = txt.splitlines()
    if len(lines) <= window:
        return "\n".join(f"{i + 1:>5}: {line}" for i, line in enumerate(lines))
    scores = [sum(w for t, w in terms.items() if t in line.lower()) for line in lines]
    best_start, best = 0, -1.0
    running = sum(scores[:window])
    for start in range(0, len(lines) - window + 1):
        if start:
            running += scores[start + window - 1] - scores[start - 1]
        if running > best:
            best, best_start = running, start
    seg = lines[best_start: best_start + window]
    return "\n".join(f"{best_start + i + 1:>5}: {line}" for i, line in enumerate(seg))
