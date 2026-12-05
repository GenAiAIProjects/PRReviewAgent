"""Settings loaded from environment variables / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


class ConfigError(Exception):
    pass


PROVIDERS = {"gemini", "sarvam"}
PLACEHOLDER_KEYS = {"", "sk_your_key_here", "your_gemini_key_here"}


@dataclass(frozen=True)
class Settings:
    # which LLM provider to use
    llm_provider: str  # gemini | sarvam
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    # provider-specific reasoning knob: Gemini thinkingLevel / Sarvam reasoning_effort (None = model default)
    llm_reasoning: str | None
    # shared LLM settings
    max_output_tokens: int
    response_format: str  # json_schema | json_object | none
    request_timeout_s: float
    # Gemini only: safety filter threshold (BLOCK_ONLY_HIGH | BLOCK_NONE | ...); None = Google default
    gemini_safety_threshold: str | None
    # GitHub + budget
    github_token: str | None
    max_context_tokens: int


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def load_settings() -> Settings:
    load_dotenv()

    provider = _env("LLM_PROVIDER", "gemini").lower()
    if provider not in PROVIDERS:
        raise ConfigError(f"LLM_PROVIDER must be one of {sorted(PROVIDERS)}.")

    if provider == "gemini":
        key = _env("GEMINI_API_KEY")
        base_url = _env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
        model = _env("GEMINI_MODEL", "gemini-flash-latest")
        reasoning = _env("GEMINI_THINKING_LEVEL")
    else:
        key = _env("SARVAM_API_KEY")
        base_url = _env("SARVAM_BASE_URL", "https://api.sarvam.ai/v2")
        model = _env("SARVAM_MODEL", "sarvam-105b")
        reasoning = _env("SARVAM_REASONING_EFFORT", "medium")

    if key in PLACEHOLDER_KEYS:
        raise ConfigError(f"{provider.upper()}_API_KEY is not set. Put it in .env (see .env.example).")

    response_format = _env("LLM_RESPONSE_FORMAT", "json_schema").lower()
    if response_format not in {"json_schema", "json_object", "none"}:
        raise ConfigError("LLM_RESPONSE_FORMAT must be json_schema, json_object or none.")

    return Settings(
        llm_provider=provider,
        llm_api_key=key,
        llm_base_url=base_url.rstrip("/"),
        llm_model=model,
        llm_reasoning=reasoning.lower() or None,
        max_output_tokens=int(_env("LLM_MAX_OUTPUT_TOKENS", "16000")),
        response_format=response_format,
        request_timeout_s=float(_env("LLM_TIMEOUT_SECONDS", "300")),
        gemini_safety_threshold=_env("GEMINI_SAFETY_THRESHOLD", "BLOCK_ONLY_HIGH").upper() or None,
        github_token=_env("GITHUB_TOKEN") or None,
        max_context_tokens=int(_env("MAX_CONTEXT_TOKENS", "60000")),
    )
