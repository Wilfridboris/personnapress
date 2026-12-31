"""Clip to Campaign service (Story 31.10): platform plan derived from data, preference order,
fit skipping with reasons, clip checks, source text, and every failure point of the create."""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.db.repositories.models import Campaign, CampaignPost, Clip, MediaItem, PostFormat, utcnow
from app.integrations import supabase_storage
from app.services.clipping import clip_campaign as cc
from app.services.clipping.clip_campaign import ClipCampaignRefused, PlatformPlan
from app.services.post_formats import (
    PUBLISHABLE_FORMATS_BY_PLATFORM,
    SINGLE_VIDEO_PAIRS,
    VIDEO_OR_IMAGE_PAIRS,
)

S = "app.services.clipping.clip_campaign"

FACTS = {
    "status": "ready", "byte_size": 5000, "duration_seconds": 30.0, "width": 1080, "height": 1920,
    "coded_width": 1080, "coded_height": 1920, "rotation": 0, "container": "mp4", "major_brand": "isom",
    "declared_container": "mp4", "video_codec": "h264", "audio_codec": "aac", "video_codec_tag": "avc1",
    "audio_codec_tag": "mp4a", "frame_rate": 30.0, "has_audio": True, "moov_at_end": False, "etag": "e1",
    "probe_bytes_read": 9000, "verified_at": "2026-11-30T12:00:00+00:00",
}

ALL = ["x", "linkedin", "instagram", "facebook_page", "threads"]


def _exported_clip(**kw):
    clip_id, rec_id, client_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    path = f"clip-exports/{client_id}/{rec_id}/{clip_id}-export-e1.mp4"
    clip = Clip(
        id=clip_id, recording_id=rec_id, client_id=client_id, user_id=uuid.uuid4(), status="accepted",
        origin="suggested", start_seconds=10.0, end_seconds=40.0, title="Why pricing fails", hook="Most teams guess",
        export_state="exported", export_stale=False,
        export={"id": "e1", "storage_path": path, "url": "https://s/x.mp4", "video": dict(FACTS)},
        created_at=utcnow(), updated_at=utcnow(),
    )
    for k, v in kw.items():
        setattr(clip, k, v)
    return clip


# ── Plan ─────────────────────────────────────────────────────────────────────


def test_candidates_are_derived_from_the_registered_pairs_and_publishable_map():
    for platform in ALL:
        expected = {
            fmt for (p, fmt) in SINGLE_VIDEO_PAIRS | VIDEO_OR_IMAGE_PAIRS
            if p == platform and any(f.value == fmt for f in PUBLISHABLE_FORMATS_BY_PLATFORM[platform])
        }
        assert set(cc.video_format_candidates(platform)) == expected


def test_reel_is_preferred_over_story_on_instagram_and_facebook():
    assert cc.video_format_candidates("instagram")[:2] == ["reel", "story"]
    assert cc.video_format_candidates("facebook_page")[:2] == ["reel", "story"]
    assert cc.CLIP_FORMAT_PREFERENCE == ("reel", "video", "story")


def _without(platform):
    """The registered video pairs with every pair of ``platform`` removed (a genuinely video-less platform)."""
    return (
        {pair for pair in SINGLE_VIDEO_PAIRS if pair[0] != platform},
        {pair for pair in VIDEO_OR_IMAGE_PAIRS if pair[0] != platform},
    )


@pytest.fixture
def linkedin_has_no_video(monkeypatch):
    """Make LinkedIn video-less inside the test, so no test depends on which real platforms take video."""
    single, either = _without("linkedin")
    monkeypatch.setattr(f"{S}.SINGLE_VIDEO_PAIRS", single)
    monkeypatch.setattr(f"{S}.VIDEO_OR_IMAGE_PAIRS", either)


def test_threads_is_a_video_target_with_format_video():
    assert cc.video_format_candidates("threads") == ["video"]
    assert "threads" in cc.video_capable_platforms()
    plan = cc.plan_platforms(["threads"], FACTS)
    assert plan.selected == [{"platform": "threads", "post_format": "video", "label": plan.selected[0]["label"]}]
    assert plan.skipped == []


