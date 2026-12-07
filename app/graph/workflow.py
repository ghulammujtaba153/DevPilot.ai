"""LangGraph workflow (spec 10).

START -> eligibility_check -> repository_analysis -> memory_retrieval -> planning -> plan_policy_check
      -> implementation -> test_execution -> independent_review -> publication_policy_check
      -> create_branch_commit_pr -> memory_candidate_extraction -> finalize -> END
Failures -> repair_budget_check -> repair -> test_execution (bounded); any halt -> stop -> END
"""

from __future__ import annotations

from contextlib import contextmanager

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.config import Settings
from app.core.logging import get_logger
from app.graph import routing
from app.graph.nodes import core as n
from app.graph.runtime import TaskBudgetExceeded, TaskCancelled, TaskRuntime
from app.graph.state import DevPilotState
from app.integrations.github.repositories import GitError
from app.providers.base import ModelRefusal, ProviderError
from app.providers.gateway import BudgetExceeded
from app.sandbox.policies import PolicyViolation
from app.services.audit import security_event

log = get_logger("devpilot.workflow")


def _wrap(name: str, fn, rt: TaskRuntime):
    def node(state: DevPilotState) -> dict:
        if state.get("halt"):
            return {}
        try:
            with rt.node(name, {"repair_attempt": state.get("repair_attempt", 0)}) as out:
                return fn(state, rt, out)
        except TaskCancelled as e:
            return {"halt": {"kind": "cancelled", "reason": str(e)}}
        except PolicyViolation as e:
            with rt.db() as s:
                security_event(s, action=f"policy.{name}", decision="deny", reason_code=e.code,
                               organization_id=rt._org_id, task_id=rt.task_id, data={"detail": str(e)[:500]})
            return {"halt": {"kind": "needs_human", "reason": f"policy: {e}"}}
        except (TaskBudgetExceeded, BudgetExceeded) as e:
            return {"halt": {"kind": "needs_human", "reason": f"budget: {e}"}}
        except ModelRefusal as e:
            return {"halt": {"kind": "needs_human", "reason": f"model declined at {name} ({e.category or 'n/a'})"}}
        except ProviderError as e:
            return {"halt": {"kind": "failed", "reason": f"provider error at {name}: {e}"}}
        except GitError as e:
            return {"halt": {"kind": "failed", "reason": f"repository error at {name}: {e}"}}
        except Exception as e:  # noqa: BLE001 - never leave a task in a running state
            log.exception("node crashed")
            return {"halt": {"kind": "failed", "reason": f"internal error at {name}: {type(e).__name__}"}}

    node.__name__ = name
    return node


def build_graph(rt: TaskRuntime, checkpointer=None):
    g = StateGraph(DevPilotState)
    steps = {
        "eligibility_check": n.eligibility_check,
        "repository_analysis": n.repository_analysis,
        "memory_retrieval": n.memory_retrieval,
        "planning": n.planning,
        "plan_policy_check": n.plan_policy_check,
        "implementation": n.implementation,
        "test_execution": n.test_execution,
        "independent_review": n.independent_review,
        "repair_budget_check": n.repair_budget_check,
        "repair": n.repair_node,
        "publication_policy_check": n.publication_policy_check,
        "create_branch_commit_pr": n.create_branch_commit_pr,
        "memory_candidate_extraction": n.memory_candidate_extraction,
        "finalize": n.finalize,
    }
    for name, fn in steps.items():
        g.add_node(name, _wrap(name, fn, rt))
    g.add_node("stop", lambda state: n.stop(state, rt))

    g.add_edge(START, "eligibility_check")
    simple = [("eligibility_check", "repository_analysis"), ("repository_analysis", "memory_retrieval"),
              ("memory_retrieval", "planning"), ("planning", "plan_policy_check"),
              ("repair_budget_check", "repair"), ("publication_policy_check", "create_branch_commit_pr"),
              ("create_branch_commit_pr", "memory_candidate_extraction"),
              ("memory_candidate_extraction", "finalize")]
    for a, b in simple:
        g.add_conditional_edges(a, routing.after_simple(b), [b, "stop"])
    g.add_conditional_edges("plan_policy_check", routing.after_plan_check, ["planning", "implementation", "stop"])
    g.add_conditional_edges("implementation", routing.after_implementation,
                            ["test_execution", "repair_budget_check", "stop"])
    g.add_conditional_edges("test_execution", routing.after_tests,
                            ["independent_review", "repair_budget_check", "stop"])
    g.add_conditional_edges("independent_review", routing.after_review,
                            ["publication_policy_check", "repair_budget_check", "stop"])
    g.add_conditional_edges("repair", routing.after_repair, ["test_execution", "repair_budget_check", "stop"])
    g.add_conditional_edges("finalize", routing.after_simple(END), [END, "stop"])
    g.add_edge("stop", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())


@contextmanager
def checkpointer_for(settings: Settings):
    """Postgres checkpointer on Neon (own tables, created by setup()); in-memory otherwise."""
    if settings.is_postgres:
        from langgraph.checkpoint.postgres import PostgresSaver

        url = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
        with PostgresSaver.from_conn_string(url) as saver:
            saver.setup()
            yield saver
    else:
        yield InMemorySaver()


def initial_state(task, repo_full_name: str, settings: Settings) -> DevPilotState:
    return DevPilotState(
        task_id=str(task.id), organization_id=str(task.organization_id), repository_id=str(task.repository_id),
        repository_full_name=repo_full_name, issue_number=task.issue_number, issue_title=task.issue_title,
        issue_body=task.issue_body, repair_attempt=0, max_repair_attempts=task.max_repair_attempts,
        token_budget={"limit": settings.task_token_budget}, time_budget_seconds=settings.task_time_budget_seconds,
        policy_decisions=[], events=[], replan_attempt=0, status="running",
    )


# Recursion limit: worst case = fixed nodes + (replans) + repairs * (repair, test, review, budget check).
def recursion_limit(settings: Settings) -> int:
    return 20 + 3 * settings.max_replan_attempts + 6 * (settings.max_repair_attempts + 1)
