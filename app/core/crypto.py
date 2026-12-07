"""Envelope-style encryption for tenant secrets (provider API keys).

AES-256-GCM with a keyring: the first key encrypts, every key can decrypt, so keys can be rotated
without downtime (`scripts/admin.py reencrypt-credentials`). The associated data binds each
ciphertext to its organization + provider, so a ciphertext copied into another tenant's row (or
another provider slot) fails to decrypt instead of leaking a key across tenants.

In production, load the keyring from a KMS-backed secrets manager; never store it in the database.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = "v1"


class CryptoNotConfigured(RuntimeError):
    pass


class DecryptionError(RuntimeError):
    pass


def generate_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def _key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:12]


class Keyring:
    def __init__(self, encoded_keys: str | None):
        keys: list[bytes] = []
        for raw in (encoded_keys or "").split(","):
            raw = raw.strip()
            if not raw:
                continue
            k = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
            if len(k) != 32:
                raise ValueError("each credentials encryption key must be 32 bytes (base64url)")
            keys.append(k)
        self._keys = {_key_id(k): k for k in keys}
        self._primary = _key_id(keys[0]) if keys else None

    @property
    def configured(self) -> bool:
        return self._primary is not None

    @property
    def primary_id(self) -> str:
        if self._primary is None:
            raise CryptoNotConfigured("DEVPILOT_CREDENTIALS_ENCRYPTION_KEYS is not set")
        return self._primary

    def encrypt(self, plaintext: str, aad: str) -> str:
        kid = self.primary_id
        nonce = os.urandom(12)
        ct = AESGCM(self._keys[kid]).encrypt(nonce, plaintext.encode(), aad.encode())
        return f"{VERSION}.{kid}.{base64.urlsafe_b64encode(nonce + ct).decode()}"

    def decrypt(self, token: str, aad: str) -> str:
        try:
            version, kid, body = token.split(".", 2)
        except ValueError as e:
            raise DecryptionError("malformed ciphertext") from e
        if version != VERSION:
            raise DecryptionError("unsupported ciphertext version")
        key = self._keys.get(kid)
        if key is None:
            if not self.configured:
                raise CryptoNotConfigured("DEVPILOT_CREDENTIALS_ENCRYPTION_KEYS is not set")
            raise DecryptionError("ciphertext was encrypted with a key that is not in the keyring")
        raw = base64.urlsafe_b64decode(body)
        try:
            return AESGCM(key).decrypt(raw[:12], raw[12:], aad.encode()).decode()
        except InvalidTag as e:
            raise DecryptionError("ciphertext failed authentication") from e

    @staticmethod
    def key_id_of(token: str) -> str | None:
        parts = token.split(".", 2)
        return parts[1] if len(parts) == 3 else None