def test_adding_a_pair_makes_the_platform_appear():
    # With its pairs removed a platform is not a target; registering a pair
    # back makes it one with no code change here.
    single, either = _without("linkedin")
    assert "linkedin" not in cc.video_capable_platforms(single_video_pairs=single, video_or_image_pairs=either)
    assert cc.video_format_candidates("linkedin", single_video_pairs=single, video_or_image_pairs=either) == []
    single |= {("linkedin", PostFormat.video.value)}
    assert cc.video_format_candidates("linkedin", single_video_pairs=single, video_or_image_pairs=either) == ["video"]
    assert "linkedin" in cc.video_capable_platforms(single_video_pairs=single, video_or_image_pairs=either)


def test_a_new_pair_without_recorded_constraints_is_skipped_with_a_plain_reason(monkeypatch):
    constraints = {k: v for k, v in cc.VIDEO_CONSTRAINTS.items() if k != ("threads", "video")}
    monkeypatch.setattr(f"{S}.VIDEO_CONSTRAINTS", constraints)
    plan = cc.plan_platforms(["threads"], FACTS)
    assert plan.selected == []
    assert plan.skipped[0]["platform"] == "threads" and "not recorded" in plan.skipped[0]["reason"]
    assert plan.skipped[0]["reason"] == "Threads Video: video rules are not recorded yet."


def test_plan_selects_one_fitting_format_per_connected_platform(linkedin_has_no_video):
    plan = cc.plan_platforms(ALL, FACTS)
    chosen = {s["platform"]: s["post_format"] for s in plan.selected}
    assert chosen.get("instagram") == "reel" and chosen.get("facebook_page") == "reel"
    assert chosen.get("threads") == "video"
    assert set(chosen) | {s["platform"] for s in plan.skipped} == set(ALL)
    linkedin = next(s for s in plan.skipped if s["platform"] == "linkedin")
    assert linkedin["reason"] == "LinkedIn does not take a video post yet."


def test_unconnected_platforms_are_ignored():
    plan = cc.plan_platforms(["instagram"], FACTS)
    assert [s["platform"] for s in plan.selected] == ["instagram"] and plan.skipped == []


def test_a_clip_too_long_for_every_format_is_skipped_with_the_validator_reason():
    long_video = {**FACTS, "duration_seconds": 4 * 3600.0}
    plan = cc.plan_platforms(["instagram"], long_video)
    assert plan.selected == []
    assert plan.skipped[0]["platform"] == "instagram" and plan.skipped[0]["reason"]


def test_falls_back_to_the_next_format_when_the_preferred_one_does_not_fit(monkeypatch):
    real = cc.fits_for_meta

    def fake(meta, keys):
        out = real(meta, keys)
        if keys == [("instagram", "reel")]:
            out = [{**out[0], "fits": False, "messages": ["Too short."]}]
        return out

    monkeypatch.setattr(f"{S}.fits_for_meta", fake)
    plan = cc.plan_platforms(["instagram"], FACTS)
    assert plan.selected[0]["post_format"] == "story"


def test_a_blocked_format_is_never_selected(monkeypatch):
    real = cc.fits_for_meta

    def fake(meta, keys):
        return [{**f, "blocker": "Rules incomplete."} for f in real(meta, keys)]

    monkeypatch.setattr(f"{S}.fits_for_meta", fake)
    plan = cc.plan_platforms(["instagram", "x"], FACTS)
    assert plan.selected == []
    assert all(s["reason"] == "Rules incomplete." for s in plan.skipped)


# ── Clip checks ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "changes, code",
    [
        ({"campaign_id": uuid.uuid4()}, "CLIP_ALREADY_IN_CAMPAIGN"),
        ({"status": "discarded"}, "CLIP_DISCARDED"),
        ({"export_state": None}, "CLIP_NOT_EXPORTED"),
        ({"export_state": "exporting"}, "CLIP_NOT_EXPORTED"),
        ({"export_stale": True}, "EXPORT_STALE"),
        ({"export": {"id": "e1", "storage_path": "elsewhere/x.mp4", "video": FACTS}}, "CLIP_NOT_EXPORTED"),
    ],
)
def test_check_clip_refusals(changes, code):
    clip = _exported_clip(**changes)
    with pytest.raises(ClipCampaignRefused) as exc:
        cc.check_clip(clip)
    assert exc.value.code == code and exc.value.status == 409 and exc.value.message
    if code == "CLIP_ALREADY_IN_CAMPAIGN":
        assert exc.value.campaign_id == changes["campaign_id"]


