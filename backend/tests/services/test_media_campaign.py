"""Post my media plan and create (batch 10): format choice, plain reasons, text only, choice checks,
and every failure point of the create (copies cleaned, nothing committed)."""
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.db.repositories.models import Campaign, MediaItem, PostFormat
from app.integrations import supabase_storage
from app.schemas.content_schemas import validate_content
from app.services import media_campaign as mc
from app.services import media_staging as ms
from tests.services.test_media_staging import CLIENT, FACTS, USER, image_token, video_token

S = "app.services.media_campaign"
ALL = ["x", "linkedin", "instagram", "facebook_page", "threads"]


def files(*tokens):
    return [ms.read_token(t, client_id=CLIENT, user_id=USER) for t in tokens]


def video(**facts):
    return video_token(facts={**FACTS, **facts})


def rows(plan):
    return {r.platform: r for r in plan.rows}


# ── Plan ─────────────────────────────────────────────────────────────────────


def test_short_vertical_video_is_a_reel_on_instagram_and_a_video_on_linkedin():
    plan = mc.plan_media(["instagram", "linkedin"], files(video()))
    r = rows(plan)
    assert r["instagram"].chosen_format == "reel" and r["instagram"].formats[0] == {"post_format": "reel", "label": "Reel"}
    assert "story" in [f["post_format"] for f in r["instagram"].formats]
    assert r["linkedin"].chosen_format == "video" and r["linkedin"].reason is None
    assert {u["platform"] for u in plan.unconnected} == {"x", "facebook_page", "threads", "youtube"}
    assert all(u["label"] for u in plan.unconnected)


def test_a_too_long_video_is_unticked_on_threads_with_the_length_reason_and_text_only():
    plan = mc.plan_media(["threads", "x"], files(video(duration_seconds=370.0)))
    threads = rows(plan)["threads"]
    assert threads.chosen_format is None and threads.formats == [] and threads.text_only is True
    assert threads.reason == "Threads: this video is 6:10; Threads takes up to 5:00."


def test_instagram_cannot_take_text_alone():
    plan = mc.plan_media(["instagram"], files(video(duration_seconds=4000.0)))
    ig = rows(plan)["instagram"]
    assert ig.chosen_format is None and ig.text_only is False and ig.reason.startswith("Instagram: ")


def test_three_jpegs_are_carousel_and_multi_image():
    plan = mc.plan_media(ALL, files(image_token(), image_token(), image_token()))
    r = rows(plan)
    assert r["instagram"].chosen_format == "carousel"
    assert r["x"].chosen_format == "multi_image" and r["x"].formats[0]["label"] == "Multi-image"
    assert r["linkedin"].chosen_format == "multi_image"
    assert r["threads"].chosen_format == "carousel"
    fb = r["facebook_page"]
    assert fb.chosen_format is None and fb.text_only is True
    assert fb.reason == "Facebook: you added 3 images; Facebook takes one image per post."


def test_webp_on_linkedin_and_threads_carousels_gives_the_publish_reason():
    plan = mc.plan_media(ALL, files(image_token(), image_token(ext=".webp")))
    r = rows(plan)
    assert r["linkedin"].chosen_format is None and "WEBP" in r["linkedin"].reason
    assert r["linkedin"].reason.startswith("LinkedIn: Image 2 is a WEBP file.")
    assert r["threads"].chosen_format is None and r["threads"].reason.startswith("Threads: ")
    assert r["instagram"].chosen_format == "carousel"  # Instagram only warns about non-JPEG
    assert r["x"].chosen_format == "multi_image"


def test_counts_follow_the_ranges():
    plan = mc.plan_media(["x", "instagram"], files(*[image_token() for _ in range(11)]))
    r = rows(plan)
    assert r["x"].reason == "X: An X Multi-image post can have at most 4 images."
    assert r["instagram"].reason == "Instagram: An Instagram Carousel can have at most 10 images."


def test_one_image_is_a_post_everywhere_and_a_story_where_one_exists():
    plan = mc.plan_media(ALL, files(image_token()))
    r = rows(plan)
    assert all(row.chosen_format == "feed" for row in plan.rows)
    assert r["instagram"].formats == [{"post_format": "feed", "label": "Post"}, {"post_format": "story", "label": "Story"}]
    assert [f["post_format"] for f in r["facebook_page"].formats] == ["feed", "story"]
    webp = rows(mc.plan_media(["facebook_page"], files(image_token(ext=".webp"))))["facebook_page"]
    assert [f["post_format"] for f in webp.formats] == ["feed"]  # a WEBP Facebook Story is blocked at publish


