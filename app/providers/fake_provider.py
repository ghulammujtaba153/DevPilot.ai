"""Deterministic provider for tests and offline development."""

from __future__ import annotations

import json
from collections.abc import Callable

from app.providers.base import ModelRequest, ModelResponse


class FakeProvider:
    name = "fake"

    def __init__(self, responder: Callable[[ModelRequest], dict | str] | None = None):
        self.responder = responder
        self.calls: list[ModelRequest] = []
        self.scripted: dict[str, list] = {}

    def script(self, capability: str, *outputs: dict | str) -> FakeProvider:
        self.scripted.setdefault(capability, []).extend(outputs)
        return self

    def complete(self, request: ModelRequest, model: str) -> ModelResponse:
        self.calls.append(request)
        if self.scripted.get(request.capability):
            out = self.scripted[request.capability].pop(0)
        elif self.responder is not None:
            out = self.responder(request)
        else:
            raise AssertionError(f"FakeProvider has no output scripted for '{request.capability}'")
        if callable(out):
            out = out(request)
        text = out if isinstance(out, str) else json.dumps(out)
        prompt_len = len(request.system) + sum(len(str(m["content"])) for m in request.messages)
        return ModelResponse(text=text, provider=self.name, model=model, requested_model=model,
                             input_tokens=prompt_len // 4, output_tokens=len(text) // 4, stop_reason="end_turn")
