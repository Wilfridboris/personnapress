"""A post whose result is unknown is never made again, however old its records are (Story 36-8a).

Runs every publisher that prepares something (a container, an upload) before it
posts, twice, on a real Postgres database (opt-in, see
``test_campaign_posts_postgres``). The platform is a fake that remembers what it
made and what it posted, so a second post shows up as a second post.
"""
import itertools
import uuid
from contextlib import ExitStack
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa

from app.core.exceptions import PlatformError
from app.db.repositories import campaign_posts as repo
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.models import CampaignPost, MediaItem
from app.services import publishing, video_publish
from tests.db.test_campaign_posts_postgres import needs_postgres, pg  # noqa: F401
from tests.services import test_facebook_reel_publish as fb_reel
from tests.services import test_facebook_story_publish as fb_story
from tests.services import test_facebook_video_story_publish as fb_video_story
from tests.services import test_instagram_carousel_publish as ig_carousel
from tests.services import test_instagram_reel_publish as ig_reel
from tests.services import test_instagram_story_publish as ig_story
from tests.services import test_instagram_video_story_publish as ig_video_story
from tests.services import test_linkedin_document_publish as li_document
from tests.services import test_linkedin_multi_image_publish as li_multi
from tests.services import test_linkedin_video_publish as li_video
from tests.services import test_threads_carousel_publish as th_carousel
from tests.services import test_threads_video_publish as th_video
from tests.services import test_x_multi_image_publish as x_multi
from tests.services import test_x_video_publish as x_video
from tests.services.fake_video_platform import FakeClock, FakeFile

pytestmark = needs_postgres

UNKNOWN = publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT


class World:
    """One platform: what it made, what it posted, and whether its answers arrive."""

    def __init__(self):
        self.made, self.posts = [], []
        # "lost": posted, the answer is lost. "dropped": not posted, no answer. "ok": posted.
        # "refused": not posted, and the platform says so.
        self.answer = "lost"
        self.status_readable = True
        self.facebook_video = False
        self._ids = itertools.count(1)

    def make(self, *_a, **_k):
        self.made.append(f"urn:li:made:{next(self._ids)}")
        return self.made[-1]

    def post(self, *args, **kwargs):
        if self.answer == "refused":
            raise PlatformError("test", 400, "not like this")
        if self.answer != "dropped":
            self.posts.append([ref for ref in self.made if ref in repr((args, kwargs))])
        if self.answer != "ok":
            # Reading the status right away does not help either.
            self.status_readable = False
            raise httpx.ReadTimeout("the answer never came")
        # Facebook answers "finish" with an object, the others with the id of the post.
        return {"success": True} if self.facebook_video else "live-1"

    def is_live(self, ref):
        if not self.status_readable:
            raise httpx.ReadTimeout("no status")
        return any(ref in post for post in self.posts)

    def container(self, ref, *_a, **_k):
        return "PUBLISHED" if self.is_live(ref) else "FINISHED"

    def facebook(self, ref, *_a, **_k):
        return {**fb_reel.READY_STATUS, **({"publishing_phase": fb_reel.DONE} if self.is_live(ref) else {})}


META, X, LINKEDIN = "app.integrations.meta.", "app.integrations.twitter.", "app.integrations.linkedin."
VIDEO, SLIDES = ["video"], ["image", "image"]


def _case(name, platform, fmt, run, creds, items, module, mocks, builds, post, *, status=None, extra=None):
    def patches(world):
        world.facebook_video = post.startswith("finish_")
        found = {f"{module}{n}": m for n, m in mocks().items() if not n.startswith("_init") and n not in (
            "load", "author", "sleep", "download_file")}
        for build, shape in builds.items():
            found[module + build] = AsyncMock(side_effect=lambda *a, _shape=shape, **k: _shape(world.make()))
        found[module + post] = AsyncMock(side_effect=world.post)
        if status:
            call, shape = status
            found[module + call] = AsyncMock(side_effect=lambda ref, *a, **k: shape(world, ref))
        return {**found, **(extra() if extra else {})}

    return pytest.param(SimpleNamespace(
        platform=platform, fmt=fmt, run=run, creds=creds, items=items, patches=patches,
    ), id=name)