def test_images_and_a_video_fit_only_the_threads_carousel():
    plan = mc.plan_media(ALL, files(image_token(), video()))
    r = rows(plan)
    assert r["threads"].chosen_format == "carousel"
    for platform in ("x", "linkedin", "instagram", "facebook_page"):
        assert r[platform].chosen_format is None
        assert r[platform].reason.endswith("you added 1 image and 1 video; " f"{r[platform].label} does not mix images and videos in one post.")
    two = rows(mc.plan_media(["x", "threads"], files(video(), video())))
    assert two["x"].reason == "X: you added 2 videos; X takes one video per post."
    assert two["threads"].chosen_format == "carousel"


@pytest.mark.parametrize("staged, reason", [
    ([image_token()], "A Short needs a video."),
    ([image_token(), image_token()], "A Short needs a video."),
    ([video(), video()], "A Short takes one video."),
    ([image_token(), video()], "A Short takes one video."),
    ([video(width=1920, height=1080)], "The video is wider than it is tall. A Short must be vertical or square."),
    ([video(duration_seconds=180.4)], "The video is 3:01. A Short can be up to 3:00."),
    ([video(duration_seconds=370.0, width=1920, height=1080)],
     "The video is 6:10. A Short can be up to 3:00. The video is wider than it is tall. A Short must be vertical or square."),
    ([video(duration_seconds=200.0, video_codec="mpeg4")],
     "The video is 3:20. A Short can be up to 3:00. This video uses the MPEG4 video format. YouTube Shorts accept H.264, "
     "HEVC (H.265), VP8 or VP9 video, so export it again in one of those formats."),
])
def test_why_the_media_is_no_youtube_short(staged, reason):
    """The sentences of the design, and never as text alone (Story 32-6)."""
    plan = mc.plan_media(["youtube", "x"], files(*staged))
    row = rows(plan)["youtube"]
    assert (row.reason, row.formats, row.chosen_format, row.text_only) == (reason, [], None, False)
    with pytest.raises(mc.MediaCampaignRefused) as exc:
        mc.apply_choice(plan, [], ["youtube"])
    assert (exc.value.code, exc.value.message) == ("TEXT_ONLY_UNAVAILABLE", "YouTube cannot post text alone.")


@pytest.mark.parametrize("facts", [{}, {"width": 1080, "height": 1080}, {"duration_seconds": 180.0}])
def test_a_vertical_or_square_video_is_a_youtube_short(facts):
    row = rows(mc.plan_media(["youtube"], files(video(**facts))))["youtube"]
    assert (row.chosen_format, row.reason) == ("short", None)


def test_another_problem_of_the_video_keeps_its_general_reason():
    row = rows(mc.plan_media(["youtube"], files(video(video_codec="mpeg4"))))["youtube"]
    assert row.chosen_format is None and row.reason.startswith("YouTube: This video uses the ")


def test_shape_reasons_count_in_the_singular_and_plural():
    assert mc._shape_reason("X", 3, 2, True) == "you added 3 images and 2 videos; X does not mix images and videos in one post."
    assert mc._shape_reason("X", 1, 2, True) == "you added 1 image and 2 videos; X does not mix images and videos in one post."
    assert mc._shape_reason("Facebook", 2, 0, True) == "you added 2 images; Facebook takes one image per post."
    assert mc._shape_reason("Facebook", 1, 0, True) == "Facebook does not take an image post yet."
    assert mc._shape_reason("X", 0, 3, True) == "you added 3 videos; X takes one video per post."


def test_a_threads_carousel_video_is_checked_against_its_rules():
    plan = mc.plan_media(["threads"], files(image_token(), video(duration_seconds=4000.0)))
    reason = rows(plan)["threads"].reason
    assert reason.startswith("Threads: Video 2: this video is 1:06:40; Threads takes up to")


# ── Choice ───────────────────────────────────────────────────────────────────


def _plan():
    # 0:40: an Instagram Reel or Story, too short for nothing; Threads stays text only below.
    plan = mc.plan_media(["instagram", "linkedin", "threads"], files(video(duration_seconds=40.0)))
    threads = plan.row("threads")
    threads.chosen_format, threads.formats, threads.reason = None, [], "Threads: does not fit."
    return plan


