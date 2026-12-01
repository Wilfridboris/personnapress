"""Tests for Story 27.7: format-appropriate generation for X thread and poll.

Covers the I/O & Edge-Case Matrix:
  - integration generate_thread / generate_poll return the registry shapes and
    round-trip through validate_content (LLM mocked)
  - run_format_generation drafts thread/poll legs, upserts content with
    status=pending, and completes the job
  - an LLM failure fails the job and writes no content
  - a validation failure fails the job and writes no content
  - no non-feed empty leg is a no-op that still completes the job

Unit tests with mocks (no live DB), matching the project pattern in
tests/test_generation_service.py and tests/services/test_post_format_selection.py.
"""
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.db.repositories.models import PostFormat
from app.schemas.content_schemas import ThreadContent, PollContent, validate_content


_BVP = {
    "tone": ["authoritative"],
    "cadence": {"avg_sentence_length": 18},
    "banned_jargon": ["leverage"],
}


def _make_anthropic_response(text: str):
    block = MagicMock()
    block.type = "text"
    block.text = text
    response = MagicMock()
    response.content = [block]
    return response


# ---------------------------------------------------------------------------
# integrations.anthropic_client.generate_thread / generate_poll
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@patch("app.integrations.anthropic_client._client")
async def test_generate_thread_returns_thread_content_shape(mock_client):
    from app.integrations.anthropic_client import generate_thread

    payload = json.dumps({"posts": [{"text": "Hook post."}, {"text": "Second post."}]})
    mock_client.messages.create = AsyncMock(return_value=_make_anthropic_response(payload))

    result = await generate_thread("brain dump", _BVP)

    # Round-trips through the Story 27.3 registry as a valid ThreadContent.
    validated = validate_content(PostFormat.thread, result)
    assert [p["text"] for p in validated["posts"]] == ["Hook post.", "Second post."]
    assert isinstance(ThreadContent.model_validate(validated), ThreadContent)


@pytest.mark.asyncio
@patch("app.integrations.anthropic_client._client")
async def test_generate_thread_strips_emdash(mock_client):
    from app.integrations.anthropic_client import generate_thread

    payload = json.dumps({"posts": [{"text": "A thought—with an em dash."}]})
    mock_client.messages.create = AsyncMock(return_value=_make_anthropic_response(payload))

    result = await generate_thread("brain dump", _BVP)
    assert "—" not in result["posts"][0]["text"]


@pytest.mark.asyncio
@patch("app.integrations.anthropic_client._client")
async def test_generate_thread_repairs_over_limit_post(mock_client):
    from app.integrations.anthropic_client import generate_thread

    over = "x" * 400
    repaired = "short enough"
    # First call returns the thread; second call is the repair call.
    mock_client.messages.create = AsyncMock(
        side_effect=[
            _make_anthropic_response(json.dumps({"posts": [{"text": over}]})),
            _make_anthropic_response(repaired),
        ]
    )

    result = await generate_thread("brain dump", _BVP)
    assert result["posts"][0]["text"] == repaired


@pytest.mark.asyncio
@patch("app.integrations.anthropic_client._client")
async def test_generate_thread_rejects_empty_posts(mock_client):
    from app.integrations.anthropic_client import generate_thread

    mock_client.messages.create = AsyncMock(
        return_value=_make_anthropic_response(json.dumps({"posts": []}))
    )
    with pytest.raises(ValueError):
        await generate_thread("brain dump", _BVP)


@pytest.mark.asyncio
@patch("app.integrations.anthropic_client._client")
async def test_generate_poll_returns_poll_content_shape(mock_client):
    from app.integrations.anthropic_client import generate_poll

    payload = json.dumps(
        {"question": "Which matters most?", "options": ["Speed", "Polish", "Price"], "duration_minutes": 1440}
    )
    mock_client.messages.create = AsyncMock(return_value=_make_anthropic_response(payload))

    result = await generate_poll("brain dump", _BVP)
    validated = validate_content(PostFormat.poll, result)
    assert validated["question"] == "Which matters most?"
    assert validated["options"] == ["Speed", "Polish", "Price"]
    assert validated["duration_minutes"] == 1440
    assert isinstance(PollContent.model_validate(validated), PollContent)


@pytest.mark.asyncio
@patch("app.integrations.anthropic_client._client")
async def test_generate_poll_rejects_non_int_duration(mock_client):
    from app.integrations.anthropic_client import generate_poll

    payload = json.dumps({"question": "?", "options": ["a", "b"], "duration_minutes": "soon"})
    mock_client.messages.create = AsyncMock(return_value=_make_anthropic_response(payload))
    with pytest.raises(ValueError):
        await generate_poll("brain dump", _BVP)


