"""Story 36-8a: a cover on video posts and Instagram Trial Reels.

Every platform answer is faked: the HTTP client for the thin calls, the thin
calls for the publishers, which run through the real engine on an in-memory leg.
"""
import copy
import json
import logging
import uuid
from contextlib import ExitStack
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.core.exceptions import PlatformError
from app.core.safe_fetch import FAILED, TOO_LARGE, FetchedMedia, MediaFetchError
from app.db.repositories.models import CampaignPost, CampaignPostStatus, MediaItem, PostFormat
from app.services import publishing, video_cover
from tests.services import test_instagram_reel_publish as ig
from tests.services import test_linkedin_video_publish as li
from tests.services import test_x_video_publish as x
from tests.services.fake_video_platform import FakeClock, FakeFile

JPEG = b"\xff\xd8\xff\xe0 a small picture"
PNG = b"\x89PNG\r\n\x1a\n a small picture"
COVER_URL = "https://store.example.supabase.co/storage/v1/object/public/images/cover.jpg"


def _image(item_id=None, *, url=COVER_URL, media_type="image"):
    item = MediaItem(campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=url, media_type=media_type, position=1)
    item.id = item_id or uuid.uuid4()
    return item


def _fetch(data=JPEG, error=None):
    mock = AsyncMock(side_effect=error) if error else AsyncMock(return_value=FetchedMedia(data=data, content_type="image/jpeg"))
    return patch("app.services.video_cover.fetch_media", mock)


# ---------------------------------------------------------------------------
# One harness for the three publishers
# ---------------------------------------------------------------------------

class Bench:
    """One leg with a video and a cover, published as often as a test wants."""

    def __init__(self, platform, fmt=PostFormat.video, *, cover=True, **choices):
        self.platform, self.fmt = platform, fmt
        self.video = {"instagram": ig, "x": x, "linkedin": li}[platform]._video(uuid.uuid4())
        self.cover = _image()
        content = {"caption": "Watch this", "share_to_feed": True, **choices}
        if cover:
            content["cover_media_id"] = str(self.cover.id)
        self.pool = [self.video, self.cover]
        self.leg = CampaignPost(
            campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform=platform, post_format=fmt,
            media_refs=[str(self.video.id)], content=content, status=CampaignPostStatus.pending, meta={},
        )
        self.failures = []
        self.published = []
        self.campaign = li._campaign()
        self.clock = FakeClock()
        # What somebody else does to the leg just before the n-th read of one publish.
        self.meanwhile = {}
        self.reads = 0

    async def _leg(self, *_a, **_k):
        self.reads += 1
        if self.reads in self.meanwhile:
            self.meanwhile.pop(self.reads)(self.leg)
        return self.leg

    async def _meta(self, _db, **kw):
        self.leg.meta = {**self.leg.meta, kw["key"]: copy.deepcopy(kw["value"])}

    async def _clear_meta(self, _db, **kw):
        self.leg.meta = {k: v for k, v in self.leg.meta.items() if k not in kw["keys"]}

    def use_another_cover(self):
        other = _image(url="https://store.example.supabase.co/storage/v1/object/public/images/other.jpg")
        self.pool.append(other)
        self.leg.content = {**self.leg.content, "cover_media_id": str(other.id)}
        return other

    def age(self, **delta):
        """Every record so far was made this long ago."""
        self.leg.meta = {**self.leg.meta, "publish_progress": [
            {**r, "done_at": (publishing.utcnow() - timedelta(**delta)).isoformat()}
            for r in self.leg.meta.get("publish_progress", [])
        ]}

    async def _items(self, _db, _campaign_id, ids):
        return [item for item in self.pool if item.id in ids]

    async def _progress(self, _db, **kw):
        self.leg.meta = {**self.leg.meta, "publish_progress": [dict(r) for r in kw["progress"]]}

    async def _attempt(self, _db, **kw):
        self.leg.meta = {**self.leg.meta, "publish_attempt": {"step": kw["step"]}}

    async def _clear_attempt(self, _db, **kw):
        self.leg.meta = {k: v for k, v in self.leg.meta.items() if k != "publish_attempt"}
        return 1

    async def _failure(self, _db, **kw):
        self.failures.append(kw["reason"])

    async def _upsert(self, _db, **kw):
        if kw["status"] == "published":
            self.published.append(kw["platform_post_id"])

    async def publish(self, mocks, *, data=JPEG, error=None):
        module = {"instagram": "meta", "x": "twitter", "linkedin": "linkedin"}[self.platform]
        run, creds = {
            "instagram": (publishing._publish_instagram_reel, ig.CREDS),
            "x": (publishing._publish_x_video, x.CREDS),
            "linkedin": (publishing._publish_linkedin_video, li.CREDS),
        }[self.platform]
        file = FakeFile(size=10)
        target = "app.services.publishing"
        self.reads = 0
        with ExitStack() as stack:
            for clock_patch in self.clock.patches():
                stack.enter_context(clock_patch)
            for name, value in {
                f"{target}.get_campaign_post": AsyncMock(side_effect=self._leg),
                f"{target}.set_publish_progress": AsyncMock(side_effect=self._progress),
                f"{target}.set_publish_attempt": AsyncMock(side_effect=self._attempt),
                f"{target}.clear_publish_attempt": AsyncMock(side_effect=self._clear_attempt),
                f"{target}.upsert_campaign_post": AsyncMock(side_effect=self._upsert),
                f"{target}.set_publish_failure": AsyncMock(side_effect=self._failure),
                f"{target}.clear_publish_failure": AsyncMock(),
                f"{target}.set_publish_meta": AsyncMock(side_effect=self._meta),
                f"{target}.clear_publish_meta": AsyncMock(side_effect=self._clear_meta),
                f"{target}.get_media_items_by_ids": AsyncMock(side_effect=self._items),
                "app.services.video_publish._default_read_range": lambda: file.read_range,
                "app.services.video_constraints.X_VIDEO_SEGMENT_BYTES": 4,
                "app.services.video_constraints.LINKEDIN_VIDEO_PART_BYTES": 4,
                **{f"app.integrations.{module}.{n}": m for n, m in mocks.items() if not n.startswith("_init")},
            }.items():
                stack.enter_context(patch(name, value))
            self.fetch = stack.enter_context(_fetch(data, error))
            return await run(AsyncMock(), self.campaign, dict(creds), self.leg)

    @property
    def left_out(self):
        return video_cover.cover_left_out(self.leg.meta)

    @property
    def steps(self):
        return [r["step"] for r in self.leg.meta.get("publish_progress", [])]


def _reel(**kw):
    return Bench("instagram", PostFormat.reel, **kw)


# ---------------------------------------------------------------------------
# Instagram
# ---------------------------------------------------------------------------

@pytest.fixture
def meta_http():
    ig._FakeClient.calls, ig._FakeClient.response = [], ig._resp(200, {"id": "r1"})
    with patch("app.integrations.meta.httpx.AsyncClient", ig._FakeClient):
        yield ig._FakeClient


PLAIN_REEL = {"media_type": "REELS", "video_url": "https://cdn/v.mp4", "caption": "Hi", "share_to_feed": "true"}


@pytest.mark.parametrize(
    "choices, extra",
    [
        ({}, {}),
        ({"cover_url": "https://cdn/c.jpg"}, {"cover_url": "https://cdn/c.jpg"}),
        ({"cover_url": "https://cdn/c.jpg", "thumb_offset": 1500}, {"cover_url": "https://cdn/c.jpg"}),
        ({"thumb_offset": 1500}, {"thumb_offset": "1500"}),
        ({"thumb_offset": 0}, {"thumb_offset": "0"}),
        ({"trial": "manual"}, {"trial_params": '{"graduation_strategy": "MANUAL"}'}),
        ({"trial": "auto"}, {"trial_params": '{"graduation_strategy": "SS_PERFORMANCE"}'}),
    ],
)
async def test_the_reel_container_carries_only_what_was_chosen(meta_http, choices, extra):
    from app.integrations import meta

    await meta.create_instagram_reel_container("ig-1", "tok", "https://cdn/v.mp4", "Hi", **choices)
    assert meta_http.calls[0][2] == {**PLAIN_REEL, **extra}


def test_plans_without_a_cover_or_a_trial_keep_the_names_of_the_release_before():
    # Recorded names of posts in progress during the release: never change them.
    import hashlib

    def short(text):
        return hashlib.sha256(text.encode()).hexdigest()[:12]

    assert ig._plan()[0]["name"] == "ig_reel_container_" + short("ig-1\x1dm\x1fhttps://cdn/v.mp4\x1eHi\x1c1")
    upload = short("video\x1dbrand\x1ditem-1\x1fp\x1f10")
    assert publishing._x_video_fingerprint("brand", "item-1", "p", 10) == upload
    assert publishing._x_video_post_fingerprint(upload, "Hi") == short(f"{upload}\x1eHi")
    assert publishing._linkedin_video_fingerprint("a", "b", "p", 10) == short('["video", "a", "b", "p", 10]')
    for plan in (ig._plan(), x._plan(), li._plan()):
        assert not any("cover" in key for call in plan for key in (call["name"], *call["kwargs"]))
        assert not any("trial" in key for call in plan for key in call["kwargs"])


