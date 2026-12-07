"""Webhook signature verification and API token helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets


def compute_github_signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_github_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    """Verify X-Hub-Signature-256 over the exact raw request bytes (constant-time)."""
    if not secret or not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = compute_github_signature(secret, body)
    return hmac.compare_digest(expected.encode(), signature_header.strip().encode())


def generate_api_token() -> str:
    return "dp_" + secrets.token_urlsafe(32)


def hash_api_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- passwords (stdlib scrypt)
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b64(salt)}${b64(digest)}"


# Verified against when the account doesn't exist, so response time doesn't reveal which emails are registered.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def verify_password(password: str, stored: str | None) -> bool:
    try:
        algo, n, r, p, salt, digest = (stored or _DUMMY_HASH).split("$")
        if algo != "scrypt":
            return False
        actual = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
        ok = hmac.compare_digest(actual, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False
    return ok and stored is not None
