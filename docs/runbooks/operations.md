# Operations runbook

## Processes
- API: `uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000`
- Worker(s): `python -m app.workers.worker` (scale horizontally; claims use `SKIP LOCKED` + leases)
- Migrations: `alembic upgrade head` using Neon's **direct** (non-pooled) endpoint via
  `DEVPILOT_MIGRATION_DATABASE_URL`; test on a Neon branch first.

## Emergency stop
| Scope | Action | Effect |
|---|---|---|
| One task | `POST /tasks/{id}/cancel` | Stops at next node boundary / before any GitHub write; sandbox destroyed |
| One tenant | `python scripts/admin.py suspend-org --org-id <id>` | New webhooks rejected; running tasks stop at next guard |
| Everything | `DEVPILOT_GLOBAL_KILL_SWITCH=true` + restart, then `python scripts/admin.py cancel-active` | No new tasks claimed or accepted; in-flight tasks cancelled |

Credential encryption key rotation: add a new key in FRONT of `DEVPILOT_CREDENTIALS_ENCRYPTION_KEYS`
(`new,old`), restart, run `python scripts/admin.py reencrypt-credentials`, then remove the old key and restart.
Users revoke their own tokens in the console (Account tab).

Revoke a leaked API token: `python scripts/admin.py revoke-tokens --email <user>`.
Rotate the GitHub App private key in GitHub, update the secret, restart; installation tokens expire within 1 hour.

## Stuck or failed tasks
- `task_events` is the timeline; `agent_runs` shows per-node status, model and errors; `security_events` shows
  policy denials and publication decisions.
- Tasks whose worker died are re-queued automatically after `DEVPILOT_WORKER_LEASE_SECONDS` (max 3 attempts),
  then marked `failed` with reason "interrupted".
- `needs_human_attention` reasons starting with `policy:` cannot be retried through the API by design.

## Useful queries
```sql
-- queue depth / status mix
SELECT status, count(*) FROM tasks GROUP BY status;
-- stuck: active with expired lease
SELECT id, status, lease_owner, lease_expires_at FROM tasks
 WHERE status IN ('running','analyzing','planning','implementing','testing','reviewing','repairing')
   AND lease_expires_at < now();
-- cost per org in the last 30 days
SELECT organization_id, sum(cost_usd) FROM usage_records WHERE created_at > now() - interval '30 days' GROUP BY 1;
-- denied security decisions today
SELECT action, reason_code, count(*) FROM security_events
 WHERE decision='deny' AND created_at > current_date GROUP BY 1,2;
```

## Alerts to configure
Stuck tasks (above query > 0 for 10 min) · webhook `rejected` rate spike · provider error rate ·
`budget:` stop reasons · any `secret_exposure` finding · Neon connection errors.
