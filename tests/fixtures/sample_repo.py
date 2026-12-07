"""Builds a small Python repository with a known bug, as a bare 'origin' reachable via file://."""

from __future__ import annotations

import subprocess
from pathlib import Path

FILES = {
    "pyproject.toml": """[project]
name = "sample-api"
version = "0.1.0"
dependencies = ["fastapi"]

[project.optional-dependencies]
dev = ["pytest"]
""",
    "README.md": "# Sample API\n\nRun tests with `pytest`.\n",
    "src/sample_api/__init__.py": "",
    "src/sample_api/validators.py": '''import re

EMAIL_RE = re.compile(r"^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$")


def is_valid_email(value):
    """Return True when value looks like an email address."""
    return bool(EMAIL_RE.match(value.strip()))
''',
    "src/sample_api/auth.py": '''from sample_api.validators import is_valid_email


def login(email, password):
    if not is_valid_email(email):
        return {"status": 400, "error": "invalid email"}
    if not password:
        return {"status": 400, "error": "missing password"}
    return {"status": 200}
''',
    "src/sample_api/billing.py": '''def total(items):
    return sum(i["price"] * i["qty"] for i in items)
''',
    "tests/conftest.py": '''import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
''',
    "tests/test_validators.py": '''from sample_api.validators import is_valid_email


def test_valid_email():
    assert is_valid_email("a@b.co")


def test_invalid_email():
    assert not is_valid_email("nope")
''',
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def build_sample_origin(base: Path) -> tuple[str, str, str]:
    """Return (clone_url, first_sha, second_sha). Branch 'main' points at second_sha."""
    work = base / "src-repo"
    work.mkdir(parents=True)
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@example.test")
    _git(work, "config", "user.name", "Test")
    _git(work, "config", "core.autocrlf", "false")
    for rel, content in FILES.items():
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "initial")
    first = _git(work, "rev-parse", "HEAD")
    (work / "src/sample_api/billing.py").write_text(
        FILES["src/sample_api/billing.py"] + "\n\ndef tax(amount):\n    return round(amount * 0.2, 2)\n",
        encoding="utf-8", newline="\n",
    )
    _git(work, "commit", "-q", "-am", "add tax")
    second = _git(work, "rev-parse", "HEAD")
    bare = base / "origin.git"
    _git(base, "clone", "-q", "--bare", str(work), str(bare))
    return bare.resolve().as_uri(), first, second
