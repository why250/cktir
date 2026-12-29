"""Stdlib-only LLM provider adapters for Experiments C & D (zero 3rd-party runtime deps)."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

TokenSource = Literal["usage", "heuristic:char_div_4"]
_RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class LlmResponse:
    """Normalized completion payload with token accounting and latency timing."""

    text: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float = 0.0
    token_source: TokenSource = "heuristic:char_div_4"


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
        seed: int | None = None,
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
        seed: int | None = None,
    ) -> LlmResponse:
        _ = (temperature, seed)
        t0 = time.perf_counter()
        self._calls += 1
        text = self._responder(system, messages, self._calls)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        prompt_chars = len(system) + sum(len(m.get("content", "")) for m in messages)
        return LlmResponse(
            text=text,
            prompt_tokens=max(1, round(prompt_chars / 4)),
            completion_tokens=max(1, round(len(text) / 4)),
            latency_ms=round(elapsed_ms, 3),
            token_source="heuristic:char_div_4",
        )


def _post_json(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout: int = 90,
    *,
    max_retries: int = 3,
    base_backoff_s: float = 1.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """POST JSON with exponential backoff retry on HTTP 429/5xx and transient network errors."""
    data_bytes = json.dumps(body).encode("utf-8")
    req_headers = {"Content-Type": "application/json", **headers}
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, data=data_bytes, method="POST", headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code not in _RETRYABLE_HTTP_CODES or attempt >= max_retries:
                raise
            sleep_fn(base_backoff_s * (2**attempt))
        except (urllib.error.URLError, TimeoutError) as exc:
            last_exc = exc
            if attempt >= max_retries:
                raise
            sleep_fn(base_backoff_s * (2**attempt))
    assert last_exc is not None
    raise last_exc


class OpenAICompatibleProvider:
    """OpenAI / OpenRouter / DeepSeek / local vLLM chat-completions adapter."""

    provider_name = "openai"

    def __init__(self, model_name: str, *, api_key: str | None = None, base_url: str | None = None) -> None:
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAICompatibleProvider")

    def complete(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        seed: int | None = None,
    ) -> LlmResponse:
        payload: dict[str, Any] = {
            "model": self.model_name,
            "temperature": temperature,
            "messages": [{"role": "system", "content": system}, *messages],
        }
        if seed is not None:
            payload["seed"] = seed
        t0 = time.perf_counter()
        data = _post_json(
            f"{self.base_url}/chat/completions",
            {"Authorization": f"Bearer {self.api_key}"},
            payload,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        text = data["choices"][0]["message"]["content"] or ""
        usage = data.get("usage") or {}
        has_usage = "prompt_tokens" in usage and "completion_tokens" in usage
        return LlmResponse(
            text=text,
            prompt_tokens=int(usage["prompt_tokens"]) if has_usage else max(1, len(json.dumps(payload)) // 4),
            completion_tokens=int(usage["completion_tokens"]) if has_usage else max(1, len(text) // 4),
            latency_ms=round(elapsed_ms, 3),
            token_source="usage" if has_usage else "heuristic:char_div_4",
        )


class GeminiProvider:
    """Google Gemini REST API adapter (stdlib urllib)."""

    provider_name = "gemini"

    def __init__(self, model_name: str, *, api_key: str | None = None) -> None:
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is required for GeminiProvider")

    def complete(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        seed: int | None = None,
    ) -> LlmResponse:
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in messages
        ]
        gen_cfg: dict[str, Any] = {"temperature": temperature}
        if seed is not None:
            gen_cfg["seed"] = seed
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_name}:generateContent?key={self.api_key}"
        t0 = time.perf_counter()
        data = _post_json(url, {}, payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts)
        usage = data.get("usageMetadata") or {}
        has_usage = "promptTokenCount" in usage and "candidatesTokenCount" in usage
        return LlmResponse(
            text=text,
            prompt_tokens=int(usage["promptTokenCount"]) if has_usage else max(1, len(json.dumps(payload)) // 4),
            completion_tokens=int(usage["candidatesTokenCount"]) if has_usage else max(1, len(text) // 4),
            latency_ms=round(elapsed_ms, 3),
            token_source="usage" if has_usage else "heuristic:char_div_4",
        )


class AnthropicProvider:
    """Anthropic Messages API adapter (stdlib urllib)."""

    provider_name = "anthropic"

    def __init__(self, model_name: str, *, api_key: str | None = None) -> None:
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for AnthropicProvider")

    def complete(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        seed: int | None = None,
    ) -> LlmResponse:
        _ = seed  # Anthropic Messages API does not accept a seed parameter
        payload = {
            "model": self.model_name,
            "max_tokens": 4096,
            "temperature": temperature,
            "system": system,
            "messages": messages,
        }
        t0 = time.perf_counter()
        data = _post_json(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
            payload,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage") or {}
        has_usage = "input_tokens" in usage and "output_tokens" in usage
        return LlmResponse(
            text=text,
            prompt_tokens=int(usage["input_tokens"]) if has_usage else max(1, len(json.dumps(payload)) // 4),
            completion_tokens=int(usage["output_tokens"]) if has_usage else max(1, len(text) // 4),
            latency_ms=round(elapsed_ms, 3),
            token_source="usage" if has_usage else "heuristic:char_div_4",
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