async def test_a_reel_goes_out_with_its_cover_and_its_trial():
    bench = _reel(cover_offset_ms=1500, trial="auto")
    mocks = ig._meta_mocks()
    assert await bench.publish(mocks) == "success"
    call = mocks["create_instagram_reel_container"].await_args
    assert call.kwargs == {"cover_url": COVER_URL, "trial": "auto"}
    assert bench.published == ["media-1"] and bench.left_out is False


async def test_a_frame_without_an_image_is_sent_as_the_offset():
    bench = _reel(cover=False, cover_offset_ms=0)
    mocks = ig._meta_mocks()
    assert await bench.publish(mocks) == "success"
    assert mocks["create_instagram_reel_container"].await_args.kwargs == {"thumb_offset": 0}


def _refused(subcode=None, text="Bad cover", status=400):
    err = PlatformError("instagram", status, text)
    err.subcode, err.graph_text = subcode, text
    return err


@pytest.mark.parametrize("subcode", [2207003, 2207004, 2207005, 2207009, 2207052, 2207057, 1, None])
async def test_a_refused_cover_builds_the_container_once_more_without_it(subcode):
    bench = _reel(cover_offset_ms=1500, trial="manual")
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=[_refused(subcode), "cont-2"])
    assert await bench.publish(mocks) == "success"
    first, second = mocks["create_instagram_reel_container"].await_args_list
    assert "cover_url" in first.kwargs
    # The trial stays: it never goes out as a normal Reel.
    assert second.kwargs == {"trial": "manual"}
    mocks["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")
    assert bench.published == ["media-1"] and bench.failures == [] and bench.left_out is True


async def test_a_second_refusal_is_the_end():
    bench = _reel()
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=[_refused(2207052), _refused(2207052, "No video")])
    assert "No video" in await bench.publish(mocks)
    assert mocks["create_instagram_reel_container"].await_count == 2
    mocks["publish_instagram_container"].assert_not_awaited()


def _coded(code, status=400, subcode=None):
    err = _refused(subcode, "no", status)
    err.graph_code = code
    return err


@pytest.mark.parametrize(
    "error",
    [
        _refused(2207052, status=500), httpx.ReadTimeout("slow"), _refused(None, status=408), _refused(None, status=429),
        _refused(None, status=401), _coded(190), _coded(4), _coded(80002), _coded(9, subcode=2207042),
        _refused(None, "You need at least 1000 followers to share trial reels"),
        _refused(None, "You reached the limit of trial reels"),
    ],
    ids=["5xx", "timeout", "408", "429", "401", "signed-out", "rate", "ig-rate", "daily", "trial", "trial-limit"],
)
async def test_any_other_container_error_is_not_tried_again(error):
    bench = _reel(trial="manual")
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=error)
    assert await bench.publish(mocks) != "success"
    mocks["create_instagram_reel_container"].assert_awaited_once()


async def test_a_container_that_fails_while_processing_is_built_once_without_the_cover():
    bench = _reel()
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=["cont-1", "cont-2"])
    mocks["get_instagram_container_status"] = AsyncMock(side_effect=["ERROR", "FINISHED"])
    bench.leg.content["trial"] = "manual"
    assert await bench.publish(mocks) == "success"
    first, second = mocks["create_instagram_reel_container"].await_args_list
    assert first.kwargs == {"cover_url": COVER_URL, "trial": "manual"} and second.kwargs == {"trial": "manual"}
    assert first.args == second.args  # the same video, caption and Feed choice
    mocks["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")
    assert bench.published == ["media-1"] and bench.left_out is True


async def test_a_later_run_goes_on_with_the_container_built_without_the_cover():
    bench = _reel()
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=[_refused(2207052), "cont-2"])
    mocks["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 400, "busy"))
    assert await bench.publish(mocks) != "success"

    again = ig._meta_mocks()
    assert await bench.publish(again) == "success"
    again["create_instagram_reel_container"].assert_not_awaited()
    again["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")
    assert bench.left_out is True


async def test_another_cover_after_a_refusal_is_tried():
    bench = _reel()
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=[_refused(2207052), "cont-2"])
    mocks["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 400, "busy"))
    await bench.publish(mocks)
    other = _image(url="https://store.example.supabase.co/storage/v1/object/public/images/other.jpg")
    bench.pool.append(other)
    bench.leg.content = {**bench.leg.content, "cover_media_id": str(other.id)}
    again = ig._meta_mocks()
    assert await bench.publish(again) == "success"
    assert again["create_instagram_reel_container"].await_args.kwargs == {"cover_url": other.url}
    assert bench.left_out is False


@pytest.mark.parametrize("platform", ["instagram", "x", "linkedin"])
async def test_a_cover_image_that_is_gone_never_stops_the_post(platform):
    bench = _reel() if platform == "instagram" else Bench(platform)
    bench.pool = [bench.video]
    mocks = {"instagram": ig._meta_mocks, "x": x._x_mocks, "linkedin": li._li_mocks}[platform]()
    assert await bench.publish(mocks) == "success"
    assert bench.left_out is True and len(bench.published) == 1


@pytest.mark.parametrize("where", ["create_instagram_reel_container", "publish_instagram_container"])
@pytest.mark.parametrize(
    "text, reason",
    [
        ("You need at least 1000 followers to share trial reels", publishing.IG_TRIAL_NOT_ALLOWED),
        ("Your account needs more followers before it can use trial reels", publishing.IG_TRIAL_NOT_ALLOWED),
        ("Trial reels: the minimum is 1,000 followers", publishing.IG_TRIAL_NOT_ALLOWED),
        ("You reached the limit of trial reels", publishing.IG_TRIAL_LIMIT_REACHED),
        ("You reached the limit of trial reels you can share with non-followers", publishing.IG_TRIAL_LIMIT_REACHED),
        ("Too many trial reels today", publishing.IG_TRIAL_LIMIT_REACHED),
        # Anything else keeps Instagram's own words.
        ("This account is not eligible for trial reels", "instagram returned 400: This account is not eligible for trial reels"),
        ("Trial reels need a video for non-followers", "instagram returned 400: Trial reels need a video for non-followers"),
        ("You need at least 1000 followers", "instagram returned 400: You need at least 1000 followers"),
        ("Something else", "instagram returned 400: Something else"),
    ],
)
async def test_a_refused_trial_fails_with_a_reason_and_is_never_posted_normally(where, text, reason):
    bench = _reel(cover=False, trial="manual")
    mocks = ig._meta_mocks()
    mocks[where] = AsyncMock(side_effect=_refused(None, text))
    assert await bench.publish(mocks) == reason
    assert bench.failures == [reason] and bench.published == []
    mocks[where].assert_awaited_once()
    assert all(c.kwargs == {"trial": "manual"} for c in mocks["create_instagram_reel_container"].await_args_list)


async def test_a_normal_reel_keeps_instagrams_words_about_followers():
    bench = _reel(cover=False)
    mocks = ig._meta_mocks()
    mocks["publish_instagram_container"] = AsyncMock(side_effect=_refused(None, "Not enough followers"))
    assert await bench.publish(mocks) == "instagram returned 400: Not enough followers"


async def test_the_whole_graph_error_is_read(meta_http):
    from app.integrations import meta

    meta_http.response = ig._resp(400, {"error": {
        "message": "Invalid parameter", "error_subcode": 99, "error_user_title": "Trial reels",
        "error_user_msg": "You have reached the maximum number of trial reels.",
    }})
    with pytest.raises(PlatformError) as caught:
        await meta.publish_instagram_container("ig-1", "tok", "c1")
    assert caught.value.message == "Invalid parameter" and caught.value.subcode == 99
    assert publishing._instagram_trial_refusal(caught.value) == publishing.IG_TRIAL_LIMIT_REACHED


async def test_an_unknown_trial_result_is_never_posted_again():
    bench = _reel(trial="auto")
    mocks = ig._meta_mocks()
    mocks["publish_instagram_container"] = AsyncMock(side_effect=httpx.ReadTimeout("slow"))
    mocks["get_instagram_container_status"] = AsyncMock(side_effect=["FINISHED", "PUBLISHED"])
    assert await bench.publish(mocks) == publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT
    mocks["publish_instagram_container"].assert_awaited_once()


# ---------------------------------------------------------------------------
# X
# ---------------------------------------------------------------------------

def _x_mocks(**over):
    return x._x_mocks(**{"upload_media": AsyncMock(return_value="p1"), **over})


async def test_x_uploads_the_cover_after_the_video_and_names_it_in_the_post():
    bench, mocks = Bench("x"), _x_mocks()
    assert await bench.publish(mocks) == "success"
    mocks["upload_media"].assert_awaited_once_with(x.TOKEN, JPEG, "image/jpeg")
    mocks["create_tweet_with_media_ids"].assert_awaited_once_with(x.TOKEN, "Watch this", ["m1"], preview_media_id="p1")
    assert [s.rsplit("_", 1)[0] for s in bench.steps][-2:] == ["x_video_cover", "x_video_post"]
    assert bench.left_out is False


@pytest.mark.parametrize(
    "over",
    [
        {"data": PNG},
        {"error": MediaFetchError(FAILED)},
        {"upload": AsyncMock(side_effect=PlatformError("X", 400, "no"))},
        {"upload": AsyncMock(side_effect=httpx.ReadTimeout("slow"))},
    ],
    ids=["png", "unreadable", "refused", "timeout"],
)
async def test_x_posts_without_a_cover_it_could_not_upload(over):
    bench = Bench("x")
    mocks = _x_mocks(**({"upload_media": over.pop("upload")} if "upload" in over else {}))
    assert await bench.publish(mocks, **over) == "success"
    mocks["create_tweet_with_media_ids"].assert_awaited_once_with(x.TOKEN, "Watch this", ["m1"])
    assert bench.left_out is True and bench.failures == []


async def test_x_posts_once_more_when_it_refuses_the_cover():
    from app.integrations.twitter import XPreviewRefusedError

    bench = Bench("x")
    mocks = _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=[XPreviewRefusedError("X", 400, "preview"), "t1"]))
    assert await bench.publish(mocks) == "success"
    first, second = mocks["create_tweet_with_media_ids"].await_args_list
    assert first.kwargs == {"preview_media_id": "p1"} and second.kwargs == {}
    mocks["initialize_video_upload"].assert_awaited_once()
    assert bench.published == ["t1"] and bench.left_out is True


