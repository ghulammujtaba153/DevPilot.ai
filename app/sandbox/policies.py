"""Workspace filesystem boundary and command policy (FR-011, 13, 24.5).

Every file read/write the agents perform goes through `Workspace`. Every command goes
through `check_command`. These are deterministic controls; the model cannot alter them.
"""

from __future__ import annotations

import fnmatch
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


class PolicyViolation(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


MAX_READ_BYTES = 512_000
MAX_WRITE_BYTES = 512_000
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".tox", ".mypy_cache",
             ".pytest_cache", ".ruff_cache", "target", ".next", "coverage", ".idea", ".vscode"}
SENSITIVE_PATTERNS = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", ".npmrc",
                      ".pypirc", ".netrc", "credentials*", "*.keystore", ".aws/*", ".ssh/*"]


def _matches_any(rel: str, patterns: list[str]) -> bool:
    name = PurePosixPath(rel).name
    for p in patterns:
        if p.endswith("/"):
            if rel.startswith(p) or f"/{p}" in f"/{rel}":
                return True
        elif fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p):
            return True
    return False


@dataclass
class Workspace:
    root: Path
    protected_paths: list[str]

    def __post_init__(self):
        self.root = Path(os.path.realpath(self.root))

    # ---------------------------------------------------------------- paths
    def normalize(self, rel: str) -> str:
        if not isinstance(rel, str) or not rel or "\x00" in rel:
            raise PolicyViolation("invalid_path", "empty or invalid path")
        rel = rel.replace("\\", "/")
        if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
            raise PolicyViolation("absolute_path", f"absolute paths are not allowed: {rel!r}")
        parts = [p for p in rel.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            raise PolicyViolation("path_traversal", f"path traversal is not allowed: {rel!r}")
        if not parts:
            raise PolicyViolation("invalid_path", "path resolves to workspace root")
        return "/".join(parts)

    def resolve(self, rel: str, *, must_exist: bool = False) -> Path:
        """Canonicalize and ensure the path (and every symlink on it) stays inside the workspace."""
        norm = self.normalize(rel)
        candidate = self.root.joinpath(*norm.split("/"))
        real = Path(os.path.realpath(candidate))
        if real != self.root and self.root not in real.parents:
            raise PolicyViolation("symlink_escape", f"path escapes workspace: {rel!r}")
        # Refuse any symlink component, even an internal one, to keep reasoning simple.
        cur = self.root
        for part in norm.split("/"):
            cur = cur / part
            if cur.is_symlink():
                raise PolicyViolation("symlink", f"symlinks are not followed: {rel!r}")
        if must_exist and not real.exists():
            raise PolicyViolation("not_found", f"no such file: {rel!r}")
        if real.exists():
            mode = real.lstat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise PolicyViolation("special_file", f"special files are not allowed: {rel!r}")
        return real

    def relpath(self, p: Path) -> str:
        return p.resolve().relative_to(self.root).as_posix()

    def is_protected(self, rel: str) -> bool:
        return _matches_any(self.normalize(rel), self.protected_paths)

    def is_sensitive(self, rel: str) -> bool:
        return _matches_any(self.normalize(rel), SENSITIVE_PATTERNS)

    # ---------------------------------------------------------------- io
    def read_text(self, rel: str, max_bytes: int = MAX_READ_BYTES) -> str:
        if self.is_sensitive(rel):
            raise PolicyViolation("sensitive_path", f"reading sensitive files is not allowed: {rel!r}")
        p = self.resolve(rel, must_exist=True)
        if not p.is_file():
            raise PolicyViolation("not_a_file", rel)
        with open(p, "rb") as f:
            data = f.read(max_bytes + 1)
        if b"\x00" in data[:8192]:
            raise PolicyViolation("binary_file", f"binary files are not readable as text: {rel!r}")
        text = data[:max_bytes].decode("utf-8", errors="replace")
        return text + ("\n[... truncated ...]" if len(data) > max_bytes else "")

    def write_text(self, rel: str, content: str) -> None:
        norm = self.normalize(rel)
        if self.is_protected(norm):
            raise PolicyViolation("protected_path", f"writes to protected path are denied: {rel!r}")
        if self.is_sensitive(norm):
            raise PolicyViolation("sensitive_path", f"writes to sensitive path are denied: {rel!r}")
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise PolicyViolation("file_too_large", f"{rel!r} exceeds {MAX_WRITE_BYTES} bytes")
        p = self.resolve(norm)
        # Validate each parent dir we may create stays inside (resolve already checked the leaf).
        p.parent.mkdir(parents=True, exist_ok=True)
        self.resolve(norm)  # re-check after mkdir
        tmp = p.with_name(p.name + ".devpilot.tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, p)

    def delete(self, rel: str) -> None:
        norm = self.normalize(rel)
        if self.is_protected(norm):
            raise PolicyViolation("protected_path", f"deleting protected path is denied: {rel!r}")
        p = self.resolve(norm, must_exist=True)
        if not p.is_file():
            raise PolicyViolation("not_a_file", rel)
        p.unlink()

    def iter_files(self, max_files: int = 20_000):
        """Yield workspace-relative POSIX paths of regular files, skipping vendored/build dirs."""
        count = 0
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames if d not in SKIP_DIRS and not os.path.islink(os.path.join(dirpath, d))
            )
            for fn in sorted(filenames):
                full = os.path.join(dirpath, fn)
                if os.path.islink(full):
                    continue
                try:
                    if not stat.S_ISREG(os.lstat(full).st_mode):
                        continue
                except OSError:
                    continue
                yield Path(full).relative_to(self.root).as_posix()
                count += 1
                if count >= max_files:
                    return


# ---------------------------------------------------------------- commands
ALLOWED_EXECUTABLES = {
    "python", "python3", "pytest", "ruff", "mypy", "flake8", "black", "pyright",
    "npm", "npx", "pnpm", "yarn", "node", "jest", "vitest", "tsc", "eslint", "prettier",
    "go", "cargo", "mvn", "gradle", "dotnet", "make",
}
DENIED_ARG_PATTERNS = [
    re.compile(r"(?i)\b(curl|wget|nc|ncat|netcat|ssh|scp|rsync|telnet|ftp)\b"),
    re.compile(r"(?i)169\.254\.169\.254|metadata\.google|/var/run/docker\.sock"),
    re.compile(r"[;&|`$<>]"),  # no shell metacharacters - argv only, never a shell
]
ALLOWED_SUBCOMMANDS = {
    "npm": {"test", "run", "ci", "install", "exec"},
    "pnpm": {"test", "run", "install", "exec"},
    "yarn": {"test", "run", "install"},
    "go": {"test", "vet", "build"},
    "cargo": {"test", "check", "clippy", "build"},
    "python": {"-m"},
    "python3": {"-m"},
    "dotnet": {"test", "build"},
}
PYTHON_MODULES = {"pytest", "mypy", "ruff", "unittest", "flake8", "black", "pyright", "compileall"}


def check_command(argv: list[str]) -> None:
    if not argv or not all(isinstance(a, str) for a in argv):
        raise PolicyViolation("invalid_command", "command must be a non-empty argv list")
    exe = PurePosixPath(argv[0].replace("\\", "/")).name
    if exe.endswith(".exe"):
        exe = exe[:-4]
    if exe not in ALLOWED_EXECUTABLES:
        raise PolicyViolation("command_not_allowed", f"executable not allowlisted: {exe!r}")
    for a in argv:
        for pat in DENIED_ARG_PATTERNS:
            if pat.search(a):
                raise PolicyViolation("command_arg_denied", f"argument not allowed: {a!r}")
    subs = ALLOWED_SUBCOMMANDS.get(exe)
    if subs is not None:
        if len(argv) < 2 or argv[1] not in subs:
            raise PolicyViolation("subcommand_not_allowed", f"{exe} {argv[1] if len(argv) > 1 else ''}".strip())
        if exe.startswith("python") and (len(argv) < 3 or argv[2] not in PYTHON_MODULES):
            raise PolicyViolation("module_not_allowed", f"python -m {argv[2] if len(argv) > 2 else ''}")
    if exe == "python" or exe == "python3":
        if any(a == "-c" for a in argv):
            raise PolicyViolation("inline_code_denied", "python -c is not allowed")