def _same(ref):
    return ref


def _li_upload(ref):
    from app.services.publish_dispatch import linkedin_video_part_layout

    return {
        "video": ref, "upload_token": "", "expires_at_ms": 4102444800000,
        "parts": [(a, b, li_video._part_url("V1", i)) for i, (a, b) in enumerate(linkedin_video_part_layout(10, 4))],
    }



IG_STATUS = ("get_instagram_container_status", lambda world, ref: world.container(ref))
TH_STATUS = ("get_threads_container_status", lambda world, ref: (world.container(ref), ""))
FB_STATUS = ("get_facebook_video_status", lambda world, ref: world.facebook(ref))
LI_AUTHOR = {
    "app.integrations.linkedin._get_linkedin_author_urn": AsyncMock(return_value="person-42"),
    "app.services.publishing.httpx.AsyncClient": MagicMock(),
}

# These read the status of the container they are given, and take "ready" for "never posted".
READS_CONTAINER = [
    _case("instagram-carousel", "instagram", "carousel", publishing._publish_instagram_carousel, ig_carousel.CREDS,
          SLIDES, META, ig_carousel._meta_mocks,
          {"create_instagram_carousel_item": _same, "create_instagram_carousel_container": _same},
          "publish_instagram_container", status=IG_STATUS),
    _case("instagram-story", "instagram", "story", publishing._publish_instagram_story, ig_story.CREDS,
          ["image"], META, ig_story._meta_mocks, {"create_instagram_story_container": _same},
          "publish_instagram_container", status=IG_STATUS),
    _case("instagram-video-story", "instagram", "story", publishing._publish_instagram_story, ig_story.CREDS,
          VIDEO, META, ig_video_story._meta_mocks, {"create_instagram_video_story_container": _same},
          "publish_instagram_container", status=IG_STATUS),
    _case("instagram-reel", "instagram", "reel", publishing._publish_instagram_reel, ig_reel.CREDS,
          VIDEO, META, ig_reel._meta_mocks, {"create_instagram_reel_container": _same},
          "publish_instagram_container", status=IG_STATUS),
    _case("threads-video", "threads", "video", publishing._publish_threads_video, th_video.CREDS,
          VIDEO, META, th_video._mocks, {"create_threads_video_container": _same},
          "publish_threads_container", status=TH_STATUS),
    _case("threads-carousel", "threads", "carousel", publishing._publish_threads_carousel, th_video.CREDS,
          SLIDES, META, th_carousel._mocks,
          {"create_threads_carousel_item": _same, "create_threads_carousel_container": _same},
          "publish_threads_container", status=TH_STATUS),
]
# Facebook says whether the video it is asked about is live.
READS_VIDEO = [
    _case("facebook-video-story", "facebook_page", "story", publishing._publish_facebook_story, fb_reel.CREDS,
          VIDEO, META, fb_video_story._meta_mocks, {"start_facebook_video_story_upload": _same},
          "finish_facebook_video_story", status=FB_STATUS),
    _case("facebook-reel", "facebook_page", "reel", publishing._publish_facebook_reel, fb_reel.CREDS,
          VIDEO, META, fb_reel._meta_mocks, {"start_facebook_reel_upload": _same},
          "finish_facebook_reel", status=FB_STATUS),
]
# Nothing can be asked: the customer has to look.
READS_NOTHING = [
    _case("facebook-story", "facebook_page", "story", publishing._publish_facebook_story, fb_story.CREDS,
          ["image"], META, fb_story._meta_mocks, {"upload_facebook_unpublished_photo": _same},
          "publish_facebook_photo_story"),
    _case("x-multi-image", "x", "multi_image", publishing._publish_x_multi_image, x_multi.CREDS,
          SLIDES, X, x_multi._x_mocks, {"upload_media": _same}, "create_tweet_with_media_ids",
          extra=lambda: {"app.services.publish_dispatch._load_x_image": x_multi._x_mocks()["load"]}),
    _case("x-video", "x", "video", publishing._publish_x_video, x_video.CREDS,
          VIDEO, X, x_video._x_mocks,
          {"initialize_video_upload": lambda ref: {"media_id": ref, "expires_after_secs": 86400}},
          "create_tweet_with_media_ids"),
    _case("linkedin-multi-image", "linkedin", "multi_image", publishing._publish_linkedin_multi_image,
          li_multi.MEMBER_CREDS, SLIDES, LINKEDIN, li_multi._li_mocks, {"upload_image": _same},
          "create_multi_image_post", extra=lambda: {
              **LI_AUTHOR, "app.services.publish_dispatch._load_linkedin_image": li_multi._li_mocks()["load"]}),
    _case("linkedin-document", "linkedin", "document", publishing._publish_linkedin_document,
          li_document.MEMBER_CREDS, ["document"], LINKEDIN, li_document._mocks, {"upload_document": _same},
          "create_document_post", extra=lambda: {
              **LI_AUTHOR, "app.integrations.supabase_storage.download_file":
                  AsyncMock(return_value=li_document.PDF_BYTES)}),
    _case("linkedin-video", "linkedin", "video", publishing._publish_linkedin_video, li_video.CREDS,
          VIDEO, LINKEDIN, li_video._li_mocks, {"initialize_video_upload": _li_upload}, "create_video_post"),
]
EVERY_CASE = [*READS_CONTAINER, *READS_VIDEO, *READS_NOTHING]


