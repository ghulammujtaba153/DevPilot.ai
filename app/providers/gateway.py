"""Model gateway: capability routing, output validation, budgets and usage reporting."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from app.config import Settings
from app.providers.base import (
    CAPABILITIES,
    DEFAULT_EFFORT,
    NO_FALLBACK_CAPABILITIES,
    ModelRequest,
    ModelResponse,
    OutputValidationError,
    Provider,
    ProviderError,
)


class BudgetExceeded(Exception):
    pass


@dataclass
class TokenBudget:
    limit: int
    used: int = 0

    def check(self) -> None:
        if self.used >= self.limit:
            raise BudgetExceeded(f"token budget exhausted ({self.used}/{self.limit})")

    def add(self, n: int) -> None:
        self.used += n


@dataclass
class UsageEvent:
    capability: str
    provider: str
    requested_model: str
    served_model: str
    input_tokens: int
    output_tokens: int
    fallback_used: bool
    duration_seconds: float


@dataclass
class ModelGateway:
    settings: Settings
    providers: dict[str, Provider]
    routing: dict[str, str] = field(default_factory=dict)
    on_usage: Callable[[UsageEvent], None] | None = None
    max_attempts: int = 3
    credential_sources: dict[str, str] = field(default_factory=dict)  # provider -> organization|platform

    def __post_init__(self):
        if not self.routing:
            self.routing = dict(self.settings.model_routing)

    def route(self, capability: str) -> tuple[str, str]:
        if capability not in CAPABILITIES:
            raise ValueError(f"unknown capability {capability!r}")
        target = self.routing.get(capability)
        if not target or ":" not in target:
            raise ProviderError(f"no route configured for capability {capability!r}")
        provider, model = target.split(":", 1)
        if provider not in self.providers:
            raise ProviderError(f"provider {provider!r} is not enabled")
        return provider, model

    def complete(self, request: ModelRequest, budget: TokenBudget | None = None) -> ModelResponse:
        if budget:
            budget.check()
        provider_name, model = self.route(request.capability)
        provider = self.providers[provider_name]
        if request.effort is None:
            request.effort = DEFAULT_EFFORT.get(request.capability)
        if request.capability in NO_FALLBACK_CAPABILITIES:
            request.allow_fallback = False

        for corrective in (False, True):  # at most one corrective retry for schema-invalid output
            resp = self._call_with_retries(provider, request, model, budget)
            if request.output_model is None:
                return resp
            try:
                resp.data = request.output_model.model_validate_json(_extract_json(resp.text))
                return resp
            except (ValidationError, ValueError) as e:
                if corrective:
                    raise OutputValidationError(
                        f"{request.capability} output failed schema validation after a corrective retry") from e
                if budget:
                    budget.check()
                # Tell the model what was wrong (the error text is ours, not untrusted content).
                request = ModelRequest(**{**request.__dict__, "messages": [
                    *request.messages,
                    {"role": "assistant", "content": resp.text[:4000] or "(empty)"},
                    {"role": "user", "content": "That output did not match the required JSON schema. "
                                                f"Validation errors: {str(e)[:1500]}. Return corrected JSON only."},
                ]})
        raise AssertionError("unreachable")

    def _call_with_retries(self, provider: Provider, request: ModelRequest, model: str,
                           budget: TokenBudget | None) -> ModelResponse:
        """Retries only transient provider/network failures, with backoff."""
        for attempt in range(self.max_attempts):
            start = time.monotonic()
            try:
                resp = provider.complete(request, model)
            except ProviderError as e:
                if not e.retryable or attempt == self.max_attempts - 1:
                    raise
                time.sleep(min(2 ** attempt, 10))
                continue
            self._account(request, resp, time.monotonic() - start, budget)
            return resp
        raise ProviderError("model call failed")

    def _account(self, request: ModelRequest, resp: ModelResponse, seconds: float, budget: TokenBudget | None):
        if budget:
            budget.add(resp.input_tokens + resp.output_tokens)
        if self.on_usage:
            self.on_usage(UsageEvent(
                capability=request.capability, provider=resp.provider, requested_model=resp.requested_model,
                served_model=resp.model, input_tokens=resp.input_tokens, output_tokens=resp.output_tokens,
                fallback_used=resp.fallback_used or resp.model != resp.requested_model,
                duration_seconds=round(seconds, 3),
            ))


def _extract_json(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    start = min((i for i in (t.find("{"), t.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise ValueError("no JSON object found in model output")
    return t[start:]


@dataclass
class ProviderKey:
    """Resolved credential for one provider. api_key=None means 'SDK ambient credentials' (dev only)."""

    api_key: str | None
    base_url: str | None = None
    source: str = "platform"  # organization | platform

    def __repr__(self) -> str:  # never print the key
        return f"ProviderKey(source={self.source!r}, base_url={self.base_url!r})"


def platform_keys(settings: Settings) -> dict[str, ProviderKey]:
    keys: dict[str, ProviderKey] = {"anthropic": ProviderKey(
        settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None)}
    if settings.openai_api_key:
        keys["openai"] = ProviderKey(settings.openai_api_key.get_secret_value())
    if settings.qwen_api_key:
        keys["qwen"] = ProviderKey(settings.qwen_api_key.get_secret_value(), base_url=settings.qwen_base_url)
    if settings.gemini_api_key:
        keys["gemini"] = ProviderKey(settings.gemini_api_key.get_secret_value())
    return keys


def build_gateway(settings: Settings, on_usage: Callable[[UsageEvent], None] | None = None,
                  *, routing: dict[str, str] | None = None,
                  keys: dict[str, ProviderKey] | None = None) -> ModelGateway:
    """Enable only providers that are routed to AND have a credential.

    `keys` defaults to the platform credentials from settings (single-tenant/dev). Multi-tenant
    callers pass the organization's resolved keys (app.services.credentials.build_gateway_for_org).
    """
    routing = dict(routing or settings.model_routing)
    keys = platform_keys(settings) if keys is None else keys
    providers: dict[str, Provider] = {}
    used = {t.split(":", 1)[0] for t in routing.values()}
    timeout, retries = settings.model_timeout_seconds, settings.model_max_retries
    from app.providers.registry import PROVIDER_SPECS

    for name in sorted(used & keys.keys()):
        spec, k = PROVIDER_SPECS.get(name), keys[name]
        if spec is None:
            continue
        if spec.kind == "anthropic":
            from app.providers.anthropic_provider import AnthropicProvider

            providers[name] = AnthropicProvider(k.api_key, timeout, retries)
        elif spec.kind == "openai_strict":
            from app.providers.openai_provider import OpenAIProvider

            providers[name] = OpenAIProvider(k.api_key, base_url=k.base_url or spec.base_url, timeout=timeout,
                                             max_retries=retries)
            providers[name].name = name
        else:
            from app.providers.qwen_provider import OpenAICompatibleJSONProvider

            base = k.base_url or (settings.qwen_base_url if name == "qwen" else spec.base_url)
            providers[name] = OpenAICompatibleJSONProvider(k.api_key, base_url=base, timeout=timeout,
                                                           max_retries=retries, name=name)
    if "fake" in used:
        from app.providers.fake_provider import FakeProvider

        providers["fake"] = FakeProvider()
    return ModelGateway(settings=settings, providers=providers, routing=routing, on_usage=on_usage)