@pytest.mark.parametrize("error", [httpx.ReadTimeout("slow"), PlatformError("X", 503, "preview"), PlatformError("X", 408, "x")])
async def test_an_unknown_x_result_is_never_retried(error):
    bench = Bench("x")
    mocks = _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=error))
    for _ in range(2):
        assert await bench.publish(mocks) == publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT
    mocks["create_tweet_with_media_ids"].assert_awaited_once()


async def test_an_unknown_x_result_without_the_cover_is_never_retried_either():
    from app.integrations.twitter import XPreviewRefusedError

    bench = Bench("x")
    mocks = _x_mocks(create_tweet_with_media_ids=AsyncMock(
        side_effect=[XPreviewRefusedError("X", 400, "preview"), httpx.ReadTimeout("slow")]
    ))
    for _ in range(2):
        assert await bench.publish(mocks) == publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT
    assert mocks["create_tweet_with_media_ids"].await_count == 2


async def test_another_cover_on_x_never_uploads_the_video_again():
    bench = Bench("x")
    failed = _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 400, "Something else")))
    assert await bench.publish(failed) != "success"
    other = _image()
    bench.pool.append(other)
    bench.leg.content = {**bench.leg.content, "cover_media_id": str(other.id)}
    again = _x_mocks(upload_media=AsyncMock(return_value="p2"))
    assert await bench.publish(again) == "success"
    again["initialize_video_upload"].assert_not_awaited()
    again["append_video_segment"].assert_not_awaited()
    again["create_tweet_with_media_ids"].assert_awaited_once_with(x.TOKEN, "Watch this", ["m1"], preview_media_id="p2")


class _Tweets:
    response = None
    sent: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None, **kwargs):
        _Tweets.sent.append(json)
        return _Tweets.response


@pytest.mark.parametrize(
    "status, body, preview, refused",
    [
        (400, {"detail": "One or more parameters is invalid", "errors": [{"message": "media.preview_media_id is bad"}]}, "p1", True),
        (400, {"detail": "Your media IDs are invalid."}, "p1", True),
        (400, {"title": "Invalid Request", "errors": [{"message": "Invalid media."}]}, "p1", True),
        (400, {"detail": "Your media IDs are invalid."}, None, False),
        (400, {"detail": "The media has expired."}, "p1", False),
        (403, {"detail": "You may not post media."}, "p1", False),
        (400, {"detail": "Duplicate content"}, "p1", False),
        # The post text X repeats says nothing about the cover.
        (400, {"detail": "Duplicate: A preview of our media menu", "errors": [{"parameters": {"text": ["A preview of our media menu"]}}]}, "p1", False),
        (400, {"detail": "preview"}, None, False),
        (408, {"detail": "preview"}, "p1", False),
        (503, {"detail": "preview"}, "p1", False),
    ],
)
async def test_only_a_definite_refusal_naming_the_preview_is_a_refused_cover(status, body, preview, refused):
    from app.integrations import twitter

    _Tweets.response, _Tweets.sent = x._resp(status, body), []
    with patch("app.integrations.twitter.httpx.AsyncClient", _Tweets), pytest.raises(PlatformError) as caught:
        await twitter.create_tweet_with_media_ids("tok", "A preview of our media menu", ["m1"], preview_media_id=preview)
    assert isinstance(caught.value, twitter.XPreviewRefusedError) is refused
    assert _Tweets.sent[0]["media"] == {"media_ids": ["m1"], **({"preview_media_id": preview} if preview else {})}


# ---------------------------------------------------------------------------
# LinkedIn
# ---------------------------------------------------------------------------

THUMB = "https://www.linkedin.com/dms-uploads/V1/thumb?sig=SIGNED"


def _li_mocks(thumbnail_url=THUMB, **over):
    mocks = li._li_mocks(**over)
    plain = mocks["_init"]

    async def init(token, owner, size, *, thumbnail=False):
        return {**await plain(token, owner, size), **({"thumbnail_url": thumbnail_url} if thumbnail else {})}

    return {**mocks, "initialize_video_upload": AsyncMock(side_effect=init),
            "upload_video_thumbnail": over.get("upload_video_thumbnail") or AsyncMock()}


async def test_linkedin_sends_the_cover_between_the_video_and_finalize():
    bench, order = Bench("linkedin"), []
    mocks = _li_mocks(
        upload_video_thumbnail=AsyncMock(side_effect=lambda *a: order.append("cover")),
        finalize_video_upload=AsyncMock(side_effect=lambda *a: order.append("finalize")),
    )
    assert await bench.publish(mocks) == "success"
    assert mocks["initialize_video_upload"].await_args.kwargs == {"thumbnail": True}
    mocks["upload_video_thumbnail"].assert_awaited_once_with(THUMB, JPEG)
    assert order == ["cover", "finalize"] and bench.left_out is False
    # The signed address stays sealed.
    assert "SIGNED" not in json.dumps(bench.leg.meta) and "thumb" not in json.dumps(bench.leg.meta)


@pytest.mark.parametrize(
    "thumbnail_url, upload, data",
    [
        (None, AsyncMock(), JPEG),
        (THUMB, AsyncMock(side_effect=PlatformError("LinkedIn", 400, "no")), JPEG),
        (THUMB, AsyncMock(side_effect=httpx.ReadTimeout("slow")), JPEG),
        (THUMB, AsyncMock(), PNG),
    ],
    ids=["no-url", "refused", "timeout", "png"],
)
async def test_linkedin_finalizes_without_a_cover_it_could_not_send(thumbnail_url, upload, data):
    bench = Bench("linkedin")
    mocks = _li_mocks(thumbnail_url, upload_video_thumbnail=upload)
    assert await bench.publish(mocks, data=data) == "success"
    mocks["finalize_video_upload"].assert_awaited_once()
    assert bench.published == ["urn:li:share:9"] and bench.left_out is True


async def test_another_cover_on_linkedin_starts_a_new_upload():
    base = li._plan()
    covered, other = li._plan(cover_media_id="a", cover_url="u"), li._plan(cover_media_id="b", cover_url="u")
    assert len({base[0]["name"], covered[0]["name"], other[0]["name"]}) == 3
    assert [c["name"].rsplit("_", 1)[0] for c in covered] == [
        "li_video_init", "li_video_upload", "li_video_cover", "li_video_finalize", "li_video_ready", "li_video_post",
    ]


@pytest.mark.parametrize("given, usable", [(THUMB, True), ("https://evil.example.com/t", False), (None, False)])
async def test_linkedin_thumbnail_url_is_used_only_on_linkedin(given, usable):
    from app.integrations import linkedin

    body = li._init_body()
    if given:
        body["value"]["thumbnailUploadUrl"] = given
    li._FakeClient.calls, li._FakeClient.responses = [], [li._resp(200, body)]
    with patch("app.integrations.linkedin.httpx.AsyncClient", li._FakeClient):
        started = await linkedin.initialize_video_upload(li.TOKEN, li.MEMBER, 10, thumbnail=True)
    assert li._FakeClient.calls[0]["json"]["initializeUploadRequest"]["uploadThumbnail"] is True
    assert started["thumbnail_url"] == (given if usable else None)


