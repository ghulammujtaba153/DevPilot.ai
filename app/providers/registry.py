"""Supported model providers. Adding a provider = adding one entry here (no other code changes),
as long as it speaks the Anthropic API or an OpenAI-compatible Chat Completions API.

kind:
  anthropic      - native Anthropic SDK (structured outputs, effort, server-side fallback)
  openai_strict  - OpenAI-compatible with strict JSON-schema response_format
  openai_json    - OpenAI-compatible JSON mode; the schema is put in the system prompt and the
                   gateway validates the result with pydantic (works on most compatible endpoints)

Example model names are hints for the console only; any model the provider offers may be routed.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    label: str
    kind: str
    base_url: str | None
    key_url: str
    key_format: str
    example_models: tuple[str, ...]
    notes: str = ""
    extra_base_urls: tuple[str, ...] = field(default_factory=tuple)


PROVIDER_SPECS: dict[str, ProviderSpec] = {s.name: s for s in [
    ProviderSpec(
        "anthropic", "Anthropic (Claude)", "anthropic", None,
        "https://console.anthropic.com/settings/keys", "starts with sk-ant-",
        ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"),
        "Default provider. Best tested with DevPilot's structured outputs.",
    ),
    ProviderSpec(
        "openai", "OpenAI", "openai_strict", "https://api.openai.com/v1",
        "https://platform.openai.com/api-keys", "starts with sk-",
        ("gpt-5", "gpt-5-mini"),
    ),
    ProviderSpec(
        "gemini", "Google Gemini", "openai_json", "https://generativelanguage.googleapis.com/v1beta/openai",
        "https://aistudio.google.com/apikey", "starts with AIza",
        ("gemini-2.5-pro", "gemini-2.5-flash"),
        "Uses Gemini's OpenAI-compatible endpoint with a Google AI Studio key.",
    ),
    ProviderSpec(
        "qwen", "Alibaba Qwen (DashScope)", "openai_json", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "https://modelstudio.console.alibabacloud.com/?tab=playground#/api-key", "starts with sk-",
        ("qwen-max", "qwen-plus"),
        "International endpoint by default; choose the China endpoint as base URL if your key is from there.",
        extra_base_urls=("https://dashscope.aliyuncs.com/compatible-mode/v1",),
    ),
    ProviderSpec(
        "deepseek", "DeepSeek", "openai_json", "https://api.deepseek.com",
        "https://platform.deepseek.com/api_keys", "starts with sk-",
        ("deepseek-chat", "deepseek-reasoner"),
    ),
    ProviderSpec(
        "mistral", "Mistral AI", "openai_json", "https://api.mistral.ai/v1",
        "https://console.mistral.ai/api-keys", "32-character key",
        ("mistral-large-latest", "codestral-latest"),
    ),
    ProviderSpec(
        "xai", "xAI (Grok)", "openai_json", "https://api.x.ai/v1",
        "https://console.x.ai", "starts with xai-",
        ("grok-4",),
    ),
]}

PROVIDERS: tuple[str, ...] = tuple(PROVIDER_SPECS)

# Shown in the console's routing editor and help.
CAPABILITY_HELP: dict[str, str] = {
    "fast_classification": "Quick triage: is the issue clear, safe and in scope? A small, cheap model is ideal.",
    "repository_reasoning": "Understands the issue against the codebase and picks relevant files.",
    "planning": "Writes the implementation plan (files, steps, tests). Benefits from the strongest model.",
    "code_generation": "Writes the actual code changes. Benefits from the strongest coding model.",
    "failure_diagnosis": "Reads failing test output and proposes a repair.",
    "independent_review": "Reviews the final diff with fresh eyes. Use a DIFFERENT model than code_generation.",
}


def default_base_urls(name: str) -> list[str]:
    spec = PROVIDER_SPECS[name]
    return [u for u in (spec.base_url, *spec.extra_base_urls) if u]