def test_check_clip_returns_the_export_source():
    clip = _exported_clip()
    src = cc.check_clip(clip)
    assert src["bucket"] == "campaign-videos" and src["path"].startswith("clip-exports/") and src["video"]["width"] == 1080


async def test_preview_reports_refusal_or_plan(linkedin_has_no_video):
    clip = _exported_clip(export_stale=True)
    out = await cc.preview(AsyncMock(), clip)
    assert out["can_create"] is False and out["refusal"]["code"] == "EXPORT_STALE" and out["platforms"] == []
    clip = _exported_clip()
    with patch(f"{S}.connected_platforms", AsyncMock(return_value=["instagram", "linkedin"])):
        out = await cc.preview(AsyncMock(), clip)
    assert out["can_create"] is True and out["platforms"][0]["post_format"] == "reel"
    assert out["skipped"][0]["platform"] == "linkedin"


# ── Source text ──────────────────────────────────────────────────────────────


class _Transcript:
    def __init__(self, text):
        self.text = text

    def word_range(self, start, end):
        return 1, 4


async def test_source_text_uses_words_in_range_with_corrections_and_hidden_words():
    clip = _exported_clip(captions={"corrections": {"2": "PersonPress", "3": ""}})
    t = _Transcript(["before", "Pricing", "personapress", "um", "after"])
    with patch(f"{S}.load_transcript", AsyncMock(return_value=t)):
        text = await cc.clip_source_text(AsyncMock(), clip)
    assert "Clip transcript: Pricing PersonPress" in text
    assert "before" not in text and "um" not in text and "after" not in text
    assert "Clip title: Why pricing fails" in text and "Clip hook: Most teams guess" in text


# ── Create: success and failure points ───────────────────────────────────────


def _db():
    db = AsyncMock()
    db.add = MagicMock()
    return db


def _create_patches(copy=None, set_format=None, job=None):
    job = job or MagicMock(id=uuid.uuid4())
    row = MagicMock()
    return (
        patch(f"{S}.load_transcript", AsyncMock(return_value=None)),
        patch(f"{S}.supabase_storage.copy_object", copy or AsyncMock(return_value="k")),
        patch(f"{S}.video_assets.delete_video_object", AsyncMock()),
        patch(f"{S}.lock_campaign_media", AsyncMock()),
        patch(f"{S}.set_post_format", set_format or AsyncMock(return_value=row)),
        patch(f"{S}.create_job", AsyncMock(return_value=job)),
    )


async def _create(clip, db, plan, reserve=None, **kw):
    p = _create_patches(**kw)
    with p[0], p[1] as copy, p[2] as delete, p[3], p[4] as set_format, p[5]:
        try:
            result = await cc.create_campaign_from_clip(
                db, clip, source=cc.check_clip(clip), plan=plan, reserve=reserve
            )
        except BaseException as exc:  # noqa: BLE001
            return exc, copy, delete, set_format
        return result, copy, delete, set_format


