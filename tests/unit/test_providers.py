"""T14: provider abstraction, routing, structured output, budgets, fallback accounting."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from app.agents.schemas import ImplementationPlan, ReviewReport
from app.providers.anthropic_provider import AnthropicProvider
from app.providers.base import ModelRefusal, ModelRequest, ProviderError, strict_json_schema
from app.providers.fake_provider import FakeProvider
from app.providers.gateway import BudgetExceeded, ModelGateway, TokenBudget
from app.services.usage import estimate_cost


def test_strict_schema_is_closed_and_self_contained():
    s = strict_json_schema(ReviewReport)
    assert "$defs" not in s and "$ref" not in str(s)
    assert s["additionalProperties"] is False and set(s["required"]) == set(s["properties"])
    item = s["properties"]["findings"]["items"]
    assert item["additionalProperties"] is False and "severity" in item["required"]


def test_routing_by_capability(settings):
    settings.model_routing = {"planning": "fake:m-plan", "independent_review": "fake:m-review"}
    gw = ModelGateway(settings=settings, providers={"fake": FakeProvider()})
    assert gw.route("planning") == ("fake", "m-plan")
    assert gw.route("independent_review") == ("fake", "m-review")
    with pytest.raises(ProviderError):
        gw.route("code_generation")
    with pytest.raises(ValueError):
        gw.route("make_coffee")


def test_disabled_provider_not_routable(settings):
    settings.model_routing = {"planning": "openai:gpt"}
    gw = ModelGateway(settings=settings, providers={"fake": FakeProvider()})
    with pytest.raises(ProviderError):
        gw.route("planning")


def test_budget_enforced(settings):
    settings.model_routing = {"planning": "fake:m"}
    fake = FakeProvider(lambda r: "x" * 4000)
    gw = ModelGateway(settings=settings, providers={"fake": fake})
    budget = TokenBudget(limit=500)
    gw.complete(ModelRequest("planning", "sys", [{"role": "user", "content": "hi"}]), budget)
    with pytest.raises(BudgetExceeded):
        gw.complete(ModelRequest("planning", "sys", [{"role": "user", "content": "hi"}]), budget)


def test_transient_errors_retried_permanent_not(settings, monkeypatch):
    monkeypatch.setattr("app.providers.gateway.time.sleep", lambda s: None)
    settings.model_routing = {"planning": "fake:m"}
    calls = {"n": 0}

    class Flaky:
        name = "fake"

        def complete(self, req, model):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ProviderError("503", retryable=True)
            return FakeProvider(lambda r: "ok").complete(req, model)

    gw = ModelGateway(settings=settings, providers={"fake": Flaky()})
    assert gw.complete(ModelRequest("planning", "s", [{"role": "user", "content": "x"}])).text == "ok"
    assert calls["n"] == 3

    class Broken:
        name = "fake"

        def complete(self, req, model):
            calls["n"] += 1
            raise ProviderError("400", retryable=False)

    calls["n"] = 0
    with pytest.raises(ProviderError):
        ModelGateway(settings=settings, providers={"fake": Broken()}).complete(
            ModelRequest("planning", "s", [{"role": "user", "content": "x"}]))
    assert calls["n"] == 1


def test_usage_reported_and_review_never_falls_back(settings):
    settings.model_routing = {"independent_review": "fake:rev"}
    events = []
    fake = FakeProvider(lambda r: "{}")
    gw = ModelGateway(settings=settings, providers={"fake": fake}, on_usage=events.append)
    gw.complete(ModelRequest("independent_review", "review system", [{"role": "user", "content": "x" * 400}]))
    assert fake.calls[0].allow_fallback is False and fake.calls[0].effort == "high"
    assert events[0].served_model == "rev" and events[0].input_tokens > 0


def test_cost_estimates():
    assert float(estimate_cost("claude-opus-5-5", 1_000_000, 1_000_000)) == 24.0
    assert float(estimate_cost("unknown", 10, 10)) == 0.0


# ---------------------------------------------------------------- Anthropic adapter (mocked SDK)


def _fake_client(message, captured):
    @contextmanager
    def stream(**kwargs):
        captured.update(kwargs)
        yield SimpleNamespace(get_final_message=lambda: message)

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))


def _msg(text, stop="end_turn", model="claude-opus-5-5", iterations=None):
    usage = SimpleNamespace(input_tokens=100, output_tokens=50, cache_read_input_tokens=10,
                            cache_creation_input_tokens=0, iterations=iterations)
    return SimpleNamespace(content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)],
                           stop_reason=stop, model=model, usage=usage, stop_details=None)


def test_anthropic_uses_output_config_format_not_forced_tools():
    captured = {}
    p = AnthropicProvider(client=_fake_client(_msg('{"a":1}'), captured))
    req = ModelRequest("planning", "sys", [{"role": "user", "content": "x"}], output_model=ImplementationPlan,
                       effort="high")
    resp = p.complete(req, "claude-opus-5-5")
    assert captured["output_config"]["format"]["type"] == "json_schema"
    assert captured["output_config"]["effort"] == "high"
    assert "tool_choice" not in captured and "thinking" not in captured and "temperature" not in captured
    assert captured["fallbacks"] == "default"
    assert resp.text == '{"a":1}' and resp.input_tokens == 110 and resp.output_tokens == 50


def test_anthropic_no_fallback_when_disallowed_and_detects_fallback():
    captured = {}
    p = AnthropicProvider(client=_fake_client(
        _msg("x", model="claude-opus-4-8", iterations=[SimpleNamespace(type="fallback_message")]), captured))
    req = ModelRequest("independent_review", "s", [{"role": "user", "content": "x"}], allow_fallback=False)
    resp = p.complete(req, "claude-opus-5-5")
    assert "fallbacks" not in captured and "betas" not in captured
    assert resp.fallback_used and resp.model == "claude-opus-4-8"


def test_anthropic_refusal_raises():
    p = AnthropicProvider(client=_fake_client(_msg("", stop="refusal"), {}))
    with pytest.raises(ModelRefusal):
        p.complete(ModelRequest("planning", "s", [{"role": "user", "content": "x"}]), "claude-opus-5-5")