def test_choice_keeps_fitting_formats_and_text_only_platforms():
    choice = mc.apply_choice(_plan(), [{"platform": "instagram", "post_format": "story"}], ["threads"])
    assert choice.selected == [{"platform": "instagram", "post_format": "story"}]
    assert choice.text_only == ["threads"] and choice.platforms() == ["instagram", "threads"]


@pytest.mark.parametrize(
    "platforms, text_only, code",
    [
        ([], ["threads"], "NO_MEDIA_PLATFORM"),
        ([{"platform": "x", "post_format": "video"}], [], "PLATFORM_NOT_CONNECTED"),
        ([{"platform": "threads", "post_format": "video"}], [], "FORMAT_DOES_NOT_FIT"),
        ([{"platform": "linkedin", "post_format": "reel"}], [], "FORMAT_DOES_NOT_FIT"),
        ([{"platform": "instagram", "post_format": "carousel"}], [], "FORMAT_DOES_NOT_FIT"),
        ([{"platform": "instagram", "post_format": "reel"}], ["instagram"], "PLATFORM_CHOSEN_TWICE"),
        ([{"platform": "instagram", "post_format": "reel"}, {"platform": "instagram", "post_format": "story"}], [], "PLATFORM_CHOSEN_TWICE"),
        ([{"platform": "instagram", "post_format": "reel"}], ["facebook_page"], "PLATFORM_NOT_CONNECTED"),
    ],
)
def test_choice_refusals(platforms, text_only, code):
    with pytest.raises(mc.MediaCampaignRefused) as exc:
        mc.apply_choice(_plan(), platforms, text_only)
    assert exc.value.code == code and exc.value.message


def test_text_only_is_refused_where_the_media_fits():
    plan = mc.plan_media(["instagram", "linkedin"], files(video()))
    assert plan.row("linkedin").formats and plan.row("linkedin").text_only is True
    with pytest.raises(mc.MediaCampaignRefused) as exc:
        mc.apply_choice(plan, [{"platform": "instagram", "post_format": "reel"}], ["linkedin"])
    assert exc.value.code == "TEXT_ONLY_UNAVAILABLE"
    assert exc.value.message == "LinkedIn takes this media. Choose a format for it, or leave it out."


def test_instagram_text_only_is_refused():
    plan = mc.plan_media(["instagram", "linkedin"], files(video(duration_seconds=4000.0)))
    with pytest.raises(mc.MediaCampaignRefused) as exc:
        mc.apply_choice(plan, [{"platform": "linkedin", "post_format": "video"}], ["instagram"])
    assert exc.value.code in ("TEXT_ONLY_UNAVAILABLE", "FORMAT_DOES_NOT_FIT")


# ── Create ───────────────────────────────────────────────────────────────────


def _db():
    db = AsyncMock()
    db.add = MagicMock()
    return db


def _patches(copy=None, set_format=None, job=None, delete=None):
    job = job or MagicMock(id=uuid.uuid4())
    return [
        patch(f"{S}.supabase_storage.copy_object", copy or AsyncMock(return_value="k")),
        patch("app.services.media_staging.supabase_storage.delete_file", delete or AsyncMock()),
        patch(f"{S}.lock_campaign_media", AsyncMock()),
        patch(f"{S}.set_post_format", set_format or AsyncMock(side_effect=lambda *a, **kw: MagicMock(**kw))),
        patch(f"{S}.create_job", AsyncMock(return_value=job)),
    ]


async def _create(staged, choice, db, *, reserve=None, connected=("instagram", "linkedin", "x"), **kw):
    ps = _patches(**kw)
    mocks = [p.start() for p in ps]
    try:
        try:
            result = await mc.create_media_campaign(
                db, client_id=CLIENT, connected=list(connected), files=staged, choice=choice, note="Launch day", reserve=reserve
            )
        except BaseException as exc:  # noqa: BLE001
            result = exc
        return result, mocks
    finally:
        for p in ps:
            p.stop()


def _items(db):
    return [c.args[0] for c in db.add.call_args_list if isinstance(c.args[0], MediaItem)]