# ---------------------------------------------------------------------------
# services.generation.run_format_generation
# ---------------------------------------------------------------------------

def _make_job(campaign_id, status="pending"):
    job = MagicMock()
    job.id = uuid.uuid4()
    job.campaign_id = campaign_id
    job.status = status
    job.started_at = None
    job.completed_at = None
    job.error_details = None
    return job


def _make_campaign(client_id=None):
    campaign = MagicMock()
    campaign.id = uuid.uuid4()
    campaign.client_id = client_id or uuid.uuid4()
    campaign.brain_dump = "Raw brain dump"
    return campaign


def _make_client(bvp=None):
    client = MagicMock()
    client.brand_voice_profile = bvp
    client.voice_samples = None
    return client


def _make_leg(platform, post_format, content=None):
    leg = MagicMock()
    leg.platform = platform
    leg.post_format = post_format
    leg.content = content if content is not None else {}
    return leg


def _make_db(job, campaign, client):
    db = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()

    async def mock_execute(stmt):
        result = MagicMock()
        s = str(stmt)
        if "jobs" in s:
            result.scalar_one_or_none = MagicMock(return_value=job)
        elif "campaigns" in s:
            result.scalar_one_or_none = MagicMock(return_value=campaign)
        elif "clients" in s:
            result.scalar_one_or_none = MagicMock(return_value=client)
        else:
            result.scalar_one_or_none = MagicMock(return_value=None)
        return result

    db.execute = AsyncMock(side_effect=mock_execute)
    return db


