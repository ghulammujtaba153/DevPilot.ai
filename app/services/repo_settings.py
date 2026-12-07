"""Per-repository settings editable from the dashboard (stored, validated, in repositories.config).

Settings can only make DevPilot stricter than the platform defaults: protected paths are added to the
platform list (never removed), and custom commands must pass the same sandbox allowlist as detected ones.
"""

from __future__ import annotations

import re
import shlex
from typing import Any

from app.config import Settings
from app.db.models import Repository
from app.sandbox.policies import PolicyViolation, check_command

DEFAULT_REVIEW_LABEL = "devpilot-review"
COMMAND_KINDS = ("test", "lint", "typecheck")
_LABEL = re.compile(r"^[\w][\w .:/+\-]{0,49}$")
MAX_PROTECTED = 50


class SettingsError(ValueError):
    pass


def _cfg(repo: Repository) -> dict:
    return dict(repo.config or {})


def trigger_label(repo: Repository, settings: Settings) -> str:
    return _cfg(repo).get("trigger_label") or settings.github_trigger_label


def review_label(repo: Repository) -> str:
    return _cfg(repo).get("review_label") or DEFAULT_REVIEW_LABEL


def pr_reviews_enabled(repo: Repository) -> bool:
    return bool(_cfg(repo).get("pr_reviews", True))


def extra_protected(repo: Repository) -> list[str]:
    return list(_cfg(repo).get("protected_paths") or [])


def view(repo: Repository, settings: Settings) -> dict[str, Any]:
    cfg = _cfg(repo)
    cmds = cfg.get("commands") or {}
    return {
        "enabled": repo.enabled,
        "trigger_label": trigger_label(repo, settings),
        "default_trigger_label": settings.github_trigger_label,
        "review_label": review_label(repo),
        "pr_reviews_enabled": pr_reviews_enabled(repo),
        "commands": {k: shlex.join(cmds[k]) if isinstance(cmds.get(k), list) else None for k in COMMAND_KINDS},
        "protected_paths": extra_protected(repo),
        "platform_protected_paths": list(settings.protected_paths),
    }


def _label(value: str, what: str) -> str:
    value = value.strip()
    if not _LABEL.match(value):
        raise SettingsError(f"{what} must be 1-50 characters (letters, digits, spaces, . : / + - _)")
    return value


def _command(kind: str, value: str) -> list[str]:
    try:
        argv = shlex.split(value)
    except ValueError as e:
        raise SettingsError(f"{kind} command: {e}") from None
    if len(value) > 300 or len(argv) > 30:
        raise SettingsError(f"{kind} command is too long")
    try:
        check_command(argv)
    except PolicyViolation as e:
        raise SettingsError(f"{kind} command is not allowed in the sandbox: {e}") from None
    return argv


def _path(value: str) -> str:
    p = value.strip().replace("\\", "/")
    if not p or p.startswith("/") or re.match(r"^[A-Za-z]:", p) or ".." in p.split("/") or len(p) > 200:
        raise SettingsError(f"protected path {value!r} must be a relative path inside the repository")
    return p


def update(repo: Repository, settings: Settings, data: dict[str, Any]) -> None:
    """Apply a partial update. Unknown keys are rejected by the API model; values are validated here."""
    cfg = _cfg(repo)
    if "enabled" in data and data["enabled"] is not None:
        repo.enabled = bool(data["enabled"])
    if "trigger_label" in data:
        v = data["trigger_label"]
        if v is None or v.strip() == "" or v.strip().lower() == settings.github_trigger_label.lower():
            cfg.pop("trigger_label", None)
        else:
            cfg["trigger_label"] = _label(v, "trigger label")
    if "review_label" in data:
        v = data["review_label"]
        if v is None or v.strip() == "" or v.strip().lower() == DEFAULT_REVIEW_LABEL:
            cfg.pop("review_label", None)
        else:
            cfg["review_label"] = _label(v, "review label")
    trig = cfg.get("trigger_label") or settings.github_trigger_label
    if trig.lower() == (cfg.get("review_label") or DEFAULT_REVIEW_LABEL).lower():
        raise SettingsError("the trigger label and the review label must be different")
    if "pr_reviews_enabled" in data and data["pr_reviews_enabled"] is not None:
        cfg["pr_reviews"] = bool(data["pr_reviews_enabled"])
    if "commands" in data and data["commands"] is not None:
        cmds = dict(cfg.get("commands") or {})
        for kind, value in data["commands"].items():
            if kind not in COMMAND_KINDS:
                raise SettingsError(f"unknown command kind {kind!r}")
            if value is None or value.strip() == "":
                cmds.pop(kind, None)  # back to auto-detection
            else:
                cmds[kind] = _command(kind, value)
        cfg["commands"] = cmds
    if "protected_paths" in data and data["protected_paths"] is not None:
        paths = sorted({_path(p) for p in data["protected_paths"] if p and p.strip()})
        if len(paths) > MAX_PROTECTED:
            raise SettingsError(f"at most {MAX_PROTECTED} protected paths")
        cfg["protected_paths"] = paths
    repo.config = cfg