async def test_create_copies_the_export_and_commits_campaign_video_legs_and_link_once():
    clip = _exported_clip(status="suggested")
    db = _db()
    plan = cc.plan_platforms(["instagram", "x"], FACTS)
    result, copy, delete, set_format = await _create(clip, db, plan)
    campaign = result.campaign
    assert isinstance(campaign, Campaign) and campaign.status == "pending_approval"
    assert campaign.campaign_type == "social_only" and campaign.skip_image is True
    assert campaign.origin["type"] == "clip" and campaign.origin["clip_id"] == str(clip.id)
    assert campaign.origin["title"] == "Why pricing fails" and campaign.origin["copy_job_id"] == str(result.job_id)
    src, dest = copy.await_args.args[1], copy.await_args.args[3]
    assert copy.await_args.args[0] == "campaign-videos" and src.startswith("clip-exports/")
    assert dest.startswith(f"{campaign.id}/") and dest.endswith(".mp4")
    items = [c.args[0] for c in db.add.call_args_list if isinstance(c.args[0], MediaItem)]
    assert len(items) == 1 and items[0].media_type == "video" and items[0].meta["status"] == "ready"
    assert items[0].meta["storage_path"] == dest and items[0].meta["width"] == 1080
    assert items[0].meta["mime_type"] == "video/mp4" and "etag" not in items[0].meta
    assert clip.campaign_id == campaign.id and clip.video_media_item_id == items[0].id
    assert clip.status == "accepted"
    assert {c.kwargs["platform"] for c in set_format.await_args_list} == {s["platform"] for s in plan.selected}
    db.commit.assert_awaited_once()
    delete.assert_not_awaited()


async def test_failure_point_copy_missing_source_creates_nothing():
    clip = _exported_clip()
    db = _db()
    exc, _, delete, _ = await _create(
        clip, db, cc.plan_platforms(["instagram"], FACTS),
        copy=AsyncMock(side_effect=supabase_storage.StorageObjectMissing("x")),
    )
    assert isinstance(exc, ClipCampaignRefused) and exc.code == "EXPORT_MISSING"
    db.add.assert_not_called()
    db.commit.assert_not_awaited()
    assert clip.campaign_id is None


async def test_failure_point_copy_http_error_is_503_and_cleans_a_partial_copy():
    clip = _exported_clip()
    db = _db()
    exc, _, delete, _ = await _create(
        clip, db, cc.plan_platforms(["instagram"], FACTS), copy=AsyncMock(side_effect=httpx.ConnectTimeout("t"))
    )
    assert isinstance(exc, ClipCampaignRefused) and exc.code == "STORAGE_UNAVAILABLE" and exc.status == 503
    delete.assert_awaited_once()
    db.commit.assert_not_awaited()


async def test_failure_point_storage_not_configured_is_503():
    clip = _exported_clip()
    exc, *_ = await _create(
        clip, _db(), cc.plan_platforms(["instagram"], FACTS),
        copy=AsyncMock(side_effect=supabase_storage.StorageNotConfigured("no")),
    )
    assert isinstance(exc, ClipCampaignRefused) and exc.status == 503


async def test_failure_point_leg_write_rolls_back_and_deletes_the_copied_object():
    clip = _exported_clip()
    db = _db()
    plan = cc.plan_platforms(["instagram"], FACTS)
    exc, copy, delete, _ = await _create(clip, db, plan, set_format=AsyncMock(side_effect=RuntimeError("db")))
    assert isinstance(exc, RuntimeError)
    db.rollback.assert_awaited()
    db.commit.assert_not_awaited()
    delete.assert_awaited_once_with(copy.await_args.args[3])


async def test_failure_point_commit_rolls_back_and_deletes_the_copied_object():
    clip = _exported_clip()
    db = _db()
    db.commit = AsyncMock(side_effect=RuntimeError("commit"))
    exc, copy, delete, _ = await _create(clip, db, cc.plan_platforms(["instagram"], FACTS))
    assert isinstance(exc, RuntimeError)
    db.rollback.assert_awaited()
    delete.assert_awaited_once_with(copy.await_args.args[3])


async def test_seed_content_matches_the_registry_shapes():
    from app.schemas.content_schemas import validate_content
    from app.services.clipping.clip_copy import seed_content

    reel = validate_content(PostFormat.reel, seed_content("instagram", "reel"))
    story = validate_content(PostFormat.story, seed_content("instagram", "story"))
    video = validate_content(PostFormat.video, seed_content("x", "video"))
    assert reel["caption"] == "" and reel["share_to_feed"] is True
    assert story["slides"] == [{"caption": ""}] or story["slides"] == [{}] or len(story["slides"]) == 1
    assert video["caption"] == ""