async def test_linkedin_thumbnail_put_has_no_token():
    from app.integrations import linkedin

    li._FakeClient.calls, li._FakeClient.responses = [], [li._resp(201, method="PUT"), li._resp(400, method="PUT")]
    with patch("app.integrations.linkedin.httpx.AsyncClient", li._FakeClient):
        await linkedin.upload_video_thumbnail(THUMB, JPEG)
        with pytest.raises(PlatformError):
            await linkedin.upload_video_thumbnail(THUMB, JPEG)
        with pytest.raises(PlatformError):
            await linkedin.upload_video_thumbnail("https://evil.example.com/t", JPEG)
    assert len(li._FakeClient.calls) == 2
    assert li._FakeClient.calls[0] == {
        "method": "PUT", "url": THUMB, "content": JPEG,
        "headers": {"Content-Type": "application/octet-stream", "media-type-family": "STILLIMAGE"},
    }


def test_a_session_sealed_before_this_release_still_opens():
    from app.services.publish_dispatch import open_linkedin_video_session, seal_linkedin_video_session

    assert open_linkedin_video_session(seal_linkedin_video_session("v", "", 1, ["u"])).thumbnail_url is None
    assert open_linkedin_video_session(seal_linkedin_video_session("v", "", 1, ["u"], THUMB)).thumbnail_url == THUMB


# ---------------------------------------------------------------------------
# The selection route
# ---------------------------------------------------------------------------

class Route:
    """One post, its video and one JPEG in the Campaign, and the PUT."""

    def __init__(self, platform="instagram", fmt=PostFormat.reel, *, selected=True, **content):
        self.video, self.cover = ig._video(uuid.uuid4()), _image()
        self.items = [self.video, self.cover]
        self.campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="pending_approval")
        self.leg = CampaignPost(
            campaign_id=self.campaign.id, client_id=uuid.uuid4(), platform=platform, post_format=fmt,
            media_refs=[str(self.video.id)] if selected else [], status=CampaignPostStatus.pending, meta={},
            content={"caption": "Hi", "slides": None, "share_to_feed": True, **content},
        )

    async def put(self, *, data=JPEG, error=None, video=None, under_lock=None, **body):
        from app.routers.campaign_media import set_post_media_selection
        from app.schemas.campaign import SetMediaSelectionRequest

        async def one(_db, _campaign_id, item_id):
            return next((i for i in self.items if i.id == item_id), None)

        async def many(_db, _campaign_id, ids):
            return [i for i in self.items if i.id in ids]

        db = AsyncMock()
        db.add = MagicMock()
        chosen = video or self.video
        request = SetMediaSelectionRequest(**{"items": [{"media_item_id": str(chosen.id)}], **body})
        target = "app.routers.campaign_media"
        with ExitStack() as stack:
            for name, mock in {
                "_get_owned_campaign": AsyncMock(return_value=self.campaign),
                "get_connections_for_client": AsyncMock(return_value=[SimpleNamespace(platform=self.leg.platform)]),
                "lock_campaign_media": AsyncMock(side_effect=lambda *a: under_lock and under_lock()),
                "list_campaign_posts_for_campaign": AsyncMock(return_value=[self.leg]),
                "get_media_item": AsyncMock(side_effect=one),
                "get_media_items_by_ids": AsyncMock(side_effect=many),
                "post_format_file_messages": AsyncMock(return_value=[]),
                "post_format_file_warnings": AsyncMock(return_value=[]),
            }.items():
                stack.enter_context(patch(f"{target}.{name}", mock))
            self.fetch = stack.enter_context(_fetch(data, error))
            return await set_post_media_selection(
                self.campaign.id, self.leg.platform, request, {"user_id": str(uuid.uuid4())}, db
            )

    async def refused(self, **body):
        before = dict(self.leg.content)
        with pytest.raises(HTTPException) as caught:
            await self.put(**body)
        assert self.leg.content == before
        assert caught.value.status_code == 422
        error = caught.value.detail["error"]
        assert error["message"].endswith(".") and "—" not in error["message"] and "--" not in error["message"]
        return error["code"]


async def test_a_cover_and_a_trial_are_stored_and_shown():
    route = Route()
    state = await route.put(cover_media_id=str(route.cover.id), cover_offset_ms=0, trial="auto")
    assert route.leg.content == {
        "caption": "Hi", "slides": None, "share_to_feed": True,
        "cover_media_id": str(route.cover.id), "cover_offset_ms": 0, "trial": "auto",
    }
    assert (state.cover_media_id, state.cover_offset_ms, state.trial) == (str(route.cover.id), 0, "auto")
    assert state.takes_cover is True and state.cover_left_out is False


async def test_saving_a_caption_keeps_all_three_and_reads_no_file():
    route = Route(cover_offset_ms=1500, trial="manual")
    route.leg.content["cover_media_id"] = str(route.cover.id)
    await route.put(caption="New", cover_media_id=str(route.cover.id))
    await route.put(caption="Newer")
    assert route.leg.content["caption"] == "Newer"
    assert route.leg.content["cover_media_id"] == str(route.cover.id)
    assert route.leg.content["cover_offset_ms"] == 1500 and route.leg.content["trial"] == "manual"
    route.fetch.assert_not_awaited()


async def test_null_clears_each_choice():
    route = Route(cover_offset_ms=1500, trial="manual")
    route.leg.content["cover_media_id"] = str(route.cover.id)
    await route.put(trial=None)
    assert "trial" not in route.leg.content and route.leg.content["cover_offset_ms"] == 1500
    await route.put(cover_media_id=None, cover_offset_ms=None)
    assert route.leg.content == {"caption": "Hi", "slides": None, "share_to_feed": True}


async def test_another_video_clears_the_cover_and_keeps_the_trial():
    route = Route(cover_offset_ms=1500, trial="manual")
    route.leg.content["cover_media_id"] = str(route.cover.id)
    other = ig._video(uuid.uuid4())
    route.items.append(other)
    await route.put(video=other)
    assert route.leg.content == {"caption": "Hi", "slides": None, "share_to_feed": True, "trial": "manual"}
    await route.put(cover_media_id=str(route.cover.id), cover_offset_ms=10)  # back, with a cover for it
    assert route.leg.content["cover_offset_ms"] == 10


@pytest.mark.parametrize(
    "platform, fmt",
    [("facebook_page", PostFormat.reel), ("threads", PostFormat.video), ("instagram", PostFormat.story)],
)
async def test_platforms_without_a_cover_refuse_it(platform, fmt):
    route = Route(platform, fmt)
    if fmt == PostFormat.story:
        route.leg.content.pop("share_to_feed")
    assert await route.refused(cover_media_id=str(route.cover.id)) == "COVER_NOT_SUPPORTED"
    assert await route.refused(cover_offset_ms=5) == "COVER_NOT_SUPPORTED"
    assert await route.refused(trial="manual") == "TRIAL_NOT_SUPPORTED"
    # Clearing what is not there is fine.
    state = await route.put(cover_media_id=None, cover_offset_ms=None, trial=None)
    assert state.takes_cover is False


@pytest.mark.parametrize("platform", ["x", "linkedin"])
async def test_x_and_linkedin_take_a_cover_and_no_trial(platform):
    route = Route(platform, PostFormat.video)
    assert await route.refused(trial="auto") == "TRIAL_NOT_SUPPORTED"
    assert (await route.put(cover_media_id=str(route.cover.id))).cover_media_id == str(route.cover.id)


async def test_a_bad_cover_saves_nothing():
    route = Route()
    good = str(route.cover.id)
    assert await route.refused(cover_media_id=str(uuid.uuid4())) == "COVER_NOT_IN_CAMPAIGN"
    assert await route.refused(cover_media_id="not an id") == "COVER_NOT_IN_CAMPAIGN"
    assert await route.refused(cover_media_id=str(route.video.id)) == "COVER_NOT_IN_CAMPAIGN"
    assert await route.refused(cover_media_id=good, data=PNG) == "COVER_NOT_JPEG"
    assert await route.refused(cover_media_id=good, error=MediaFetchError(TOO_LARGE)) == "COVER_TOO_LARGE"
    assert await route.refused(cover_media_id=good, error=MediaFetchError(FAILED)) == "COVER_NOT_READABLE"
    assert route.fetch.await_args.kwargs["max_bytes"] == 5 * 1024 * 1024
    for offset in (-1, 30_000):  # the video is 30 seconds
        assert await route.refused(cover_media_id=good, cover_offset_ms=offset) == "COVER_OFFSET_OUT_OF_RANGE"
    assert await Route(selected=False).refused(items=[], cover_offset_ms=5) == "COVER_NEEDS_VIDEO"
    await route.put(cover_offset_ms=29_999)


# ---------------------------------------------------------------------------
# Deleting the image, the state, the seed
# ---------------------------------------------------------------------------

def _covered_leg(status=CampaignPostStatus.pending, meta=None):
    bench = Bench("x", cover_offset_ms=5)
    bench.leg.status, bench.leg.meta = status, meta or {}
    return bench.leg, bench.cover.id


