"""Per-organization model credentials and routing (multi-tenant bring-your-own-key).

Users (org admins) add their own provider API keys; DevPilot encrypts them, never returns them,
and uses them only for that organization's tasks. Resolution order for each routed provider:

  1. the organization's own credential
  2. the platform credential from settings - only if platform credentials are enabled
  3. otherwise the task stops with needs_human_attention ("credentials: ...") before any model call
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.crypto import Keyring
from app.db.models import Organization, ProviderCredential
from app.db.models.base import utcnow
from app.providers.base import CAPABILITIES
from app.providers.gateway import ModelGateway, ProviderKey, build_gateway, platform_keys
from app.providers.registry import PROVIDERS, default_base_urls
from app.services.audit import security_event

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,99}$")
_KEY_RE = re.compile(r"^[\x21-\x7e]{16,512}$")  # printable ASCII, no whitespace


class CredentialError(ValueError):
    pass


class MissingCredentials(RuntimeError):
    def __init__(self, providers: list[str]):
        self.providers = providers
        super().__init__(
            "credentials: no API key configured for provider(s) "
            f"{', '.join(providers)}; an organization admin must add one (console or "
            "PUT /organizations/{id}/credentials/{provider}), then retry the task"
        )


def _aad(org_id: uuid.UUID, provider: str) -> str:
    return f"devpilot-credential|{org_id}|{provider}"


def keyring(settings: Settings) -> Keyring:
    raw = settings.credentials_encryption_keys.get_secret_value() if settings.credentials_encryption_keys else None
    return Keyring(raw)


def key_hint(api_key: str) -> str:
    prefix = api_key[:7] if api_key.startswith("sk-") else api_key[:4]
    return f"{prefix}…{api_key[-4:]}"


# ------------------------------------------------------------------ validation
def validate_key(provider: str, api_key: str) -> str:
    if provider not in PROVIDERS:
        raise CredentialError(f"unsupported provider {provider!r}")
    api_key = api_key.strip()
    if not _KEY_RE.match(api_key):
        raise CredentialError("API key must be 16-512 printable characters with no spaces")
    return api_key


def validate_base_url(settings: Settings, provider: str, base_url: str | None) -> str | None:
    """Only operator-allowlisted endpoints: a user-supplied URL would otherwise let a tenant point
    the worker at an internal address (SSRF) or exfiltrate prompts to an arbitrary server."""
    if base_url is None or base_url.strip() == "":
        return None
    url = base_url.strip().rstrip("/")
    allowed = allowed_base_urls(settings, provider)
    if url not in allowed:
        raise CredentialError(f"base_url is not allowed for {provider}; allowed: {allowed or 'none'}")
    return url


def allowed_base_urls(settings: Settings, provider: str) -> list[str]:
    urls = default_base_urls(provider) + list(settings.allowed_provider_base_urls.get(provider, []))
    return list(dict.fromkeys(u.rstrip("/") for u in urls))


def validate_routing(routing: dict[str, str]) -> dict[str, str]:
    clean: dict[str, str] = {}
    for cap, target in routing.items():
        if cap not in CAPABILITIES:
            raise CredentialError(f"unknown capability {cap!r}; expected one of {sorted(CAPABILITIES)}")
        if not isinstance(target, str) or ":" not in target:
            raise CredentialError(f"{cap}: target must look like 'provider:model'")
        provider, model = target.split(":", 1)
        if provider not in PROVIDERS:
            raise CredentialError(f"{cap}: provider must be one of {list(PROVIDERS)}")
        if not _MODEL_RE.match(model):
            raise CredentialError(f"{cap}: invalid model name")
        clean[cap] = f"{provider}:{model}"
    return clean


def routing_warnings(effective: dict[str, str]) -> list[str]:
    w = []
    if effective.get("independent_review") == effective.get("code_generation"):
        w.append("independent_review uses the same model as code_generation; the spec recommends a "
                 "different model or provider so the reviewer is independent")
    return w


# ------------------------------------------------------------------ routing
def effective_routing(settings: Settings, org: Organization) -> dict[str, str]:
    overrides = (org.settings or {}).get("model_routing") or {}
    return {**settings.model_routing, **overrides}


def set_routing(session: Session, org: Organization, routing: dict[str, str] | None, *, actor: str) -> None:
    clean = validate_routing(routing) if routing else {}
    org.settings = {**(org.settings or {}), "model_routing": clean}
    security_event(session, action="org.model_routing.update", decision="allow", actor=actor,
                   organization_id=org.id, data={"routing": clean})


# ------------------------------------------------------------------ credentials CRUD
def list_credentials(session: Session, org_id: uuid.UUID) -> list[ProviderCredential]:
    return list(session.scalars(select(ProviderCredential).where(ProviderCredential.organization_id == org_id)
                                .order_by(ProviderCredential.provider)))


def get_credential(session: Session, org_id: uuid.UUID, provider: str) -> ProviderCredential | None:
    return session.scalar(select(ProviderCredential).where(ProviderCredential.organization_id == org_id,
                                                           ProviderCredential.provider == provider))


def upsert_credential(session: Session, settings: Settings, *, org_id: uuid.UUID, provider: str, api_key: str,
                      base_url: str | None, user_id: uuid.UUID | None, status: str,
                      actor: str) -> ProviderCredential:
    api_key = validate_key(provider, api_key)
    base_url = validate_base_url(settings, provider, base_url)
    ciphertext = keyring(settings).encrypt(api_key, _aad(org_id, provider))
    cred = get_credential(session, org_id, provider)
    now = utcnow()
    if cred is None:
        cred = ProviderCredential(organization_id=org_id, provider=provider, created_by=user_id,
                                  ciphertext=ciphertext, key_hint=key_hint(api_key))
        session.add(cred)
        action = "org.credential.create"
    else:
        action = "org.credential.replace"
    cred.ciphertext, cred.key_hint, cred.base_url = ciphertext, key_hint(api_key), base_url
    cred.status, cred.updated_by, cred.updated_at = status, user_id, now
    cred.last_verified_at = now if status == "verified" else None
    security_event(session, action=action, decision="allow", actor=actor, organization_id=org_id,
                   data={"provider": provider, "key_hint": cred.key_hint, "status": status})
    return cred


def delete_credential(session: Session, *, org_id: uuid.UUID, provider: str, actor: str) -> bool:
    cred = get_credential(session, org_id, provider)
    if cred is None:
        return False
    session.delete(cred)
    security_event(session, action="org.credential.delete", decision="allow", actor=actor,
                   organization_id=org_id, data={"provider": provider, "key_hint": cred.key_hint})
    return True


def decrypt_credential(settings: Settings, cred: ProviderCredential) -> str:
    return keyring(settings).decrypt(cred.ciphertext, _aad(cred.organization_id, cred.provider))


def reencrypt_all(session: Session, settings: Settings) -> int:
    """Re-encrypt every credential with the primary key (after adding a new key to the keyring)."""
    ring, n = keyring(settings), 0
    for cred in session.scalars(select(ProviderCredential)):
        if Keyring.key_id_of(cred.ciphertext) != ring.primary_id:
            aad = _aad(cred.organization_id, cred.provider)
            cred.ciphertext = ring.encrypt(ring.decrypt(cred.ciphertext, aad), aad)
            n += 1
    return n


# ------------------------------------------------------------------ resolution
@dataclass
class ProviderStatus:
    provider: str
    required: bool          # routed to by the effective routing
    source: str | None      # organization | platform | None (missing)


def provider_statuses(session: Session, settings: Settings, org: Organization) -> list[ProviderStatus]:
    used = {t.split(":", 1)[0] for t in effective_routing(settings, org).values()}
    own = {c.provider for c in list_credentials(session, org.id)}
    platform = platform_keys(settings) if settings.platform_credentials_enabled else {}
    out = []
    for p in PROVIDERS:
        source = "organization" if p in own else ("platform" if p in platform else None)
        out.append(ProviderStatus(p, p in used, source))
    return out


def resolve_keys(session: Session, settings: Settings, org: Organization) -> tuple[dict[str, str], dict]:
    """Returns (routing, keys) for the org, raising MissingCredentials if a routed provider has none."""
    routing = effective_routing(settings, org)
    used = {t.split(":", 1)[0] for t in routing.values()} - {"fake"}
    own = {c.provider: c for c in list_credentials(session, org.id)}
    platform = platform_keys(settings) if settings.platform_credentials_enabled else {}
    keys: dict[str, ProviderKey] = {}
    missing = []
    for p in sorted(used):
        if p in own:
            c = own[p]
            keys[p] = ProviderKey(decrypt_credential(settings, c), base_url=c.base_url, source="organization")
        elif p in platform:
            keys[p] = platform[p]
        else:
            missing.append(p)
    if missing:
        raise MissingCredentials(missing)
    return routing, keys


def build_gateway_for_org(session: Session, settings: Settings, org_id: uuid.UUID) -> ModelGateway:
    org = session.get(Organization, org_id)
    if org is None:
        raise MissingCredentials(["(unknown organization)"])
    routing, keys = resolve_keys(session, settings, org)
    gw = build_gateway(settings, routing=routing, keys=keys)
    gw.credential_sources = {p: k.source for p, k in keys.items()}
    return gw
