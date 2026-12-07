"""OpenAI provider (Chat Completions with strict JSON-schema output)."""

from __future__ import annotations

import openai

from app.providers.base import ModelRefusal, ModelRequest, ModelResponse, ProviderError, strict_json_schema


class OpenAIProvider:
    name = "openai"
    supports_json_schema = True

    def __init__(self, api_key: str | None, base_url: str | None = None, timeout: float = 600.0,
                 max_retries: int = 2, client: openai.OpenAI | None = None):
        self.client = client or openai.OpenAI(api_key=api_key, base_url=base_url, timeout=timeout,
                                              max_retries=max_retries)

    def _response_format(self, request: ModelRequest) -> dict | None:
        if request.output_model is None:
            return None
        return {
            "type": "json_schema",
            "json_schema": {"name": request.output_model.__name__, "strict": True,
                            "schema": strict_json_schema(request.output_model)},
        }

    def complete(self, request: ModelRequest, model: str) -> ModelResponse:
        messages = [{"role": "system", "content": request.system}, *request.messages]
        kwargs: dict = {"model": model, "messages": messages, "max_completion_tokens": request.max_tokens}
        fmt = self._response_format(request)
        if fmt:
            kwargs["response_format"] = fmt
        try:
            resp = self.client.chat.completions.create(**kwargs)
        except openai.RateLimitError as e:
            raise ProviderError(f"{self.name} rate limited", retryable=True) from e
        except openai.APIStatusError as e:
            raise ProviderError(f"{self.name} HTTP {e.status_code}", retryable=e.status_code >= 500) from e
        except openai.APIConnectionError as e:
            raise ProviderError(f"{self.name} connection error", retryable=True) from e
        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            raise ModelRefusal(choice.message.refusal)
        if choice.finish_reason == "length":
            raise ProviderError("model output hit max tokens")
        usage = resp.usage
        return ModelResponse(
            text=choice.message.content or "",
            provider=self.name,
            model=resp.model,
            requested_model=model,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
            stop_reason=choice.finish_reason,
        )