async def test_create_copies_files_in_order_and_commits_campaign_rows_legs_and_job_once():
    staged = files(video(), image_token(), image_token())
    choice = mc.MediaChoice(selected=[{"platform": "threads", "post_format": "carousel"}], text_only=["x"])
    db = _db()
    result, (copy, delete, _, set_format, _) = await _create(staged, choice, db, connected=("threads", "x", "linkedin"))
    campaign = result.campaign
    assert isinstance(campaign, Campaign) and campaign.status == "pending_approval"
    assert campaign.campaign_type == "social_only" and campaign.skip_image is True and campaign.brain_dump == "Launch day"
    assert campaign.origin == {
        "type": "media", "platforms": ["threads", "x"], "item_count": 3, "copy_job_id": str(result.job_id),
        "staged_ids": sorted(f.staged_id for f in staged),
    }
    assert campaign.excluded_platforms == ["linkedin"]
    # Copies: the staged object to the Campaign's normal paths, in upload order.
    calls = [c.args for c in copy.await_args_list]
    assert calls[0][0] == "campaign-videos" and calls[0][1] == staged[0].path
    assert calls[0][2] == "campaign-videos" and calls[0][3].startswith(f"{campaign.id}/") and calls[0][3].endswith(".mp4")
    assert calls[1][0] == "article-images" and calls[1][3].startswith(f"{CLIENT}/") and "media-staging" not in calls[1][3]
    items = _items(db)
    assert [i.media_type for i in items] == ["video", "image", "image"] and [i.position for i in items] == [0, 1, 2]
    assert items[0].meta["status"] == "ready" and items[0].meta["width"] == 1080 and "etag" not in items[0].meta
    assert items[0].meta["storage_path"] == calls[0][3] and items[0].meta["source"] == {"type": "media"}
    assert items[1].meta["storage_path"] == calls[1][3]
    # One leg: the Threads Carousel with every item, in order, and the empty seed.
    assert [c.kwargs["platform"] for c in set_format.await_args_list] == ["threads"]
    db.commit.assert_awaited_once()
    # After the commit the staged copies go.
    assert sorted(c.args[1] for c in delete.await_args_list) == sorted(f.path for f in staged)


async def test_create_sets_format_media_and_seed_per_chosen_platform():
    staged = files(video())
    choice = mc.MediaChoice(
        selected=[{"platform": "instagram", "post_format": "reel"}, {"platform": "linkedin", "post_format": "video"}],
        text_only=[],
    )
    legs = {}

    async def set_format(db, **kw):
        legs[kw["platform"]] = MagicMock(platform=kw["platform"])
        return legs[kw["platform"]]

    db = _db()
    result, _ = await _create(staged, choice, db, set_format=AsyncMock(side_effect=set_format))
    item = _items(db)[0]
    for platform, fmt in (("instagram", "reel"), ("linkedin", "video")):
        assert legs[platform].media_refs == [str(item.id)]
        assert legs[platform].content == validate_content(PostFormat(fmt), {"caption": "", "share_to_feed": True})
    assert result.campaign.image_url is None


async def test_one_image_as_a_post_becomes_the_featured_image():
    staged = files(image_token())
    choice = mc.MediaChoice(
        selected=[{"platform": "x", "post_format": "feed"}, {"platform": "instagram", "post_format": "story"}],
        text_only=[],
    )
    legs = {}

    async def set_format(db, **kw):
        legs[kw["platform"]] = MagicMock(platform=kw["platform"], media_refs=None, content=None)
        return legs[kw["platform"]]

    db = _db()
    result, _ = await _create(staged, choice, db, set_format=AsyncMock(side_effect=set_format))
    item = _items(db)[0]
    assert result.campaign.image_url == item.url
    assert legs["x"].media_refs is None  # a Post has no selection
    assert legs["instagram"].media_refs == [str(item.id)]
    assert legs["instagram"].content == validate_content(PostFormat.story, {"caption": "", "slides": [{}]})


async def test_carousel_seed_has_one_empty_slide_per_image():
    staged = files(image_token(), image_token(), image_token())
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "carousel"}], text_only=[])
    legs = {}

    async def set_format(db, **kw):
        legs[kw["platform"]] = MagicMock()
        return legs[kw["platform"]]

    db = _db()
    await _create(staged, choice, db, set_format=AsyncMock(side_effect=set_format))
    assert len(legs["instagram"].media_refs) == 3
    assert legs["instagram"].content == validate_content(PostFormat.carousel, {"caption": "", "slides": [{}, {}, {}]})