@pytest_asyncio.fixture
async def post(pg, request):  # noqa: F811
    """One post of the case's format with its files, and a way to publish it."""
    case, world, ids = request.param, World(), []
    metas = {"video": dict(li_video.READY_META), "image": {}, "document": {
        "sha256": li_document.PDF_SHA, "storage_path": "c/leg-abc.pdf"}}
    async with pg.sessions() as s:
        campaign = await get_campaign(s, pg.campaign_id)
        for position, kind in enumerate(case.items):
            ids.append(uuid.uuid4())
            s.add(MediaItem(
                id=ids[-1], campaign_id=campaign.id, client_id=campaign.client_id, media_type=kind, position=position,
                url=li_video.VIDEO_URL if kind == "video" else f"https://cdn/{position}.jpg", meta=metas[kind],
            ))
        await s.commit()
    content, meta = {"caption": "" if case.fmt == "story" else "Hi"}, {}
    if len(ids) > 1:
        content["slides"] = [{"caption": None}] * len(ids)
    if case.fmt == "document":
        content = dict(li_document.VALID_DOC)
        meta = {"document_render": li_document._render_state(ids[0], content)}
    await pg.add_leg(platform=case.platform, post_format=case.fmt, content=content, meta=meta,
                     media_refs=[str(i) for i in ids])

    async def publish():
        file = FakeFile(size=10)
        with ExitStack() as stack:
            for clock_patch in FakeClock(start=video_publish.wall_now()).patches():
                stack.enter_context(clock_patch)
            stack.enter_context(patch.dict(
                video_publish._PLATFORM_WAIT_OVERRIDES, {"threads": {"initial_delay_seconds": 0}}))
            for target, value in {
                "app.services.video_publish._default_read_range": lambda: file.read_range,
                "app.services.video_constraints.X_VIDEO_SEGMENT_BYTES": 4,
                "app.services.video_constraints.LINKEDIN_VIDEO_PART_BYTES": 4,
                **case.patches(world),
            }.items():
                stack.enter_context(patch(target, value))
            async with pg.sessions() as s:
                current = await get_campaign(s, pg.campaign_id)
                leg = await repo.get_campaign_post(s, current.id, case.platform, case.fmt)
                return await case.run(s, current, dict(case.creds), leg)

    async def change(**values):
        async with pg.sessions() as s:
            await s.execute(sa.update(CampaignPost).where(CampaignPost.campaign_id == pg.campaign_id).values(**values))
            await s.commit()

    async def records():
        return (await pg.leg()).meta.get("publish_progress") or []

    async def make_old():
        """Every record is older than any container or upload lives."""
        leg = await pg.leg()
        old = (publishing.utcnow() - timedelta(hours=30)).isoformat()
        await change(meta={**leg.meta, "publish_progress": [{**r, "done_at": old} for r in await records()]})

    try:
        yield SimpleNamespace(case=case, world=world, publish=publish, change=change, records=records,
                              make_old=make_old, leg=pg.leg, pg=pg)
    finally:
        async with pg.sessions() as s:
            await s.execute(sa.delete(MediaItem).where(MediaItem.campaign_id == pg.campaign_id))
            await s.commit()


