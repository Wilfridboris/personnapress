"""Unit tests for integrations/gemini.py — extract_brand_voice()."""
import json
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest


# integrations/gemini.py moved from google.generativeai (GenerativeModel +
# generate_content_async) to the google-genai SDK: a module-level ``_client``
# whose ``aio.models.generate_content`` is awaited with model/contents/config.
def _wire_client(mock_client, response_text: str) -> AsyncMock:
    """Make the patched genai client return response_text; return the call mock."""
    mock_response = MagicMock()
    mock_response.text = response_text
    generate = AsyncMock(return_value=mock_response)
    mock_client.aio.models.generate_content = generate
    return generate


_VALID_BVP_JSON = json.dumps({
    "tone": ["authoritative", "direct"],
    "cadence": {
        "avg_sentence_length": 18,
        "variation_pattern": "short punchy sentences",
        "paragraph_structure": "3-5 sentences, opens with a claim",
    },
    "banned_jargon": ["leverage", "synergy"],
})


# ── Happy path ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_returns_dict(mock_genai):
    from app.integrations.gemini import extract_brand_voice

    _wire_client(mock_genai, _VALID_BVP_JSON)

    result = await extract_brand_voice("Some brand text", thinking_tokens=1024)

    assert isinstance(result, dict)
    assert result["tone"] == ["authoritative", "direct"]
    assert result["cadence"]["avg_sentence_length"] == 18
    assert "leverage" in result["banned_jargon"]


@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_strips_markdown_fences(mock_genai):
    from app.integrations.gemini import extract_brand_voice

    # Simulate model wrapping JSON in ```json ... ``` code fences
    wrapped = f"```json\n{_VALID_BVP_JSON}\n```"
    _wire_client(mock_genai, wrapped)

    result = await extract_brand_voice("Some text")

    assert isinstance(result, dict)
    assert isinstance(result["tone"], list)


@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_uses_thinking_budget(mock_genai):
    """generate_content must receive a JSON config carrying the thinking budget."""
    from app.integrations.gemini import extract_brand_voice

    generate = _wire_client(mock_genai, _VALID_BVP_JSON)

    with patch("app.integrations.gemini.types") as mock_types:
        await extract_brand_voice("Text", thinking_tokens=1024)

    # The first Gemini call is the JSON extraction; extract_brand_voice then makes
    # a second, separate call to synthesise the voice brief.
    assert mock_types.ThinkingConfig.call_args_list[0] == call(thinking_budget=1024)
    assert mock_types.GenerateContentConfig.call_args_list[0] == call(
        thinking_config=mock_types.ThinkingConfig.return_value,
        response_mime_type="application/json",
    )
    first_call = generate.await_args_list[0]
    assert first_call.kwargs["config"] is mock_types.GenerateContentConfig.return_value


# ── Validation errors ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_invalid_json_raises_value_error(mock_genai):
    from app.integrations.gemini import extract_brand_voice

    _wire_client(mock_genai, "not valid json at all")

    with pytest.raises(ValueError, match="invalid JSON"):
        await extract_brand_voice("Some text")


@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_missing_tone_raises_value_error(mock_genai):
    from app.integrations.gemini import extract_brand_voice

    bad_json = json.dumps({
        "cadence": {"avg_sentence_length": 18, "variation_pattern": "x", "paragraph_structure": "y"},
        "banned_jargon": [],
    })
    _wire_client(mock_genai, bad_json)

    with pytest.raises(ValueError, match="tone"):
        await extract_brand_voice("Some text")


@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_missing_cadence_raises_value_error(mock_genai):
    from app.integrations.gemini import extract_brand_voice

    bad_json = json.dumps({
        "tone": ["direct"],
        "banned_jargon": [],
    })
    _wire_client(mock_genai, bad_json)

    with pytest.raises(ValueError, match="cadence"):
        await extract_brand_voice("Some text")


@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_tone_not_list_raises_value_error(mock_genai):
    from app.integrations.gemini import extract_brand_voice

    bad_json = json.dumps({
        "tone": "should be a list",
        "cadence": {"avg_sentence_length": 10, "variation_pattern": "", "paragraph_structure": ""},
        "banned_jargon": [],
    })
    _wire_client(mock_genai, bad_json)

    with pytest.raises(ValueError, match="tone"):
        await extract_brand_voice("Some text")


# ── Gap-fill: banned_jargon validation ───────────────────────────────────────

@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_banned_jargon_not_list_raises_value_error(mock_genai):
    """banned_jargon must be a list; a string value raises ValueError."""
    from app.integrations.gemini import extract_brand_voice

    bad_json = json.dumps({
        "tone": ["direct"],
        "cadence": {"avg_sentence_length": 10, "variation_pattern": "", "paragraph_structure": ""},
        "banned_jargon": "should be a list not a string",
    })
    _wire_client(mock_genai, bad_json)

    with pytest.raises(ValueError, match="banned_jargon"):
        await extract_brand_voice("Some text")


# ── Gap-fill: 50 k character text cap ────────────────────────────────────────

@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_extract_brand_voice_truncates_text_at_50k_chars(mock_genai):
    """Text longer than 50 000 chars is truncated before being sent to Gemini."""
    from app.integrations.gemini import extract_brand_voice

    generate = _wire_client(mock_genai, _VALID_BVP_JSON)

    long_text = "a" * 100_000
    await extract_brand_voice(long_text)

    prompt_sent: str = generate.await_args_list[0].kwargs["contents"]
    # The prompt embeds the text slice; 50 001 identical chars must NOT appear
    assert "a" * 50_001 not in prompt_sent
    assert "a" * 50_000 in prompt_sent