@pytest.mark.asyncio
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_drafts_thread_and_completes(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    campaign = _make_campaign()
    client = _make_client(bvp=_BVP)
    job = _make_job(campaign.id)
    db = _make_db(job, campaign, client)

    leg = _make_leg("x", PostFormat.thread, content={})
    mock_list.return_value = [leg]
    mock_update.return_value = 1  # one row written (leg still present and empty)
    mock_llm.generate_thread = AsyncMock(
        return_value={"posts": [{"text": "Hook."}, {"text": "Body."}]}
    )

    await run_format_generation(job.id, db)

    mock_update.assert_awaited_once()
    kwargs = mock_update.await_args.kwargs
    assert kwargs["platform"] == "x"
    assert kwargs["post_format"] == "thread"
    assert kwargs["status"] == "pending"
    assert kwargs["content"] == {"posts": [{"text": "Hook."}, {"text": "Body."}]}
    assert kwargs["commit"] is False
    assert job.status == "complete"


@pytest.mark.asyncio
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_drafts_poll(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    campaign = _make_campaign()
    client = _make_client(bvp=_BVP)
    job = _make_job(campaign.id)
    db = _make_db(job, campaign, client)

    leg = _make_leg("x", PostFormat.poll, content={})
    mock_list.return_value = [leg]
    mock_update.return_value = 1
    mock_llm.generate_poll = AsyncMock(
        return_value={"question": "Which?", "options": ["a", "b"], "duration_minutes": 1440}
    )

    await run_format_generation(job.id, db)

    kwargs = mock_update.await_args.kwargs
    assert kwargs["post_format"] == "poll"
    assert kwargs["content"]["duration_minutes"] == 1440
    assert job.status == "complete"


@pytest.mark.asyncio
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_skips_feed_and_already_drafted(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    campaign = _make_campaign()
    client = _make_client(bvp=_BVP)
    job = _make_job(campaign.id)
    db = _make_db(job, campaign, client)

    feed_leg = _make_leg("linkedin", PostFormat.feed, content={})
    done_thread = _make_leg("x", PostFormat.thread, content={"posts": [{"text": "already"}]})
    mock_list.return_value = [feed_leg, done_thread]

    await run_format_generation(job.id, db)

    mock_update.assert_not_awaited()
    assert job.status == "complete"


@pytest.mark.asyncio
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_llm_failure_fails_job_no_write(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    campaign = _make_campaign()
    client = _make_client(bvp=_BVP)
    job = _make_job(campaign.id)
    db = _make_db(job, campaign, client)

    leg = _make_leg("x", PostFormat.thread, content={})
    mock_list.return_value = [leg]
    mock_llm.generate_thread = AsyncMock(side_effect=ValueError("LLM returned garbage"))

    await run_format_generation(job.id, db)

    mock_update.assert_not_awaited()
    assert job.status == "failed"
    assert job.error_details
    # No raw API codes surfaced to the user.
    assert "ValueError" not in job.error_details


@pytest.mark.asyncio
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_validation_failure_fails_job_no_write(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    campaign = _make_campaign()
    client = _make_client(bvp=_BVP)
    job = _make_job(campaign.id)
    db = _make_db(job, campaign, client)

    leg = _make_leg("x", PostFormat.poll, content={})
    mock_list.return_value = [leg]
    # Shape that passes the integration guards but violates PollContent (extra key -> forbid).
    mock_llm.generate_poll = AsyncMock(
        return_value={"question": "?", "options": ["a"], "duration_minutes": 60, "stray": True}
    )

    await run_format_generation(job.id, db)

    mock_update.assert_not_awaited()
    assert job.status == "failed"


@pytest.mark.asyncio
@patch("app.services.generation.leg_awaits_draft", new=AsyncMock(return_value=False))
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_superseded_leg_writes_nothing_and_completes(mock_llm, mock_list, mock_update):
    """Format-switch race guard: if the leg is superseded during the LLM call
    (format changed or already drafted), the guarded update writes 0 rows -- no
    stray row is inserted -- and the job still completes cleanly."""
    from app.services.generation import run_format_generation

    campaign = _make_campaign()
    client = _make_client(bvp=_BVP)
    job = _make_job(campaign.id)
    db = _make_db(job, campaign, client)

    leg = _make_leg("x", PostFormat.thread, content={})
    mock_list.return_value = [leg]
    mock_update.return_value = 0  # leg superseded before the write landed
    mock_llm.generate_thread = AsyncMock(return_value={"posts": [{"text": "Hook."}]})

    await run_format_generation(job.id, db)

    mock_update.assert_awaited_once()  # attempted, but guarded by the WHERE clause
    assert job.status == "complete"
    assert job.error_details is None


@pytest.mark.asyncio
@patch("app.services.generation.leg_awaits_draft", new=AsyncMock(return_value=True))
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_fails_when_the_draft_was_not_saved(mock_llm, mock_list, mock_update):
    """0 rows written while the leg still waits for a draft is a failure, not success."""
    from app.services.generation import run_format_generation

    campaign = _make_campaign()
    client = _make_client(bvp=_BVP)
    job = _make_job(campaign.id)
    db = _make_db(job, campaign, client)

    leg = _make_leg("x", PostFormat.thread, content={})
    mock_list.return_value = [leg]
    mock_update.return_value = 0  # leg superseded before the write landed
    mock_llm.generate_thread = AsyncMock(return_value={"posts": [{"text": "Hook."}]})

    await run_format_generation(job.id, db)

    mock_update.assert_awaited_once()  # attempted, but guarded by the WHERE clause
    assert job.status == "failed"
    assert job.error_details



# ---------------------------------------------------------------------------
# integrations.gemini.generate_thread / generate_poll (provider parity)
# ---------------------------------------------------------------------------

def _make_gemini_response(text: str):
    return MagicMock(text=text)


@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_gemini_generate_thread_returns_thread_content_shape(mock_client):
    from app.integrations.gemini import generate_thread

    payload = json.dumps({"posts": [{"text": "Hook post."}, {"text": "Second post."}]})
    mock_client.aio.models.generate_content = AsyncMock(return_value=_make_gemini_response(payload))

    result = await generate_thread("brain dump", _BVP)

    validated = validate_content(PostFormat.thread, result)
    assert [p["text"] for p in validated["posts"]] == ["Hook post.", "Second post."]
    assert isinstance(ThreadContent.model_validate(validated), ThreadContent)


@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_gemini_generate_poll_returns_poll_content_shape(mock_client):
    from app.integrations.gemini import generate_poll

    payload = json.dumps(
        {"question": "Which matters most?", "options": ["Speed", "Polish", "Price"], "duration_minutes": 1440}
    )
    mock_client.aio.models.generate_content = AsyncMock(return_value=_make_gemini_response(payload))

    result = await generate_poll("brain dump", _BVP)
    validated = validate_content(PostFormat.poll, result)
    assert validated["question"] == "Which matters most?"
    assert validated["options"] == ["Speed", "Polish", "Price"]
    assert validated["duration_minutes"] == 1440


@pytest.mark.asyncio
@patch("app.integrations.gemini._client")
async def test_gemini_generate_thread_handles_none_text(mock_client):
    """Gemini can return a blocked/empty candidate (response.text is None); the
    guard surfaces a clean ValueError rather than an AttributeError."""
    from app.integrations.gemini import generate_thread

    mock_client.aio.models.generate_content = AsyncMock(return_value=_make_gemini_response(None))
    with pytest.raises(ValueError):
        await generate_thread("brain dump", _BVP)
