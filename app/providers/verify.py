"""Cheap, read-only key verification (lists models; no tokens are generated or billed)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class VerifyResult:
    ok: bool
    reason: str  # "verified" | "rejected" | "unreachable"


def verify_provider_key(provider: str, api_key: str, base_url: str | None = None,
                        timeout: float = 15.0) -> VerifyResult:
    try:
        if provider == "anthropic":
            import anthropic

            client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=0)
            try:
                client.models.list(limit=1)
            except anthropic.AuthenticationError:
                return VerifyResult(False, "rejected")
            except anthropic.PermissionDeniedError:
                return VerifyResult(False, "rejected")
            except anthropic.APIConnectionError:
                return VerifyResult(False, "unreachable")
            return VerifyResult(True, "verified")
        from app.providers.registry import PROVIDER_SPECS

        spec = PROVIDER_SPECS.get(provider)
        if spec is not None and spec.kind != "anthropic":
            import openai

            client = openai.OpenAI(api_key=api_key, base_url=base_url or spec.base_url, timeout=timeout,
                                   max_retries=0)
            try:
                client.models.list()
            # Some providers (e.g. Gemini) answer an invalid key with 400 rather than 401.
            except (openai.AuthenticationError, openai.PermissionDeniedError, openai.BadRequestError):
                return VerifyResult(False, "rejected")
            except openai.APIConnectionError:
                return VerifyResult(False, "unreachable")
            return VerifyResult(True, "verified")
    except Exception:  # never surface provider error text (it can echo request data)
        return VerifyResult(False, "unreachable")
    raise ValueError(f"unknown provider {provider!r}")
