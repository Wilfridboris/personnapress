"""Provider-neutral transcription types (Epic 31, Story 31.3).

A :class:`TranscriptionProvider` turns one audio part into a
:class:`PartTranscript`: ordered words with start and end seconds relative
to the start of that part, the plain text, the detected language, and the
audio duration. Decision D-3: OpenAI ``whisper-1`` is the only provider built
in this epic; another one is added by implementing this protocol and
registering it in :mod:`app.services.transcription` (``TRANSCRIPTION_PROVIDER``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import IO, Optional, Protocol, Union, runtime_checkable

#: Audio passed to a provider: the bytes of one part, or a readable binary file.
AudioInput = Union[bytes, IO[bytes]]


@dataclass(frozen=True)
class TranscribedWord:
    """One word. ``raw`` is the provider's token, ``text`` the readable form.

    ``text`` carries the punctuation and casing of the provider's sentence
    text (``"Hello,"`` where ``raw`` is ``"Hello"``); captions use ``text``,
    matching and search use ``raw``.
    """

    start: float
    end: float
    raw: str
    text: str


@dataclass(frozen=True)
class TranscribedSegment:
    """A provider sentence or phrase, with the index of its first word."""

    start: float
    end: float
    text: str
    first_word: int


@dataclass(frozen=True)
class PartTranscript:
    """The transcript of one audio part; every time is relative to the part."""

    words: list[TranscribedWord]
    text: str
    language: Optional[str]
    duration: float
    segments: list[TranscribedSegment] = field(default_factory=list)


class TranscriptionProviderError(Exception):
    """A provider call failed.

    ``code`` is a stable, secret-free reason (``rate_limited``,
    ``provider_unavailable``, ``provider_rejected``, ``bad_response``,
    ``network``, ``not_configured``); ``retryable`` says whether sending the
    same part again can succeed; ``retry_after`` is the provider's hint in
    seconds, when it gave one. The message never contains a key, token,
    header, or URL query.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool,
        status_code: Optional[int] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.status_code = status_code
        self.retry_after = retry_after


@runtime_checkable
class TranscriptionProvider(Protocol):
    """Word-level speech to text for one audio part."""

    #: Registry name (the ``TRANSCRIPTION_PROVIDER`` value).
    name: str
    #: Model identifier stored with each transcript.
    model: str

    def is_configured(self) -> bool:
        """True when the provider has the credentials it needs."""
        ...

    async def transcribe(
        self,
        audio: AudioInput,
        *,
        content_type: str,
        filename: str,
        language: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> PartTranscript:
        """Transcribe one part or raise :class:`TranscriptionProviderError`."""
        ...