async def _lose_the_answer(post, answer="lost"):
    post.world.answer = answer
    assert await post.publish() == UNKNOWN
    leg = await post.leg()
    assert leg.meta["publish_attempt"] and leg.status.value != "published"
    assert len(post.world.posts) == (1 if answer == "lost" else 0) and post.world.made
    await post.make_old()
    # A day later the platform works again.
    post.world.answer, post.world.status_readable = "ok", True


@pytest.mark.parametrize("post", [*READS_CONTAINER, *READS_NOTHING], indirect=True)
async def test_a_post_that_may_be_live_is_not_made_again(post):
    await _lose_the_answer(post)
    made, records = list(post.world.made), await post.records()
    for _ in range(2):
        assert await post.publish() == UNKNOWN
    assert post.world.made == made and len(post.world.posts) == 1
    assert await post.records() == records
    assert (await post.leg()).meta["publish_attempt"]


@pytest.mark.parametrize("post", READS_VIDEO, indirect=True)
async def test_facebook_confirms_the_video_it_already_posted(post):
    await _lose_the_answer(post)
    made = list(post.world.made)
    assert await post.publish() == "success"
    assert post.world.made == made and len(post.world.posts) == 1
    leg = await post.leg()
    assert leg.status.value == "published" and leg.platform_post_id == made[0]


@pytest.mark.parametrize("post", READS_CONTAINER, indirect=True)
async def test_a_container_that_never_went_out_is_posted_itself(post):
    await _lose_the_answer(post, "dropped")
    made = list(post.world.made)
    assert await post.publish() == "success"
    assert post.world.made == made and post.world.posts == [[made[-1]]]
    leg = await post.leg()
    assert leg.status.value == "published" and "publish_attempt" not in leg.meta


@pytest.mark.parametrize("post", EVERY_CASE, indirect=True)
async def test_nothing_is_made_again_when_the_records_are_already_gone(post):
    """The release before dropped them, so this can be in the database."""
    await _lose_the_answer(post)
    leg, made = await post.leg(), list(post.world.made)
    await post.change(meta={**leg.meta, "publish_progress": []})
    assert await post.publish() == UNKNOWN
    assert post.world.made == made and len(post.world.posts) == 1


@pytest.mark.parametrize("post", EVERY_CASE, indirect=True)
async def test_the_customer_can_still_post_it_again(post):
    await _lose_the_answer(post)
    made = len(post.world.made)
    async with post.pg.sessions() as s:
        assert await repo.clear_publish_attempt(s, campaign_id=post.pg.campaign_id, platform=post.case.platform) == 1
    assert await post.publish() == "success"
    # Old containers and uploads are of no use: everything is made new.
    assert len(post.world.made) == 2 * made and len(post.world.posts) == 2
    assert not set(post.world.posts[1]) & set(post.world.posts[0])


@pytest.mark.parametrize("post", [c for c in EVERY_CASE if "story" not in c.id], indirect=True)
async def test_an_edit_that_is_taken_back_does_not_post_again(post):
    await _lose_the_answer(post, "lost")
    leg, made = await post.leg(), list(post.world.made)
    key = "text" if post.case.fmt == "document" else "caption"
    edited = {**leg.content, key: "Something else"}
    meta = leg.meta
    if post.case.fmt == "document":
        meta = {**meta, "document_render": li_document._render_state(leg.media_refs[0], edited)}
    await post.change(content=edited, meta=meta)
    assert await post.publish() == UNKNOWN
    now = await post.leg()
    await post.change(content=leg.content, meta={**now.meta, **{
        k: v for k, v in leg.meta.items() if k == "document_render"}})
    assert await post.publish() == ("success" if post.case.platform == "facebook_page" else UNKNOWN)
    assert post.world.made == made and len(post.world.posts) == 1


