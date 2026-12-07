"""Graph node implementations. Each takes (state, runtime, out) and returns a state update.

`out` is the node's AgentRun output summary (persisted, redacted).
"""

from __future__ import annotations

from app.agents import analyst, coder, planner, publisher, repair, reviewer, tester
from app.agents.schemas import EditSet, ImplementationPlan
from app.db.models import GitHubInstallation, Organization, Repository
from app.graph.runtime import TaskRuntime
from app.graph.state import DevPilotState
from app.integrations.github.repositories import GitRepo, branch_name_for
from app.memory import service as memory
from app.retrieval.indexing import profile_repository
from app.retrieval.search import extract_terms, retrieve_relevant_files
from app.services import repo_settings
from app.services.audit import security_event
from app.services.task_lifecycle import TaskStatus as S


def _issue_ref(state: DevPilotState) -> str:
    return f"{state['repository_full_name']}#{state['issue_number']}"


def _ensure_sandbox(state: DevPilotState, rt: TaskRuntime):
    """Re-attach to the workspace after a resume, or fail safely if it is gone."""
    if rt.sandbox is None:
        if not state.get("workspace_path"):
            raise RuntimeError("no workspace for this task")
        rt.sandbox = rt.sandboxes.attach(rt.task_id, state["workspace_path"])
        if not rt.extra_protected:
            with rt.db() as s:
                rt.extra_protected = repo_settings.extra_protected(s.get(Repository, rt._repo_id))
        rt.sandbox.workspace.protected_paths.extend(rt.extra_protected)
    return rt.sandbox


