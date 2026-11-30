"""Story 31.3: provider interface, OpenAI whisper-1 request shape and parsing,
punctuation alignment, part merge, and the stored transcript format.

The provider is exercised against recorded-shape fake HTTP responses through
``httpx.MockTransport``; no live call is made.
"""
import json

import httpx
import pytest

from app.services.transcription import (
    UnknownTranscriptionProviderError,
    get_transcription_provider,
)
from app.services.transcription.align import display_forms
from app.services.transcription.base import (
    TranscribedSegment,
    TranscribedWord,
    TranscriptionProvider,
    TranscriptionProviderError,
)
from app.services.transcription.merge import PartWords, merge_parts
from app.services.transcription.openai_whisper import (
    OPENAI_TRANSCRIPTION_URL,
    OpenAIWhisperProvider,
    parse_verbose_json,
)
from app.services.transcription.store import (
    StoredTranscript,
    decode_segments,
    decode_words,
    encode_segments,
    encode_words,
)

SECRET = "sk-test-DO-NOT-LEAK-123"

# Shape recorded from the documented verbose_json response (words without punctuation).
VERBOSE = {
    "task": "transcribe",
    "language": "english",
    "duration": 8.47,
    "text": "Hello, world. It's a well-known fact.",
    "segments": [
        {"id": 0, "seek": 0, "start": 0.0, "end": 1.6, "text": " Hello, world.", "tokens": [1], "temperature": 0.0,
         "avg_logprob": -0.2, "compression_ratio": 1.1, "no_speech_prob": 0.01},
        {"id": 1, "seek": 0, "start": 2.0, "end": 4.4, "text": " It's a well-known fact.", "tokens": [2],
         "temperature": 0.0, "avg_logprob": -0.25, "compression_ratio": 1.2, "no_speech_prob": 0.02},
        {"id": 2, "seek": 0, "start": 6.0, "end": 8.4, "text": " Thank you.", "tokens": [3], "temperature": 0.0,
         "avg_logprob": -1.4, "compression_ratio": 0.8, "no_speech_prob": 0.9},
    ],
    "words": [
        {"word": "Hello", "start": 0.0, "end": 0.5},
        {"word": "world", "start": 0.6, "end": 1.6},
        {"word": "It's", "start": 2.0, "end": 2.3},
        {"word": "a", "start": 2.3, "end": 2.4},
        {"word": "well", "start": 2.4, "end": 2.8},
        {"word": "known", "start": 2.8, "end": 3.4},
        {"word": "fact", "start": 3.5, "end": 4.4},
        {"word": "Thank", "start": 6.5, "end": 7.0},
        {"word": "you", "start": 7.0, "end": 7.4},
    ],
}


# ── Alignment ─────────────────────────────────────────────────────────────────


def test_display_forms_take_punctuation_from_the_text():
    assert display_forms(["Hello", "world"], " Hello, world.") == ["Hello,", "world."]


def test_display_forms_cut_a_hyphenated_token_per_word():
    assert display_forms(["a", "well", "known", "fact"], "a well-known fact.") == ["a", "well-", "known", "fact."]


def test_display_forms_accept_words_that_already_carry_punctuation():
    assert display_forms(["Hello,", "world."], "Hello, world.") == ["Hello,", "world."]


def test_display_forms_skip_stray_tokens_and_keep_unmatched_words():
    assert display_forms(["so", "yes", "zebra"], "So - yes.") == ["So", "yes.", "zebra"]
    assert display_forms(["one"], "") == ["one"]


# ── Provider ──────────────────────────────────────────────────────────────────


def _provider(handler, key=SECRET):
    return OpenAIWhisperProvider(api_key=key, transport=httpx.MockTransport(handler))


