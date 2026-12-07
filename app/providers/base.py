"""Provider-neutral model interface (spec 14, NFR-09)."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel

CAPABILITIES = {
    "fast_classification",
    "repository_reasoning",
    "planning",
    "code_generation",
    "failure_diagnosis",
    "independent_review",
}
# Capabilities where a silent model switch is not acceptable (spec 14).
NO_FALLBACK_CAPABILITIES = {"independent_review"}
DEFAULT_EFFORT = {
    "fast_classification": "low",
    "repository_reasoning": "high",
    "planning": "high",
    "code_generation": "high",
    "failure_diagnosis": "high",
    "independent_review": "high",
}


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class ModelRefusal(ProviderError):
    def __init__(self, message: str, category: str | None = None):
        super().__init__(message, retryable=False)
        self.category = category


class OutputValidationError(ProviderError):
    pass


@dataclass
class ModelRequest:
    capability: str
    system: str
    messages: list[dict]  # [{"role": "user"|"assistant", "content": str}]
    output_model: type[BaseModel] | None = None
    max_tokens: int = 16000
    effort: str | None = None
    allow_fallback: bool = True
    metadata: dict = field(default_factory=dict)


@dataclass
class ModelResponse:
    text: str
    provider: str
    model: str  # model that actually served the response
    requested_model: str
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str | None = None
    fallback_used: bool = False
    data: Any = None  # validated pydantic instance when output_model was given
    request_id: str | None = None


class Provider(Protocol):
    name: str

    def complete(self, request: ModelRequest, model: str) -> ModelResponse: ...


def strict_json_schema(model: type[BaseModel]) -> dict:
    """Pydantic schema -> self-contained strict schema (refs inlined, closed objects, all required)."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                ref = node["$ref"].split("/")[-1]
                return walk(copy.deepcopy(defs[ref]))
            node = {k: walk(v) for k, v in node.items() if k not in ("title", "default")}
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            return node
        if isinstance(node, list):
            return [walk(n) for n in node]
        return node

    return walk(schema)
