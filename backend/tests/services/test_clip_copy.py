"""Clip Campaign post text (Story 31.10): prompt parity with fake Anthropic and Gemini clients,
limits and dash scrubbing, guarded writes, failure path, dedup and resume."""
import json
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import Select, Update

from app.db.repositories.models import Campaign, CampaignPost, Client, Job, PostFormat
from app.integrations.generation_prompts import (
    SOURCE_MODE_CLIP_TRANSCRIPT,
    apply_source_mode,
    build_clip_source_text,
)
from app.schemas.content_schemas import validate_content
from app.services.clipping import clip_copy
from app.services.clipping.clip_copy import seed_content as _seed_content
from app.services.platform_limits import HARD_LIMITS, over_limit

BVP = {"tone": ["warm", "direct"], "voice_brief": "Talks like a friendly coach.", "cadence": {"avg_sentence_length": 11}}
SOURCE = build_clip_source_text("Why pricing fails", "Most teams guess", "We priced by gut feel and lost our best customers.")

REPLY = {
    "x_post": "Pricing by gut feel cost us -- our best customers.",
    "linkedin_post": "We priced by gut feel. " * 10,
    "instagram_caption": "We priced by gut feel and it hurt. " * 6,
    "facebook_post": "Ever priced by gut feel? We did. " * 8,
    "threads_post": "Gut feel pricing is a trap — trust me.",
}


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": False}))


# ── Prompt and provider parity ───────────────────────────────────────────────


async def _run_provider(provider):
    with ExitStack() as stack:
        stack.enter_context(patch("app.core.config.settings.ANTHROPIC_API_KEY", "test-key"))
        stack.enter_context(patch("app.core.config.settings.GEMINI_API_KEY", "test-key"))
        client = MagicMock()
        if provider == "anthropic":
            client.messages.create = AsyncMock(return_value=MagicMock(content=[MagicMock(text=json.dumps(REPLY))]))
            stack.enter_context(patch("app.integrations.anthropic_client._client", client))
        else:
            client.aio.models.generate_content = AsyncMock(return_value=MagicMock(text=json.dumps(REPLY)))
            stack.enter_context(patch("app.integrations.gemini._client", client))
        fn = clip_copy.get_copy_generator(provider)
        out = await fn(SOURCE, BVP, 0, generation_mode="generate", voice_samples=None,
                       source_mode=SOURCE_MODE_CLIP_TRANSCRIPT)
    if provider == "anthropic":
        prompt = client.messages.create.await_args.kwargs["messages"][0]["content"]
    else:
        prompt = client.aio.models.generate_content.await_args.kwargs["contents"]
    return out, prompt if isinstance(prompt, str) else json.dumps(prompt)


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
async def test_prompt_carries_transcript_title_hook_voice_and_directive(provider):
    out, prompt = await _run_provider(provider)
    assert "We priced by gut feel and lost our best customers." in prompt
    assert "Clip title: Why pricing fails" in prompt and "Clip hook: Most teams guess" in prompt
    assert "SOURCE FOR THESE POSTS (a short video clip)" in prompt
    assert "warm" in prompt  # Brand Voice Profile tone
    for text in out.values():
        assert "--" not in text and "—" not in text


async def test_anthropic_and_gemini_give_identical_posts():
    a, _ = await _run_provider("anthropic")
    g, _ = await _run_provider("gemini")
    assert a == g


def test_default_prompt_is_unchanged_and_unknown_mode_refused():
    assert apply_source_mode("P", None) == "P"
    assert apply_source_mode("P", SOURCE_MODE_CLIP_TRANSCRIPT).startswith("P\nSOURCE FOR THESE POSTS")
    with pytest.raises(ValueError):
        apply_source_mode("P", "other")


def test_source_text_is_dash_free_and_bounded():
    text = build_clip_source_text("A -- title", None, "word " * 5000)
    assert "--" not in text and len(text) < 6200 and "Clip hook" not in text


