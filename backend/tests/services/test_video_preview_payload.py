"""Story 29.11: payload facts the Approval Gate video preview needs.

The LinkedIn Video preview shows the media title the publisher will send
(`linkedin_video_title`), so the post-format state carries it as
`video_title`; every other leg carries None.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.db.repositories.models import CampaignPostStatus, PostFormat
from app.routers.campaigns import build_post_format_state
from app.services.post_formats import available_formats
from app.services.pre_publish_validation import leg_video_title


def _leg(platform="linkedin", fmt=PostFormat.video, refs=None):
    return SimpleNamespace(
        platform=platform,
        post_format=fmt,
        status=CampaignPostStatus.pending,
        content={"caption": "Hello", "share_to_feed": True},
        media_refs=refs if refs is not None else [str(uuid.uuid4())],
        meta={},
        created_at=None,
    )


def _item(filename="launch-teaser.mp4"):
    return SimpleNamespace(id=uuid.uuid4(), media_type="video", meta={"status": "ready", "filename": filename})


async def test_linkedin_video_title_is_the_campaign_title():
    campaign = SimpleNamespace(title="  Spring   launch  ")
    with patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=campaign)), patch(
        "app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=[_item()])
    ):
        assert await leg_video_title(AsyncMock(), uuid.uuid4(), _leg()) == "Spring launch"


async def test_linkedin_video_title_falls_back_to_the_file_name_without_extension():
    campaign = SimpleNamespace(title="")
    with patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=campaign)), patch(
        "app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=[_item()])
    ):
        assert await leg_video_title(AsyncMock(), uuid.uuid4(), _leg()) == "launch-teaser"


async def test_video_title_is_none_for_other_legs_and_on_lookup_failure():
    db = AsyncMock()
    assert await leg_video_title(db, uuid.uuid4(), None) is None
    assert await leg_video_title(db, uuid.uuid4(), _leg(platform="x")) is None
    assert await leg_video_title(db, uuid.uuid4(), _leg(fmt=PostFormat.feed)) is None
    with patch("app.db.repositories.campaigns.get_campaign", AsyncMock(side_effect=RuntimeError("down"))):
        assert await leg_video_title(db, uuid.uuid4(), _leg()) is None
    # No title and no file: nothing to show.
    with patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=SimpleNamespace(title=""))):
        assert await leg_video_title(db, uuid.uuid4(), _leg(refs=[])) is None


def test_post_format_state_carries_the_video_title():
    leg = _leg()
    state = build_post_format_state("linkedin", available_formats("linkedin"), leg, video_title="Spring launch")
    assert state.video_title == "Spring launch"
    assert state.model_dump()["video_title"] == "Spring launch"
    other = build_post_format_state("x", available_formats("x"), None)
    assert other.video_title is None


async def test_post_formats_route_carries_the_linkedin_video_title():
    """The GET post-formats route puts the title the publisher sends on the LinkedIn Video leg."""
    from contextlib import ExitStack

    from app.routers.campaigns import get_campaign_post_formats

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), title="Spring launch")
    user_id = uuid.uuid4()
    leg = _leg()
    with ExitStack() as stack:
        for target, value in [
            ("get_campaign", AsyncMock(return_value=campaign)),
            ("get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
            ("get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform="linkedin")])),
            ("list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
            ("get_active_format_generation_job", AsyncMock(return_value=None)),
            ("post_format_file_messages", AsyncMock(return_value=[])),
            ("post_format_file_warnings", AsyncMock(return_value=[])),
            ("selected_item_is_video", AsyncMock(return_value=False)),
        ]:
            stack.enter_context(patch(f"app.routers.campaigns.{target}", value))
        # leg_video_title reads the Campaign through the repository module.
        stack.enter_context(patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=campaign)))
        response = await get_campaign_post_formats(campaign.id, {"user_id": str(user_id)}, AsyncMock())
    (state,) = [p for p in response.posts if p.platform == "linkedin"]
    assert state.video_title == "Spring launch"


async def test_file_name_is_read_only_when_the_campaign_has_no_title():
    lookup = AsyncMock(return_value=[_item()])
    with patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=SimpleNamespace(title="Set"))), patch(
        "app.services.pre_publish_validation.get_media_items_by_ids", lookup
    ):
        assert await leg_video_title(AsyncMock(), uuid.uuid4(), _leg(refs=["not-a-uuid"])) == "Set"
    lookup.assert_not_awaited()
