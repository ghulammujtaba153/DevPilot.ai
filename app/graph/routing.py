"""Conditional routing. Every route first checks for a halt (explicit termination)."""

from __future__ import annotations

from app.graph.state import DevPilotState


def _halted(state: DevPilotState) -> bool:
    return bool(state.get("halt"))


def after_simple(next_node: str):
    def route(state: DevPilotState) -> str:
        return "stop" if _halted(state) else next_node

    route.__name__ = f"route_to_{next_node}"
    return route


def after_plan_check(state: DevPilotState) -> str:
    if _halted(state):
        return "stop"
    return "planning" if state.get("plan_feedback") else "implementation"


def after_implementation(state: DevPilotState) -> str:
    if _halted(state):
        return "stop"
    return "repair_budget_check" if state.get("edit_failed") else "test_execution"


def after_tests(state: DevPilotState) -> str:
    if _halted(state):
        return "stop"
    return "independent_review" if state.get("checks_passed") else "repair_budget_check"


def after_review(state: DevPilotState) -> str:
    if _halted(state):
        return "stop"
    return "repair_budget_check" if state.get("blocking_findings") else "publication_policy_check"


def after_repair(state: DevPilotState) -> str:
    if _halted(state):
        return "stop"
    # A repair whose edits were rejected goes back through the budget check, otherwise re-test.
    return "repair_budget_check" if state.get("edit_failed") else "test_execution"
