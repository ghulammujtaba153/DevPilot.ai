"""T02/T03/T06/T08: config, redaction/logging, signature verification, state machine."""

from __future__ import annotations

import json
import logging

import pytest

from app.core.logging import JsonFormatter, bind_context, reset_context
from app.core.redaction import contains_secret, redact, redact_obj
from app.core.security import compute_github_signature, verify_github_signature
from app.db.models import Task
from app.services.task_lifecycle import InvalidTransition, TaskStatus, can_transition, transition

# ------------------------------------------------------------ signature (FR-002, AC-02)


def test_valid_signature_accepted():
    body = b'{"a":1}'
    assert verify_github_signature("s3cret", body, compute_github_signature("s3cret", body))


@pytest.mark.parametrize("header", [None, "", "sha1=abc", "sha256=deadbeef", "sha256="])
def test_invalid_or_missing_signature_rejected(header):
    assert not verify_github_signature("s3cret", b'{"a":1}', header)


def test_signature_bound_to_raw_bytes():
    sig = compute_github_signature("s3cret", b'{"a": 1}')
    assert not verify_github_signature("s3cret", b'{"a":1}', sig)  # re-serialized body must fail


def test_empty_secret_never_verifies():
    assert not verify_github_signature("", b"x", compute_github_signature("", b"x"))


# ------------------------------------------------------------ redaction


@pytest.mark.parametrize(
    "secret",
    [
        "ghp_" + "a" * 36,
        "AKIAABCDEFGHIJKLMNOP",
        "sk-ant-" + "x" * 30,
        "postgresql://user:hunter2pass@db.neon.tech/app",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----",
        "API_KEY=abcd1234efgh5678",
    ],
)
def test_redaction_removes_secrets(secret):
    text = f"before {secret} after"
    assert contains_secret(text)
    out = redact(text)
    assert "[REDACTED]" in out
    for fragment in ("hunter2pass", "a" * 36, "ABCDEFGHIJKLMNOP", "x" * 30, "MIIabc", "abcd1234efgh5678"):
        assert fragment not in out


def test_redact_obj_drops_secret_keys():
    out = redact_obj({"token": "abc", "nested": [{"password": "p"}], "ok": "fine"})
    assert out == {"token": "[REDACTED]", "nested": [{"password": "[REDACTED]"}], "ok": "fine"}


def test_json_logs_include_context_and_redact():
    rec = logging.LogRecord("t", logging.INFO, __file__, 1, "token ghp_" + "b" * 36, None, None)
    tok = bind_context(task_id="t-1", correlation_id="c-1")
    try:
        line = json.loads(JsonFormatter().format(rec))
    finally:
        reset_context(tok)
    assert line["task_id"] == "t-1" and line["correlation_id"] == "c-1"
    assert "b" * 36 not in line["msg"]


# ------------------------------------------------------------ state machine (section 18)


def test_cannot_jump_from_queued_to_completed():
    assert not can_transition(TaskStatus.QUEUED, TaskStatus.COMPLETED)
    assert not can_transition(TaskStatus.QUEUED, TaskStatus.PR_CREATED)


def test_happy_path_transitions_allowed():
    path = ["queued", "running", "analyzing", "planning", "implementing", "testing", "reviewing", "pr_created",
            "completed"]
    for a, b in zip(path, path[1:], strict=False):
        assert can_transition(a, b), (a, b)


def test_pr_created_requires_evidence(session, tenant_a):
    task = Task(
        organization_id=tenant_a["org"].id, repository_id=tenant_a["repo"].id, github_delivery_id="d-1",
        issue_number=1, status=TaskStatus.REVIEWING,
    )
    session.add(task)
    session.flush()
    with pytest.raises(InvalidTransition):
        transition(session, task, TaskStatus.PR_CREATED)
    task.pr_url, task.head_sha = "https://github.com/acme/backend-api/pull/1", "a" * 40
    transition(session, task, TaskStatus.PR_CREATED)
    assert task.status == TaskStatus.PR_CREATED


def test_completed_is_terminal():
    for s in ["queued", "running", "failed", "cancelled"]:
        assert not can_transition(TaskStatus.COMPLETED, s)