async def test_deleting_the_cover_image_clears_it_from_a_waiting_post():
    from app.db.repositories.campaign_posts import strip_media_ref_from_posts

    leg, cover_id = _covered_leg()
    refs = list(leg.media_refs)
    session = MagicMock()
    with patch("app.db.repositories.campaign_posts.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])):
        assert await strip_media_ref_from_posts(session, uuid.uuid4(), cover_id) == [leg]
    assert leg.media_refs == refs and leg.content == {"caption": "Watch this", "share_to_feed": True}


async def _delete_cover(leg, cover_id):
    from app.routers import campaign_media

    item = _image(cover_id)
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="failed", image_url=None)
    target = "app.routers.campaign_media"
    with ExitStack() as stack:
        for name, mock in {
            f"{target}._get_owned_campaign": AsyncMock(return_value=campaign),
            f"{target}.lock_campaign_media": AsyncMock(),
            f"{target}.lock_status": AsyncMock(),
            f"{target}.get_media_item": AsyncMock(return_value=item),
            f"{target}.list_campaign_posts_for_campaign": AsyncMock(return_value=[leg]),
            "app.db.repositories.campaign_posts.list_campaign_posts_for_campaign": AsyncMock(return_value=[leg]),
        }.items():
            stack.enter_context(patch(name, mock))
        deleted = stack.enter_context(patch(f"{target}.delete_media_item", AsyncMock()))
        review = stack.enter_context(patch(f"{target}.return_to_review", MagicMock()))
        with pytest.raises(HTTPException) if leg.status != CampaignPostStatus.pending or leg.meta else ExitStack() as caught:
            await campaign_media.delete_campaign_media_item(campaign.id, cover_id, {"user_id": "u"}, AsyncMock())
    return caught, deleted, review


async def test_the_delete_route_sends_the_post_back_to_review():
    leg, cover_id = _covered_leg()
    _, deleted, review = await _delete_cover(leg, cover_id)
    deleted.assert_awaited_once()
    review.assert_called_once()
    assert "cover_media_id" not in leg.content


@pytest.mark.parametrize(
    "status, meta, code",
    [
        (CampaignPostStatus.published, None, "MEDIA_ITEM_PUBLISHED"),
        (CampaignPostStatus.pending, {"publish_continuation": {"job_id": "j", "kind": "processing"}}, "MEDIA_PUBLISH_IN_PROGRESS"),
    ],
)
async def test_a_cover_in_use_cannot_be_deleted(status, meta, code):
    leg, cover_id = _covered_leg(status, meta)
    caught, deleted, _ = await _delete_cover(leg, cover_id)
    assert caught.value.status_code == 409 and caught.value.detail["error"]["code"] == code
    deleted.assert_not_awaited()
    assert leg.content["cover_media_id"] == str(cover_id)


@pytest.mark.parametrize("status, shown", [("published", True), ("pending", False), ("failed", False)])
def test_the_state_says_when_the_cover_was_left_out(status, shown):
    from app.mcp.tools.campaigns import post_view
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    leg, cover_id = _covered_leg(
        CampaignPostStatus(status), {"publish_progress": [{"step": "x_video_cover_abc", "ref": ""}]}
    )
    state = build_post_format_state("x", available_formats("x"), leg)
    assert state.cover_left_out is shown and state.takes_cover is True and state.cover_media_id == str(cover_id)
    assert post_view(state.model_dump(mode="json")).get("note") == ("Posted without your cover." if shown else None)


def test_content_stored_before_this_release_reads_as_no_cover_and_no_trial():
    from app.schemas.content_schemas import parse_content, validate_content

    old = {"caption": "Hi", "slides": None, "share_to_feed": False}
    for fmt in (PostFormat.reel, PostFormat.video):
        parsed = parse_content(fmt, old)
        assert (parsed.cover_media_id, parsed.cover_offset_ms, parsed.trial) == (None, None, None)
        # The stored shape is untouched, so a seed made before the release still matches.
        assert validate_content(fmt, {**old, "cover_media_id": None, "trial": None}) == old
    with pytest.raises(ValueError):
        validate_content(PostFormat.video, {**old, "trial": "manual"})
    with pytest.raises(ValueError):
        validate_content(PostFormat.reel, {**old, "trial": "sometimes"})


async def test_the_caption_is_written_beside_a_cover_chosen_before_it():
    from sqlalchemy.dialects import postgresql

    from app.services.clipping import clip_copy

    leg = SimpleNamespace(
        id=uuid.uuid4(), platform="instagram", post_format=PostFormat.reel, status="pending", meta={}, media_refs=["v"],
        content={"caption": "", "slides": None, "share_to_feed": True, "trial": "auto"},
    )
    db = SimpleNamespace(execute=AsyncMock(side_effect=[SimpleNamespace(rowcount=0), SimpleNamespace(rowcount=1)]))
    with patch.object(clip_copy, "list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])):
        assert await clip_copy.write_leg_captions(db, uuid.uuid4(), {"instagram": "Hello"}) == ["instagram"]
    compiled = db.execute.await_args_list[1].args[0].compile(dialect=postgresql.dialect())
    params = list(compiled.params.values())
    assert {"caption": "Hello"} in params and {"caption": "", "slides": None, "share_to_feed": True} in params
    assert {"cover_media_id", "cover_offset_ms", "trial"} <= {p for p in params if isinstance(p, str)}
    assert str(compiled).count(" - ") == 3 and "||" in str(compiled)


async def test_a_replaced_video_loses_the_cover_of_the_earlier_one():
    from app.services import video_assets

    route = Route(cover_offset_ms=5, trial="manual")
    route.leg.content["cover_media_id"] = str(route.cover.id)
    new = ig._video(uuid.uuid4())
    with (
        patch.object(video_assets, "get_video_item", AsyncMock(return_value=route.video)),
        patch.object(video_assets, "return_to_review", MagicMock()),
        patch("app.db.repositories.campaign_posts.list_campaign_posts_for_campaign", AsyncMock(return_value=[route.leg])),
    ):
        db = AsyncMock()
        db.add = MagicMock()
        await video_assets._swap_replaced_video(db, route.campaign, str(route.video.id), new)
    assert route.leg.media_refs == [str(new.id)]
    assert route.leg.content == {"caption": "Hi", "slides": None, "share_to_feed": True, "trial": "manual"}


# ---------------------------------------------------------------------------
# After the reviews: never twice, never the wrong version, never without a way back
# ---------------------------------------------------------------------------

def _shut_off(bench, change):
    """What a test changes between two publishes."""
    if change == "cover":
        bench.use_another_cover()
    elif change == "trial off":
        bench.leg.content = {k: v for k, v in bench.leg.content.items() if k != "trial"}
    elif change == "a day later":
        bench.age(hours=30)


@pytest.mark.parametrize("change", ["nothing", "cover", "trial off", "a day later"])
@pytest.mark.parametrize("without", [False, True], ids=["with-cover", "without-cover"])
async def test_a_reel_that_may_be_live_is_never_built_again(change, without):
    bench = _reel(trial="manual")
    mocks = ig._meta_mocks()
    if without:
        mocks["create_instagram_reel_container"] = AsyncMock(side_effect=[_refused(2207052), "cont-2"])
    mocks["publish_instagram_container"] = AsyncMock(side_effect=httpx.ReadTimeout("slow"))
    # The container is read once for the wait and once after the lost answer.
    mocks["get_instagram_container_status"] = AsyncMock(side_effect=["FINISHED", "ERROR"])
    unknown = publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT
    assert await bench.publish(mocks) == unknown

    original = bench.leg.content
    _shut_off(bench, change)
    again = ig._meta_mocks(status="ERROR")
    for content in (bench.leg.content, bench.leg.content, original, original):
        bench.leg.content = content
        assert await bench.publish(again) == unknown
    # Not even a new container, which would read FINISHED and look unpublished.
    again["create_instagram_reel_container"].assert_not_awaited()
    again["publish_instagram_container"].assert_not_awaited()
    assert bench.published == []


async def test_a_cover_refused_at_the_publish_step_is_one_post():
    bench = _reel(trial="auto")
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=["cont-1", "cont-2"])
    mocks["publish_instagram_container"] = AsyncMock(side_effect=[_refused(2207052), "media-1"])
    assert await bench.publish(mocks) == "success"
    assert [c.args[2] for c in mocks["publish_instagram_container"].await_args_list] == ["cont-1", "cont-2"]
    assert mocks["create_instagram_reel_container"].await_args.kwargs == {"trial": "auto"}
    assert bench.published == ["media-1"] and bench.left_out is True


@pytest.mark.parametrize(
    "error, result",
    [
        (_refused(2207052, status=500), publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT),
        (_refused(2207052, status=408), publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT),
        (_refused(1, "no"), "instagram returned 400: no"),
    ],
    ids=["5xx", "408", "other"],
)
async def test_nothing_else_at_the_publish_step_is_built_again(error, result):
    bench = _reel()
    mocks = ig._meta_mocks()
    mocks["publish_instagram_container"] = AsyncMock(side_effect=error)
    mocks["get_instagram_container_status"] = AsyncMock(side_effect=["FINISHED", "PUBLISHED"])
    assert await bench.publish(mocks) == result
    mocks["create_instagram_reel_container"].assert_awaited_once()
    mocks["publish_instagram_container"].assert_awaited_once()


