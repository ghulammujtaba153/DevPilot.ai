# DevPilot AI — Architecture

A modular monolith with two independently scalable processes: the **API** (webhook ingress, task queries)
and the **worker** (LangGraph orchestration). Neon PostgreSQL is the system of record.

```
GitHub ──signed webhook──▶ FastAPI /webhooks/github
                             │ verify HMAC on raw bytes → validate → dedupe delivery id
                             ▼
                Neon: webhook_deliveries + tasks + outbox_events   (one transaction)
                             │
                Worker: claim outbox (SKIP LOCKED) → conditional task claim + lease/heartbeat
                             ▼
                LangGraph supervisor (app/graph) ── guards at every node: cancel / kill switch / budgets
                             │
     eligibility → analysis → memory → plan → plan-policy → implement → test → review → publish-gate → PR
                                                   ▲            │        │
                                                   └── repair ◀─┴────────┘  (bounded)
                             ▼
                Sandbox workspace (git checkout at exact base SHA; commands via policy-checked runner)
                             ▼
                GitHub: push devpilot/* branch, open PR (never merge)
```

## Module map

| Path | Responsibility |
|---|---|
| `app/api` | Thin FastAPI handlers; bearer-token auth; tenant authorization (`require_role`, 404 on non-membership) |
| `app/services/webhook_intake.py` | Event filtering, idempotency, atomic task + outbox |
| `app/services/task_lifecycle.py` | Status state machine with evidence requirements |
| `app/integrations/github` | App JWT, token broker, narrow REST client (no merge/delete/admin), git ops, access port |
| `app/sandbox` | `Workspace` filesystem boundary, command policy, Docker/Local runners, lifecycle |
| `app/retrieval` | Deterministic repo profile + lexical relevant-file retrieval with rationale |
| `app/providers` | Provider-neutral gateway: capability routing, schema-validated output, budgets, usage |
| `app/agents` | Analyst, planner, coder, tester, reviewer, repair, publisher (typed outputs) |
| `app/graph` | State, runtime (DB recording, guards), nodes, routing, workflow + checkpointer |
| `app/memory` | Scoped memory retrieval/writes with provenance, redaction, audit |
| `app/workers` | Outbox consumer, leases, recovery sweep |

## Key design decisions

- **Model outputs are proposals.** The coder returns structured edits; trusted code validates scope, paths,
  protected files and secrets before writing. The publisher is a deterministic gate, not a model.
- **Reviewer independence.** The reviewer sees the issue, the real `git diff`, and runner-recorded test
  results — never the coder's summary. It uses its own capability route (different model by default),
  and server-side model fallback is disabled for it.
- **Honest evidence.** Test outcomes come only from the runner (`passed/failed/not_configured/skipped/
  timeout/error`). A required check that did not run blocks publication.
- **Recoverability.** Every node writes an `agent_runs` row and `task_events`; graph state is checkpointed
  (Postgres checkpointer on Neon). Expired leases are re-queued up to 3 attempts, then failed as interrupted.
- **Tokens never in state.** Installation tokens live only in the runtime object, are passed to git via
  `GIT_CONFIG_*` env (not URL/argv/.git/config), and are revoked at task end.

## Multi-tenancy and credentials
Organizations are created by the GitHub App installation. Users belong to organizations with a role
(owner/admin/member/viewer); every API check is per organization (404 for non-members). Each organization
brings its **own model keys** (`provider_credentials`, AES-GCM encrypted, write-only) and may override
model routing (`organizations.settings.model_routing`). The worker builds a fresh gateway per task from
that task's organization only (`services/credentials.build_gateway_for_org`). Teammates join through
one-time invites; users manage their own API tokens. The web console (`/console`) is a static page over
the same API.

## Model routing (defaults via `DEVPILOT_MODEL_ROUTING`; per-org overrides in the console)

| Capability | Default |
|---|---|
| fast_classification | `anthropic:claude-haiku-5-5` |
| repository_reasoning, planning, code_generation | `anthropic:claude-opus-5-5` |
| failure_diagnosis, independent_review | `anthropic:claude-sonnet-5-5` |

Supported providers live in `app/providers/registry.py`: Anthropic (native SDK), OpenAI (strict JSON schema),
and Gemini, Qwen, DeepSeek, Mistral, xAI through their OpenAI-compatible endpoints (JSON mode + pydantic
validation). Organizations add keys for any of them and route steps with `provider:model`.