async def test_no_platform_for_the_video_is_refused_before_any_copy():
    clip = _exported_clip()
    db = _db()
    exc, copy, delete, _ = await _create(clip, db, PlatformPlan())
    assert isinstance(exc, ClipCampaignRefused) and exc.code == "NO_VIDEO_PLATFORM"
    copy.assert_not_awaited()
    db.commit.assert_not_awaited()


async def test_preview_refuses_when_no_platform_takes_the_video(linkedin_has_no_video):
    clip = _exported_clip()
    with patch(f"{S}.connected_platforms", AsyncMock(return_value=["linkedin"])):
        out = await cc.preview(AsyncMock(), clip)
    assert out["can_create"] is False and out["refusal"]["code"] == "NO_VIDEO_PLATFORM"


async def test_failure_point_campaign_limit_after_copy_deletes_the_copied_object():
    from fastapi import HTTPException

    clip = _exported_clip()
    db = _db()
    reserve = AsyncMock(side_effect=HTTPException(status_code=400, detail={}))
    exc, copy, delete, _ = await _create(clip, db, cc.plan_platforms(["instagram"], FACTS), reserve=reserve)
    assert isinstance(exc, HTTPException) and exc.status_code == 400
    # The locking gate runs after the network copy, never before it.
    copy.assert_awaited_once()
    delete.assert_awaited_once_with(copy.await_args.args[3])
    db.commit.assert_not_awaited()


async def test_failure_point_cancelled_request_deletes_the_copied_object():
    import asyncio

    clip = _exported_clip()
    db = _db()
    db.commit = AsyncMock(side_effect=asyncio.CancelledError())
    exc, copy, delete, _ = await _create(clip, db, cc.plan_platforms(["instagram"], FACTS))
    assert isinstance(exc, asyncio.CancelledError)
    delete.assert_awaited_once_with(copy.await_args.args[3])


# ── Platform choice (Story 31.12) ────────────────────────────────────────────


def test_skipped_platforms_say_whether_they_can_take_text_alone(linkedin_has_no_video):
    long_video = {**FACTS, "duration_seconds": 4 * 3600.0}
    plan = cc.plan_platforms(["instagram", "linkedin"], long_video)
    flags = {s["platform"]: s["text_only"] for s in plan.skipped}
    assert flags == {"instagram": False, "linkedin": True}


def test_default_selection_keeps_video_platforms_and_adds_no_text_only(linkedin_has_no_video):
    plan = cc.apply_selection(cc.plan_platforms(["instagram", "linkedin"], FACTS), None)
    assert [p["platform"] for p in plan.selected] == ["instagram"]
    assert plan.text_only == [] and [s["platform"] for s in plan.skipped] == ["linkedin"]
    assert plan.platforms() == ["instagram"]


def test_chosen_text_only_platform_is_kept_and_unchosen_video_platform_is_dropped(linkedin_has_no_video):
    base = cc.plan_platforms(["instagram", "facebook_page", "linkedin"], FACTS)
    plan = cc.apply_selection(base, ["instagram", "linkedin", "instagram"])
    assert [p["platform"] for p in plan.selected] == ["instagram"]
    assert [p["platform"] for p in plan.text_only] == ["linkedin"]
    dropped = next(s for s in plan.skipped if s["platform"] == "facebook_page")
    assert dropped["reason"] == "Not chosen for this Campaign."
    assert plan.platforms() == ["instagram", "linkedin"]


@pytest.mark.parametrize(
    "chosen, code, status",
    [
        ([], "NO_PLATFORM_SELECTED", 422),
        (["instagram", "x"], "PLATFORM_NOT_CONNECTED", 422),
        (["linkedin"], "NO_VIDEO_PLATFORM", 409),
    ],
)
def test_selection_refusals(linkedin_has_no_video, chosen, code, status):
    base = cc.plan_platforms(["instagram", "linkedin"], FACTS)
    with pytest.raises(ClipCampaignRefused) as exc:
        cc.apply_selection(base, chosen)
    assert exc.value.code == code and exc.value.status == status and exc.value.message


