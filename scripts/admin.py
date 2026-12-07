"""DevPilot operator CLI.

  python scripts/admin.py add-user --org-id <uuid> --email a@b.com --role admin   # prints an API token once
  python scripts/admin.py list-orgs
  python scripts/admin.py suspend-org --org-id <uuid> [--resume]                  # tenant kill switch
  python scripts/admin.py cancel-active [--org-id <uuid>]                         # stop running work now
  python scripts/admin.py revoke-tokens --email a@b.com
  python scripts/admin.py set-repo-commands --repo acme/api --test "python -m pytest -q" --lint "ruff check ."
  python scripts/admin.py gen-encryption-key           # for DEVPILOT_CREDENTIALS_ENCRYPTION_KEYS
  python scripts/admin.py reencrypt-credentials        # after rotating keys

Organization users manage their own model keys, routing, teammates and tokens in the web console
(/console) or the API - the operator never needs to handle a customer's provider keys.

Global kill switch: set DEVPILOT_GLOBAL_KILL_SWITCH=true and restart API + workers; combine with
`cancel-active` to stop in-flight tasks immediately (checked at every node boundary and before GitHub writes).
"""

from __future__ import annotations

import argparse
import shlex
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.security import generate_api_token, hash_api_token  # noqa: E402
from app.db.models import ApiToken, Organization, OrganizationMember, Repository, Task, User  # noqa: E402
from app.db.models.base import utcnow  # noqa: E402
from app.db.session import session_scope  # noqa: E402
from app.sandbox.policies import check_command  # noqa: E402
from app.services.audit import security_event  # noqa: E402
from app.services.task_lifecycle import ACTIVE, TaskStatus, add_event, transition  # noqa: E402


def add_user(a):
    with session_scope() as s:
        org = s.get(Organization, uuid.UUID(a.org_id))
        if org is None:
            sys.exit("organization not found")
        user = s.scalar(select(User).where(User.email == a.email))
        if user is None:
            user = User(email=a.email, display_name=a.name)
            s.add(user)
            s.flush()
        if not s.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == org.id,
                                                         OrganizationMember.user_id == user.id)):
            s.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=a.role))
        token = generate_api_token()
        s.add(ApiToken(user_id=user.id, token_hash=hash_api_token(token), name=a.token_name))
        security_event(s, action="admin.add_user", decision="allow", actor="operator", organization_id=org.id,
                       data={"email": a.email, "role": a.role})
    print(f"API token (shown once, store it securely):\n{token}")


def list_orgs(_):
    with session_scope() as s:
        for o in s.scalars(select(Organization).order_by(Organization.created_at)):
            repos = s.scalars(select(Repository.full_name).where(Repository.organization_id == o.id)).all()
            print(f"{o.id}  {o.name:<30} suspended={o.suspended}  repos={', '.join(repos)}")


def suspend_org(a):
    with session_scope() as s:
        org = s.get(Organization, uuid.UUID(a.org_id))
        org.suspended = not a.resume
        security_event(s, action="admin.tenant_kill_switch", decision="allow", actor="operator",
                       organization_id=org.id, data={"suspended": org.suspended})
    print(f"{org.name}: suspended={not a.resume}")


def cancel_active(a):
    n = 0
    with session_scope() as s:
        q = select(Task).where(Task.status.in_(ACTIVE | {TaskStatus.QUEUED}))
        if a.org_id:
            q = q.where(Task.organization_id == uuid.UUID(a.org_id))
        for t in s.scalars(q):
            t.cancel_requested = True
            add_event(s, t, "cancel_requested", "operator kill switch", {"actor": "operator"})
            if t.status == TaskStatus.QUEUED:
                transition(s, t, TaskStatus.CANCELLED, "operator kill switch", actor="operator")
            n += 1
        security_event(s, action="admin.cancel_active", decision="allow", actor="operator",
                       organization_id=uuid.UUID(a.org_id) if a.org_id else None, data={"tasks": n})
    print(f"cancellation requested for {n} task(s)")


def revoke_tokens(a):
    with session_scope() as s:
        user = s.scalar(select(User).where(User.email == a.email))
        if user is None:
            sys.exit("user not found")
        n = 0
        for t in s.scalars(select(ApiToken).where(ApiToken.user_id == user.id, ApiToken.revoked_at.is_(None))):
            t.revoked_at = utcnow()
            n += 1
    print(f"revoked {n} token(s)")


def set_repo_commands(a):
    commands = {}
    for kind in ("test", "lint", "typecheck"):
        raw = getattr(a, kind)
        if raw:
            argv = shlex.split(raw)
            check_command(argv)  # customer config is schema- and policy-validated
            commands[kind] = argv
    with session_scope() as s:
        repo = s.scalar(select(Repository).where(Repository.full_name == a.repo))
        if repo is None:
            sys.exit("repository not found")
        repo.config = {**(repo.config or {}), "commands": {**(repo.config or {}).get("commands", {}), **commands}}
    print(f"{a.repo}: {commands}")


def gen_encryption_key(_):
    from app.core.crypto import generate_key

    print(generate_key())


def reencrypt_credentials(_):
    from app.config import get_settings
    from app.services.credentials import reencrypt_all

    with session_scope() as s:
        n = reencrypt_all(s, get_settings())
    print(f"re-encrypted {n} credential(s) with the primary key; old keys can now be removed")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("add-user")
    s.add_argument("--org-id", required=True)
    s.add_argument("--email", required=True)
    s.add_argument("--name")
    s.add_argument("--role", default="member", choices=["viewer", "member", "admin", "owner"])
    s.add_argument("--token-name", default="cli")
    s.set_defaults(fn=add_user)
    sub.add_parser("list-orgs").set_defaults(fn=list_orgs)
    s = sub.add_parser("suspend-org")
    s.add_argument("--org-id", required=True)
    s.add_argument("--resume", action="store_true")
    s.set_defaults(fn=suspend_org)
    s = sub.add_parser("cancel-active")
    s.add_argument("--org-id")
    s.set_defaults(fn=cancel_active)
    s = sub.add_parser("revoke-tokens")
    s.add_argument("--email", required=True)
    s.set_defaults(fn=revoke_tokens)
    s = sub.add_parser("set-repo-commands")
    s.add_argument("--repo", required=True)
    s.add_argument("--test")
    s.add_argument("--lint")
    s.add_argument("--typecheck")
    s.set_defaults(fn=set_repo_commands)
    sub.add_parser("gen-encryption-key").set_defaults(fn=gen_encryption_key)
    sub.add_parser("reencrypt-credentials").set_defaults(fn=reencrypt_credentials)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
