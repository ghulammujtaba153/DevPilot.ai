"""Secret detection and redaction.

Used before logging, before persisting, before sending context to model
providers, and before PR publication (spec 24.6).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REDACTED = "[REDACTED]"

# (name, pattern). Patterns are intentionally conservative on false negatives.
SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)")),
    ("github_token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("aws_access_key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("openai_key", re.compile(r"\bsk-(proj-)?[A-Za-z0-9_\-]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")),
    ("connection_string", re.compile(r"\b[a-z][a-z0-9+]*://[^\s:/@]+:[^\s@/]+@[^\s]+", re.I)),
    ("bearer", re.compile(r"(?i)\b(authorization\s*[:=]\s*)(bearer|token)\s+[A-Za-z0-9_\-\.=]{12,}")),
    (
        "generic_assignment",
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|ACCESS_TOKEN|AUTH_TOKEN|PRIVATE_KEY))"
            r"\s*[:=]\s*['\"]?([^\s'\"]{8,})"
        ),
    ),
]


@dataclass(frozen=True)
class SecretFinding:
    kind: str
    start: int
    end: int


def find_secrets(text: str) -> list[SecretFinding]:
    if not text:
        return []
    out: list[SecretFinding] = []
    for name, pat in SECRET_PATTERNS:
        for m in pat.finditer(text):
            out.append(SecretFinding(name, m.start(), m.end()))
    return out


def contains_secret(text: str) -> bool:
    return bool(find_secrets(text))


def redact(text: str) -> str:
    """Return text with every detected secret replaced. Never returns the secret."""
    if not text:
        return text
    for name, pat in SECRET_PATTERNS:
        if name == "generic_assignment":
            text = pat.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
        elif name == "bearer":
            text = pat.sub(lambda m: f"{m.group(1)}{m.group(2)} {REDACTED}", text)
        else:
            text = pat.sub(REDACTED, text)
    return text


def redact_obj(obj):
    """Recursively redact strings in dicts/lists; drop values of secret-looking keys."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and re.search(r"(?i)(token|secret|password|private_key|authorization|api_key)", k):
                out[k] = REDACTED
            else:
                out[k] = redact_obj(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    return obj
