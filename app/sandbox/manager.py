"""Sandbox lifecycle: one disposable workspace per task, destroyed after completion."""

from __future__ import annotations

import os
import shutil
import stat
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings
from app.sandbox.policies import Workspace
from app.sandbox.runner import CommandResult, Runner, make_runner


@dataclass
class Sandbox:
    task_id: uuid.UUID
    workspace: Workspace
    runner: Runner
    settings: Settings
    execution_seconds: float = 0.0
    commands: list[CommandResult] = field(default_factory=list)
    destroyed: bool = False

    @property
    def path(self) -> Path:
        return self.workspace.root

    def run(self, argv: list[str], timeout: int | None = None) -> CommandResult:
        if self.destroyed:
            raise RuntimeError("sandbox already destroyed")
        res = self.runner.run(argv, self.path, timeout or self.settings.sandbox_command_timeout_seconds)
        self.execution_seconds += res.duration_seconds
        self.commands.append(res)
        return res


def _on_rm_error(func, path, _exc):
    os.chmod(path, stat.S_IWRITE)
    func(path)


class SandboxManager:
    def __init__(self, settings: Settings, runner: Runner | None = None):
        self.settings = settings
        self.runner = runner or make_runner(settings)
        self.base = Path(settings.workspace_root).resolve()

    def create(self, task_id: uuid.UUID) -> Sandbox:
        self.base.mkdir(parents=True, exist_ok=True)
        root = self.base / f"task-{task_id}-{int(time.time())}"
        root.mkdir(parents=False, exist_ok=False)
        ws = Workspace(root=root, protected_paths=list(self.settings.protected_paths))
        return Sandbox(task_id=task_id, workspace=ws, runner=self.runner, settings=self.settings)

    def attach(self, task_id: uuid.UUID, path: str | Path) -> Sandbox:
        """Re-attach to an existing workspace (resume after restart). Must live under workspace_root."""
        p = Path(path).resolve()
        if self.base not in p.parents:
            raise ValueError("workspace is outside the configured workspace root")
        ws = Workspace(root=p, protected_paths=list(self.settings.protected_paths))
        return Sandbox(task_id=task_id, workspace=ws, runner=self.runner, settings=self.settings)

    def destroy(self, sandbox: Sandbox) -> None:
        if sandbox.destroyed:
            return
        root = sandbox.path
        if self.base in root.parents:  # never delete outside the workspace root
            shutil.rmtree(root, onerror=_on_rm_error) if root.exists() else None
        sandbox.destroyed = True
