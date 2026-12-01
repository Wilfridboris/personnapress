"""OpenAI ``whisper-1`` word-level transcription (Epic 31, Story 31.3).

Verified 2026-11-30 against OpenAI's current official docs:

- API reference, Create transcription
  (https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create):
  ``POST /v1/audio/transcriptions`` multipart with ``file`` (flac, mp3, mp4,
  mpeg, mpga, m4a, ogg, wav, webm; an extension-bearing file name),
  ``model``, optional ``language`` (ISO-639-1, "will improve accuracy and
  latency"), optional ``prompt``, ``response_format`` and
  ``timestamp_granularities`` (``word``, ``segment`` or both; needs
  ``verbose_json``). The verbose response has ``duration``, ``language``,
  ``text``, ``segments[]`` (``id, seek, start, end, text, tokens,
  temperature, avg_logprob, compression_ratio, no_speech_prob``) and
  ``words[]`` (``word, start, end``). "There is no additional latency for
  segment timestamps, but generating word timestamps incurs additional
  latency." ``whisper-1`` ignores ``stream``.
- Speech to text guide: "Files can be up to 25 MB"; word timestamps are
  only supported for ``whisper-1``, which the guide and the model page mark
  as deprecated (no shutdown date given). D-3 keeps it; the provider
  interface is the way out when it is retired.
- Model page: whisper-1 rate limits 3 RPM (free), 2,500 (Build), 7,500
  (Launch), 10,000 (Grow); $0.006 per minute.

The word list's punctuation is not specified by the reference; whisper-1
returns bare tokens in ``words[]`` and the punctuation in segment ``text``,
so every word is aligned to its segment's text (:mod:`.align`) and stored
with a raw and a display form.

The key is sent only in the ``Authorization`` header. Errors are mapped to
:class:`TranscriptionProviderError` with secret-free messages.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

from app.core.config import settings
from app.services.transcription.align import display_forms
from app.services.transcription.base import (
    AudioInput,
    PartTranscript,
    TranscribedSegment,
    TranscribedWord,
    TranscriptionProviderError,
)

logger = logging.getLogger(__name__)

OPENAI_TRANSCRIPTION_URL = "https://api.openai.com/v1/audio/transcriptions"
WHISPER_MODEL = "whisper-1"

#: One part is at most 900 s of 16 kHz speech; whisper-1 answers in well
#: under a minute for that. The read timeout is generous but bounded.
REQUEST_TIMEOUT = httpx.Timeout(300.0, connect=15.0)

#: Whisper's own silence heuristic: a segment with a high no-speech
#: probability and a low average log probability is treated as silence (its
#: words are usually a hallucination such as "Thank you.").
NO_SPEECH_PROB_THRESHOLD = 0.6
LOW_LOGPROB_THRESHOLD = -1.0

_RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}


class OpenAIWhisperProvider:
    """:class:`~app.services.transcription.base.TranscriptionProvider` for whisper-1."""

    name = "openai"
    model = WHISPER_MODEL

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._api_key = api_key
        self._transport = transport

    def _key(self) -> str:
        return self._api_key if self._api_key is not None else settings.OPENAI_API_KEY

    def is_configured(self) -> bool:
        return bool(self._key())

    async def transcribe(
        self,
        audio: AudioInput,
        *,
        content_type: str,
        filename: str,
        language: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> PartTranscript:
        if not self._key():
            raise TranscriptionProviderError(
                "not_configured", "Transcription provider is not configured.", retryable=False
            )
        data: dict[str, Any] = {
            "model": self.model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": ["word", "segment"],
            "temperature": "0",
        }
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt
        base_type = content_type.split(";")[0].strip().lower()
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, transport=self._transport) as client:
                response = await client.post(
                    OPENAI_TRANSCRIPTION_URL,
                    headers={"Authorization": f"Bearer {self._key()}"},
                    data=data,
                    files={"file": (filename, audio, base_type)},
                )
        except httpx.TimeoutException:
            raise TranscriptionProviderError("network", "Transcription request timed out.", retryable=True)
        except httpx.RequestError as exc:
            raise TranscriptionProviderError(
                "network", f"Transcription request failed ({type(exc).__name__}).", retryable=True
            )

        status = response.status_code
        if status >= 400:
            raise _status_error(response)
        try:
            body = response.json()
        except ValueError:
            raise TranscriptionProviderError(
                "bad_response", "Transcription response was not JSON.", retryable=True, status_code=status
            )
        return parse_verbose_json(body)


def _status_error(response: httpx.Response) -> TranscriptionProviderError:
    status = response.status_code
    retry_after: Optional[float] = None
    header = response.headers.get("retry-after")
    if header:
        try:
            retry_after = max(0.0, float(header))
        except ValueError:
            retry_after = None
    if status == 429:
        return TranscriptionProviderError(
            "rate_limited", "Transcription provider rate limit (429).", retryable=True,
            status_code=status, retry_after=retry_after,
        )
    if status in (401, 403):
        return TranscriptionProviderError(
            "not_configured", f"Transcription provider refused the credentials ({status}).",
            retryable=False, status_code=status,
        )
    if status in _RETRYABLE_STATUS or status >= 500:
        return TranscriptionProviderError(
            "provider_unavailable", f"Transcription provider unavailable ({status}).", retryable=True,
            status_code=status, retry_after=retry_after,
        )
    return TranscriptionProviderError(
        "provider_rejected", f"Transcription provider rejected the audio ({status}).", retryable=False,
        status_code=status,
    )


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _is_silence(segment: dict) -> bool:
    nsp = _num(segment.get("no_speech_prob"))
    logprob = _num(segment.get("avg_logprob"))
    return nsp is not None and logprob is not None and nsp > NO_SPEECH_PROB_THRESHOLD and logprob < LOW_LOGPROB_THRESHOLD


def parse_verbose_json(body: Any) -> PartTranscript:
    """Turn a ``verbose_json`` body into a :class:`PartTranscript`.

    Words are sorted by start, given non-negative non-reversed times, and
    dropped when blank or inside a segment Whisper itself scores as silence.
    Each kept word is aligned to the text of the segment it falls in (by its
    midpoint; the whole text when there are no segments).
    """
    if not isinstance(body, dict):
        raise TranscriptionProviderError("bad_response", "Transcription response was not an object.", retryable=True)
    duration = _num(body.get("duration")) or 0.0
    language = body.get("language") if isinstance(body.get("language"), str) else None
    full_text = body.get("text") if isinstance(body.get("text"), str) else ""
    raw_words = body.get("words")
    if raw_words is None:
        raw_words = []
    if not isinstance(raw_words, list):
        raise TranscriptionProviderError("bad_response", "Transcription words were not a list.", retryable=True)

    words: list[tuple[float, float, str]] = []
    for item in raw_words:
        if not isinstance(item, dict) or not isinstance(item.get("word"), str):
            continue
        start, end = _num(item.get("start")), _num(item.get("end"))
        token = item["word"].strip()
        if start is None or end is None or not token:
            continue
        start = max(0.0, start)
        words.append((start, max(start, end), token))
    words.sort(key=lambda w: (w[0], w[1]))

    segments_in: list[dict] = []
    for seg in body.get("segments") or []:
        if isinstance(seg, dict) and _num(seg.get("start")) is not None and _num(seg.get("end")) is not None:
            segments_in.append(seg)
    segments_in.sort(key=lambda s: _num(s["start"]))

    if not segments_in:
        display = display_forms([w[2] for w in words], full_text)
        out_words = [TranscribedWord(s, e, r, d or r) for (s, e, r), d in zip(words, display)]
        segments = [TranscribedSegment(out_words[0].start, out_words[-1].end, full_text.strip(), 0)] if out_words else []
        return PartTranscript(words=out_words, text=full_text.strip(), language=language, duration=duration, segments=segments)

    # Assign each word to the segment holding its midpoint (else the nearest one).
    # Assignment never moves back to an earlier segment, so the emitted words
    # stay in time order even when Whisper's segments overlap.
    buckets: list[list[tuple[float, float, str]]] = [[] for _ in segments_in]
    floor = 0
    for w in words:
        mid = (w[0] + w[1]) / 2
        best, best_dist = floor, float("inf")
        for i in range(floor, len(segments_in)):
            seg = segments_in[i]
            s, e = _num(seg["start"]), _num(seg["end"])
            dist = 0.0 if s <= mid <= e else min(abs(mid - s), abs(mid - e))
            if dist < best_dist:
                best, best_dist = i, dist
                if dist == 0.0:
                    break
        buckets[best].append(w)
        floor = best

    out_words: list[TranscribedWord] = []
    segments: list[TranscribedSegment] = []
    texts: list[str] = []
    for seg, bucket in zip(segments_in, buckets):
        if _is_silence(seg):
            continue
        seg_text = seg.get("text") if isinstance(seg.get("text"), str) else ""
        if not bucket:
            continue
        display = display_forms([w[2] for w in bucket], seg_text)
        first = len(out_words)
        for (s, e, r), d in zip(bucket, display):
            out_words.append(TranscribedWord(s, e, r, d or r))
        segments.append(TranscribedSegment(bucket[0][0], bucket[-1][1], seg_text.strip(), first))
        texts.append(seg_text.strip())
    return PartTranscript(
        words=out_words, text=" ".join(t for t in texts if t), language=language, duration=duration, segments=segments
    )