def _platform_refusing_the_cover(platform):
    from app.integrations.twitter import XPreviewRefusedError

    if platform == "instagram":
        mocks = ig._meta_mocks()
        mocks["create_instagram_reel_container"] = AsyncMock(side_effect=[_refused(2207052), "cont-2"])
        return _reel(), mocks, mocks["create_instagram_reel_container"]
    if platform == "x":
        post = AsyncMock(side_effect=[XPreviewRefusedError("X", 400, "preview"), "t1"])
        return Bench("x"), _x_mocks(create_tweet_with_media_ids=post), post
    mocks = _li_mocks(get_video_status=AsyncMock(side_effect=[("PROCESSING_FAILED", ""), ("AVAILABLE", "")]))
    return Bench("linkedin"), mocks, mocks["initialize_video_upload"]


def _set(name, value):
    return lambda leg: setattr(leg, name, value)


@pytest.mark.parametrize("platform", ["instagram", "x", "linkedin"])
@pytest.mark.parametrize(
    "change, result",
    [
        (_set("status", CampaignPostStatus.published), "already_published"),
        (lambda leg: setattr(leg, "content", {**leg.content, "caption": "Other"}), publishing._CHANGED_WHILE_PUBLISHING),
        (_set("media_refs", ["another"]), publishing._CHANGED_WHILE_PUBLISHING),
        (
            lambda leg: setattr(leg, "meta", {**leg.meta, "publish_claim": {"token": "t", "expires_at": 1_900_000_000}}),
            publishing.PUBLISH_IN_PROGRESS_RESULT,
        ),
    ],
    ids=["published", "caption", "video", "claimed"],
)
async def test_the_leg_is_read_again_before_the_second_build(platform, change, result):
    bench, mocks, first_call = _platform_refusing_the_cover(platform)
    bench.meanwhile[3] = change  # the publisher reads it, the engine reads it, then this
    assert await bench.publish(mocks) == result
    assert first_call.await_count == 1 and bench.published == []
    # Only the change itself is a failure to show.
    assert bench.failures == ([result] if result == publishing._CHANGED_WHILE_PUBLISHING else [])


@pytest.mark.parametrize("platform", ["instagram", "x", "linkedin"])
async def test_an_attempt_found_before_the_second_build_stops_it(platform):
    bench, mocks, first_call = _platform_refusing_the_cover(platform)
    bench.meanwhile[3] = lambda leg: setattr(leg, "meta", {**leg.meta, "publish_attempt": {"step": "somebody"}})
    assert await bench.publish(mocks) != "success"
    assert first_call.await_count == 1 and bench.published == []


async def test_a_restart_while_the_reel_is_built_again_is_an_interruption_not_a_maybe():
    from app.workers.publish_continuation import interrupted_results

    class Killed(BaseException):
        pass

    bench = _reel()
    mocks = ig._meta_mocks()
    mocks["get_instagram_container_status"] = AsyncMock(return_value="ERROR")
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=["cont-1", Killed()])
    with pytest.raises(Killed):
        await bench.publish(mocks)
    judged = interrupted_results(
        {}, [bench.leg], ["instagram"], job_started_at=None, never_started=False, now_epoch=bench.clock.now + 10_000,
    )
    assert judged == {"instagram": "interrupted"}
    # The next run finds the dead container, and goes on without the cover.
    again = ig._meta_mocks(container="cont-2")
    again["get_instagram_container_status"] = AsyncMock(side_effect=["ERROR", "FINISHED"])
    assert await bench.publish(again) == "success"
    again["create_instagram_reel_container"].assert_awaited_once()
    assert bench.published == ["media-1"] and bench.left_out is True


async def test_an_old_build_without_the_cover_is_forgotten_and_the_cover_is_tried_again():
    bench = _reel()
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=[_refused(2207052), "cont-2"])
    mocks["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 400, "busy"))
    await bench.publish(mocks)
    bench.age(hours=30)
    again = ig._meta_mocks()
    assert await bench.publish(again) == "success"
    assert again["create_instagram_reel_container"].await_args.kwargs == {"cover_url": COVER_URL}
    assert bench.left_out is False


@pytest.mark.parametrize("platform", ["instagram", "linkedin"])
async def test_the_second_build_gets_the_whole_waiting_time_again(platform):
    from app.services import video_publish as vp

    waiting = "IN_PROGRESS" if platform == "instagram" else ("PROCESSING", "")
    dead = "ERROR" if platform == "instagram" else ("PROCESSING_FAILED", "")
    ready = "FINISHED" if platform == "instagram" else ("AVAILABLE", "")
    if platform == "instagram":
        bench, mocks, read = _reel(), ig._meta_mocks(), "get_instagram_container_status"
        mocks["create_instagram_reel_container"] = AsyncMock(side_effect=["cont-1", "cont-2"])
    else:
        bench, mocks, read = Bench("linkedin"), _li_mocks(), "get_video_status"
    longest = vp.processing_wait_policy(platform, bench.fmt.value).max_wait_seconds

    async def go_on(until):
        while bench.clock.now < until:
            mocks[read] = AsyncMock(return_value=waiting)
            assert await bench.publish(mocks) == publishing.PUBLISH_PROCESSING_RESULT
            bench.clock.advance(max(300, bench.leg.meta["publish_continuation"]["next_run_at"] - bench.clock.now))

    # Nearly the whole time goes by, then the first one fails.
    start = bench.clock.now
    await go_on(start + longest * 0.7)
    mocks[read] = AsyncMock(side_effect=[dead] + [waiting] * 500)
    assert await bench.publish(mocks) == publishing.PUBLISH_PROCESSING_RESULT
    second = bench.leg.meta["publish_continuation"]
    assert "nocover_" in second["step"] and second["started_at"] >= start + longest * 0.7
    assert second["deadline_at"] == second["started_at"] + longest
    # Past the first deadline the second one still waits, on its own clock.
    bench.clock.advance(second["next_run_at"] - bench.clock.now)
    await go_on(second["started_at"] + longest * 0.7)
    assert bench.leg.meta["publish_continuation"]["started_at"] == second["started_at"]
    mocks[read] = AsyncMock(return_value=ready)
    assert await bench.publish(mocks) == "success"
    assert len(bench.published) == 1 and bench.left_out is True
    made = mocks["create_instagram_reel_container" if platform == "instagram" else "initialize_video_upload"]
    assert made.await_count == 2


# X -------------------------------------------------------------------------

async def test_a_cover_x_could_not_take_for_a_moment_is_uploaded_on_the_next_run():
    bench = Bench("x")
    busy = _x_mocks(
        upload_media=AsyncMock(side_effect=PlatformError("X", 503, "busy")),
        create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 429, "wait")),
    )
    assert await bench.publish(busy) != "success"
    assert bench.left_out is True
    again = _x_mocks()
    assert await bench.publish(again) == "success"
    again["initialize_video_upload"].assert_not_awaited()
    assert again["create_tweet_with_media_ids"].await_args.kwargs == {"preview_media_id": "p1"}
    assert bench.left_out is False


async def test_a_cover_x_refused_is_never_sent_again():
    from app.integrations.twitter import XPreviewRefusedError

    bench = Bench("x")
    mocks = _x_mocks(create_tweet_with_media_ids=AsyncMock(
        side_effect=[XPreviewRefusedError("X", 400, "preview"), PlatformError("X", 429, "wait")]
    ))
    assert await bench.publish(mocks) != "success"
    again = _x_mocks(upload_media=AsyncMock(return_value="p2"))
    assert await bench.publish(again) == "success"
    assert again["create_tweet_with_media_ids"].await_args.kwargs == {"preview_media_id": "p2"}
    again["initialize_video_upload"].assert_not_awaited()


async def test_an_x_post_that_may_be_live_keeps_its_records():
    bench = Bench("x")
    mocks = _x_mocks(
        upload_media=AsyncMock(side_effect=PlatformError("X", 503, "busy")),
        create_tweet_with_media_ids=AsyncMock(side_effect=httpx.ReadTimeout("slow")),
    )
    await bench.publish(mocks)
    steps = bench.steps
    again = _x_mocks()
    assert await bench.publish(again) == publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT
    assert bench.steps == steps
    again["upload_media"].assert_not_awaited()


