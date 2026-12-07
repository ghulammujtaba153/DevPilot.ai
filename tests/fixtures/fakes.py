"""Test doubles: local git origin as 'GitHub', and scripted model outputs for the sample repo."""

from __future__ import annotations

import subprocess

from app.integrations.github.port import RepoHandle

FIX_SEARCH = "    return bool(EMAIL_RE.match(value.strip()))"
FIX_REPLACE = ("    if not isinstance(value, str):\n        return False\n"
               "    return bool(EMAIL_RE.match(value.strip()))")
NEW_TEST = '''from sample_api.auth import login
from sample_api.validators import is_valid_email


def test_none_email_is_invalid():
    assert is_valid_email(None) is False


def test_login_with_none_email_returns_400():
    assert login(None, "pw")["status"] == 400
'''


class LocalRepoAccess:
    def __init__(self, clone_url: str, branch: str = "main"):
        self.clone_url = clone_url
        self.branch = branch
        self.pulls: list[dict] = []
        self.closed = 0
        self.access_ok = True

    def open(self, *, installation_id, github_repo_id, full_name, base_branch) -> RepoHandle:
        sha = subprocess.run(["git", "ls-remote", self.clone_url, f"refs/heads/{self.branch}"], capture_output=True,
                             text=True, check=True).stdout.split()[0]
        return RepoHandle(full_name=full_name, clone_url=self.clone_url, base_branch=self.branch, base_sha=sha,
                          token=None, protected_branches={self.branch})

    def find_open_pull(self, handle, branch):
        return next((p for p in self.pulls if p["head"]["ref"] == branch), None)

    def create_pull_request(self, handle, *, title, body, head, base):
        n = len(self.pulls) + 1
        pr = {"number": n, "html_url": f"https://github.com/{handle.full_name}/pull/{n}", "title": title,
              "body": body, "head": {"ref": head}, "base": base, "merged": False}
        self.pulls.append(pr)
        return pr

    def recheck_access(self, handle) -> bool:
        return self.access_ok

    def close(self, handle) -> None:
        self.closed += 1


def eligible():
    return {"eligible": True, "category": "bug_fix", "reason": "Small, well-scoped validation bug."}


def plan(extra_modify=(), extra_create=()):
    return {
        "status": "ok", "reason": "",
        "summary": "Make is_valid_email return False for non-string input so login returns 400 instead of crashing.",
        "steps": [
            {"step": 1, "action": "Guard non-string input in is_valid_email",
             "target_paths": ["src/sample_api/validators.py"], "validation": "None returns False"},
            {"step": 2, "action": "Add regression tests", "target_paths": ["tests/test_none_email.py"],
             "validation": "pytest passes"},
        ],
        "files_to_modify": ["src/sample_api/validators.py", *extra_modify],
        "files_to_create": ["tests/test_none_email.py", *extra_create],
        "assumptions": ["Existing error format for login is preserved"],
        "risks": ["Callers relying on AttributeError (unlikely)"],
        "recommended_tests": ["tests/test_none_email.py"],
        "test_plan": "Run pytest",
    }


def good_edits():
    return {"status": "ok", "reason": "", "summary": "Guard None and add tests", "edits": [
        {"path": "src/sample_api/validators.py", "operation": "replace_block", "search": FIX_SEARCH,
         "replace": FIX_REPLACE},
        {"path": "tests/test_none_email.py", "operation": "create", "search": "", "replace": NEW_TEST},
    ]}


def test_only_edits():
    """Adds the regression test but not the fix -> tests fail."""
    return {"status": "ok", "reason": "", "summary": "Add tests", "edits": [
        {"path": "tests/test_none_email.py", "operation": "create", "search": "", "replace": NEW_TEST}]}


def fix_only_edits():
    return {"status": "ok", "reason": "", "summary": "Guard None", "edits": [
        {"path": "src/sample_api/validators.py", "operation": "replace_block", "search": FIX_SEARCH,
         "replace": FIX_REPLACE}]}


def approve():
    return {"verdict": "approve", "issue_addressed": True, "summary": "Correct and minimal.", "findings": [
        {"severity": "minor", "category": "tests", "path": "tests/test_none_email.py", "line_start": 1,
         "line_end": 1, "message": "Consider testing non-string types like int.", "suggestion": ""}]}


def reject():
    return {"verdict": "request_changes", "issue_addressed": True, "summary": "Security issue.", "findings": [
        {"severity": "blocking", "category": "security", "path": "src/sample_api/validators.py", "line_start": 7,
         "line_end": 9, "message": "Blocking concern.", "suggestion": "Fix it."}]}
