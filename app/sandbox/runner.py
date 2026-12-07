"""Command runners. `DockerRunner` is the isolated runner; `LocalRunner` is for development only."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from app.config import Settings
from app.core.redaction import redact
from app.sandbox.policies import check_command


@dataclass
class CommandResult:
    command: list[str]
    exit_code: int | None
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool = False
    truncated: bool = False
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and self.error is None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["passed"] = self.passed
        return d


class Runner(Protocol):
    isolated: bool

    def run(self, argv: list[str], workspace: Path, timeout: int) -> CommandResult: ...


def _truncate(data: bytes, limit: int) -> tuple[str, bool]:
    text = data.decode("utf-8", errors="replace")
    if len(text) <= limit:
        return text, False
    half = limit // 2
    return text[:half] + "\n[... output truncated ...]\n" + text[-half:], True


def _minimal_env(workspace: Path) -> dict:
    """No provider keys, GitHub keys, DB URLs or cloud credentials ever enter the sandbox."""
    keep = {"PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP", "LANG"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update({"HOME": str(workspace), "CI": "true", "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1",
                "PIP_NO_INPUT": "1", "npm_config_audit": "false", "npm_config_fund": "false"})
    if sys.platform == "win32":
        env["USERPROFILE"] = str(workspace)
    return env


class LocalRunner:
    """Runs commands as a subprocess with a scrubbed env. NOT an isolation boundary."""

    isolated = False

    def __init__(self, settings: Settings):
        self.settings = settings
        if settings.environment == "production":
            raise RuntimeError("LocalRunner is not permitted in production; use the docker sandbox")

    def run(self, argv: list[str], workspace: Path, timeout: int) -> CommandResult:
        check_command(argv)
        if argv[0] in ("python", "python3"):
            exe = sys.executable  # dev runner: use the worker's interpreter
        else:
            exe = shutil.which(argv[0], path=_minimal_env(workspace).get("PATH"))
        if exe is None:
            return CommandResult(argv, None, "", "", 0.0, error=f"executable not found: {argv[0]}")
        start = time.monotonic()
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen([exe, *argv[1:]], cwd=workspace, env=_minimal_env(workspace),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    **kwargs)
            try:
                out, err = proc.communicate(timeout=timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                out, err = proc.communicate()
                timed_out = True
        except OSError as e:
            return CommandResult(argv, None, "", "", time.monotonic() - start, error=str(e))
        limit = self.settings.sandbox_output_limit_bytes
        so, t1 = _truncate(out, limit)
        se, t2 = _truncate(err, limit)
        return CommandResult(argv, None if timed_out else proc.returncode, redact(so), redact(se),
                             round(time.monotonic() - start, 3), timed_out, t1 or t2)


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        proc.kill()


class DockerRunner:
    """Per-command disposable container: no network, non-root, read-only rootfs, dropped caps, limits."""

    isolated = True

    def __init__(self, settings: Settings, docker_bin: str = "docker"):
        self.settings = settings
        self.docker = docker_bin

    def build_argv(self, argv: list[str], workspace: Path, name: str) -> list[str]:
        s = self.settings
        return [
            self.docker, "run", "--rm", "--name", name,
            "--network", s.sandbox_network,
            "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=512m",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--pids-limit", str(s.sandbox_pids_limit),
            "--memory", s.sandbox_memory,
            "--memory-swap", s.sandbox_memory,
            "--cpus", str(s.sandbox_cpus),
            "--ulimit", "fsize=268435456",
            "--user", "1000:1000",
            "--env", "HOME=/workspace", "--env", "CI=true",
            "-v", f"{workspace}:/workspace:rw",
            "-w", "/workspace",
            s.sandbox_image,
            *argv,
        ]

    def run(self, argv: list[str], workspace: Path, timeout: int) -> CommandResult:
        import uuid

        check_command(argv)
        name = f"devpilot-{uuid.uuid4().hex[:12]}"
        start = time.monotonic()
        try:
            proc = subprocess.run(self.build_argv(argv, workspace, name), capture_output=True,
                                  timeout=timeout, env={"PATH": os.environ.get("PATH", "")})
            timed_out = False
            rc, out, err = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as e:
            subprocess.run([self.docker, "kill", name], capture_output=True)
            timed_out, rc, out, err = True, None, e.stdout or b"", e.stderr or b""
        except FileNotFoundError:
            return CommandResult(argv, None, "", "", 0.0, error="docker is not available")
        limit = self.settings.sandbox_output_limit_bytes
        so, t1 = _truncate(out, limit)
        se, t2 = _truncate(err, limit)
        return CommandResult(argv, rc, redact(so), redact(se), round(time.monotonic() - start, 3), timed_out, t1 or t2)


def make_runner(settings: Settings) -> Runner:
    return DockerRunner(settings) if settings.sandbox_backend == "docker" else LocalRunner(settings)