def test_a_platform_that_needs_media_cannot_be_chosen_text_only():
    long_for_reels = {**FACTS, "duration_seconds": 4 * 3600.0}
    base = cc.plan_platforms(["instagram", "x"], long_for_reels)
    base.selected.append({"platform": "x", "post_format": "video", "label": "X Video"})
    base.skipped = [s for s in base.skipped if s["platform"] != "x"]
    with pytest.raises(ClipCampaignRefused) as exc:
        cc.apply_selection(base, ["x", "instagram"])
    assert exc.value.code == "TEXT_ONLY_UNAVAILABLE" and "Instagram" in exc.value.message


async def test_create_records_the_chosen_platforms_on_the_origin(linkedin_has_no_video):
    clip = _exported_clip()
    plan = cc.apply_selection(cc.plan_platforms(["instagram", "linkedin", "facebook_page"], FACTS), ["instagram", "linkedin"])
    result, _, _, set_format = await _create(clip, _db(), plan)
    assert result.campaign.origin["platforms"] == ["instagram", "linkedin"]
    # Legs only for the video platforms; a text-only platform gets its column, not a leg.
    assert {c.kwargs["platform"] for c in set_format.await_args_list} == {"instagram"}


def test_no_body_and_no_video_platform_keeps_the_no_video_refusal(linkedin_has_no_video):
    with pytest.raises(ClipCampaignRefused) as exc:
        cc.apply_selection(cc.plan_platforms(["linkedin"], FACTS), None)
    assert exc.value.code == "NO_VIDEO_PLATFORM" and exc.value.status == 409
    assert exc.value.message == cc.NO_VIDEO_PLATFORM


# ── YouTube (Story 32-5) ─────────────────────────────────────────────────────


def test_a_clip_goes_to_youtube_only_when_the_person_says_so(linkedin_has_no_video):
    base = cc.plan_platforms(["instagram", "youtube"], FACTS)
    assert [p["platform"] for p in base.selected] == ["instagram", "youtube"]
    assert cc.apply_selection(base, None).platforms() == ["instagram"]
    assert cc.apply_selection(base, ["youtube"]).platforms() == ["youtube"]
    with pytest.raises(ClipCampaignRefused) as exc:
        cc.apply_selection(cc.plan_platforms(["youtube"], FACTS), None)
    assert exc.value.code == "NO_PLATFORM_SELECTED"


def test_a_wide_clip_is_no_short_and_youtube_takes_no_text_alone():
    plan = cc.plan_platforms(["x", "youtube"], {**FACTS, "width": 1920, "height": 1080})
    [skipped] = [p for p in plan.skipped if p["platform"] == "youtube"]
    assert skipped["reason"] == "This clip is wider than it is tall. A Short must be vertical or square."
    assert skipped["text_only"] is False
    both = cc.plan_platforms(["youtube"], {**FACTS, "width": 1920, "height": 1080, "byte_size": 300 * 10**9}).skipped[0]["reason"]
    assert both.startswith(f"{skipped['reason']} This video file is ") and both.count("wide") == 1
    with pytest.raises(ClipCampaignRefused) as exc:
        cc.apply_selection(plan, ["x", "youtube"])
    assert (exc.value.code, exc.value.message) == ("TEXT_ONLY_UNAVAILABLE", "YouTube cannot post text alone.")
    square = cc.plan_platforms(["youtube"], {**FACTS, "width": 1080, "height": 1080})
    assert [p["platform"] for p in square.selected] == ["youtube"]


async def test_a_short_from_a_clip_starts_with_the_clip_title():
    clip = _exported_clip(title="Why <b>pricing</b>\nfails")
    post = CampaignPost(campaign_id=uuid.uuid4(), client_id=clip.client_id, platform="youtube", post_format=PostFormat.short)
    plan = cc.apply_selection(cc.plan_platforms(["youtube"], FACTS), ["youtube"])
    await _create(clip, _db(), plan, set_format=AsyncMock(return_value=post))
    assert (post.content["title"], post.content["caption"]) == ("Why bpricing/b fails", "")


def test_export_state_constant_matches_the_export_service():
    from app.db.repositories.clips import EXPORT_STATE_EXPORTED
    from app.services.clipping import clip_export

    assert EXPORT_STATE_EXPORTED == clip_export.STATE_EXPORTED
