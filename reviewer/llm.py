"""LLM provider clients behind one tiny interface.

Every agent calls `llm.chat(messages, json_schema=...)` with OpenAI-style messages
(`system` / `user` / `assistant`). Each provider class translates that to its own API.
Swap providers with LLM_PROVIDER in .env; nothing else in the code changes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

import httpx

from reviewer.config import Settings
from reviewer.models import Usage

RETRYABLE_STATUS = {429, 500, 502, 503, 504}

GEMINI_SAFETY_CATEGORIES = [
    "HARM_CATEGORY_HARASSMENT",
    "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT",
]


class LLMError(Exception):
    pass


@dataclass
class LLMResponse:
    content: str
    finish_reason: str
    usage: Usage


class LLMClient(Protocol):
    def chat(self, messages: list[dict], *, json_schema: dict | None = None, schema_name: str = "output") -> LLMResponse: ...
    def close(self) -> None: ...


def make_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "gemini":
        return GeminiClient(settings)
    if settings.llm_provider == "sarvam":
        return SarvamClient(settings)
    raise LLMError(f"Unknown provider {settings.llm_provider!r}")


class _HttpLLM:
    """Shared HTTP plumbing: retries with exponential backoff, clean error messages."""

    name = "LLM"

    def __init__(self, settings: Settings, headers: dict[str, str], max_retries: int = 3):
        self.settings = settings
        self.max_retries = max_retries
        self._http = httpx.Client(
            base_url=settings.llm_base_url,
            headers={"Content-Type": "application/json", **headers},
            timeout=settings.request_timeout_s,
        )

    def close(self) -> None:
        self._http.close()

    def _post_with_retries(self, path: str, body: dict) -> dict:
        last_error = "unknown error"
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._http.post(path, json=body)
            except httpx.TransportError as exc:
                last_error = f"network error: {exc}"
                self._backoff(attempt, None)
                continue

            if resp.status_code in RETRYABLE_STATUS:
                last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
                self._backoff(attempt, resp.headers.get("retry-after"))
                continue
            if resp.status_code == 402:
                raise LLMError(f"{self.name}: no credits left (HTTP 402).")
            if resp.status_code in (401, 403):
                raise LLMError(f"{self.name} rejected the API key (HTTP {resp.status_code}): {resp.text[:300]}")
            if resp.status_code >= 400:
                raise LLMError(f"{self.name} HTTP {resp.status_code}: {resp.text[:800]}")
            return resp.json()

        raise LLMError(f"{self.name} request failed after {self.max_retries + 1} attempts: {last_error}")

    def _backoff(self, attempt: int, retry_after: str | None) -> None:
        if attempt >= self.max_retries:
            return
        try:
            delay = float(retry_after) if retry_after else 0.0
        except ValueError:
            delay = 0.0
        time.sleep(max(delay, 2.0 * (2**attempt)))  # 2s, 4s, 8s ...


# --------------------------------------------------------------------------- Gemini


def inline_refs(schema: dict) -> dict:
    """Replace "$ref": "#/$defs/X" with the definition itself (Pydantic emits $defs)."""
    defs = schema.get("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].rsplit("/", 1)[-1]])
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)


class GeminiClient(_HttpLLM):
    """Google Gemini native API: POST {base}/models/{model}:generateContent."""

    name = "Gemini"

    def __init__(self, settings: Settings, max_retries: int = 3):
        super().__init__(settings, {"x-goog-api-key": settings.llm_api_key}, max_retries)

    def chat(self, messages: list[dict], *, json_schema: dict | None = None, schema_name: str = "output") -> LLMResponse:
        s = self.settings
        system_parts = [{"text": m["content"]} for m in messages if m["role"] == "system"]
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in messages
            if m["role"] != "system"
        ]

        gen_config: dict = {"maxOutputTokens": s.max_output_tokens}
        if json_schema is not None and s.response_format != "none":
            gen_config["responseMimeType"] = "application/json"
            if s.response_format == "json_schema":
                gen_config["responseJsonSchema"] = inline_refs(json_schema)
        if s.llm_reasoning:
            gen_config["thinkingConfig"] = {"thinkingLevel": s.llm_reasoning}

        body: dict = {"contents": contents, "generationConfig": gen_config}
        if s.gemini_safety_threshold:
            # Reviewing vulnerable code (exploits, pickle RCE, injections) trips the default
            # chat-oriented filters. Relax them for this use case; configurable in .env.
            body["safetySettings"] = [
                {"category": c, "threshold": s.gemini_safety_threshold} for c in GEMINI_SAFETY_CATEGORIES
            ]
        if system_parts:
            body["systemInstruction"] = {"parts": system_parts}

        data = self._post_with_retries(f"/models/{s.llm_model}:generateContent", body)

        candidates = data.get("candidates") or []
        if not candidates:
            block = (data.get("promptFeedback") or {}).get("blockReason")
            raise LLMError(f"Gemini returned no candidates (blockReason={block}).")
        cand = candidates[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        finish = cand.get("finishReason", "")

        if finish == "MAX_TOKENS":
            raise LLMError(
                "Model hit max output tokens before finishing (thinking tokens count too). "
                "Raise LLM_MAX_OUTPUT_TOKENS or lower GEMINI_THINKING_LEVEL."
            )
        if not text:
            flagged = [
                f"{r.get('category')}={r.get('probability')}"
                for r in cand.get("safetyRatings") or []
                if r.get("blocked") or r.get("probability") in ("MEDIUM", "HIGH")
            ]
            hint = " Try GEMINI_SAFETY_THRESHOLD=BLOCK_NONE in .env." if finish == "SAFETY" else ""
            raise LLMError(f"Gemini returned no text (finishReason={finish}, flagged={flagged}).{hint}")

        meta = data.get("usageMetadata") or {}
        thoughts = meta.get("thoughtsTokenCount", 0)
        usage = Usage(
            prompt_tokens=meta.get("promptTokenCount", 0),
            completion_tokens=meta.get("candidatesTokenCount", 0) + thoughts,
            reasoning_tokens=thoughts,
            calls=1,
        )
        return LLMResponse(content=text, finish_reason=finish, usage=usage)


# --------------------------------------------------------------------------- Sarvam


class SarvamClient(_HttpLLM):
    """Sarvam OpenAI-compatible V2: POST {base}/chat/completions."""

    name = "Sarvam"

    def __init__(self, settings: Settings, max_retries: int = 3):
        super().__init__(settings, {"api-subscription-key": settings.llm_api_key}, max_retries)

    def chat(self, messages: list[dict], *, json_schema: dict | None = None, schema_name: str = "output") -> LLMResponse:
        s = self.settings
        body: dict = {"model": s.llm_model, "messages": messages, "max_tokens": s.max_output_tokens}
        if s.llm_reasoning:
            body["reasoning_effort"] = s.llm_reasoning
        if json_schema is not None and s.response_format == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": json_schema, "strict": True},
            }
        elif json_schema is not None and s.response_format == "json_object":
            body["response_format"] = {"type": "json_object"}

        data = self._post_with_retries("/chat/completions", body)

        try:
            choice = data["choices"][0]
            content = choice["message"].get("content") or ""
            finish_reason = choice.get("finish_reason") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Unexpected Sarvam response shape: {str(data)[:300]}") from exc

        if finish_reason == "length":
            raise LLMError(
                "Model hit max_tokens before finishing (reasoning tokens count too). "
                "Raise LLM_MAX_OUTPUT_TOKENS or lower SARVAM_REASONING_EFFORT."
            )

        raw = data.get("usage") or {}
        usage = Usage(
            prompt_tokens=raw.get("prompt_tokens", 0),
            completion_tokens=raw.get("completion_tokens", 0),
            reasoning_tokens=(raw.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0,
            calls=1,
        )
        return LLMResponse(content=content, finish_reason=finish_reason, usage=usage)
