"""Story 36-8a on a real Postgres database (opt-in, see ``test_campaign_posts_postgres``).

What only a real database shows: a row changed by another session between two
reads, two publishers at once, and what a stored result looks like to a later
request. Every platform call and every file read is faked.
"""
import asyncio
import uuid
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import HTTPException

from app.core.exceptions import PlatformError
from app.core.safe_fetch import FetchedMedia
from app.db.repositories import campaign_posts as repo
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.models import CampaignPost, Client, MediaItem
from app.routers import campaign_media, campaigns
from app.schemas.campaign import SetMediaSelectionRequest
from app.services import publishing
from app.services.clipping.clip_copy import write_leg_captions
from app.services.video_publish import wall_now
from tests.db.test_campaign_posts_postgres import needs_postgres, pg  # noqa: F401
from tests.services import test_instagram_reel_publish as ig
from tests.services import test_linkedin_video_publish as li
from tests.services.fake_video_platform import FakeClock, FakeFile

pytestmark = needs_postgres

JPEG = b"\xff\xd8\xff\xe0 a small picture"


@pytest_asyncio.fixture
async def pool(pg):  # noqa: F811
    """The campaign's video and two images, removed before the campaign is."""
    async with pg.sessions() as s:
        campaign = await get_campaign(s, pg.campaign_id)
        client = await s.get(Client, campaign.client_id)
        ids = {name: uuid.uuid4() for name in ("video", "cover", "other")}
        for position, (name, item_id) in enumerate(ids.items()):
            s.add(MediaItem(
                id=item_id, campaign_id=campaign.id, client_id=client.id, position=position,
                url=f"https://store.example.supabase.co/storage/v1/object/public/images/{name}.jpg",
                media_type="video" if name == "video" else "image",
                meta=dict(li.READY_META) if name == "video" else {},
            ))
        await s.commit()
    try:
        yield SimpleNamespace(
            **{name: str(item_id) for name, item_id in ids.items()}, user={"user_id": str(client.user_id)}
        )
    finally:
        async with pg.sessions() as s:
            await s.execute(sa.delete(MediaItem).where(MediaItem.campaign_id == pg.campaign_id))
            await s.commit()


async def _add_leg(pg, pool, platform="instagram", *, cover=True, **fields):  # noqa: F811
    content = {"caption": "Hi", "slides": None, "share_to_feed": True}
    if cover:
        content["cover_media_id"] = pool.cover
    await pg.add_leg(**{
        "platform": platform, "post_format": "reel" if platform == "instagram" else "video",
        "media_refs": [pool.video], "content": content, **fields,
    })


async def _change(pg, **values):  # noqa: F811
    """Another session changes the leg and commits."""
    async with pg.sessions() as s:
        await s.execute(sa.update(CampaignPost).where(CampaignPost.campaign_id == pg.campaign_id).values(**values))
        await s.commit()


def _claim(expires_in):
    return {"publish_claim": {"token": "somebody", "expires_at": wall_now() + expires_in}}


def _platform(module, mocks):
    """The fake platform and the fake files, for as many publishers as run inside."""
    file, stack = FakeFile(size=10), ExitStack()
    for clock_patch in FakeClock(start=wall_now()).patches():
        stack.enter_context(clock_patch)
    for target, value in {
        "app.services.video_publish._default_read_range": lambda: file.read_range,
        "app.services.video_constraints.LINKEDIN_VIDEO_PART_BYTES": 4,
        "app.services.video_cover.fetch_media": AsyncMock(
            return_value=FetchedMedia(data=JPEG, content_type="image/jpeg")
        ),
        **{f"app.integrations.{module}.{n}": m for n, m in mocks.items() if not n.startswith("_init")},
    }.items():
        stack.enter_context(patch(target, value))
    return stack


async def _publish(pg, run, creds, platform, fmt):  # noqa: F811
    async with pg.sessions() as s:
        campaign = await get_campaign(s, pg.campaign_id)
        leg = await repo.get_campaign_post(s, campaign.id, platform, fmt)
        return await run(s, campaign, dict(creds), leg)