async def test_request_shape_matches_the_documented_api():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = request.content.decode("latin-1")
        return httpx.Response(200, json=VERBOSE)

    provider = _provider(handler)
    assert isinstance(provider, TranscriptionProvider)
    await provider.transcribe(b"OPUS", content_type="audio/webm;codecs=opus", filename="part-000.webm", language="en")
    body = seen["body"]
    assert seen["url"] == OPENAI_TRANSCRIPTION_URL
    assert seen["auth"] == f"Bearer {SECRET}"
    assert SECRET not in seen["url"]
    for field, value in [
        ("model", "whisper-1"),
        ("response_format", "verbose_json"),
        ("language", "en"),
    ]:
        assert f'name="{field}"\r\n\r\n{value}' in body
    assert body.count('name="timestamp_granularities[]"') == 2
    assert 'name="timestamp_granularities[]"\r\n\r\nword' in body
    assert 'filename="part-000.webm"' in body and "Content-Type: audio/webm" in body


async def test_response_parsing_aligns_words_and_drops_silence_hallucinations():
    provider = _provider(lambda r: httpx.Response(200, json=VERBOSE))
    out = await provider.transcribe(b"x", content_type="audio/wav", filename="part-001.wav")
    assert [w.raw for w in out.words] == ["Hello", "world", "It's", "a", "well", "known", "fact"]
    assert [w.text for w in out.words] == ["Hello,", "world.", "It's", "a", "well-", "known", "fact."]
    assert out.language == "english" and out.duration == pytest.approx(8.47)
    assert [s.first_word for s in out.segments] == [0, 2]
    assert "Thank you" not in out.text


def test_parse_handles_no_speech_and_bad_values():
    empty = parse_verbose_json({"text": "", "duration": 600.0, "language": "english", "words": [], "segments": []})
    assert empty.words == [] and empty.text == "" and empty.duration == 600.0
    odd = parse_verbose_json(
        {"text": "b a", "words": [{"word": "a", "start": 2, "end": 1}, {"word": "b", "start": -1, "end": 0.5},
                                  {"word": " ", "start": 3, "end": 4}, {"word": "c", "start": "x", "end": 1}]}
    )
    assert [(w.raw, w.start, w.end) for w in odd.words] == [("b", 0.0, 0.5), ("a", 2.0, 2.0)]
    with pytest.raises(TranscriptionProviderError):
        parse_verbose_json(["not", "an", "object"])


@pytest.mark.parametrize(
    "status, code, retryable",
    [(429, "rate_limited", True), (500, "provider_unavailable", True), (503, "provider_unavailable", True),
     (401, "not_configured", False), (400, "provider_rejected", False), (413, "provider_rejected", False)],
)
async def test_http_errors_map_to_secret_free_codes(status, code, retryable):
    provider = _provider(lambda r: httpx.Response(status, headers={"retry-after": "7"}, json={"error": {"message": SECRET}}))
    with pytest.raises(TranscriptionProviderError) as exc:
        await provider.transcribe(b"x", content_type="audio/wav", filename="p.wav")
    assert exc.value.code == code and exc.value.retryable is retryable
    assert SECRET not in str(exc.value)
    if status == 429:
        assert exc.value.retry_after == 7.0


async def test_network_errors_and_missing_key():
    def boom(request):
        raise httpx.ConnectTimeout("slow", request=request)

    with pytest.raises(TranscriptionProviderError) as exc:
        await _provider(boom).transcribe(b"x", content_type="audio/wav", filename="p.wav")
    assert exc.value.code == "network" and exc.value.retryable
    unconfigured = OpenAIWhisperProvider(api_key="")
    assert not unconfigured.is_configured()
    with pytest.raises(TranscriptionProviderError) as exc:
        await unconfigured.transcribe(b"x", content_type="audio/wav", filename="p.wav")
    assert exc.value.code == "not_configured"


def test_provider_registry_and_fail_fast_setting():
    assert get_transcription_provider("openai").model == "whisper-1"
    with pytest.raises(UnknownTranscriptionProviderError):
        get_transcription_provider("acme")
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(TRANSCRIPTION_PROVIDER="acme")
    assert Settings(TRANSCRIPTION_PROVIDER=" OpenAI ").TRANSCRIPTION_PROVIDER == "openai"