def test_fit_text_respects_every_hard_limit():
    for platform, limit in HARD_LIMITS.items():
        long = ("word " * (limit // 2)) + "-- end"
        fitted = clip_copy.fit_text(platform, long)
        assert over_limit(platform, fitted) == 0 and "--" not in fitted
    assert clip_copy.fit_text("x", None) == ""


# ── Run: success, failure, resume ────────────────────────────────────────────


class FakeDB:
    def __init__(self, job, campaign, client):
        self.job, self.campaign, self.client = job, campaign, client
        self.commit = AsyncMock()
        self.rollback = AsyncMock()
        self.updates = []

    def add(self, obj):
        pass

    async def execute(self, stmt):
        result = MagicMock()
        if isinstance(stmt, Update):
            self.updates.append(stmt)
            result.rowcount = 1
            return result
        if isinstance(stmt, Select):
            entity = stmt.column_descriptions[0]["entity"]
            value = {Job: self.job, Campaign: self.campaign, Client: self.client}.get(entity)
            result.scalar_one_or_none.return_value = value
            result.scalar_one.return_value = value
            return result
        raise AssertionError(stmt)


def _fixtures(job_status="pending", origin=None):
    campaign = Campaign(
        id=uuid.uuid4(), client_id=uuid.uuid4(), brain_dump=SOURCE, status="pending_approval",
        campaign_type="social_only", origin=origin if origin is not None else {"type": "clip"},
    )
    job = Job(id=uuid.uuid4(), job_type="clip_copy_generation", status=job_status, campaign_id=campaign.id)
    client = Client(id=campaign.client_id, user_id=uuid.uuid4(), name="Acme", brand_voice_profile=BVP,
                    voice_samples=[{"text": "sample"}])
    return job, campaign, client


async def test_run_drafts_texts_and_marks_the_job_complete():
    job, campaign, client = _fixtures()
    db = FakeDB(job, campaign, client)
    generate = AsyncMock(return_value=dict(REPLY))
    with patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=["instagram"])) as legs:
        await clip_copy.run_clip_copy(job.id, db, generate=generate)
    assert job.status == "complete" and job.error_details is None
    kwargs = generate.await_args.kwargs
    assert generate.await_args.args[0] == SOURCE and generate.await_args.args[1] == BVP
    assert kwargs["source_mode"] == SOURCE_MODE_CLIP_TRANSCRIPT and kwargs["voice_samples"] == [{"text": "sample"}]
    # The atomic claim, then one guarded write per platform column (only where still empty).
    claim, *columns = db.updates
    assert "jobs.status = %(status_1)s" in _sql(claim)
    assert len(columns) == 5
    for stmt in columns:
        sql = _sql(stmt)
        assert "IS NULL" in sql and "= %(" in sql
    legs.assert_awaited_once()
    assert campaign.status == "pending_approval"


async def test_only_the_chosen_platforms_get_text(monkeypatch):
    # Story 31.12: origin.platforms lists the platforms that get a post; the rest stay empty.
    job, campaign, client = _fixtures(origin={"type": "clip", "platforms": ["instagram", "linkedin"]})
    db = FakeDB(job, campaign, client)
    written = []

    async def fake_write(db_, campaign_id, texts):
        written.append(dict(texts))
        return list(texts)

    monkeypatch.setattr(clip_copy, "write_texts", fake_write)
    with patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=[])):
        await clip_copy.run_clip_copy(job.id, db, generate=AsyncMock(return_value=dict(REPLY)))
    assert job.status == "complete"
    assert set(written[0]) == {"instagram", "linkedin"}


@pytest.mark.parametrize("kind", ["clip", "media"])
async def test_only_youtube_needs_no_text_and_pays_for_none(kind):
    job, campaign, client = _fixtures(origin={"type": kind, "platforms": ["youtube"]})
    generate = AsyncMock(return_value=dict(REPLY))
    await clip_copy.run_clip_copy(job.id, FakeDB(job, campaign, client), generate=generate)
    generate.assert_not_awaited()
    assert (job.status, job.error_details) == ("complete", None)


def test_chosen_columns_fall_back_to_every_platform_for_older_campaigns():
    _, campaign, _ = _fixtures()
    assert clip_copy.chosen_text_columns(campaign) == clip_copy.PLATFORM_TEXT_COLUMNS
    _, chosen, _ = _fixtures(origin={"type": "clip", "platforms": ["x"]})
    assert clip_copy.chosen_text_columns(chosen) == {"x": "x_post"}


