"""Word-level transcription behind one provider interface (Epic 31, Story 31.3).

``get_transcription_provider()`` returns the provider named by
``TRANSCRIPTION_PROVIDER`` (default ``openai``). An unknown name fails at
startup (settings validator) and again here, with a clear error.
"""
from __future__ import annotations

from typing import Callable, Optional

from app.core.config import SUPPORTED_TRANSCRIPTION_PROVIDERS, settings
from app.services.transcription.base import (
    PartTranscript,
    TranscribedSegment,
    TranscribedWord,
    TranscriptionProvider,
    TranscriptionProviderError,
)
from app.services.transcription.openai_whisper import OpenAIWhisperProvider


class UnknownTranscriptionProviderError(RuntimeError):
    pass


_REGISTRY: dict[str, Callable[[], TranscriptionProvider]] = {
    "openai": OpenAIWhisperProvider,
}

assert set(_REGISTRY) == set(SUPPORTED_TRANSCRIPTION_PROVIDERS)


def get_transcription_provider(name: Optional[str] = None) -> TranscriptionProvider:
    key = (name if name is not None else settings.TRANSCRIPTION_PROVIDER or "").strip().lower()
    factory = _REGISTRY.get(key)
    if factory is None:
        raise UnknownTranscriptionProviderError(
            f"Unknown TRANSCRIPTION_PROVIDER {key!r}; expected one of {', '.join(sorted(_REGISTRY))}."
        )
    return factory()


__all__ = [
    "PartTranscript",
    "TranscribedSegment",
    "TranscribedWord",
    "TranscriptionProvider",
    "TranscriptionProviderError",
    "UnknownTranscriptionProviderError",
    "get_transcription_provider",
]