def _cover_refused():
    error = PlatformError("instagram", 400, "Bad cover")
    error.subcode = 2207052
    return error


# ---------------------------------------------------------------------------
# Publishing
# ---------------------------------------------------------------------------

async def test_a_refused_cover_is_shown_as_left_out_on_the_published_post(pg, pool):  # noqa: F811
    await _add_leg(pg, pool)
    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=[_cover_refused(), "cont-2"])
    with _platform("meta", mocks):
        assert await _publish(pg, publishing._publish_instagram_reel, ig.CREDS, "instagram", "reel") == "success"
    first, second = mocks["create_instagram_reel_container"].await_args_list
    assert "cover_url" in first.kwargs and "cover_url" not in second.kwargs
    mocks["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")

    # Read again by a later request, in its own session.
    leg = await pg.leg()
    state = campaigns.build_post_format_state("instagram", campaigns.available_formats("instagram"), leg)
    assert leg.status.value == "published" and leg.platform_post_id == "media-1"
    assert state.cover_left_out is True


async def test_a_cover_that_was_taken_is_not_shown_as_left_out(pg, pool):  # noqa: F811
    await _add_leg(pg, pool)
    with _platform("meta", ig._meta_mocks()):
        assert await _publish(pg, publishing._publish_instagram_reel, ig.CREDS, "instagram", "reel") == "success"
    state = campaigns.build_post_format_state(
        "instagram", campaigns.available_formats("instagram"), await pg.leg()
    )
    assert state.cover_left_out is False


@pytest.mark.parametrize("change", ["content", "published", "claimed"])
async def test_a_post_changed_during_the_first_build_is_not_built_again(pg, pool, change):  # noqa: F811
    await _add_leg(pg, pool)

    async def refuse(*_a, **_k):
        # Another session writes while Instagram answers.
        if change == "content":
            await _change(pg, content={"caption": "New", "share_to_feed": True, "cover_media_id": pool.other})
        elif change == "published":
            await _change(pg, status="published")
        raise _cover_refused()

    mocks = ig._meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=refuse)
    real_release = repo.release_publish_claim

    async def release(session, **kw):
        await real_release(session, **kw)
        if change == "claimed":
            await _change(pg, meta=_claim(600))

    with _platform("meta", mocks), patch("app.services.publishing.release_publish_claim", release):
        result = await _publish(pg, publishing._publish_instagram_reel, ig.CREDS, "instagram", "reel")
    assert result == {
        "content": publishing._CHANGED_WHILE_PUBLISHING,
        "published": "already_published",
        "claimed": publishing.PUBLISH_IN_PROGRESS_RESULT,
    }[change]
    mocks["create_instagram_reel_container"].assert_awaited_once()
    mocks["publish_instagram_container"].assert_not_awaited()


async def test_two_linkedin_publishers_at_once_make_one_post(pg, pool):  # noqa: F811
    await _add_leg(pg, pool, "linkedin")
    mocks = li._li_mocks()
    start = mocks["initialize_video_upload"].side_effect
    second_is_done = asyncio.Event()

    async def init(*args, **kwargs):
        # The first run holds its claim until the second one has given up.
        await asyncio.wait_for(second_is_done.wait(), 20)
        kwargs.pop("thumbnail", None)
        return await start(*args)

    mocks["initialize_video_upload"] = AsyncMock(side_effect=init)

    async def run():
        result = await _publish(pg, publishing._publish_linkedin_video, li.CREDS, "linkedin", "video")
        second_is_done.set()
        return result

    with _platform("linkedin", mocks):
        results = await asyncio.gather(run(), run())
    assert sorted(results) == sorted(["success", publishing.PUBLISH_IN_PROGRESS_RESULT])
    mocks["initialize_video_upload"].assert_awaited_once()
    mocks["create_video_post"].assert_awaited_once()
    assert (await pg.leg()).status.value == "published"


# ---------------------------------------------------------------------------
# Choosing a cover while somebody else works on the post
# ---------------------------------------------------------------------------