async def test_failure_leaves_the_campaign_usable_and_fails_only_the_job():
    job, campaign, client = _fixtures()
    db = FakeDB(job, campaign, client)
    await clip_copy.run_clip_copy(job.id, db, generate=AsyncMock(side_effect=ValueError("bad json")))
    assert job.status == "failed" and job.error_details == clip_copy.FAILURE_MESSAGE
    assert campaign.status == "pending_approval" and campaign.x_post is None
    db.rollback.assert_awaited()


async def test_empty_reply_fails_the_job():
    job, campaign, client = _fixtures()
    db = FakeDB(job, campaign, client)
    await clip_copy.run_clip_copy(job.id, db, generate=AsyncMock(return_value={k: "" for k in REPLY}))
    assert job.status == "failed"


async def test_a_finished_job_is_not_run_again_and_a_lost_one_resumes():
    job, campaign, client = _fixtures(job_status="complete")
    generate = AsyncMock(return_value=dict(REPLY))
    await clip_copy.run_clip_copy(job.id, FakeDB(job, campaign, client), generate=generate)
    generate.assert_not_awaited()
    job, campaign, client = _fixtures(job_status="in_progress")  # worker lost mid-run
    with patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=[])):
        await clip_copy.run_clip_copy(job.id, FakeDB(job, campaign, client), generate=generate)
    assert job.status == "complete"


async def test_a_campaign_not_made_from_a_clip_is_refused():
    job, campaign, client = _fixtures(origin={})
    generate = AsyncMock()
    await clip_copy.run_clip_copy(job.id, FakeDB(job, campaign, client), generate=generate)
    assert job.status == "failed"
    generate.assert_not_awaited()


# ── Guarded leg writes ───────────────────────────────────────────────────────