def test_voice_brain_dump_transcription_is_unchanged():
    from app.integrations import openai_audio

    assert openai_audio._MODEL == "gpt-4o-mini-transcribe"


# ── Merge ─────────────────────────────────────────────────────────────────────


def _w(start, end, raw, text=None):
    return TranscribedWord(start, end, raw, text or raw)


def test_merge_adds_part_offsets_in_index_order():
    parts = [
        PartWords(1, 600.0, 400.0, [_w(0.2, 0.6, "second")], text="second", language="english"),
        PartWords(0, 0.0, 600.0, [_w(0.0, 0.4, "first"), _w(599.5, 600.4, "edge")], text="first edge",
                  language="english"),
    ]
    merged = merge_parts(parts, recording_duration=1000.0)
    assert [(w.raw, w.start, w.end) for w in merged.words] == [
        ("first", 0.0, 0.4), ("edge", 599.5, 600.0), ("second", 600.2, 600.6),
    ]
    assert merged.text == "first edge second" and merged.language == "english"


def test_merge_is_monotonic_non_overlapping_and_clamped():
    parts = [
        PartWords(0, 0.0, 10.0, [_w(1.0, 3.0, "a"), _w(2.0, 2.5, "b"), _w(9.0, 12.0, "c")]),
        PartWords(1, 10.0, 10.0, [_w(0.0, 1.0, "d"), _w(4.0, 30.0, "e"), _w(8.0, 9.0, "late")]),
    ]
    merged = merge_parts(parts, recording_duration=15.0)
    starts = [w.start for w in merged.words]
    assert starts == sorted(starts)
    for prev, nxt in zip(merged.words, merged.words[1:]):
        assert prev.end <= nxt.start and prev.start <= prev.end
    assert merged.words[-1].end <= 15.0
    assert "late" not in [w.raw for w in merged.words]  # starts after the recording ends


def test_merge_handles_empty_parts_and_parts_without_speech():
    parts = [
        PartWords(0, 0.0, 600.0, []),
        PartWords(1, 600.0, 600.0, [_w(1.0, 1.5, "hi", "Hi.")], segments=[TranscribedSegment(1.0, 1.5, "Hi.", 0)],
                  text="Hi."),
        PartWords(2, 1200.0, 100.0, [], text=""),
    ]
    merged = merge_parts(parts, recording_duration=1300.0)
    assert [(w.text, w.start) for w in merged.words] == [("Hi.", 601.0)]
    assert merged.segments == [TranscribedSegment(601.0, 601.5, "Hi.", 0)]
    assert merge_parts([], 10.0).words == []


# ── Stored format ─────────────────────────────────────────────────────────────


def test_columnar_round_trip_and_ranged_reads():
    words = [_w(0.0, 0.5, "hello", "Hello,"), _w(0.6, 1.0, "world", "world."), _w(3.0, 3.4, "next", "Next")]
    segs = [TranscribedSegment(0.0, 1.0, "Hello, world.", 0), TranscribedSegment(3.0, 3.4, "Next", 2)]
    data = encode_words(words)
    assert set(data) == {"v", "start", "end", "raw", "text"}
    assert json.loads(json.dumps(data)) == data
    assert decode_words(data) == words and decode_segments(encode_segments(segs)) == segs
    t = StoredTranscript.from_columns(data, encode_segments(segs), language="english", duration_seconds=4.0)
    assert len(t) == 3
    assert [w.raw for w in t.words_between(0.7, 3.1)] == ["world", "next"]
    assert t.word_range(1.5, 2.5) == (2, 2)
    assert t.snap_range(0.7, 3.1) == (0.6, 3.4)
    assert t.snap_range(1.5, 2.5) is None
    assert t.plain_text() == "Hello, world. Next"
    assert t.plain_text_with_times()[0] == (0.0, 1.0, "Hello, world.")
