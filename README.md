# DevPilot AI

GitHub-native autonomous software engineering for software houses: a labelled GitHub issue becomes a
tested, independently reviewed, **human-mergeable** pull request — with a full audit trail.

Spec: `DevPilot_AI_Product_Requirements_Specification_v1.2.html` · Progress: open **`Done.html`**.

## How it works
1. A developer labels an issue `devpilot`. The webhook is verified (HMAC), deduplicated, and stored with an
   outbox event in one transaction.
2. A worker claims the task, checks out the **exact base commit** into a disposable workspace, profiles the
   repo and retrieves relevant files.
3. Agents plan → edit → run real tests → independent review → bounded repair. Deterministic policy gates
   check every plan, edit and diff.
4. If all gates pass, DevPilot pushes `devpilot/issue-N-task-xxxx` and opens a PR with factual evidence.
   **It never merges.**

Details: [docs/architecture.md](docs/architecture.md) · [docs/threat-model.md](docs/threat-model.md) ·
[docs/github-app-setup.md](docs/github-app-setup.md) · [docs/runbooks/operations.md](docs/runbooks/operations.md)

## Setup (Windows / PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
# If Windows Application Control blocks SQLAlchemy's compiled extension:
$env:DISABLE_SQLALCHEMY_CEXT="1"; .\.venv\Scripts\python -m pip install --force-reinstall --no-deps --no-binary sqlalchemy sqlalchemy
copy .env.example .env    # then fill in values
```

Configure `.env`: Neon `DEVPILOT_DATABASE_URL`, GitHub App id/key/webhook secret, and model credentials.
For Anthropic, `ant auth login` works without a key in development (or set `DEVPILOT_ANTHROPIC_API_KEY`).

```powershell
.\.venv\Scripts\python -m alembic upgrade head                                # create schema on Neon
.\.venv\Scripts\uvicorn app.main:create_app --factory --port 8000             # API
.\.venv\Scripts\python -m app.workers.worker                                  # worker
```

## Database (Neon)
The project is linked to Neon (`.neon`, `neon.ts`). `neon deploy` (or `neon env pull`) writes `DATABASE_URL` (pooled,
used by the API/worker) and `DATABASE_URL_UNPOOLED` (direct, used by Alembic) into `.env`; the app reads them
automatically (`DEVPILOT_DATABASE_URL` / `DEVPILOT_MIGRATION_DATABASE_URL` override them if set).
```powershell
neon deploy                              # apply neon.ts, refresh .env
.\.venv\Scripts\python -m alembic upgrade head
```
Use `neon checkout dev --create` for an isolated development branch of the database.

## Multi-user: users bring their own credentials
Open **http://localhost:8000/console** (or use the API). Everything below is self-service per organization:

| Who | Can do |
|---|---|
| Org **admin/owner** | Add/replace/verify/remove the org's own AI keys (Anthropic, OpenAI, Google Gemini, Qwen, DeepSeek, Mistral, xAI); choose which model runs each step; invite teammates; change roles |
| Any **member** | See the team, view routing, manage **their own** API tokens, leave the org |
| Invitee | Redeem a one-time invite code → becomes a member and gets their own API token |

- Keys are **write-only**: encrypted (AES-256-GCM, bound to org + provider) with `DEVPILOT_CREDENTIALS_ENCRYPTION_KEYS`,
  verified against the provider before saving, never returned (only a hint like `sk-ant-…a1b2`), never logged.
- Each task uses **its own organization's** keys and routing. If a routed provider has no key, the task stops as
  `needs_human_attention` with reason `credentials: …`; add the key and press retry.
- The console has a **Help** tab (also on the sign-in page): getting started, where to get each provider's key,
  what each step does, roles and FAQ. `GET /providers` returns the same catalog for API clients.
- Adding another provider: one entry in `app/providers/registry.py` (Anthropic API or any OpenAI-compatible API).
  Extra endpoints (e.g. Azure OpenAI, a company gateway) are allowed via `DEVPILOT_ALLOWED_PROVIDER_BASE_URLS`.
- Platform keys in `.env` are an optional fallback (`DEVPILOT_ALLOW_PLATFORM_CREDENTIALS`, default on only in dev).
- Bootstrap: the GitHub App installation creates the organization; the operator creates its first owner once with
  `python scripts/admin.py add-user --org-id <id> --email owner@company.com --role owner`. From then on the owner
  invites everyone else from the console.

Sandbox: `DEVPILOT_SANDBOX_BACKEND=docker` (build `docker compose --profile build build sandbox-image`).
`local` runs checks as plain subprocesses with a scrubbed environment and is for development only —
it refuses to start when `DEVPILOT_ENVIRONMENT=production`.

## Web app (Next.js) — `frontend/`

Public landing page at `/` (features, how it works, security); the signed-in dashboard lives at `/dashboard`;
connect GitHub accounts at `/github`.
A full dashboard: overview, tasks (filters, live progress, test results, review findings, timeline,
cancel/retry), repositories, usage & cost, model keys, model routing, team & invites, account & tokens, help.
```powershell
cd frontend
copy .env.example .env.local   # DEVPILOT_API_URL = where the FastAPI backend runs (default http://localhost:8000)
npm install
npm run dev                    # http://localhost:3000  (production: npm run build; npm start)
```
The browser only talks to the Next.js origin; `/api/*` is proxied server-side to `DEVPILOT_API_URL`, so the
backend needs no CORS setup. On the login page people can **create an account** (email + password; this also
creates their organization, with them as owner), **log in**, join with an **invite code**, or paste an API token.
Run `alembic upgrade head` once to add the password column (migration 0003). Set `DEVPILOT_ALLOW_SIGNUP=false`
for invite-only deployments.
The token is kept in `sessionStorage` (cleared when the tab closes). The older `/console` still works.

### Connect GitHub from the dashboard (each organization brings its own token)
The server needs **no GitHub credentials**. On the **GitHub** page an org admin enters a GitHub username or
organization and a GitHub token (classic: `repo` scope; fine-grained: Contents + Pull requests read & write, Issues
read). DevPilot checks it with GitHub, stores it **encrypted for that organization only** (shows just a hint), and
syncs every non-archived repository of that account the token can push to. A repository already connected to another
DevPilot organization is never taken over. There are no webhooks: the worker checks connected repositories for open
issues carrying the `devpilot` label every `DEVPILOT_GITHUB_POLL_SECONDS` (60) and creates one task per labeling
(remove and re-add the label to run again). Tasks clone, push their own branch and open the PR with that token; pull
requests appear as the token's user. A token GitHub rejects is marked on the page; Disconnect deletes it.
`POST /organizations/{id}/github/connect-token`. Run `alembic upgrade head` (migration 0005).

An operator-run shared GitHub App (webhooks, `/github/callback`) is still supported but optional.

## Dashboard features
- **Run from the dashboard** — Repositories → a repository → *Run DevPilot*: pick an open issue, or describe a new one (DevPilot creates the issue on GitHub). No label needed.
- **PR review mode** — *Review a pull request*: DevPilot reads the diff and posts a **comment-only** review with inline comments on changed lines; findings outside the diff go in the summary. Also triggered by adding the review label (default `devpilot-review`) to a PR.
- **Notifications** — the bell (top right) shows PR opened, review posted, task failed and needs-attention events for your organizations; checks every 20 s. Choose which ones you get on the Account page.
- **Repository settings** (admins) — enable/disable, custom trigger and review labels, test / lint / type-check commands (must use allowed tools), and extra protected paths DevPilot must never change.

## Tests
```powershell
.\.venv\Scripts\python -m pytest          # unit, integration (real git + pytest), security
.\.venv\Scripts\python -m ruff check app tests
```
The end-to-end tests use a local bare git repo as "GitHub" and a scripted model provider, so they need no
credentials.

## API
| Method | Path | Auth |
|---|---|---|
| POST | `/webhooks/github` | GitHub HMAC signature |
| GET | `/health` | none |
| GET | `/tasks?organization_id=&repository_id=&status=&limit=&offset=` | bearer (own orgs only) |
| GET | `/tasks/{id}`, `/tasks/{id}/events` | bearer, org member |
| POST | `/tasks/{id}/cancel`, `/tasks/{id}/retry` | bearer, member+ |
| GET | `/repositories` | bearer |
| GET | `/organizations/{id}/usage` | bearer, admin+ |
| GET/PUT/DELETE | `/organizations/{id}/credentials[/{provider}]`, POST `…/{provider}/verify` | bearer, admin+ |
| GET / PUT | `/organizations/{id}/model-routing` | member+ / admin+ |
| GET, PUT, DELETE | `/organizations/{id}/members[/{user_id}]` | viewer+ / admin+ |
| GET, POST, DELETE | `/organizations/{id}/invites[/{id}]` | admin+ |
| POST | `/invites/accept` | invite code (+ own bearer token if the account already exists) |
| GET, POST, DELETE | `/me`, `/me/tokens[/{id}]` | bearer |
| PATCH / PUT | `/me` (name), `/me/password` | bearer (+ current password to change it) |
| POST | `/auth/signup`, `/auth/login` | public, rate limited; returns a web-session token |
| POST | `/auth/logout` | bearer (revokes web-session tokens only) |
| GET | `/auth/config` | public — whether sign-up is enabled |
| GET | `/organizations/{id}/github` | viewer+ — connected GitHub accounts |
| POST | `/organizations/{id}/github/connect` | admin+ — returns GitHub install URL + signed state |
| POST | `/github/link` | admin+ of the org in the state — verifies the GitHub user can access the installation |
| POST / DELETE | `/organizations/{id}/github/installations/{inst}[/sync]` | admin+ — sync repositories / disconnect |
| POST | `/organizations/{id}/github/connect-token` | admin+ — connect a GitHub account with a personal access token (stored encrypted, per org) |
| GET / PATCH | `/repositories/{id}/settings` | viewer+ / admin+ — trigger & review labels, PR reviews on/off, check commands, extra protected paths |
| GET | `/repositories/{id}/issues`, `/repositories/{id}/pulls` | member+ — open issues / pull requests from GitHub |
| POST | `/repositories/{id}/tasks` | member+ — run DevPilot on `{issue_number}` or a new issue `{title, body}` |
| POST | `/repositories/{id}/reviews` | member+ — comment-only review of `{pr_number}` (never approves or merges) |
| GET | `/notifications?organization_id=&unread_only=&limit=` | bearer — your notifications + unread count |
| POST | `/notifications/read` | bearer — `{ids}` or `{}` for all |
| GET / PUT | `/me/notification-preferences` | bearer — which events notify you |
| GET | `/providers` | public — supported providers and help content |
| GET | `/console` | web console |

Create users/tokens with `python scripts/admin.py` (see `--help`).

## Updating progress
`python scripts/update_done.py T01 T02` marks tasks done in `docs/tasks.json` and regenerates `Done.html`.
