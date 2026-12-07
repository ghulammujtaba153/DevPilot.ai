"""Typed agent output contracts (spec 9: agents return structured results, not prose)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class EligibilityDecision(BaseModel):
    eligible: bool
    category: Literal["bug_fix", "regression_test", "small_enhancement", "refactoring", "large_redesign",
                      "unsafe", "unclear", "other"]
    reason: str = Field(max_length=1000)


class PlanStep(BaseModel):
    step: int
    action: str = Field(max_length=1000)
    target_paths: list[str]
    validation: str = Field(max_length=1000)


class ImplementationPlan(BaseModel):
    status: Literal["ok", "out_of_scope", "unsafe", "needs_clarification"]
    reason: str = Field(description="Why the status is not 'ok'; empty when ok", max_length=2000)
    summary: str = Field(max_length=2000)
    steps: list[PlanStep]
    files_to_modify: list[str]
    files_to_create: list[str]
    assumptions: list[str]
    risks: list[str]
    recommended_tests: list[str]
    test_plan: str = Field(max_length=2000)


class FileEdit(BaseModel):
    path: str
    operation: Literal["replace_block", "create", "overwrite", "delete"]
    search: str = Field(description="replace_block only: exact existing text to replace (must occur once); "
                                    "empty for other operations")
    replace: str = Field(description="replace_block: new text; create/overwrite: full file content; "
                                     "delete: empty")


class EditSet(BaseModel):
    status: Literal["ok", "cannot_complete"]
    reason: str = Field(max_length=2000)
    summary: str = Field(max_length=2000)
    edits: list[FileEdit]


class ReviewFinding(BaseModel):
    severity: Literal["blocking", "major", "minor", "info"]
    category: Literal["correctness", "regression", "security", "scope", "tests", "maintainability",
                      "secret_exposure"]
    path: str
    line_start: int
    line_end: int
    message: str = Field(max_length=2000)
    suggestion: str = Field(max_length=2000)


class ReviewReport(BaseModel):
    verdict: Literal["approve", "request_changes"]
    issue_addressed: bool
    summary: str = Field(max_length=2000)
    findings: list[ReviewFinding]
