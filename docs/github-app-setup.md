# GitHub App setup

1. **Create the App**: GitHub → Settings → Developer settings → GitHub Apps → *New GitHub App*
   (create it under a **test organization** first — acceptance criterion AC-01).
   - Webhook URL: `https://<your-api-host>/webhooks/github`
   - Webhook secret: generate a long random value → `DEVPILOT_GITHUB_WEBHOOK_SECRET`
2. **Repository permissions** (least privilege — do not add anything else):

   | Permission | Access |
   |---|---|
   | Metadata | Read |
   | Issues | Read |
   | Contents | Read & write |
   | Pull requests | Read & write |
   | Checks / Commit statuses | Read (optional, for later CI feedback) |

   Do **not** grant Administration, Actions (write), Secrets, Deployments, Environments or Workflows.
3. **Subscribe to events**: Issues, Installation, Installation repositories (later: Pull request, Check run/suite).
4. Generate a **private key** and store it in your secrets manager. Locally: save it outside the repo and set
   `DEVPILOT_GITHUB_PRIVATE_KEY_PATH`. Set `DEVPILOT_GITHUB_APP_ID`.
5. **Install** the App on the test organization and select a test repository. The `installation` webhook
   creates the organization and repository records automatically.
6. **Bootstrap the org owner** (once per organization): `python scripts/admin.py list-orgs`, then
   `python scripts/admin.py add-user --org-id <id> --email owner@company.com --role owner` (token printed once).
   The owner signs in at `/console`, adds the organization's own model keys, and invites teammates.
7. **Configure checks** if auto-detection is wrong:
   `python scripts/admin.py set-repo-commands --repo org/repo --test "python -m pytest -q" --lint "ruff check ."`
8. Create the label `devpilot` in the repository, open an issue, apply the label, and watch:
   `GET /tasks/{id}` and `GET /tasks/{id}/events`.

Local webhook testing: use a tunnel (e.g. `gh webhook forward` or smee.io) to reach `localhost:8000`.