async def test_failure_point_missing_staged_file_creates_nothing_and_cleans_earlier_copies():
    staged = files(image_token(), image_token())
    copy = AsyncMock(side_effect=["k", supabase_storage.StorageObjectMissing("gone")])
    db = _db()
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "carousel"}], text_only=[])
    exc, (copy, delete, *_rest) = await _create(staged, choice, db, copy=copy)
    assert isinstance(exc, mc.MediaCampaignRefused) and exc.code == "STAGED_FILE_EXPIRED" and exc.status == 410
    assert exc.message == "This file expired. Add it again." and exc.tokens == [staged[1].token]
    first_dest = copy.await_args_list[0].args[3]
    delete.assert_awaited_once_with("article-images", first_dest)
    db.add.assert_not_called()
    db.commit.assert_not_awaited()


async def test_failure_point_copy_timeout_is_503_and_removes_the_partial_copy():
    staged = files(video())
    db = _db()
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "reel"}], text_only=[])
    exc, (copy, delete, *_rest) = await _create(staged, choice, db, copy=AsyncMock(side_effect=httpx.ConnectTimeout("t")))
    assert isinstance(exc, mc.MediaCampaignRefused) and exc.status == 503
    delete.assert_awaited_once_with("campaign-videos", copy.await_args.args[3])
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("where", ["reserve", "leg", "commit"])
async def test_failure_after_copy_rolls_back_and_deletes_every_copy_but_keeps_staged_files(where):
    from fastapi import HTTPException

    staged = files(image_token(), image_token())
    db = _db()
    kw = {}
    reserve = None
    if where == "reserve":
        reserve = AsyncMock(side_effect=HTTPException(status_code=400, detail={"error": {"code": "CAMPAIGN_LIMIT_EXCEEDED"}}))
    elif where == "leg":
        kw["set_format"] = AsyncMock(side_effect=RuntimeError("db"))
    else:
        db.commit = AsyncMock(side_effect=RuntimeError("commit"))
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "carousel"}], text_only=[])
    exc, (copy, delete, *_rest) = await _create(staged, choice, db, reserve=reserve, **kw)
    assert isinstance(exc, (HTTPException, RuntimeError))
    db.rollback.assert_awaited()
    copies = sorted(c.args[3] for c in copy.await_args_list)
    assert sorted(c.args[1] for c in delete.await_args_list) == copies
    assert not any("media-staging" in c.args[1] for c in delete.await_args_list)


async def test_reserve_runs_after_the_copies():
    order = []
    staged = files(image_token())
    copy = AsyncMock(side_effect=lambda *a, **kw: order.append("copy"))
    reserve = AsyncMock(side_effect=lambda: order.append("reserve"))
    choice = mc.MediaChoice(selected=[{"platform": "x", "post_format": "feed"}], text_only=[])
    await _create(staged, choice, _db(), reserve=reserve, copy=copy)
    assert order == ["copy", "reserve"]


def test_staged_tokens_expire_after_24_hours():
    assert ms.STAGING_TTL == timedelta(hours=24) and ms.SWEEP_GRACE == timedelta(hours=1)


# ── Batch 10 review: order, idempotency, copy bounds ─────────────────────────


async def test_media_refs_are_the_item_ids_in_upload_order():
    staged = files(image_token(), video(), image_token())
    choice = mc.MediaChoice(selected=[{"platform": "threads", "post_format": "carousel"}], text_only=[])
    legs = {}

    async def set_format(db, **kw):
        legs[kw["platform"]] = MagicMock()
        return legs[kw["platform"]]

    db = _db()
    await _create(staged, choice, db, connected=("threads",), set_format=AsyncMock(side_effect=set_format))
    items = _items(db)
    assert [i.media_type for i in items] == ["image", "video", "image"]
    assert legs["threads"].media_refs == [str(i.id) for i in items]


async def test_every_missing_staged_file_is_named_and_no_copy_is_left():
    staged = files(image_token(), image_token(), image_token())
    missing = supabase_storage.StorageObjectMissing("gone")
    copy = AsyncMock(side_effect=[missing, "k", missing])
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "carousel"}], text_only=[])
    exc, (copy, delete, *_rest) = await _create(staged, choice, _db(), copy=copy)
    assert exc.tokens == [staged[0].token, staged[2].token]
    delete.assert_awaited_once_with("article-images", copy.await_args_list[1].args[3])