# ---------------------------------------------------------------- eligibility
def eligibility_check(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    ok, reason, signals = analyst.policy_precheck(state["issue_title"], state["issue_body"])
    out["injection_signals"] = signals
    if signals:
        rt.event("injection_signals", "issue text contains instruction-like content (treated as data)",
                 {"signals": signals})
        with rt.db() as s:
            security_event(s, action="prompt_injection.detect", decision="detect", reason_code=",".join(signals),
                           organization_id=rt._org_id, task_id=rt.task_id)
    if not ok:
        out["decision"] = reason
        return {"halt": {"kind": "needs_human", "reason": reason}, "injection_signals": signals}
    decision, _ = analyst.classify(rt.agent_ctx, state["issue_title"], state["issue_body"], _issue_ref(state))
    out["decision"] = decision.model_dump()
    rt.event("eligibility", decision.reason, decision.model_dump())
    if not decision.eligible:
        return {"halt": {"kind": "needs_human", "reason": f"not eligible ({decision.category}): {decision.reason}"},
                "injection_signals": signals}
    return {"injection_signals": signals,
            "policy_decisions": [*state.get("policy_decisions", []), {"gate": "eligibility", "decision": "allow"}]}


# ---------------------------------------------------------------- analysis
def repository_analysis(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    rt.set_status(S.ANALYZING)
    with rt.db() as s:
        repo = s.get(Repository, rt._repo_id)
        inst = s.get(GitHubInstallation, repo.installation_id)
        installation_id, github_repo_id, full_name = inst.github_installation_id, repo.github_repo_id, repo.full_name
        base_branch, repo_config = rt.task(s).base_branch or repo.default_branch, dict(repo.config or {})
        rt.extra_protected = repo_settings.extra_protected(repo)
        extra = {}
        if inst.auth_type == "token":  # the organization's own GitHub token (never logged or sent to the model)
            from app.services.github_token import read_token

            extra["token"] = read_token(rt.settings, inst)
    rt.handle = rt.repo_access.open(installation_id=installation_id, github_repo_id=github_repo_id,
                                    full_name=full_name, base_branch=base_branch, **extra)
    branch = branch_name_for(state["issue_number"], rt.task_id)
    rt.update_task(base_sha=rt.handle.base_sha, base_branch=rt.handle.base_branch, branch_name=branch)
    rt.event("base_commit_recorded", rt.handle.base_sha, {"branch": rt.handle.base_branch})

    rt.sandbox = rt.sandboxes.create(rt.task_id)
    rt.sandbox.workspace.protected_paths.extend(rt.extra_protected)
    GitRepo(rt.sandbox.path, token=rt.handle.token, bot_name=rt.settings.github_bot_name).clone_at(
        rt.handle.clone_url, rt.handle.base_branch, rt.handle.base_sha, branch)
    ws = rt.sandbox.workspace

    profile = profile_repository(ws, repo_config)
    out["profile"] = {k: profile[k] for k in ("primary_language", "frameworks", "commands", "file_count")}
    if not profile["supported"]:
        return {"halt": {"kind": "needs_human",
                         "reason": f"unsupported primary language: {profile['primary_language']}"},
                "workspace_path": str(rt.sandbox.path), "repository_profile": profile}
    relevant = retrieve_relevant_files(ws, state["issue_title"], state["issue_body"])
    out["relevant_files"] = [{"path": r["path"], "rationale": r["rationale"]} for r in relevant]
    rt.event("files_retrieved", f"{len(relevant)} relevant files",
             {"files": [{"path": r["path"], "score": r["score"], "rationale": r["rationale"]} for r in relevant]})
    rt.save_result(repository_profile=profile, relevant_files=out["relevant_files"])
    with rt.db() as s:
        memory.record_repository_profile(s, task=rt.task(s), profile=profile, commit_sha=rt.handle.base_sha)
    return {"base_commit_sha": rt.handle.base_sha, "branch_name": branch, "workspace_path": str(rt.sandbox.path),
            "repository_profile": profile, "relevant_files": relevant, "file_list": list(ws.iter_files(2000))}


def memory_retrieval(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    query = " ".join(extract_terms(f"{state['issue_title']} {state['issue_body']}"))
    with rt.db() as s:
        items = memory.retrieve(s, organization_id=rt._org_id, repository_id=rt._repo_id, task_id=rt.task_id,
                                query=query, current_commit=state.get("base_commit_sha"))
    out["memory_ids"] = [i["id"] for i in items]
    return {"memory_context": items}


# ---------------------------------------------------------------- planning
def planning(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    rt.set_status(S.PLANNING)
    _ensure_sandbox(state, rt)
    plan, _ = planner.make_plan(
        rt.agent_ctx, title=state["issue_title"], body=state["issue_body"], issue_ref=_issue_ref(state),
        profile=state["repository_profile"], relevant_files=state.get("relevant_files", []),
        file_list=state.get("file_list", []), memory_context=state.get("memory_context"),
        feedback=state.get("plan_feedback"))
    out["plan"] = plan.model_dump()
    rt.save_result(implementation_plan=plan.model_dump())
    return {"implementation_plan": plan.model_dump(), "plan_feedback": ""}


def plan_policy_check(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    sb = _ensure_sandbox(state, rt)
    plan = ImplementationPlan.model_validate(state["implementation_plan"])
    problems = planner.check_plan(plan, sb.workspace, rt.settings.max_changed_files)
    out["problems"] = problems
    decisions = [*state.get("policy_decisions", []),
                 {"gate": "plan", "decision": "deny" if problems else "allow", "reasons": problems}]
    rt.event("plan_policy", "rejected" if problems else "approved", {"problems": problems})
    if not problems:
        return {"policy_decisions": decisions}
    if plan.status in ("unsafe", "out_of_scope"):
        return {"policy_decisions": decisions,
                "halt": {"kind": "needs_human", "reason": f"policy: planner reported {plan.status}: {plan.reason}"}}
    if plan.status == "needs_clarification":
        return {"policy_decisions": decisions, "halt": {"kind": "needs_human", "reason": f"needs clarification: "
                                                                                        f"{plan.reason}"}}
    attempt = state.get("replan_attempt", 0)
    if attempt >= rt.settings.max_replan_attempts:
        return {"policy_decisions": decisions,
                "halt": {"kind": "needs_human", "reason": "plan rejected: " + "; ".join(problems)}}
    return {"policy_decisions": decisions, "replan_attempt": attempt + 1, "plan_feedback": "; ".join(problems)}


# ---------------------------------------------------------------- implementation
def _allowed_paths(plan: ImplementationPlan) -> set[str]:
    return set(plan.files_to_modify) | set(plan.files_to_create)


def _apply(state: DevPilotState, rt: TaskRuntime, edits: EditSet, out: dict) -> dict:
    sb = _ensure_sandbox(state, rt)
    plan = ImplementationPlan.model_validate(state["implementation_plan"])
    try:
        changed = coder.apply_edits(sb.workspace, edits, _allowed_paths(plan), rt.settings.max_changed_files)
    except coder.EditError as e:
        out["edit_error"] = str(e)
        rt.event("edit_rejected", str(e))
        return {"edit_failed": True, "checks_passed": False,
                "failure_context": repair.build_failure_context("", [], [str(e)])}
    out["changed_files"] = changed
    rt.event("edits_applied", f"{len(changed)} file(s)", {"files": changed, "summary": edits.summary})
    return {"changed_files": changed, "failure_context": "", "edit_failed": False}


def implementation(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    rt.set_status(S.IMPLEMENTING)
    sb = _ensure_sandbox(state, rt)
    plan = ImplementationPlan.model_validate(state["implementation_plan"])
    edits, _ = coder.propose_edits(rt.agent_ctx, sb.workspace, title=state["issue_title"], body=state["issue_body"],
                                   issue_ref=_issue_ref(state), plan=plan)
    if edits.status != "ok":
        return {"halt": {"kind": "needs_human", "reason": f"coding agent could not complete: {edits.reason}"}}
    return _apply(state, rt, edits, out)


def test_execution(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    rt.set_status(S.TESTING)
    sb = _ensure_sandbox(state, rt)
    results = tester.run_checks(sb, state["repository_profile"].get("commands", {}))
    passed = tester.checks_passed(results)
    out["results"] = [{k: r.get(k) for k in ("kind", "command", "outcome", "exit_code", "duration_seconds")}
                      for r in results]
    rt.event("checks_completed", "passed" if passed else "failed", {"results": out["results"]})
    rt.save_result(test_results=results)
    update = {"test_results": results, "checks_passed": passed}
    if not passed:
        update["failure_context"] = repair.build_failure_context(tester.failure_summary(results), [], [])
    return update


def independent_review(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    rt.set_status(S.REVIEWING)
    sb = _ensure_sandbox(state, rt)
    plan = ImplementationPlan.model_validate(state["implementation_plan"])
    diff = GitRepo(sb.path).diff_against(state["base_commit_sha"])
    deterministic = publisher.diff_safety_findings(diff, rt.settings, _allowed_paths(plan),
                                                   [*rt.settings.protected_paths, *rt.extra_protected])
    report, _ = reviewer.review_patch(rt.agent_ctx, title=state["issue_title"], body=state["issue_body"],
                                      issue_ref=_issue_ref(state), diff=diff.patch,
                                      test_results=state.get("test_results", []))
    blocking = reviewer.blocking_findings(report, deterministic)
    review = {**report.model_dump(), "findings": [*report.model_dump()["findings"], *deterministic]}
    out.update(verdict=report.verdict, blocking=len(blocking), deterministic=len(deterministic))
    rt.event("review_completed", f"verdict={report.verdict}, blocking={len(blocking)}",
             {"findings": review["findings"]})
    rt.save_result(review=review, changed_files=diff.paths,
                   diff_stats={"files": len(diff.files), "added": diff.added, "removed": diff.removed})
    update = {"review": review, "review_findings": review["findings"], "blocking_findings": blocking,
              "changed_files": diff.paths, "diff_summary": f"{len(diff.files)} files, +{diff.added}/-{diff.removed}"}
    if blocking:
        update["failure_context"] = repair.build_failure_context("", blocking, [])
    return update


# ---------------------------------------------------------------- repair
def repair_budget_check(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    attempt = state.get("repair_attempt", 0)
    limit = state.get("max_repair_attempts", rt.settings.max_repair_attempts)
    out.update(attempt=attempt, limit=limit)
    if attempt >= limit:
        return {"halt": {"kind": "needs_human", "reason": f"repair budget exhausted after {attempt} attempt(s)"}}
    return {}


def repair_node(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    rt.set_status(S.REPAIRING)
    sb = _ensure_sandbox(state, rt)
    attempt = state.get("repair_attempt", 0) + 1
    rt.update_task(repair_attempt=attempt)
    plan = ImplementationPlan.model_validate(state["implementation_plan"])
    edits, _ = repair.propose_repair(rt.agent_ctx, sb.workspace, title=state["issue_title"], body=state["issue_body"],
                                     issue_ref=_issue_ref(state), plan=plan,
                                     failure_context=state.get("failure_context", ""))
    out["attempt"] = attempt
    if edits.status != "ok":
        return {"repair_attempt": attempt,
                "halt": {"kind": "needs_human", "reason": f"repair agent could not complete: {edits.reason}"}}
    return {"repair_attempt": attempt, **_apply(state, rt, edits, out)}


# ---------------------------------------------------------------- publication
def publication_policy_check(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    sb = _ensure_sandbox(state, rt)
    diff = GitRepo(sb.path).diff_against(state["base_commit_sha"])
    with rt.db() as s:
        t = rt.task(s)
        org = s.get(Organization, t.organization_id)
        repo = s.get(Repository, t.repository_id)
        decision = publisher.publication_gate(
            checks_ok=bool(state.get("checks_passed")), blocking=state.get("blocking_findings", []), diff=diff,
            cancel_requested=t.cancel_requested, kill_switch=rt.settings.global_kill_switch,
            org_suspended=bool(org and org.suspended), repo_enabled=bool(repo and repo.enabled))
        security_event(s, action="github.publish_gate", decision="allow" if decision.allowed else "deny",
                       reason_code=None if decision.allowed else "gate_failed", organization_id=t.organization_id,
                       repository_id=t.repository_id, task_id=t.id, data={"reasons": decision.reasons})
    if decision.allowed and rt.handle is not None and not rt.repo_access.recheck_access(rt.handle):
        decision = publisher.GateDecision(False, ["repository access could not be re-verified"])
    out["reasons"] = decision.reasons
    decisions = [*state.get("policy_decisions", []),
                 {"gate": "publication", "decision": "allow" if decision.allowed else "deny",
                  "reasons": decision.reasons}]
    if not decision.allowed:
        return {"policy_decisions": decisions,
                "halt": {"kind": "needs_human", "reason": "publication blocked: " + "; ".join(decision.reasons)}}
    return {"policy_decisions": decisions}


def create_branch_commit_pr(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    sb = _ensure_sandbox(state, rt)
    if rt.handle is None:
        raise RuntimeError("repository handle unavailable (resume requires re-analysis)")
    branch = state["branch_name"]
    git = GitRepo(sb.path, token=rt.handle.token, bot_name=rt.settings.github_bot_name)
    diff = git.diff_against(state["base_commit_sha"])
    plan = state["implementation_plan"]
    existing = rt.repo_access.find_open_pull(rt.handle, branch)  # idempotent publication
    if existing:
        pr, head = existing, existing.get("head", {}).get("sha") or git.head_sha()
    else:
        head = git.commit(f"DevPilot: {state['issue_title'][:60]} (#{state['issue_number']})\n\n"
                          f"Automated change for issue #{state['issue_number']}. Task {rt.task_id}.")
        rt.guard()  # re-check cancellation / kill switch immediately before the GitHub write
        git.push_task_branch(branch, rt.handle.protected_branches)
        body = publisher.build_pr_body(
            task_id=str(rt.task_id), issue_number=state["issue_number"], plan=plan, diff=diff,
            test_results=state.get("test_results", []), review=state.get("review", {}),
            repair_attempts=state.get("repair_attempt", 0), base_sha=state["base_commit_sha"],
            isolated=sb.runner.isolated)
        pr = rt.repo_access.create_pull_request(rt.handle, title=f"[DevPilot] {state['issue_title'][:200]}",
                                                body=body, head=branch, base=rt.handle.base_branch)
    rt.update_task(head_sha=head, pr_url=pr["html_url"], pr_number=pr["number"])
    with rt.db() as s:
        security_event(s, action="github.pull_request.create", decision="allow", organization_id=rt._org_id,
                       repository_id=rt._repo_id, task_id=rt.task_id,
                       data={"pr": pr["html_url"], "branch": branch, "head": head})
    rt.set_status(S.PR_CREATED, pr["html_url"])
    out.update(pr_url=pr["html_url"], head_sha=head)
    return {"pull_request_url": pr["html_url"]}


def memory_candidate_extraction(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    plan = state.get("implementation_plan", {})
    with rt.db() as s:
        memory.record_task_episode(s, task=rt.task(s), outcome="pr_created", summary=plan.get("summary", ""),
                                   changed_paths=state.get("changed_files", []),
                                   test_results=state.get("test_results", []))
    return {}


def finalize(state: DevPilotState, rt: TaskRuntime, out: dict) -> dict:
    report = final_report(state, rt)
    rt.save_result(final_report=report)
    rt.set_status(S.COMPLETED, "pull request created; awaiting human review")
    return {"status": S.COMPLETED}


def stop(state: DevPilotState, rt: TaskRuntime) -> dict:
    """Terminal node for every non-success path. Not wrapped by guards (must always run)."""
    halt = state.get("halt") or {"kind": "failed", "reason": "unknown"}
    target = {"needs_human": S.NEEDS_HUMAN_ATTENTION, "cancelled": S.CANCELLED}.get(halt["kind"], S.FAILED)
    with rt.db() as s:
        t = rt.task(s)
        if t.status not in (S.COMPLETED, S.FAILED, S.CANCELLED, S.NEEDS_HUMAN_ATTENTION):
            from app.services.task_lifecycle import transition

            transition(s, t, target, halt["reason"][:2000], actor="worker")
        if state.get("implementation_plan") and target != S.CANCELLED:
            try:
                memory.record_task_episode(s, task=t, outcome=target, summary=halt["reason"][:500],
                                           changed_paths=state.get("changed_files", []),
                                           test_results=state.get("test_results", []))
            except ValueError:
                pass
    rt.save_result(final_report=final_report({**state, "status": target}, rt))
    return {"status": target}


def final_report(state: DevPilotState, rt: TaskRuntime) -> str:
    """Human-readable task report (spec 15), built only from recorded evidence."""
    label = {"passed": "PASSED", "failed": "FAILED", "not_configured": "NOT CONFIGURED", "skipped": "SKIPPED",
             "timeout": "TIMED OUT", "error": "ERROR"}
    findings = state.get("review_findings", [])
    lines = [
        f"Task: #{state.get('issue_number')} - {state.get('issue_title', '')}",
        f"Status: {state.get('status', '').upper()}",
        f"Repository: {state.get('repository_full_name')}",
        f"Base commit: {(state.get('base_commit_sha') or 'n/a')[:12]}",
        "Summary:", f"- {state.get('implementation_plan', {}).get('summary', 'n/a')}",
        "Validation:",
        *[f"- {' '.join(r['command']) if r.get('command') else r['kind']} - {label.get(r['outcome'], r['outcome'])}"
          for r in state.get("test_results", [])],
        "Review:",
        f"- Blocking findings: {len(state.get('blocking_findings', []))}",
        f"- Non-blocking findings: {sum(1 for f in findings if f.get('severity') != 'blocking')}",
    ]
    if state.get("pull_request_url"):
        lines += ["Pull request:", state["pull_request_url"], "Human action:",
                  "Review and merge if acceptable. DevPilot did not merge."]
    if state.get("halt"):
        lines += ["Stopped:", f"- {state['halt']['reason']}"]
    return "\n".join(lines)

