# DevPilot AI — Threat Model (MVP)

**Core invariant:** the LLM is an untrusted planner inside a trusted control plane. Models recommend;
only deterministic code authorizes and executes.

## Assets
GitHub App private key · installation tokens · provider API keys · Neon credentials · customer source code ·
task evidence/memory · tenant boundaries · ability to write to customer repositories.

## Threats → controls (where implemented)

| Threat | Control | Code | Test |
|---|---|---|---|
| Forged / replayed webhook | HMAC-SHA256 over raw bytes, constant-time; delivery-id unique PK; size limit; schema validation | `core/security.py`, `api/routes/webhooks.py`, `services/webhook_intake.py` | `test_api.py`, `test_webhook_intake.py` |
| Spoofed installation/repository | Repo must belong to the installation that signed the event; never rebind repos across tenants | `webhook_intake._handle_issue/_upsert_repo` | `test_spoofed_repository_rejected` |
| Prompt injection (issue, files, test output, memory) | Provenance-labelled `<untrusted_data>` blocks, delimiter neutralisation, platform policy precedence, hard-stop precheck for secret/privileged requests, signals carried to audit | `core/prompting.py`, `agents/analyst.py` | `tests/security` injection cases, `test_prompt_injection_issue_stops_before_any_model_call` |
| Malicious repo code | Commands only in sandbox runner; Docker: no network, read-only rootfs, non-root, caps dropped, pids/mem/cpu limits; argv allowlist, no shell | `sandbox/runner.py`, `sandbox/policies.py` | `test_disallowed_commands`, `test_docker_runner_hardening_flags` |
| Path traversal / symlink escape | Canonicalisation, no `..`/absolute paths, no symlink components, no special files; git `core.symlinks=false` | `sandbox/policies.Workspace` | traversal + symlink tests |
| Git hook / filter abuse on worker | `core.hooksPath` → empty dir, fsmonitor off, `protocol.ext.allow=never`, no submodules, `--no-verify` | `integrations/github/repositories.py` | — |
| Secret leakage | Minimal sandbox env; redaction in logs/events/memory/prompts; secret scan on edits and on diff before publish | `core/redaction.py`, `agents/coder.py`, `agents/publisher.py` | redaction + diff safety tests |
| Unauthorized GitHub action | Adapter exposes no merge/delete/admin methods; least-privilege token per repo; pushes only `devpilot/*`, never base/default branch; guard re-check before write | `integrations/github/*` | `test_github_adapter_has_no_merge...`, `test_push_refuses_non_devpilot_branch` |
| Scope creep / unsafe patch | Plan policy (protected/sensitive paths, file limits, forbidden actions); edits limited to plan; deterministic diff findings; independent review; bounded repair | `agents/planner.py`, `agents/publisher.py` | workflow tests |
| Cross-tenant access | Membership check on every endpoint (404 on non-member); memory filtered by org+repo in SQL and re-checked; access log | `api/dependencies.py`, `memory/service.py` | `test_tenant_*`, `test_memory_tenant_isolation` |
| Memory poisoning | Suspicious content stays `candidate`; org policy needs admin approval; memory is labelled untrusted; uninstall invalidates | `memory/service.py` | memory security tests |
| Tenant key theft / cross-tenant key use | Org keys encrypted with AES-GCM, AAD = org+provider (a copied ciphertext won't decrypt for another tenant); write-only API (hint only); keyring outside DB with rotation; resolution strictly by the task's org; no silent platform fallback in production; audit of every change | `core/crypto.py`, `services/credentials.py`, `api/routes/credentials.py` | `test_credentials.py` |
| SSRF via custom provider endpoint | `base_url` only from operator allowlist (`DEVPILOT_ALLOWED_PROVIDER_BASE_URLS`) | `services/credentials.validate_base_url` | `test_base_url_allowlist_blocks_ssrf` |
| Account takeover via invites | Codes are one-time, hashed, expiring, revocable; invites for an existing account require that account's own token; only owners grant owner; last owner protected | `api/routes/members.py` | invite tests |
| Console XSS / clickjacking | No inline script, strict CSP, `frame-ancestors 'none'`, all values rendered via textContent, token in sessionStorage | `app/web`, `api/routes/console.py` | `test_console_served_with_strict_csp` |
| Runaway cost / DoS | Token + wall-clock budgets, repair/replan limits, rate limits, kill switches | `providers/gateway.py`, `graph/runtime.guard` | `test_budget_enforced`, kill switch tests |

## Known gaps before production (tracked)

1. **Docker alone is not a strong kernel boundary.** Use gVisor/Kata/Firecracker or a managed sandbox for
   high-risk code (spec 24.5). The worker currently needs a container runtime; do not give it the host socket in production.
2. **Dependency installation** requires an egress proxy with registry allowlisting; sandboxes are offline today,
   so repos needing `npm ci`/`pip install` at test time will fail checks (safely: no PR).
3. **Rate limiting is per process.** Move to a shared store behind multiple API replicas.
4. **API auth is hashed bearer tokens** (self-service tokens + invites). Move the console to an IdP / GitHub OAuth
   login (spec section 23) so users don't handle long-lived tokens in the browser.
5. **PostgreSQL row-level security** is not yet enabled (defence in depth; service-layer checks are in place).
6. **Secrets manager:** the app reads secrets from env; wire env from a KMS-backed manager in deployment.
7. Symlink-escape test is skipped on Windows hosts without symlink privilege — run CI on Linux.