async def test_the_cover_goes_with_the_x_video_it_was_made_for():
    # The video expired at X: the next run uploads both again.
    bench = Bench("x")
    gone = _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 400, "The media has expired")))
    assert await bench.publish(gone) != "success"
    assert bench.steps == []
    again = _x_mocks(upload_media=AsyncMock(return_value="p2"))
    assert await bench.publish(again) == "success"
    again["initialize_video_upload"].assert_awaited_once()
    assert again["create_tweet_with_media_ids"].await_args.kwargs == {"preview_media_id": "p2"}

    # And after 23 hours, when a new upload is due.
    old = Bench("x")
    await old.publish(_x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 429, "wait"))))
    old.age(hours=30)
    again = _x_mocks(upload_media=AsyncMock(return_value="p3"))
    assert await old.publish(again) == "success"
    assert again["create_tweet_with_media_ids"].await_args.kwargs == {"preview_media_id": "p3"}


# LinkedIn ------------------------------------------------------------------

async def test_linkedin_is_asked_for_a_cover_only_with_the_image_in_hand():
    for over in ({"data": PNG}, {"error": MediaFetchError(FAILED)}):
        bench, mocks = Bench("linkedin"), _li_mocks()
        assert await bench.publish(mocks, **over) == "success"
        assert mocks["initialize_video_upload"].await_args.kwargs == {}
        mocks["upload_video_thumbnail"].assert_not_awaited()
        assert bench.left_out is True


async def _init_answers(mocks, *errors):
    """The first starts of an upload fail with ``errors``, the later ones work."""
    works, left = mocks["initialize_video_upload"].side_effect, list(errors)

    async def init(*args, **kwargs):
        if left:
            raise left.pop(0)
        return await works(*args, **kwargs)

    mocks["initialize_video_upload"] = AsyncMock(side_effect=init)


@pytest.mark.parametrize("status, tries", [(400, 2), (403, 2), (422, 2), (401, 1), (408, 1), (429, 1), (503, 1)])
async def test_a_linkedin_upload_refused_with_a_cover_starts_once_more_without_it(status, tries):
    bench, mocks = Bench("linkedin"), _li_mocks()
    await _init_answers(mocks, PlatformError("LinkedIn", status, "no thumbnail"))
    result = await bench.publish(mocks)
    assert [c.kwargs for c in mocks["initialize_video_upload"].await_args_list] == [{"thumbnail": True}, {}][:tries]
    assert (result == "success") is (tries == 2)
    if tries == 2:
        assert bench.left_out is True and bench.published == ["urn:li:share:9"]
        assert all("nocover_" in step for step in bench.steps)


async def test_a_linkedin_upload_refused_twice_or_without_a_cover_is_the_end():
    bench, mocks = Bench("linkedin"), _li_mocks()
    refusal = PlatformError("LinkedIn", 400, "bad size")
    await _init_answers(mocks, refusal, refusal, refusal)
    assert "bad size" in await bench.publish(mocks)
    assert mocks["initialize_video_upload"].await_count == 2
    # The image could not be read, so the refusal has nothing to do with it.
    bench, mocks = Bench("linkedin"), _li_mocks()
    await _init_answers(mocks, refusal)
    assert "bad size" in await bench.publish(mocks, data=PNG)
    mocks["initialize_video_upload"].assert_awaited_once()


@pytest.mark.parametrize("status", ["PROCESSING_FAILED", "WAITING_UPLOAD"])
async def test_a_linkedin_video_that_never_becomes_available_is_sent_once_more_without_its_cover(status):
    bench, mocks = Bench("linkedin"), _li_mocks()
    mocks["_init"].videos = ["urn:li:video:V1", "urn:li:video:V2"]

    async def read(_token, video):
        return ("AVAILABLE", "") if video.endswith("V2") else (status, "")

    mocks["get_video_status"] = AsyncMock(side_effect=read)
    for _ in range(100):
        result = await bench.publish(mocks)
        if result != publishing.PUBLISH_PROCESSING_RESULT:
            break
        bench.clock.advance(max(300, bench.leg.meta["publish_continuation"]["next_run_at"] - bench.clock.now))
    assert result == "success" and bench.failures == []
    assert [c.kwargs for c in mocks["initialize_video_upload"].await_args_list] == [{"thumbnail": True}, {}]
    mocks["create_video_post"].assert_awaited_once()
    assert mocks["create_video_post"].await_args.args[3] == "urn:li:video:V2"
    assert bench.left_out is True and "publish_timeout" not in bench.leg.meta


async def test_a_linkedin_video_that_fails_without_a_cover_too_is_the_end():
    failed = AsyncMock(return_value=("PROCESSING_FAILED", "bad codec"))
    bench, mocks = Bench("linkedin"), _li_mocks(get_video_status=failed)
    assert "bad codec" in await bench.publish(mocks)
    assert mocks["initialize_video_upload"].await_count == 2
    mocks["create_video_post"].assert_not_awaited()
    assert bench.steps == []  # a retry starts from nothing, with the cover
    # A post whose upload never asked for a cover is not sent twice.
    bench, mocks = Bench("linkedin"), _li_mocks(get_video_status=failed)
    await bench.publish(mocks, data=PNG)
    mocks["initialize_video_upload"].assert_awaited_once()


async def test_linkedin_refusing_to_finalize_a_video_with_a_cover_sends_it_without():
    bench = Bench("linkedin")
    mocks = _li_mocks(
        upload_video_thumbnail=AsyncMock(side_effect=PlatformError("LinkedIn", 500, "no")),
        finalize_video_upload=AsyncMock(side_effect=[PlatformError("LinkedIn", 400, "thumbnail missing"), None]),
        get_video_status=AsyncMock(side_effect=[("WAITING_UPLOAD", ""), ("AVAILABLE", "")]),
    )
    assert await bench.publish(mocks) == "success"
    assert mocks["initialize_video_upload"].await_count == 2 and bench.left_out is True


async def test_a_linkedin_restart_between_the_cover_and_finalize_sends_nothing_again():
    class Killed(BaseException):
        pass

    bench = Bench("linkedin")
    mocks = _li_mocks(finalize_video_upload=AsyncMock(side_effect=Killed()))
    with pytest.raises(Killed):
        await bench.publish(mocks)
    assert bench.steps[-1].startswith("li_video_cover_")
    again = _li_mocks()
    assert await bench.publish(again) == "success"
    again["initialize_video_upload"].assert_not_awaited()
    again["upload_video_part"].assert_not_awaited()
    again["upload_video_thumbnail"].assert_not_awaited()
    again["finalize_video_upload"].assert_awaited_once()
    assert bench.left_out is False


@pytest.mark.parametrize("finalized", [False, True])
async def test_a_failed_linkedin_cover_is_tried_again_only_before_finalize(finalized):
    class Killed(BaseException):
        pass

    where = "get_video_status" if finalized else "finalize_video_upload"
    bench = Bench("linkedin")
    mocks = _li_mocks(
        upload_video_thumbnail=AsyncMock(side_effect=PlatformError("LinkedIn", 503, "busy")),
        **{where: AsyncMock(side_effect=Killed())},
    )
    with pytest.raises(Killed):
        await bench.publish(mocks)
    again = _li_mocks()
    # A run killed in its wait left a record of when to go on.
    bench.clock.advance(3600 * 0.2)
    assert await bench.publish(again) == "success"
    assert again["upload_video_thumbnail"].await_count == (0 if finalized else 1)
    assert bench.left_out is finalized


async def test_the_cover_goes_with_the_linkedin_upload_it_was_made_for():
    from app.integrations.linkedin import LinkedInUploadUrlExpiredError

    bench = Bench("linkedin")
    assert await bench.publish(_li_mocks(finalize_video_upload=AsyncMock(side_effect=LinkedInUploadUrlExpiredError()))) != "success"
    assert bench.steps == []
    again = _li_mocks()
    assert await bench.publish(again) == "success"
    again["upload_video_thumbnail"].assert_awaited_once()
    assert bench.left_out is False

    # The upload addresses ran out between two runs.
    late = Bench("linkedin")
    await late.publish(_li_mocks(
        finalize_video_upload=AsyncMock(side_effect=PlatformError("LinkedIn", 503, "busy")),
        get_video_status=AsyncMock(return_value=("WAITING_UPLOAD", "")),
    ))
    assert late.steps[-1].startswith("li_video_cover_")
    late.leg.meta = {**late.leg.meta, "publish_progress": [
        {**r, "ref": "unreadable"} if r["step"].startswith("li_video_init_") else r
        for r in late.leg.meta["publish_progress"]
    ]}
    again = _li_mocks()
    assert await late.publish(again) == "success"
    again["initialize_video_upload"].assert_awaited_once()
    again["upload_video_thumbnail"].assert_awaited_once()


# Stored content, the Graph body, the logs ----------------------------------

@pytest.mark.parametrize("platform", ["instagram", "x", "linkedin"])
async def test_a_stored_cover_nobody_can_read_is_dropped_and_the_post_goes_out(platform):
    choices = {"cover_media_id": 5, "cover_offset_ms": -3}
    bench = _reel(cover=False, **choices) if platform == "instagram" else Bench(platform, cover=False, **choices)
    mocks = {"instagram": ig._meta_mocks, "x": _x_mocks, "linkedin": _li_mocks}[platform]()
    assert await bench.publish(mocks) == "success"
    assert not any("cover" in step for step in bench.steps)


