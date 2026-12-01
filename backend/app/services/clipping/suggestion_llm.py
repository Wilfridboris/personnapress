"""LLM adapter for clip suggestions with Anthropic and Gemini parity (Story 31.4).

``settings.LLM_PROVIDER`` picks the provider, as in ``services/generation.py``.
Both integrations expose ``generate_clip_suggestions(prompt, max_tokens) ->
str``; transient provider errors are retried with ``_llm_with_retry``. Tests
inject a fake :class:`SuggestionLLM`, or fake the integration clients.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Protocol

from app.core.config import settings


class SuggestionLLM(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    async def complete(self, prompt: str, *, max_tokens: int) -> str: ...


class ProviderSuggestionLLM:
    """Calls the configured provider's ``generate_clip_suggestions``."""

    def __init__(self, name: str, api_key: str, load: Callable[[], Callable[..., Awaitable[str]]]) -> None:
        self.name = name
        self._api_key = api_key
        self._load = load

    def is_configured(self) -> bool:
        return bool(self._api_key and self._api_key.strip())

    async def complete(self, prompt: str, *, max_tokens: int) -> str:
        from app.services.generation import _llm_with_retry

        return await _llm_with_retry(self._load(), prompt, max_tokens=max_tokens)


def _anthropic():
    from app.integrations import anthropic_client

    return anthropic_client.generate_clip_suggestions


def _gemini():
    from app.integrations import gemini

    return gemini.generate_clip_suggestions


def get_suggestion_llm(provider: str | None = None) -> SuggestionLLM:
    provider = (provider or settings.LLM_PROVIDER or "anthropic").strip().lower()
    if provider == "anthropic":
        return ProviderSuggestionLLM("anthropic", settings.ANTHROPIC_API_KEY, _anthropic)
    if provider == "gemini":
        return ProviderSuggestionLLM("gemini", settings.GEMINI_API_KEY, _gemini)
    # An unknown provider is reported as not configured (never a silent fallback).
    return ProviderSuggestionLLM(provider, "", _anthropic)
