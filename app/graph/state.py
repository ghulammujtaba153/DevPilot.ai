from __future__ import annotations

from typing import TypedDict


class DevPilotState(TypedDict, total=False):
    # spec section 10
    task_id: str
    organization_id: str
    repository_id: str
    repository_full_name: str
    issue_number: int
    issue_title: str
    issue_body: str
    base_commit_sha: str
    branch_name: str
    repository_profile: dict
    relevant_files: list[dict]
    implementation_plan: dict
    changed_files: list[str]
    diff_summary: str
    test_results: list[dict]
    review_findings: list[dict]
    repair_attempt: int
    max_repair_attempts: int
    token_budget: dict
    time_budget_seconds: int
    policy_decisions: list[dict]
    pull_request_url: str
    status: str
    events: list[dict]
    # implementation extras
    workspace_path: str
    file_list: list[str]
    memory_context: list[dict]
    injection_signals: list[str]
    replan_attempt: int
    plan_feedback: str
    failure_context: str
    review: dict
    blocking_findings: list[dict]
    checks_passed: bool
    edit_failed: bool
    halt: dict  # {"kind": "needs_human"|"failed"|"cancelled", "reason": str}
