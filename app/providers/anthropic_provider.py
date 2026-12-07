"""Anthropic (Claude) provider using the official SDK.

- Structured output via `output_config.format` (forced tool_choice is rejected on current models).
- Streaming + get_final_message() so long outputs don't hit HTTP timeouts.
- Adaptive thinking is the default on current models; depth is controlled with `effort`.
- Server-side refusal fallback is opt-in per request and disabled for security reviews.
"""

from __future__ import annotations

import anthropic

from app.providers.base import (
    ModelRefusal,
    ModelRequest,
    ModelResponse,
    ProviderError,
    strict_json_schema,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str | None = None, timeout: float = 600.0, max_retries: int = 2,
                 client: anthropic.Anthropic | None = None):
        # api_key=None lets the SDK resolve ANTHROPIC_API_KEY / an `ant auth login` profile.
        self.client = client or anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=max_retries)

    def complete(self, request: ModelRequest, model: str) -> ModelResponse:
        output_config: dict = {}
        if request.effort:
            output_config["effort"] = request.effort
        if request.output_model is not None:
            output_config["format"] = {"type": "json_schema", "schema": strict_json_schema(request.output_model)}
        kwargs: dict = {
            "model": model,
            "max_tokens": request.max_tokens,
            "system": [{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}],
            "messages": request.messages,
        }
        if output_config:
            kwargs["output_config"] = output_config
        if request.allow_fallback:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        try:
            with self.client.beta.messages.stream(**kwargs) as stream:
                msg = stream.get_final_message()
        except anthropic.RateLimitError as e:
            raise ProviderError(f"anthropic rate limited: {e.message}", retryable=True) from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"anthropic HTTP {e.status_code}: {e.message}",
                                retryable=e.status_code >= 500) from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("anthropic connection error", retryable=True) from e

        if msg.stop_reason == "refusal":
            details = getattr(msg, "stop_details", None)
            raise ModelRefusal("model declined the request", getattr(details, "category", None))
        if msg.stop_reason == "max_tokens":
            raise ProviderError("model output hit max_tokens", retryable=False)

        text = "".join(b.text for b in msg.content if b.type == "text")
        iterations = getattr(msg.usage, "iterations", None) or []
        fallback = any(getattr(i, "type", None) == "fallback_message" for i in iterations)
        usage = msg.usage
        return ModelResponse(
            text=text,
            provider=self.name,
            model=msg.model,
            requested_model=model,
            input_tokens=(usage.input_tokens or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0)
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0),
            output_tokens=usage.output_tokens or 0,
            stop_reason=msg.stop_reason,
            fallback_used=fallback,
            request_id=getattr(msg, "_request_id", None),
        )