async def test_a_video_copy_gets_the_longer_timeout():
    staged = files(video(), image_token())
    choice = mc.MediaChoice(selected=[{"platform": "threads", "post_format": "carousel"}], text_only=[])
    _, (copy, *_rest) = await _create(staged, choice, _db(), connected=("threads",))
    timeouts = [c.kwargs["timeout"] for c in copy.await_args_list]
    assert timeouts == [mc.LONG_COPY_READ_WAIT, mc.SHORT_COPY_READ_WAIT]
    assert mc.LONG_COPY_READ_WAIT > 60


async def test_a_read_timeout_keeps_a_copy_that_storage_finished():
    staged = files(video())
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "reel"}], text_only=[])
    db = _db()
    with patch(f"{S}.supabase_storage.object_info", AsyncMock(return_value={"size": 5, "content_type": "video/mp4"})):
        result, (copy, delete, *_rest) = await _create(
            staged, choice, db, copy=AsyncMock(side_effect=httpx.ReadTimeout("slow"))
        )
    assert isinstance(result, mc.CreatedMediaCampaign)
    db.commit.assert_awaited_once()


async def test_a_read_timeout_with_no_copy_is_503_and_cleans_up():
    staged = files(video())
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "reel"}], text_only=[])
    db = _db()
    with patch(f"{S}.supabase_storage.object_info", AsyncMock(return_value=None)):
        exc, (copy, delete, *_rest) = await _create(
            staged, choice, db, copy=AsyncMock(side_effect=httpx.ReadTimeout("slow"))
        )
    assert isinstance(exc, mc.MediaCampaignRefused) and exc.status == 503 and exc.code == "STORAGE_UNAVAILABLE"
    delete.assert_awaited_once_with("campaign-videos", copy.await_args.args[3])
    db.commit.assert_not_awaited()


async def test_the_whole_copy_is_time_bounded_and_returns_503(monkeypatch):
    import asyncio

    monkeypatch.setattr(mc, "COPY_TOTAL_SECONDS", 0.05)

    async def slow(*a, **kw):
        await asyncio.sleep(1)

    staged = files(image_token(), image_token())
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "carousel"}], text_only=[])
    exc, (copy, delete, *_rest) = await _create(staged, choice, _db(), copy=AsyncMock(side_effect=slow))
    assert isinstance(exc, mc.MediaCampaignRefused) and exc.status == 503
    # The copy in flight may exist: it is deleted too.
    delete.assert_awaited_once_with("article-images", copy.await_args_list[0].args[3])


async def test_a_cancelled_request_deletes_the_copies_made_so_far():
    import asyncio

    staged = files(image_token(), image_token())
    choice = mc.MediaChoice(selected=[{"platform": "instagram", "post_format": "carousel"}], text_only=[])
    copy = AsyncMock(side_effect=["k", asyncio.CancelledError()])
    exc, (copy, delete, *_rest) = await _create(staged, choice, _db(), copy=copy)
    assert isinstance(exc, asyncio.CancelledError)
    assert sorted(c.args[1] for c in delete.await_args_list) == sorted(c.args[3] for c in copy.await_args_list)


async def test_lock_and_lookup_sql():
    from sqlalchemy.dialects import postgresql as pg

    db = AsyncMock()
    await mc.lock_media_create(db, CLIENT)
    sql, params = str(db.execute.await_args.args[0]), db.execute.await_args.args[1]
    assert "pg_advisory_xact_lock" in sql and params == {"key": f"media_campaign_create:{CLIENT}"}

    campaign_id, job_id = uuid.uuid4(), uuid.uuid4()
    result = MagicMock()
    result.first.return_value = (campaign_id, {"type": "media", "copy_job_id": str(job_id), "staged_ids": ["a"]})
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    found = await mc.find_existing_media_campaign(db, CLIENT, ["a", "b"])
    assert found == mc.ExistingMediaCampaign(campaign_id=campaign_id, job_id=job_id)
    compiled = str(db.execute.await_args.args[0].compile(dialect=pg.dialect()))
    assert "?|" in compiled and "campaigns.client_id" in compiled and "origin ->> " in compiled

    none = MagicMock()
    none.first.return_value = None
    db.execute = AsyncMock(return_value=none)
    assert await mc.find_existing_media_campaign(db, CLIENT, ["a"]) is None
    assert await mc.find_existing_media_campaign(db, CLIENT, []) is None