async def _choose(pg, pool, *, meanwhile=None, **body):  # noqa: F811
    async def load(_url):
        if meanwhile:
            await meanwhile()
        return JPEG

    connections = AsyncMock(return_value=[SimpleNamespace(platform="instagram")])
    request = SetMediaSelectionRequest(items=[{"media_item_id": pool.video}], **body)
    with patch.object(campaign_media, "load_cover", load), \
            patch.object(campaign_media, "get_connections_for_client", connections):
        async with pg.sessions() as s:
            return await campaign_media.set_post_media_selection(pg.campaign_id, "instagram", request, pool.user, s)


async def test_a_new_cover_is_stored(pg, pool):  # noqa: F811
    await _add_leg(pg, pool, cover=False)
    await _choose(pg, pool, cover_media_id=pool.other)
    assert (await pg.leg()).content["cover_media_id"] == pool.other


@pytest.mark.parametrize("meta, status, code", [
    (_claim, "pending", "MEDIA_PUBLISH_IN_PROGRESS"),
    ({}, "published", "MEDIA_LOCKED"),
], ids=["claimed", "published"])
async def test_a_publish_that_starts_while_the_cover_is_read_wins(pg, pool, meta, status, code):  # noqa: F811
    await _add_leg(pg, pool)
    before = (await pg.leg()).content

    async def start():
        await _change(pg, meta=meta(600) if callable(meta) else meta, status=status)

    with pytest.raises(HTTPException) as refused:
        await _choose(pg, pool, meanwhile=start, cover_media_id=pool.other)
    assert refused.value.status_code == 409
    assert refused.value.detail["error"]["code"] == code
    assert (await pg.leg()).content == before


async def test_a_cover_nobody_checked_is_not_stored(pg, pool):  # noqa: F811
    """The post had this cover, so its file was not read; then somebody chose another one."""
    await _add_leg(pg, pool)
    real, reads = campaign_media._check_new_cover_file, []

    async def check(*args):
        reads.append(await real(*args))
        await _change(pg, content={"caption": "Hi", "share_to_feed": True, "cover_media_id": pool.other})
        return reads[0]

    with patch.object(campaign_media, "_check_new_cover_file", check), pytest.raises(HTTPException) as refused:
        await _choose(pg, pool, cover_media_id=pool.cover)
    assert reads == [None]
    assert refused.value.status_code == 409
    assert refused.value.detail["error"]["code"] == "COVER_NOT_CHECKED"
    assert (await pg.leg()).content["cover_media_id"] == pool.other


# ---------------------------------------------------------------------------
# A clip caption that arrives late
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cover", [True, False], ids=["with-cover", "plain"])
@pytest.mark.parametrize("now, written", [
    ({"meta": _claim(86400)}, False),  # made when the tests are collected, so longer than a whole run
    ({"meta": {"publish_attempt": {"step": "s"}}}, False),
    ({"meta": {"publish_continuation": {"run_at": "2100-01-01T00:00:00"}}}, False),
    ({"status": "published"}, False),
    ({"meta": _claim(-5)}, True),
    ({"meta": {}}, True),
], ids=["claimed", "attempt", "continuing", "published", "old-claim", "idle"])
async def test_a_late_caption_leaves_a_post_that_started_alone(pg, pool, now, written, cover):  # noqa: F811
    seed = {"caption": "", "slides": None, "share_to_feed": True}
    if cover:
        seed["cover_media_id"] = pool.cover
    await _add_leg(pg, pool, content=seed)
    real = repo.list_campaign_posts_for_campaign

    async def read_then_changed(session, campaign_id, **kw):
        legs = await real(session, campaign_id, **kw)
        await _change(pg, **now)
        return legs

    with patch("app.services.clipping.clip_copy.list_campaign_posts_for_campaign", read_then_changed):
        async with pg.sessions() as s:
            result = await write_leg_captions(s, pg.campaign_id, {"instagram": "Hello"})
            await s.commit()
    assert result == (["instagram"] if written else [])
    assert (await pg.leg()).content["caption"] == ("Hello" if written else "")