def _leg(platform, fmt, status="pending"):
    content = {} if fmt == "feed" else validate_content(PostFormat(fmt), _seed_content(platform, fmt))
    return CampaignPost(
        id=uuid.uuid4(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform=platform,
        post_format=fmt, status=status, content=content,
    )


async def test_leg_captions_only_replace_the_exact_seed_of_unpublished_video_legs():
    legs = [
        _leg("instagram", "reel"),
        _leg("x", "video"),
        _leg("instagram", "story"),  # a Story shows no caption
        _leg("linkedin", "feed"),  # not a video leg
        _leg("facebook_page", "reel", status="published"),
    ]
    db = FakeDB(None, None, None)
    texts = {"instagram": "IG text", "x": "X text", "linkedin": "LI", "facebook_page": "FB"}
    with patch.object(clip_copy, "list_campaign_posts_for_campaign", AsyncMock(return_value=legs)):
        written = await clip_copy.write_leg_captions(db, uuid.uuid4(), texts)
    assert written == ["instagram", "x"]
    for stmt in db.updates:
        sql = _sql(stmt)
        assert "campaign_posts.content = %(content_1)s::JSONB" in sql and "campaign_posts.post_format" in sql
        # The seed binds as a dict (encoded once), never as a JSON string.
        assert isinstance(stmt.compile(dialect=postgresql.dialect()).params["content_1"], dict)
        params = stmt.compile(dialect=postgresql.dialect()).params
        assert params["content"]["caption"] in ("IG text", "X text")


async def test_leg_write_skips_platforms_without_text():
    db = FakeDB(None, None, None)
    with patch.object(clip_copy, "list_campaign_posts_for_campaign", AsyncMock(return_value=[_leg("instagram", "reel")])):
        assert await clip_copy.write_leg_captions(db, uuid.uuid4(), {"instagram": ""}) == []
    assert db.updates == []


# ── Dedup ────────────────────────────────────────────────────────────────────


async def test_ensure_copy_job_reuses_an_active_job_and_records_a_new_one_on_the_origin():
    job, campaign, client = _fixtures()
    job.started_at = clip_copy._utcnow()
    db = FakeDB(job, campaign, client)
    with patch.object(clip_copy, "_latest_open_job", AsyncMock(return_value=job)):
        same, created = await clip_copy.ensure_copy_job(db, campaign)
    assert same is job and created is False
    new = Job(id=uuid.uuid4(), job_type="clip_copy_generation", status="pending")
    with patch.object(clip_copy, "_latest_open_job", AsyncMock(return_value=None)), patch.object(
        clip_copy, "create_job", AsyncMock(return_value=new)
    ):
        got, created = await clip_copy.ensure_copy_job(db, campaign)
    assert got is new and created is True and campaign.origin["copy_job_id"] == str(new.id)
    db.commit.assert_awaited()


async def test_active_copy_job_treats_an_old_running_job_as_lost():
    job, campaign, client = _fixtures(job_status="in_progress")
    job.started_at = clip_copy._utcnow() - timedelta(minutes=30)
    assert await clip_copy.active_copy_job(FakeDB(job, campaign, client), campaign.id) is None
    job.started_at = clip_copy._utcnow()
    assert await clip_copy.active_copy_job(FakeDB(job, campaign, client), campaign.id) is job


async def test_ensure_copy_job_locks_the_campaign_and_fails_a_lost_job():
    job, campaign, client = _fixtures(job_status="in_progress")
    job.started_at = clip_copy._utcnow() - timedelta(hours=1)
    db = FakeDB(job, campaign, client)
    seen = []
    real = db.execute

    async def spy(stmt):
        seen.append(stmt)
        return await real(stmt)

    db.execute = spy
    new = Job(id=uuid.uuid4(), job_type="clip_copy_generation", status="pending")
    with patch.object(clip_copy, "_latest_open_job", AsyncMock(return_value=job)), patch.object(
        clip_copy, "create_job", AsyncMock(return_value=new)
    ):
        got, created = await clip_copy.ensure_copy_job(db, campaign)
    assert "FOR UPDATE" in _sql(seen[0])
    assert got is new and created and job.status == "failed"


async def test_a_job_already_claimed_elsewhere_does_not_run():
    job, campaign, client = _fixtures()
    db = FakeDB(job, campaign, client)
    real = db.execute

    async def no_claim(stmt):
        result = await real(stmt)
        if isinstance(stmt, Update):
            result.rowcount = 0
        return result

    db.execute = no_claim
    generate = AsyncMock()
    await clip_copy.run_clip_copy(job.id, db, generate=generate)
    generate.assert_not_awaited()


async def test_in_flight_legs_are_not_written():
    db = FakeDB(None, None, None)
    leg = _leg("instagram", "reel")
    with patch.object(clip_copy, "list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])), patch.object(
        clip_copy, "publish_activity", return_value={"in_flight": True}
    ):
        assert await clip_copy.write_leg_captions(db, uuid.uuid4(), {"instagram": "x"}) == []


def test_scrub_dashes_leaves_clean_punctuation():
    from app.integrations.generation_prompts import scrub_dashes

    assert scrub_dashes("a \u2014 b") == "a, b"
    assert scrub_dashes("a -- b") == "a, b"
    assert scrub_dashes("well-known") == "well-known"


# ── Return to review (Story 35-1) ────────────────────────────────────────────


class ReviewDB(FakeDB):
    """The Campaign is approved while the draft runs: only a locked re-read sees it."""

    def __init__(self, *args, rowcount=1):
        super().__init__(*args)
        self.rowcount = rowcount
        self.status_at_commit = []

        async def commit():
            self.status_at_commit.append(self.campaign.status)

        self.commit = AsyncMock(side_effect=commit)

    async def execute(self, stmt):
        result = await super().execute(stmt)
        if isinstance(stmt, Update) and stmt.table.name == "campaigns":
            result.rowcount = self.rowcount
        if isinstance(stmt, Select) and "FOR UPDATE" in _sql(stmt):
            assert stmt.get_execution_options().get("populate_existing") is True
            self.campaign.status = "approved"
        return result


@pytest.mark.parametrize("text_written,captions,expected", [
    (1, [], "pending_approval"),
    (0, ["instagram"], "pending_approval"),
    (0, [], "approved"),
])
async def test_drafted_text_sends_an_approved_campaign_back_to_review(text_written, captions, expected):
    job, campaign, client = _fixtures()
    when = datetime(2026, 12, 30, 9, 0)
    campaign.scheduled_at = when
    db = ReviewDB(job, campaign, client, rowcount=text_written)
    with patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=captions)):
        await clip_copy.run_clip_copy(job.id, db, generate=AsyncMock(return_value=dict(REPLY)))
    assert job.status == "complete"
    assert campaign.status == expected and campaign.scheduled_at == when
    # One commit carries the texts, the status and the finished job.
    assert db.status_at_commit == ["pending_approval", expected]
