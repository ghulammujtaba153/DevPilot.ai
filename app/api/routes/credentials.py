"""Self-service credentials: org admins manage their own model-provider keys and routing.

Secrets are write-only: the API accepts a key, encrypts it, and only ever returns a hint
(e.g. `sk-ant-…a1b2`). Every change is written to security_events (without the key).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.orm import Session

from app.api.dependencies import Principal, current_principal, get_db, get_settings_dep, require_role
from app.config import Settings
from app.core.crypto import CryptoNotConfigured, DecryptionError
from app.db.models import Organization
from app.db.models.base import utcnow
from app.providers.verify import VerifyResult, verify_provider_key
from app.services import credentials as creds
from app.services.audit import security_event

router = APIRouter(prefix="/organizations/{org_id}")
catalog_router = APIRouter()
Verifier = Callable[[str, str, "str | None"], VerifyResult]


def get_verifier(request: Request) -> Verifier:
    return getattr(request.app.state, "credential_verifier", None) or verify_provider_key


class CredentialIn(BaseModel):
    api_key: SecretStr
    base_url: str | None = Field(default=None, max_length=300)
    verify: bool = True


class CredentialOut(BaseModel):
    provider: str
    configured: bool
    key_hint: str | None = None
    base_url: str | None = None
    status: str | None = None
    last_verified_at: datetime | None = None
    updated_at: datetime | None = None
    required_by_routing: bool
    effective_source: str | None  # organization | platform | None (missing -> tasks will stop)


class RoutingIn(BaseModel):
    routing: dict[str, str] | None = None  # null/{} resets to platform defaults


class RoutingOut(BaseModel):
    overrides: dict[str, str]
    effective: dict[str, str]
    warnings: list[str]


def _org(db: Session, org_id: uuid.UUID) -> Organization:
    org = db.get(Organization, org_id)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    return org


def _require_crypto(settings: Settings) -> None:
    if not creds.keyring(settings).configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "credential storage is not configured on this server "
                            "(operator: set DEVPILOT_CREDENTIALS_ENCRYPTION_KEYS)")


def _check_provider(provider: str) -> None:
    if provider not in creds.PROVIDERS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown provider; expected one of {list(creds.PROVIDERS)}")


def _listing(db: Session, settings: Settings, org: Organization) -> list[CredentialOut]:
    own = {c.provider: c for c in creds.list_credentials(db, org.id)}
    out = []
    for st in creds.provider_statuses(db, settings, org):
        c = own.get(st.provider)
        out.append(CredentialOut(
            provider=st.provider, configured=c is not None, key_hint=c.key_hint if c else None,
            base_url=c.base_url if c else None, status=c.status if c else None,
            last_verified_at=c.last_verified_at if c else None,
            updated_at=(c.updated_at or c.created_at) if c else None,
            required_by_routing=st.required, effective_source=st.source,
        ))
    return out


@router.get("/credentials", response_model=list[CredentialOut])
def list_credentials(org_id: uuid.UUID, db: Session = Depends(get_db),
                     principal: Principal = Depends(current_principal),
                     settings: Settings = Depends(get_settings_dep)):
    require_role(principal, org_id, "admin")
    return _listing(db, settings, _org(db, org_id))


@router.put("/credentials/{provider}", response_model=CredentialOut)
def put_credential(org_id: uuid.UUID, provider: str, body: CredentialIn, db: Session = Depends(get_db),
                   principal: Principal = Depends(current_principal),
                   settings: Settings = Depends(get_settings_dep), verifier: Verifier = Depends(get_verifier)):
    require_role(principal, org_id, "admin")
    _check_provider(provider)
    _require_crypto(settings)
    org = _org(db, org_id)
    actor = f"user:{principal.user.id}"
    try:
        api_key = creds.validate_key(provider, body.api_key.get_secret_value())
        base_url = creds.validate_base_url(settings, provider, body.base_url)
    except creds.CredentialError as e:
        raise HTTPException(422, str(e)) from None
    state = "unverified"
    if body.verify:
        result = verifier(provider, api_key, base_url)
        if not result.ok:
            security_event(db, action="org.credential.verify", decision="deny", actor=actor,
                           organization_id=org_id, reason_code=result.reason, data={"provider": provider})
            db.commit()
            if result.reason == "rejected":
                raise HTTPException(422,
                                    f"{provider} rejected this API key; nothing was saved")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                f"could not reach {provider} to verify the key; nothing was saved. "
                                "Retry, or save with verify=false")
        state = "verified"
    creds.upsert_credential(db, settings, org_id=org_id, provider=provider, api_key=api_key, base_url=base_url,
                            user_id=principal.user.id, status=state, actor=actor)
    db.commit()
    return next(c for c in _listing(db, settings, org) if c.provider == provider)


@router.post("/credentials/{provider}/verify", response_model=CredentialOut)
def verify_credential(org_id: uuid.UUID, provider: str, db: Session = Depends(get_db),
                      principal: Principal = Depends(current_principal),
                      settings: Settings = Depends(get_settings_dep), verifier: Verifier = Depends(get_verifier)):
    require_role(principal, org_id, "admin")
    _check_provider(provider)
    _require_crypto(settings)
    org = _org(db, org_id)
    cred = creds.get_credential(db, org_id, provider)
    if cred is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no credential stored for this provider")
    try:
        api_key = creds.decrypt_credential(settings, cred)
    except (DecryptionError, CryptoNotConfigured):
        raise HTTPException(status.HTTP_409_CONFLICT, "stored credential cannot be decrypted; add it again") from None
    result = verifier(provider, api_key, cred.base_url)
    if result.reason != "unreachable":
        cred.status = "verified" if result.ok else "failed"
        cred.last_verified_at = utcnow() if result.ok else cred.last_verified_at
    security_event(db, action="org.credential.verify", decision="allow" if result.ok else "deny",
                   actor=f"user:{principal.user.id}", organization_id=org_id, reason_code=result.reason,
                   data={"provider": provider})
    db.commit()
    if result.reason == "unreachable":
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"could not reach {provider}")
    return next(c for c in _listing(db, settings, org) if c.provider == provider)


@router.delete("/credentials/{provider}", status_code=204)
def delete_credential(org_id: uuid.UUID, provider: str, db: Session = Depends(get_db),
                      principal: Principal = Depends(current_principal)):
    require_role(principal, org_id, "admin")
    _check_provider(provider)
    if not creds.delete_credential(db, org_id=org_id, provider=provider, actor=f"user:{principal.user.id}"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no credential stored for this provider")
    db.commit()
    return Response(status_code=204)


@router.get("/model-routing", response_model=RoutingOut)
def get_routing(org_id: uuid.UUID, db: Session = Depends(get_db),
                principal: Principal = Depends(current_principal), settings: Settings = Depends(get_settings_dep)):
    require_role(principal, org_id, "member")
    org = _org(db, org_id)
    effective = creds.effective_routing(settings, org)
    return RoutingOut(overrides=(org.settings or {}).get("model_routing") or {}, effective=effective,
                      warnings=creds.routing_warnings(effective))


@router.put("/model-routing", response_model=RoutingOut)
def put_routing(org_id: uuid.UUID, body: RoutingIn, db: Session = Depends(get_db),
                principal: Principal = Depends(current_principal), settings: Settings = Depends(get_settings_dep)):
    require_role(principal, org_id, "admin")
    org = _org(db, org_id)
    try:
        creds.set_routing(db, org, body.routing, actor=f"user:{principal.user.id}")
    except creds.CredentialError as e:
        raise HTTPException(422, str(e)) from None
    db.commit()
    return get_routing(org_id, db, principal, settings)


@catalog_router.get("/providers")
def provider_catalog(settings: Settings = Depends(get_settings_dep)):
    """Public: supported providers, where to get a key, and what each step does (help content)."""
    from app.providers.registry import CAPABILITY_HELP, PROVIDER_SPECS

    return {
        "providers": [
            {"name": s.name, "label": s.label, "key_url": s.key_url, "key_format": s.key_format,
             "example_models": list(s.example_models), "notes": s.notes,
             "default_base_url": s.base_url, "allowed_base_urls": creds.allowed_base_urls(settings, s.name)}
            for s in PROVIDER_SPECS.values()
        ],
        "capabilities": CAPABILITY_HELP,
        "default_routing": settings.model_routing,
    }