async def test_a_stored_trial_nobody_can_read_is_never_posted_as_a_normal_reel():
    bench = _reel(trial="sometimes")
    mocks = ig._meta_mocks()
    assert await bench.publish(mocks) != "success"
    mocks["create_instagram_reel_container"].assert_not_awaited()


@pytest.mark.parametrize("subcode", [2207003, 2207004, 2207005, 2207009, 2207052, 2207057])
async def test_a_graph_answer_about_the_cover_ends_in_a_reel_without_it(subcode):
    """From Meta's body, through the thin call, up to the published Reel."""
    answers = [
        ig._resp(400, {"error": {"message": "Bad", "code": 9004, "error_subcode": subcode, "error_user_msg": "Bad"}}),
        ig._resp(200, {"id": "cont-2"}),
    ]
    sent = []

    class Graph(ig._FakeClient):
        async def post(self, url, data=None, headers=None, **kwargs):
            sent.append(data)
            return answers.pop(0)

    bench = _reel(trial="auto")
    mocks = ig._meta_mocks()
    del mocks["create_instagram_reel_container"]
    with patch("app.integrations.meta.httpx.AsyncClient", Graph):
        assert await bench.publish(mocks) == "success"
    first, second = sent
    assert first["cover_url"] == COVER_URL and "cover_url" not in second
    assert second["trial_params"] == first["trial_params"] == '{"graduation_strategy": "SS_PERFORMANCE"}'
    mocks["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")
    assert bench.left_out is True and bench.failures == []


async def test_the_logs_hold_no_platform_text_and_no_signed_address(caplog):
    from app.integrations import linkedin
    from app.integrations.twitter import XPreviewRefusedError

    caplog.set_level(logging.DEBUG)
    bench = Bench("x")
    await bench.publish(_x_mocks(create_tweet_with_media_ids=AsyncMock(
        side_effect=[XPreviewRefusedError("X", 400, "preview SAID-BY-X"), PlatformError("X", 400, "SAID-BY-X")]
    )))
    bench = _reel(trial="manual")
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=_refused(7, "trial SAID-BY-META"))
    await bench.publish(mocks)
    assert "subcode=7" in caplog.text and "SAID-BY-META" in bench.failures[0]

    class Broken(li._FakeClient):
        async def put(self, url, **kwargs):
            raise httpx.ConnectError(f"cannot reach {url}")

    upload = linkedin.upload_video_thumbnail

    async def send(url, data):
        with patch("app.integrations.linkedin.httpx.AsyncClient", Broken):
            await upload(url, data)

    for error in (send, PlatformError("LinkedIn", 400, f"bad {THUMB}")):
        bench = Bench("linkedin")
        assert await bench.publish(_li_mocks(upload_video_thumbnail=AsyncMock(side_effect=error))) == "success"
        assert bench.left_out is True
    assert "LinkedIn video cover not used" in caplog.text
    for secret in ("SAID-BY", "SIGNED", "dms-uploads", x.TOKEN):
        assert secret not in caplog.text


# The selection route -------------------------------------------------------

@pytest.mark.parametrize("platform", ["x", "linkedin"])
async def test_x_and_linkedin_refuse_a_frame_without_an_image(platform):
    route = Route(platform, PostFormat.video)
    assert await route.refused(cover_offset_ms=5) == "COVER_IMAGE_REQUIRED"
    assert await route.refused(cover_media_id=None, cover_offset_ms=5) == "COVER_IMAGE_REQUIRED"
    await route.put(cover_media_id=str(route.cover.id), cover_offset_ms=5)
    assert route.leg.content["cover_offset_ms"] == 5
    # A frame left behind by an older version never blocks an edit.
    route = Route(platform, PostFormat.video, cover_offset_ms=5)
    await route.put(caption="New")
    assert route.leg.content == {"caption": "New", "slides": None, "share_to_feed": True}


async def test_the_frame_goes_with_its_image():
    route = Route(cover_offset_ms=1500)
    route.leg.content["cover_media_id"] = str(route.cover.id)
    # The same image again is no change.
    await route.put(cover_media_id=str(route.cover.id).upper())
    assert route.leg.content["cover_offset_ms"] == 1500
    assert route.leg.content["cover_media_id"] == str(route.cover.id)
    other = _image()
    route.items.append(other)
    await route.put(cover_media_id=str(other.id))
    assert route.leg.content["cover_media_id"] == str(other.id) and "cover_offset_ms" not in route.leg.content
    await route.put(cover_media_id=str(route.cover.id), cover_offset_ms=20)
    await route.put(cover_media_id=None)
    assert route.leg.content == {"caption": "Hi", "slides": None, "share_to_feed": True}
    # A frame alone is an Instagram cover, and null for the image takes it off too.
    await route.put(cover_media_id=None, cover_offset_ms=20)
    assert route.leg.content["cover_offset_ms"] == 20
    await route.put(cover_media_id=None)
    assert "cover_offset_ms" not in route.leg.content


@pytest.mark.parametrize("why", ["format", "cover"])
async def test_a_cover_nobody_checked_is_refused_under_the_lock(why):
    """The post changed between the file check and the lock."""
    route = Route("x", PostFormat.video if why == "cover" else PostFormat.feed)
    if why == "cover":
        route.leg.content["cover_media_id"] = str(route.cover.id)
    else:
        route.leg.content = {}
    before = dict(route.leg.content)

    def change():
        route.leg.post_format = PostFormat.video
        route.leg.content = {"caption": "Hi", "slides": None, "share_to_feed": True}

    with pytest.raises(HTTPException) as caught:
        await route.put(cover_media_id=str(route.cover.id), under_lock=change)
    assert caught.value.status_code == 409 and caught.value.detail["error"]["code"] == "COVER_NOT_CHECKED"
    assert caught.value.detail["error"]["message"].endswith("Try again.")
    route.fetch.assert_not_awaited()
    assert "cover_media_id" not in route.leg.content and before != route.leg.content


@pytest.mark.parametrize("change", [{"cover_media_id": "other"}, {"cover_offset_ms": 7}, {"trial": "auto"}, {"trial": None}])
async def test_a_change_of_a_choice_alone_sends_the_campaign_back_to_review(change):
    route = Route(cover_offset_ms=5, trial="manual")
    route.leg.content["cover_media_id"] = str(route.cover.id)
    same = {"cover_media_id": str(route.cover.id), "cover_offset_ms": 5, "trial": "manual"}
    route.campaign.status = "approved"
    route.campaign.approved_at = "then"
    for body in (same, {}):
        await route.put(**body)
        assert route.campaign.status == "approved"
    if change.get("cover_media_id"):
        other = _image()
        route.items.append(other)
        change = {"cover_media_id": str(other.id)}
    await route.put(**change)
    assert getattr(route.campaign.status, "value", route.campaign.status) == "pending_approval"


async def test_deleting_the_video_clears_its_cover_and_keeps_the_trial():
    from app.db.repositories.campaign_posts import strip_media_ref

    route = Route(cover_offset_ms=5, trial="manual")
    route.leg.content["cover_media_id"] = str(route.cover.id)
    refs, content = strip_media_ref(route.leg.media_refs, route.leg.content, str(route.video.id))
    assert refs == [] and content == {"caption": "Hi", "slides": None, "share_to_feed": True, "trial": "manual"}


@pytest.mark.parametrize("alt,by_name", [
    ("Frame at 0:04.2 of v1.mp4", True), ("Frame at 1:02:03.0 of the video", True),
    ("Cover for v1.mp4", True), ("Cover for Our launch.MOV", True), ("Cover for the video", True),
    ("Cover for our spring guide", False), ("Cover for the video series", False), ("Frame at the museum", False),
    ("Our mug", False), ("", False), (None, False),
])
def test_an_image_is_a_cover_by_its_use_or_by_the_name_the_cover_screen_gave_it(alt, by_name):
    image = _image()
    image.alt = alt
    key = str(image.id)
    as_cover = SimpleNamespace(content={"cover_media_id": key}, media_refs=["a-video"])
    as_media = SimpleNamespace(content={"caption": ""}, media_refs=[key])
    bare = SimpleNamespace(content=None, media_refs=None)

    def is_cover(*posts, featured=None):
        return video_cover.cover_only_ids([image], posts, featured) == {key}

    assert is_cover() == is_cover(bare) == by_name
    assert is_cover(as_cover)
    # A picture of the Campaign as well: never only a cover.
    assert not is_cover(as_cover, as_media) and not is_cover(as_media)
    assert not is_cover(as_cover, featured=image.url)
    assert is_cover(as_cover, featured="https://cdn/other.png")


def test_the_cover_names_are_the_ones_the_screen_makes():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[3] / "frontend/lib/videoCover.ts").read_text(encoding="utf-8")
    assert "=> `Frame at ${formatMoment(ms)} of ${from}`" in source and "=> `Cover for ${from}`" in source
