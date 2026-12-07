"""OpenAI-compatible providers that use JSON mode (Qwen, Gemini, DeepSeek, Mistral, xAI, ...).

Compatible endpoints vary in JSON-schema support, so this uses JSON mode with the schema
embedded in the system prompt; the gateway validates the result with pydantic either way.
"""

from __future__ import annotations

import json

from app.providers.base import ModelRequest, strict_json_schema
from app.providers.openai_provider import OpenAIProvider


class OpenAICompatibleJSONProvider(OpenAIProvider):
    name = "openai_compatible"

    def __init__(self, *args, name: str | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        if name:
            self.name = name

    def _response_format(self, request: ModelRequest) -> dict | None:
        return {"type": "json_object"} if request.output_model is not None else None

    def complete(self, request: ModelRequest, model: str):
        if request.output_model is not None:
            schema = json.dumps(strict_json_schema(request.output_model))
            system = f"{request.system}\n\nRespond ONLY with JSON matching this schema:\n{schema}"
            request = ModelRequest(**{**request.__dict__, "system": system})
        return super().complete(request, model)


class QwenProvider(OpenAICompatibleJSONProvider):
    name = "qwen"
