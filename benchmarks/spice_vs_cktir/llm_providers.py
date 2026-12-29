"""Stdlib-only LLM provider adapters for Experiment C (zero 3rd-party runtime deps)."""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class LlmResponse:
    """Normalized completion payload with token accounting."""

    text: str
    prompt_tokens: int
    completion_tokens: int


class LlmProvider(Protocol):
    """Minimal provider protocol for controlled-variable A/B evaluation."""

    provider_name: str
    model_name: str

    def complete(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
    ) -> LlmResponse: ...


class MockLlmProvider:
    """Deterministic scripted provider for zero-cost offline CI testing."""

    provider_name = "mock"

    def __init__(
        self,
        responder: Callable[[str, list[dict[str, str]], int], str],
        *,
        model_name: str = "mock-deterministic-v1",
    ) -> None:
        self._responder = responder
        self.model_name = model_name
        self._calls = 0

    def complete(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
    ) -> LlmResponse:
        _ = temperature
        self._calls += 1
        text = self._responder(system, messages, self._calls)
        prompt_chars = len(system) + sum(len(m.get("content", "")) for m in messages)
        return LlmResponse(
            text=text,
            prompt_tokens=max(1, round(prompt_chars / 4)),
            completion_tokens=max(1, round(len(text) / 4)),
        )


def _post_json(url: str, headers: dict[str, str], body: dict[str, Any], timeout: int = 90) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", **headers},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class OpenAICompatibleProvider:
    """OpenAI / OpenRouter / DeepSeek / local vLLM chat-completions adapter."""

    provider_name = "openai"

    def __init__(self, model_name: str, *, api_key: str | None = None, base_url: str | None = None) -> None:
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAICompatibleProvider")

    def complete(self, system: str, messages: list[dict[str, str]], *, temperature: float = 0.0) -> LlmResponse:
        payload = {
            "model": self.model_name,
            "temperature": temperature,
            "messages": [{"role": "system", "content": system}, *messages],
        }
        data = _post_json(
            f"{self.base_url}/chat/completions",
            {"Authorization": f"Bearer {self.api_key}"},
            payload,
        )
        text = data["choices"][0]["message"]["content"] or ""
        usage = data.get("usage") or {}
        return LlmResponse(
            text=text,
            prompt_tokens=int(usage.get("prompt_tokens", max(1, len(json.dumps(payload)) // 4))),
            completion_tokens=int(usage.get("completion_tokens", max(1, len(text) // 4))),
        )


class GeminiProvider:
    """Google Gemini REST API adapter (stdlib urllib)."""

    provider_name = "gemini"

    def __init__(self, model_name: str, *, api_key: str | None = None) -> None:
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is required for GeminiProvider")

    def complete(self, system: str, messages: list[dict[str, str]], *, temperature: float = 0.0) -> LlmResponse:
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in messages
        ]
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": temperature},
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_name}:generateContent?key={self.api_key}"
        data = _post_json(url, {}, payload)
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts)
        usage = data.get("usageMetadata") or {}
        return LlmResponse(
            text=text,
            prompt_tokens=int(usage.get("promptTokenCount", max(1, len(json.dumps(payload)) // 4))),
            completion_tokens=int(usage.get("candidatesTokenCount", max(1, len(text) // 4))),
        )


class AnthropicProvider:
    """Anthropic Messages API adapter (stdlib urllib)."""

    provider_name = "anthropic"

    def __init__(self, model_name: str, *, api_key: str | None = None) -> None:
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for AnthropicProvider")

    def complete(self, system: str, messages: list[dict[str, str]], *, temperature: float = 0.0) -> LlmResponse:
        payload = {
            "model": self.model_name,
            "max_tokens": 4096,
            "temperature": temperature,
            "system": system,
            "messages": messages,
        }
        data = _post_json(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
            payload,
        )
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage") or {}
        return LlmResponse(
            text=text,
            prompt_tokens=int(usage.get("input_tokens", max(1, len(json.dumps(payload)) // 4))),
            completion_tokens=int(usage.get("output_tokens", max(1, len(text) // 4))),
        )


def build_provider(provider: str, model: str) -> LlmProvider:
    """Construct a live LLM provider by name."""
    key = provider.strip().lower()
    if key == "openai":
        return OpenAICompatibleProvider(model)
    if key == "gemini":
        return GeminiProvider(model)
    if key == "anthropic":
        return AnthropicProvider(model)
    raise ValueError(f"Unsupported provider '{provider}'. Expected openai, gemini, or anthropic.")