# ── Which video was sent (Story 36-9) ────────────────────────────────────────

SENDS_VIDEO = [c for c in EVERY_CASE if c.values[0].items == VIDEO]


async def _another_video(post):
    """Choose another video for the post. Returns its id."""
    async with post.pg.sessions() as s:
        campaign, other = await get_campaign(s, post.pg.campaign_id), uuid.uuid4()
        s.add(MediaItem(
            id=other, campaign_id=campaign.id, client_id=campaign.client_id, media_type="video", position=1,
            url=li_video.VIDEO_URL, meta=dict(li_video.READY_META),
        ))
        await s.commit()
    await post.change(media_refs=[str(other)])
    return str(other)


@pytest.mark.parametrize("post", SENDS_VIDEO, indirect=True)
async def test_only_a_refusal_drops_the_note_of_what_was_sent(post):
    refs = (await post.leg()).media_refs
    post.world.answer = "refused"
    assert await post.publish() not in ("success", UNKNOWN)
    meta = (await post.leg()).meta
    assert "publish_attempt" not in meta and "sent_media" not in meta and post.world.posts == []
    post.world.answer = "lost"
    assert await post.publish() == UNKNOWN
    assert (await post.leg()).meta["sent_media"] == refs


@pytest.mark.parametrize("post", SENDS_VIDEO, indirect=True)
async def test_a_post_found_later_counts_with_the_video_it_had(post):
    """Posted with A, stopped before that was written down. The last attempt on record was about B."""
    first = (await post.leg()).media_refs
    post.world.answer = "ok"
    assert await post.publish() == "success"
    leg = await post.leg()
    assert leg.meta["sent_media"] == first and leg.meta["publish_progress"][-1]["media"] == first
    other = await _another_video(post)
    await post.change(
        status="failed", platform_post_id=None, published_at=None, meta={**leg.meta, "sent_media": [other]})
    assert await post.publish() == "already_published"
    leg = await post.leg()
    assert leg.status.value == "published" and leg.meta["sent_media"] == first and len(post.world.posts) == 1


@pytest.mark.parametrize("post", SENDS_VIDEO[:1], indirect=True)
async def test_a_refusal_after_a_post_on_record_keeps_the_note(post):
    refs, answers = (await post.leg()).media_refs, iter([SimpleNamespace(ref="live-1"), PlatformError("test", 400, "no")])

    async def step(**_):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async with post.pg.sessions() as s:
        campaign = await get_campaign(s, post.pg.campaign_id)
        with patch("app.services.publishing.resolve_step", return_value=step), pytest.raises(PlatformError):
            await publishing.run_resumable_publish(
                s, campaign_id=campaign.id, client_id=campaign.client_id, platform=post.case.platform,
                post_format=publishing.PostFormat(post.case.fmt), content={"caption": ""}, media_refs=refs,
                step_calls=[{"name": f"post_{n}", "kwargs": {}, "non_idempotent": True} for n in (1, 2)],
                permalink_resolver=AsyncMock(return_value=None))
    meta = (await post.leg()).meta
    assert meta["sent_media"] == refs and "publish_attempt" not in meta and len(meta["publish_progress"]) == 1


@pytest.mark.parametrize("post", READS_VIDEO, indirect=True)
async def test_a_lost_answer_that_turns_out_to_be_a_post_keeps_what_it_sent(post):
    refs = (await post.leg()).media_refs
    await _lose_the_answer(post)
    assert await post.publish() == "success"
    leg = await post.leg()
    assert leg.meta["sent_media"] == refs and leg.meta["publish_progress"][-1]["media"] == refs
