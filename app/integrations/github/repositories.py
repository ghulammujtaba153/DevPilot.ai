"""Git operations on the task workspace (FR-007, FR-016).

Git runs in the trusted worker against the workspace directory. Hardening:
- repository hooks never run (core.hooksPath -> empty dir), fsmonitor off, ext:: protocol off
- symlinks are checked out as plain files (core.symlinks=false)
- the installation token is passed through GIT_CONFIG_* env, never in the URL, argv or .git/config
- pushes only to refs/heads/devpilot/*; never to the default/base branch; never force
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.redaction import redact

BRANCH_PREFIX = "devpilot/"
_SAFE_REF = re.compile(r"^[A-Za-z0-9._/\-]{1,200}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_EMPTY_HOOKS = Path(tempfile.gettempdir()) / "devpilot-empty-hooks"


class GitError(Exception):
    pass


@dataclass
class DiffSummary:
    files: list[dict]  # {"path", "status", "added", "removed", "binary"}
    patch: str
    added: int
    removed: int

    @property
    def paths(self) -> list[str]:
        return [f["path"] for f in self.files]


def branch_name_for(issue_number: int, task_id) -> str:
    return f"{BRANCH_PREFIX}issue-{int(issue_number)}-task-{str(task_id)[:8]}"


class GitRepo:
    def __init__(self, path: Path, token: str | None = None, bot_name: str = "devpilot-ai[bot]",
                 bot_email: str = "devpilot-ai[bot]@users.noreply.github.com"):
        self.path = Path(path)
        self._token = token
        self.bot_name = bot_name
        self.bot_email = bot_email
        _EMPTY_HOOKS.mkdir(exist_ok=True)

    def _env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1", "GIT_CONFIG_NOSYSTEM": "1"})
        cfg = [
            ("core.hooksPath", str(_EMPTY_HOOKS)),
            ("core.fsmonitor", "false"),
            ("core.symlinks", "false"),
            ("protocol.ext.allow", "never"),
            ("submodule.recurse", "false"),
            ("advice.detachedHead", "false"),
        ]
        if self._token:
            basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode()
            cfg.append(("http.extraHeader", f"AUTHORIZATION: basic {basic}"))
        env["GIT_CONFIG_COUNT"] = str(len(cfg))
        for i, (k, v) in enumerate(cfg):
            env[f"GIT_CONFIG_KEY_{i}"] = k
            env[f"GIT_CONFIG_VALUE_{i}"] = v
        return env

    def git(self, *args: str, cwd: Path | None = None, check: bool = True, timeout: int = 300) -> str:
        proc = subprocess.run(["git", *args], cwd=cwd or self.path, env=self._env(), capture_output=True,
                              timeout=timeout, stdin=subprocess.DEVNULL)
        out = proc.stdout.decode("utf-8", errors="replace")
        if check and proc.returncode != 0:
            err = redact(proc.stderr.decode("utf-8", errors="replace"))[-2000:]
            raise GitError(f"git {args[0]} failed ({proc.returncode}): {err}")
        return out

    # ------------------------------------------------------------ checkout
    def clone_at(self, clone_url: str, base_branch: str, base_sha: str, task_branch: str) -> str:
        if not _SHA.match(base_sha or ""):
            raise GitError("base_sha must be a full 40-char commit SHA")
        for ref in (base_branch, task_branch):
            if not _SAFE_REF.match(ref) or ".." in ref:
                raise GitError(f"unsafe ref name: {ref!r}")
        if "@" in clone_url.split("//", 1)[-1].split("/", 1)[0]:
            raise GitError("credentials must not be embedded in the clone URL")
        if any(self.path.iterdir()):
            raise GitError("workspace is not empty")
        self.git("clone", "--no-tags", "--single-branch", "--branch", base_branch, "--depth", "50",
                 "--no-recurse-submodules", clone_url, ".")
        try:
            self.git("cat-file", "-e", f"{base_sha}^{{commit}}")
        except GitError:
            self.git("fetch", "--depth", "50", "origin", base_sha)
        self.git("checkout", "--detach", base_sha)
        self.git("switch", "-c", task_branch)
        head = self.head_sha()
        if head != base_sha:  # AC-05: exact recorded base commit
            raise GitError(f"checkout integrity failure: HEAD {head} != base {base_sha}")
        return head

    def head_sha(self) -> str:
        return self.git("rev-parse", "HEAD").strip()

    def current_branch(self) -> str:
        return self.git("rev-parse", "--abbrev-ref", "HEAD").strip()

    # ------------------------------------------------------------ diff
    def diff_against(self, base_sha: str, max_patch_bytes: int = 400_000) -> DiffSummary:
        self.git("add", "-A")
        numstat = self.git("diff", "--cached", "--numstat", "--no-renames", base_sha)
        status = self.git("diff", "--cached", "--name-status", "--no-renames", base_sha)
        kinds = {}
        for line in status.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                kinds[parts[-1]] = parts[0][0]
        files, added, removed = [], 0, 0
        for line in numstat.splitlines():
            a, r, p = line.split("\t", 2)
            binary = a == "-"
            ai, ri = (0, 0) if binary else (int(a), int(r))
            added, removed = added + ai, removed + ri
            files.append({"path": p, "status": {"A": "added", "D": "deleted"}.get(kinds.get(p, "M"), "modified"),
                          "added": ai, "removed": ri, "binary": binary})
        patch = self.git("diff", "--cached", "--no-renames", "--no-color", base_sha)
        if len(patch) > max_patch_bytes:
            patch = patch[:max_patch_bytes] + "\n[... diff truncated ...]\n"
        return DiffSummary(files=files, patch=patch, added=added, removed=removed)

    def reset_to(self, base_sha: str) -> None:
        self.git("reset", "--hard", base_sha)
        self.git("clean", "-fdx")

    # ------------------------------------------------------------ publish
    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("-c", f"user.name={self.bot_name}", "-c", f"user.email={self.bot_email}",
                 "commit", "--no-verify", "--no-gpg-sign", "-m", message)
        return self.head_sha()

    def push_task_branch(self, branch: str, protected_branches: set[str]) -> None:
        if not branch.startswith(BRANCH_PREFIX) or not _SAFE_REF.match(branch) or ".." in branch:
            raise GitError(f"refusing to push non-DevPilot branch {branch!r}")
        if branch in protected_branches:
            raise GitError("refusing to push to a protected/default branch")
        self.git("push", "--no-verify", "origin", f"HEAD:refs/heads/{branch}")
