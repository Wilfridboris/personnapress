"""Batch 8 backend (Stories 34-22, 34-23, 34-24): save and publish.

Covers:
- the Post (feed) over-limit check in ``validate_post``, on the post-format
  state and in the publish gate (same limit and wording basis as the
  publisher's ``over_limit`` result);
- ``permalink``, ``published_at`` and ``publish_error`` on the post-format state;
- re-review (Decision D5): every content route sends an Approved Campaign back
  to Needs review only when something changed, keeping ``scheduled_at``;
- the fire-time hold: a scheduled run dispatches nothing unless the Campaign
  is approved, and the catch-up sweep never publishes a held Campaign;
- late Approve and Reject dropping the held schedule;
- article autosave merging into the latest edit revision.
"""
import json
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories.models import (
    ArticleRevision,
    CampaignPost,
    CampaignPostStatus,
    Job,
    MediaItem,
    PostFormat,
    utcnow,
)
from app.services.platform_limits import HARD_LIMITS

CAMPAIGNS = "app.routers.campaigns"
DEST = "app.routers.campaign_destinations"
MEDIA = "app.routers.campaign_media"


# ── helpers ──────────────────────────────────────────────────────────────────


def _campaign(status="approved", scheduled_at=None, **texts):
    fields = {
        "x_post": None,
        "linkedin_post": None,
        "instagram_caption": None,
        "facebook_post": None,
        "threads_post": None,
        "blog_html": None,
        "image_url": None,
    }
    fields.update(texts)
    return SimpleNamespace(
        id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        status=status,
        scheduled_at=scheduled_at,
        created_at=datetime(2026, 12, 1),
        updated_at=datetime(2026, 12, 1),
        brain_dump="Notes",
        voice_score=None,
        image_regen_count=0,
        excluded_platforms=[],
        rejection_reason=None,
        roadmap_id=None,
        campaign_type="social_only",
        **fields,
    )


def _owner(user_id):
    return SimpleNamespace(user_id=user_id)


def _conn(platform):
    return SimpleNamespace(platform=platform)


def _leg(campaign_id, platform="x", post_format=PostFormat.feed, status=CampaignPostStatus.pending, **extra):
    return CampaignPost(
        id=uuid.uuid4(),
        campaign_id=campaign_id,
        client_id=uuid.uuid4(),
        platform=platform,
        post_format=post_format,
        status=status,
        content=extra.pop("content", {}),
        media_refs=extra.pop("media_refs", []),
        meta=extra.pop("meta", {}),
        created_at=datetime(2026, 12, 1),
        **extra,
    )


def _db():
    db = AsyncMock()
    db.add = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=result)
    return db


def _over(platform, by):
    return "a" * (HARD_LIMITS[platform] + by)


# ── feed over-limit check ────────────────────────────────────────────────────


def _feed(text, has_image=True):
    from app.services.pre_publish_validation import FeedPost

    return FeedPost(text=text, has_image=has_image)


def test_feed_over_limit_message_matches_the_publisher_limit():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("x", "feed", None, feed=_feed(_over("x", 12))) == [
        "Post text is 12 characters over the X limit."
    ]
    assert validate_post("linkedin", "feed", None, feed=_feed(_over("linkedin", 1))) == [
        "Post text is 1 character over the LinkedIn limit."
    ]


def test_feed_within_limit_is_ready_and_unchecked_feed_is_silent():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("x", "feed", None, feed=_feed("a" * HARD_LIMITS["x"])) == []
    # No feed passed at all: not checked.
    assert validate_post("x", "feed", {"text": _over("x", 5)}) == []


def test_feed_with_empty_text_after_the_fallback_needs_text():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("x", "feed", None, feed=_feed("")) == ["Add post text."]
    assert validate_post("threads", "feed", None, feed=_feed("   ")) == ["Add post text."]


def test_instagram_post_without_an_image_needs_one():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("instagram", "feed", None, feed=_feed("Caption", has_image=False)) == [
        "Add an image to post on Instagram."
    ]
    # Only Instagram needs the image for a Post.
    assert validate_post("x", "feed", None, feed=_feed("Text", has_image=False)) == []


def test_feed_post_follows_the_publisher_fallback():
    from app.services.pre_publish_validation import feed_post, feed_post_text

    campaign = _campaign(linkedin_post="From LinkedIn", x_post="From X", image_url="https://cdn/a.png")
    assert feed_post_text(campaign, "instagram") == "From LinkedIn"
    assert feed_post_text(campaign, "facebook_page") == "From LinkedIn"
    assert feed_post_text(campaign, "threads") == "From X"
    assert feed_post(campaign, "instagram").has_image is True
    no_image = feed_post(_campaign(linkedin_post="From LinkedIn"), "instagram")
    assert no_image.text == "From LinkedIn" and no_image.has_image is False
    assert feed_post(_campaign(), "x").text == ""
    assert feed_post(campaign, "wordpress") is None


def test_post_format_state_reports_the_feed_over_limit_message():
    from app.routers.campaigns import build_post_format_state, post_state_context
    from app.services.post_formats import available_formats

    campaign = _campaign(x_post=_over("x", 12))
    state = build_post_format_state(
        "x", available_formats("x"), None, **post_state_context(campaign, "x", {})
    )
    assert state.validation.valid is False
    assert state.validation.messages == ["Post text is 12 characters over the X limit."]
    assert state.campaign_status == "approved"


async def test_publish_gate_blocks_an_over_limit_post_with_no_leg():
    from app.services import pre_publish_validation as ppv

    campaign = _campaign(x_post=_over("x", 12), linkedin_post="Fine.")
    with (
        patch.object(ppv, "list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.resolve_publish_targets", AsyncMock(return_value=["linkedin", "x"])),
    ):
        violations = await ppv.validate_campaign_for_publish(_db(), campaign.id, excluded=frozenset())
    assert violations == [
        {"platform": "x", "post_format": "feed", "messages": ["Post text is 12 characters over the X limit."]}
    ]


async def test_publish_gate_checks_only_the_platforms_this_publish_reaches():
    from app.services import pre_publish_validation as ppv

    campaign = _campaign(x_post=_over("x", 12), linkedin_post="Fine.")
    leg = _leg(campaign.id, "x")
    with (
        patch.object(ppv, "list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        # Not a target (not requested, removed, or already reached).
        patch("app.services.publishing.resolve_publish_targets", AsyncMock(return_value=["linkedin"])),
    ):
        assert await ppv.validate_campaign_for_publish(_db(), campaign.id, excluded=frozenset()) == []
    with (
        patch.object(ppv, "list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.resolve_publish_targets", AsyncMock(return_value=["x"])),
    ):
        violations = await ppv.validate_campaign_for_publish(_db(), campaign.id, excluded=frozenset())
    assert violations[0]["messages"] == ["Post text is 12 characters over the X limit."]


async def test_publish_now_refuses_an_over_limit_post_with_422():
    from app.routers.publishing import publish_campaign_now

    user_id = uuid.uuid4()
    campaign = _campaign(x_post=_over("x", 3))
    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock()),
        patch("app.routers.publishing.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.publishing._refuse_if_nothing_included", AsyncMock()),
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.resolve_publish_targets", AsyncMock(return_value=["x"])),
        patch("app.routers.publishing.create_job", AsyncMock()) as create_job,
    ):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            await publish_campaign_now(
                campaign_id=campaign.id, background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)}, db=_db(), request=None,
            )
    assert exc.value.status_code == 422
    assert "Post text is 3 characters over the X limit." in json.dumps(exc.value.detail)
    create_job.assert_not_awaited()


# ── permalink, published_at, publish_error ───────────────────────────────────


def _state(row, campaign, results=None, platform="x"):
    from app.routers.campaigns import build_post_format_state, post_state_context
    from app.services.post_formats import available_formats, is_platform_included

    return build_post_format_state(
        platform, available_formats(platform), row,
        included=is_platform_included(campaign, platform),
        **post_state_context(campaign, platform, results or {}),
    )


def test_published_leg_carries_permalink_and_published_at():
    campaign = _campaign(status="published", x_post="Hello")
    when = datetime(2026, 6, 18, 9, 2)
    row = _leg(
        campaign.id, "x", status=CampaignPostStatus.published,
        permalink="https://x.com/p/1", published_at=when,
    )
    state = _state(row, campaign, {"x": "success"})
    assert state.permalink == "https://x.com/p/1"
    assert state.published_at == when
    assert state.publish_error is None


def test_publish_error_prefers_the_leg_reason():
    campaign = _campaign(status="partially_published", x_post="Hello")
    row = _leg(
        campaign.id, "linkedin", status=CampaignPostStatus.failed,
        meta={"publish_failure": {"reason": "LinkedIn refused the PDF.", "failed_at": "2026-12-01T09:00:00"}},
    )
    state = _state(row, campaign, {"linkedin": "linkedin returned 500: boom"}, platform="linkedin")
    assert state.publish_error == "LinkedIn refused the PDF."


def test_publish_error_maps_the_job_result_to_plain_copy():
    campaign = _campaign(status="partially_published", x_post=_over("x", 4))
    assert _state(None, campaign, {"x": "over_limit"}).publish_error == (
        "Post text is 4 characters over the X limit. Shorten it, then retry X."
    )
    fixed = _campaign(status="partially_published", x_post="Short now")
    assert _state(None, fixed, {"x": "over_limit"}).publish_error == (
        "The post text was over the X limit. Shorten it, then retry X."
    )
    assert _state(None, fixed, {"x": "x returned 401: token expired"}).publish_error == (
        "X refused the post. Reconnect X, then retry."
    )
    assert _state(None, fixed, {"x": "Unexpected error: boom"}).publish_error == (
        "X did not accept the post. Retry X to try again."
    )
    assert "may already be live" in _state(None, fixed, {"x": "outcome_unknown"}).publish_error
    # Not failed: success, nothing to send, still running.
    for result in ("success", "skipped", "retrying", "processing", "already_publishing", None):
        assert _state(None, fixed, {"x": result} if result else {}).publish_error is None


def test_publish_error_is_none_for_a_removed_platform():
    campaign = _campaign(status="failed", x_post="Hello")
    campaign.excluded_platforms = ["x"]
    assert _state(None, campaign, {"x": "Unexpected error: boom"}).publish_error is None


async def test_last_publish_results_reads_the_job_and_never_raises():
    from app.routers import campaigns as routes

    job = Job(id=uuid.uuid4(), job_type="publish", status="failed", error_details=json.dumps({"x": "over_limit"}))
    with patch.object(routes, "get_publish_job_for_campaign", AsyncMock(return_value=job)):
        assert await routes.last_publish_results(_db(), uuid.uuid4()) == {"x": "over_limit"}
    with patch.object(routes, "get_publish_job_for_campaign", AsyncMock(side_effect=RuntimeError("db"))):
        assert await routes.last_publish_results(_db(), uuid.uuid4()) == {}


# ── re-review helper ─────────────────────────────────────────────────────────


def test_return_to_review_flips_only_an_approved_campaign_and_keeps_the_time():
    from app.services.campaign_review import return_to_review

    when = datetime(2026, 6, 18, 9, 0)
    campaign = _campaign(status="approved", scheduled_at=when)
    db = _db()
    assert return_to_review(db, campaign) is True
    assert campaign.status == "pending_approval"
    assert campaign.scheduled_at == when
    db.add.assert_called_once_with(campaign)
    for status in ("pending_approval", "failed", "partially_published", "published"):
        other = _campaign(status=status)
        assert return_to_review(_db(), other) is False
        assert other.status == status


# ── re-review on every content route ─────────────────────────────────────────


async def _patch_campaign(campaign, **fields):
    from app.routers.campaigns import patch_campaign
    from app.schemas.campaign import CampaignPatch

    user_id = uuid.uuid4()
    db = _db()
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{CAMPAIGNS}.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
    ):
        await patch_campaign(
            campaign_id=campaign.id, body=CampaignPatch(**fields),
            current_user={"user_id": str(user_id)}, db=db,
        )
    return db


async def test_editing_a_scheduled_campaign_needs_review_and_keeps_its_time():
    when = utcnow() + timedelta(days=1)
    campaign = _campaign(status="approved", scheduled_at=when, linkedin_post="Old")
    db = await _patch_campaign(campaign, linkedin_post="New")
    assert campaign.linkedin_post == "New"
    assert campaign.status == "pending_approval"
    assert campaign.scheduled_at == when
    db.commit.assert_awaited_once()


async def test_saving_the_same_text_changes_nothing():
    campaign = _campaign(status="approved", linkedin_post="Same")
    db = await _patch_campaign(campaign, linkedin_post="Same")
    assert campaign.status == "approved"
    db.commit.assert_not_awaited()


async def test_editing_a_campaign_in_review_keeps_its_status():
    campaign = _campaign(status="pending_approval", x_post="Old")
    await _patch_campaign(campaign, x_post="New")
    assert campaign.status == "pending_approval"


async def _set_format(campaign, legs, post_format, updated):
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest

    user_id = uuid.uuid4()
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{CAMPAIGNS}.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch(f"{CAMPAIGNS}.list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
        patch(f"{CAMPAIGNS}.set_post_format", AsyncMock(return_value=updated)),
        patch(f"{CAMPAIGNS}.get_active_format_generation_job", AsyncMock(return_value=None)),
        patch(f"{CAMPAIGNS}.create_job", AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4()))),
        patch(f"{CAMPAIGNS}.post_format_file_messages", AsyncMock(return_value=[])),
        patch(f"{CAMPAIGNS}.post_format_file_warnings", AsyncMock(return_value=[])),
        patch(f"{CAMPAIGNS}.selected_item_is_video", AsyncMock(return_value=False)),
        patch(f"{CAMPAIGNS}.leg_video_title", AsyncMock(return_value=None)),
        patch(f"{CAMPAIGNS}.get_publish_job_for_campaign", AsyncMock(return_value=None)),
    ):
        return await set_campaign_post_format(
            campaign_id=campaign.id, platform="x", body=SetPostFormatRequest(post_format=post_format),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=_db(),
        )


async def test_a_new_format_needs_review_and_the_response_says_so():
    campaign = _campaign(status="approved")
    updated = _leg(campaign.id, "x", PostFormat.poll, content={"question": "Q?", "options": ["a", "b"], "duration_minutes": 60})
    resp = await _set_format(campaign, [], "poll", updated)
    assert campaign.status == "pending_approval"
    assert resp.campaign_status == "pending_approval"


async def test_reselecting_the_current_format_keeps_approval():
    campaign = _campaign(status="approved")
    leg = _leg(campaign.id, "x", PostFormat.feed)
    resp = await _set_format(campaign, [leg], "feed", leg)
    assert campaign.status == "approved"
    assert resp.campaign_status == "approved"


class _DestPatched(ExitStack):
    def __init__(self, campaign, user_id, legs, connections=("x",)):
        super().__init__()
        self.items = [
            patch(f"{DEST}.get_campaign", AsyncMock(return_value=campaign)),
            patch(f"{DEST}.get_client", AsyncMock(return_value=_owner(user_id))),
            patch(f"{DEST}.get_connections_for_client", AsyncMock(return_value=[_conn(p) for p in connections])),
            patch(f"{DEST}.list_campaign_posts_for_campaign", AsyncMock(return_value=list(legs))),
            patch(f"{DEST}.get_active_format_generation_job", AsyncMock(return_value=None)),
            patch(f"{DEST}.get_publish_job_for_campaign", AsyncMock(return_value=None)),
            patch(f"{DEST}.get_scheduled_job", AsyncMock(return_value=None)),
            patch(f"{DEST}.post_format_file_messages", AsyncMock(return_value=[])),
            patch(f"{DEST}.post_format_file_warnings", AsyncMock(return_value=[])),
            patch(f"{DEST}.selected_item_is_video", AsyncMock(return_value=False)),
            patch(f"{DEST}.leg_video_title", AsyncMock(return_value=None)),
            patch(f"{CAMPAIGNS}.get_publish_job_for_campaign", AsyncMock(return_value=None)),
        ]

    def __enter__(self):
        super().__enter__()
        for item in self.items:
            self.enter_context(item)
        return self


async def _put_content(campaign, legs, content):
    from app.routers.campaign_destinations import set_post_content
    from app.schemas.campaign import SetPostContentRequest

    user_id = uuid.uuid4()
    with _DestPatched(campaign, user_id, legs):
        return await set_post_content(
            campaign_id=campaign.id, platform="x", body=SetPostContentRequest(content=content),
            current_user={"user_id": str(user_id)}, db=_db(),
        )


async def test_new_thread_content_needs_review():
    campaign = _campaign(status="approved", scheduled_at=utcnow() + timedelta(hours=3))
    leg = _leg(campaign.id, "x", PostFormat.thread, content={"posts": [{"text": "One"}, {"text": "Two"}]})
    resp = await _put_content(campaign, [leg], {"posts": [{"text": "One"}, {"text": "Two, edited"}]})
    assert campaign.status == "pending_approval"
    assert campaign.scheduled_at is not None
    assert resp.campaign_status == "pending_approval"


async def test_unchanged_thread_content_keeps_approval():
    campaign = _campaign(status="approved")
    content = {"posts": [{"text": "One"}, {"text": "Two"}]}
    leg = _leg(campaign.id, "x", PostFormat.thread, content=dict(content))
    await _put_content(campaign, [leg], content)
    assert campaign.status == "approved"


async def test_adding_or_removing_a_platform_needs_review():
    from app.routers.campaign_destinations import set_platform_inclusion
    from app.schemas.campaign import SetInclusionRequest

    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    with _DestPatched(campaign, user_id, [], connections=("x", "linkedin")):
        resp = await set_platform_inclusion(
            campaign_id=campaign.id, platform="x", body=SetInclusionRequest(included=False),
            current_user={"user_id": str(user_id)}, db=_db(),
        )
    assert campaign.status == "pending_approval"
    assert resp.campaign_status == "pending_approval"
    # Asking for what is already so changes nothing.
    again = _campaign(status="approved")
    with _DestPatched(again, user_id, [], connections=("x", "linkedin")):
        await set_platform_inclusion(
            campaign_id=again.id, platform="x", body=SetInclusionRequest(included=True),
            current_user={"user_id": str(user_id)}, db=_db(),
        )
    assert again.status == "approved"


async def _put_media(campaign, leg, items, items_found, others=()):
    from app.routers.campaign_media import set_post_media_selection
    from app.schemas.campaign import SetMediaSelectionRequest

    user_id = uuid.uuid4()
    with (
        patch(f"{MEDIA}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{MEDIA}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{MEDIA}.get_connections_for_client", AsyncMock(return_value=[_conn("instagram")])),
        patch(f"{MEDIA}.lock_campaign_media", AsyncMock()),
        patch(f"{MEDIA}.list_campaign_posts_for_campaign",
              AsyncMock(return_value=leg if isinstance(leg, list) else [leg, *others])),
        patch(f"{MEDIA}.get_media_items_by_ids", AsyncMock(return_value=items_found)),
        patch(f"{MEDIA}.post_format_file_messages", AsyncMock(return_value=[])),
        patch(f"{MEDIA}.post_format_file_warnings", AsyncMock(return_value=[])),
        patch(f"{MEDIA}.selected_item_is_video", AsyncMock(return_value=False)),
        patch(f"{MEDIA}.leg_video_title", AsyncMock(return_value=None)),
        patch(f"{CAMPAIGNS}.get_publish_job_for_campaign", AsyncMock(return_value=None)),
    ):
        return await set_post_media_selection(
            campaign_id=campaign.id, platform="instagram",
            body=SetMediaSelectionRequest(items=items, caption="Caption"),
            current_user={"user_id": str(user_id)}, db=_db(),
        )


def _image(campaign_id):
    return MediaItem(
        id=uuid.uuid4(), campaign_id=campaign_id, client_id=uuid.uuid4(),
        url="https://cdn.example.com/a.png", media_type="image", position=0,
    )


async def test_a_new_media_order_needs_review_and_the_same_one_does_not():
    campaign = _campaign(status="approved")
    a, b = _image(campaign.id), _image(campaign.id)
    leg = _leg(
        campaign.id, "instagram", PostFormat.carousel,
        media_refs=[str(a.id), str(b.id)],
        content={"caption": "Caption", "slides": [{}, {}]},
    )
    same = [{"media_item_id": str(a.id)}, {"media_item_id": str(b.id)}]
    await _put_media(campaign, leg, same, [a, b])
    assert campaign.status == "approved"

    swapped = [{"media_item_id": str(b.id)}, {"media_item_id": str(a.id)}]
    resp = await _put_media(campaign, leg, swapped, [a, b])
    assert campaign.status == "pending_approval"
    assert resp.campaign_status == "pending_approval"


async def _patch_alt(campaign, item, legs, alt):
    from app.routers.campaign_media import patch_campaign_media_item
    from app.schemas.campaign import MediaItemAltPatch

    user_id = uuid.uuid4()
    with (
        patch(f"{MEDIA}.lock_campaign_media", AsyncMock()),
        patch(f"{MEDIA}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{MEDIA}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{MEDIA}.get_media_item", AsyncMock(return_value=item)),
        patch(f"{MEDIA}.list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
    ):
        return await patch_campaign_media_item(
            campaign_id=campaign.id, media_item_id=item.id, body=MediaItemAltPatch(alt=alt),
            current_user={"user_id": str(user_id)}, db=_db(),
        )


async def test_alt_text_of_an_image_a_post_uses_needs_review():
    campaign = _campaign(status="approved")
    item = _image(campaign.id)
    leg = _leg(campaign.id, "instagram", PostFormat.carousel, media_refs=[str(item.id)])
    resp = await _patch_alt(campaign, item, [leg], "A red bicycle")
    assert campaign.status == "pending_approval"
    assert resp.campaign_status == "pending_approval"


async def test_alt_text_of_a_tray_only_image_keeps_approval():
    campaign = _campaign(status="approved")
    item = _image(campaign.id)
    resp = await _patch_alt(campaign, item, [], "A red bicycle")
    assert campaign.status == "approved"
    assert resp.campaign_status == "approved"


async def _redraft_document(campaign, leg, lock_leg=None):
    from app.routers.campaigns import regenerate_campaign_document

    user_id = uuid.uuid4()
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{CAMPAIGNS}.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch(f"{CAMPAIGNS}.lock_document_leg", lock_leg or AsyncMock(return_value=leg)),
        patch(f"{CAMPAIGNS}.get_publish_job_for_campaign", AsyncMock(return_value=None)),
        patch(f"{CAMPAIGNS}._ensure_format_job", AsyncMock(return_value=uuid.uuid4())),
        patch(f"{CAMPAIGNS}.post_format_file_messages", AsyncMock(return_value=[])),
        patch(f"{CAMPAIGNS}.post_format_file_warnings", AsyncMock(return_value=[])),
        patch(f"{CAMPAIGNS}.selected_item_is_video", AsyncMock(return_value=False)),
        patch(f"{CAMPAIGNS}.leg_video_title", AsyncMock(return_value=None)),
    ):
        return await regenerate_campaign_document(
            campaign_id=campaign.id, platform="linkedin", background_tasks=MagicMock(), body=None,
            current_user={"user_id": str(user_id)}, db=_db(),
        )


async def test_document_regenerate_needs_review():
    campaign = _campaign(status="approved")
    leg = _leg(campaign.id, "linkedin", PostFormat.document, content={})
    resp = await _redraft_document(campaign, leg)
    assert campaign.status == "pending_approval"
    assert resp.campaign_status == "pending_approval"


# ── fire-time hold ───────────────────────────────────────────────────────────


def _scheduled_job(campaign_id, when):
    job = Job(job_type="scheduled_publish", status="scheduled", campaign_id=campaign_id)
    job.id = uuid.uuid4()
    job.scheduled_at = when
    return job


def _worker_db(job_row):
    db = AsyncMock()
    db.add = MagicMock()
    first = MagicMock()
    first.scalar_one_or_none.return_value = job_row
    others = MagicMock()
    others.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(side_effect=[first, others])
    return db


async def _run_scheduled(campaign, job):
    from contextlib import asynccontextmanager

    from app.workers import publish as worker

    db = _worker_db(job)

    @asynccontextmanager
    async def _session():
        yield db

    dispatch = AsyncMock(return_value={"linkedin": "success"})
    with (
        patch.object(worker, "get_session_context", _session),
        patch.object(worker, "get_campaign", AsyncMock(return_value=campaign)),
        patch.object(worker, "dispatch_publish", dispatch),
        patch.object(worker, "update_job", AsyncMock()) as update_job,
        patch.object(worker, "_remember_targets", AsyncMock()),
        patch.object(worker, "finalize_publish_results", AsyncMock()) as finalize,
    ):
        await worker.run_publish(job.id, campaign.id, [])
    return dispatch, update_job, finalize, db


async def test_held_campaign_publishes_nothing_at_its_time():
    when = utcnow() - timedelta(seconds=5)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    dispatch, update_job, finalize, _db_ = await _run_scheduled(campaign, job)
    dispatch.assert_not_awaited()
    update_job.assert_not_awaited()
    finalize.assert_not_awaited()
    assert job.status == "scheduled"
    assert campaign.status == "pending_approval"
    assert campaign.scheduled_at == when


async def test_reapproved_before_the_time_publishes_as_scheduled():
    when = utcnow() - timedelta(seconds=1)
    campaign = _campaign(status="approved", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    dispatch, _update_job, finalize, _db_ = await _run_scheduled(campaign, job)
    dispatch.assert_awaited_once()
    finalize.assert_awaited_once()


async def test_held_run_puts_the_time_back_when_the_sweep_cleared_it():
    when = utcnow() - timedelta(minutes=10)
    # The catch-up sweep claimed it while approved (clearing the time), then
    # an edit sent it back to review before the run started.
    campaign = _campaign(status="pending_approval", scheduled_at=None)
    job = _scheduled_job(campaign.id, when)
    dispatch, _update_job, _finalize, db = await _run_scheduled(campaign, job)
    dispatch.assert_not_awaited()
    assert campaign.scheduled_at == when
    db.commit.assert_awaited()


async def test_publish_now_of_an_approved_campaign_starts():
    """A publish-now job is ``pending``: it is never held, it starts while the Campaign is approved."""
    from app.workers import publish as worker

    campaign = _campaign(status="approved")
    job = Job(job_type="publish", status="pending", campaign_id=campaign.id)
    job.id = uuid.uuid4()
    with patch.object(worker, "get_campaign", AsyncMock(return_value=campaign)):
        assert await worker._start_allowed(_worker_db(job), job.id, campaign.id) is True
    assert job.status == "pending"


@pytest.mark.parametrize("read", ["pending_approval", "rejected", None, "error"])
async def test_publish_now_after_an_edit_sends_nothing(read):
    """The Campaign changed between the click and the run: the job fails with a plain reason."""
    from app.workers import publish as worker

    campaign = _campaign(status=read) if read not in (None, "error") else None
    job = Job(job_type="publish", status="pending", campaign_id=uuid.uuid4())
    job.id = uuid.uuid4()
    get = AsyncMock(side_effect=RuntimeError("db")) if read == "error" else AsyncMock(return_value=campaign)
    db = _worker_db(job)
    with patch.object(worker, "get_campaign", get):
        assert await worker._start_allowed(db, job.id, job.campaign_id) is False
    assert job.status == "failed"
    assert json.loads(job.error_details) == {
        "general": "This Campaign changed after approval. Approve it again, then publish."
    }
    db.commit.assert_awaited()


async def test_run_publish_after_an_edit_dispatches_nothing():
    campaign = _campaign(status="pending_approval")
    job = Job(job_type="publish", status="pending", campaign_id=campaign.id)
    job.id = uuid.uuid4()
    dispatch, update_job, finalize, _db_ = await _run_scheduled(campaign, job)
    dispatch.assert_not_awaited()
    update_job.assert_not_awaited()
    assert job.status == "failed"


async def test_rejected_campaign_cancels_its_scheduled_run():
    when = utcnow() - timedelta(seconds=5)
    campaign = _campaign(status="rejected", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    dispatch, _update_job, _finalize, db = await _run_scheduled(campaign, job)
    dispatch.assert_not_awaited()
    db.delete.assert_awaited_once_with(job)
    assert campaign.scheduled_at is None


@pytest.mark.parametrize("status", ["published", "failed", "partially_published"])
async def test_other_statuses_run_as_before(status):
    """Only Needs review holds and only Rejected cancels; the rest run as before this batch."""
    from app.workers import publish as worker

    campaign = _campaign(status=status)
    job = _scheduled_job(campaign.id, utcnow())
    with patch.object(worker, "get_campaign", AsyncMock(return_value=campaign)):
        assert await worker._hold_for_review(_db(), job, campaign.id) is False


@pytest.mark.parametrize("failure", ["read_error", "missing_row"])
async def test_hold_fails_closed(failure):
    from app.workers import publish as worker

    job = _scheduled_job(uuid.uuid4(), utcnow())
    get = AsyncMock(side_effect=RuntimeError("db")) if failure == "read_error" else AsyncMock(return_value=None)
    db = _db()
    with patch.object(worker, "get_campaign", get):
        assert await worker._hold_for_review(db, job, job.campaign_id) is True
    assert job.status == "scheduled"
    db.delete.assert_not_awaited()
    db.rollback.assert_awaited()


async def test_catchup_sweep_never_publishes_a_held_campaign():
    """The sweep only claims approved Campaigns, and a run it starts still holds."""
    from contextlib import asynccontextmanager

    from sqlalchemy.dialects import postgresql

    from app.db.repositories.campaigns import get_due_scheduled_campaigns
    from app.workers import publish as worker
    from app.workers.publish_catchup import scheduled_publish_catchup

    session = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)
    await get_due_scheduled_campaigns(session, utcnow(), 20)
    compiled = session.execute.await_args.args[0].compile(dialect=postgresql.dialect())
    assert "approved" in compiled.params.values()
    assert any(
        param == "approved" and f"campaigns.status = %({name})s" in str(compiled)
        for name, param in compiled.params.items()
    )

    # Defense in depth: the sweep itself runs; the Campaign it claimed was
    # edited back to review before its run started, so the run holds.
    when = utcnow() - timedelta(minutes=10)
    claimed = _campaign(status="approved", scheduled_at=when)
    job = _scheduled_job(claimed.id, when)
    edited = _campaign(status="pending_approval", scheduled_at=None)
    edited.id = claimed.id

    sweep_session = AsyncMock()
    sweep_session.add = MagicMock()

    @asynccontextmanager
    async def _factory():
        yield sweep_session

    run_db = _worker_db(job)

    @asynccontextmanager
    async def _run_session():
        yield run_db

    dispatch = AsyncMock(return_value={"x": "success"})
    scheduler = MagicMock()
    scheduler.get_job.return_value = None
    with (
        patch("app.workers.publish_catchup.async_session_factory", _factory),
        patch("app.workers.publish_catchup.get_due_scheduled_campaigns", AsyncMock(return_value=[claimed])),
        patch("app.workers.publish_catchup.get_scheduled_job", AsyncMock(return_value=job)),
        patch("app.workers.publish_catchup.get_article_by_campaign_id", AsyncMock(return_value=None)),
        patch("app.scheduler.scheduler.scheduler", scheduler),
        patch.object(worker, "get_session_context", _run_session),
        patch.object(worker, "get_campaign", AsyncMock(return_value=edited)),
        patch.object(worker, "dispatch_publish", dispatch),
        patch.object(worker, "update_job", AsyncMock()),
        patch.object(worker, "_remember_targets", AsyncMock()),
    ):
        await scheduled_publish_catchup()
    dispatch.assert_not_awaited()
    assert job.status == "scheduled"
    # The time the sweep cleared is put back from the job.
    assert edited.scheduled_at == when


# ── approve and reject with a held schedule ──────────────────────────────────


def _lock_db(job):
    """A session whose row-lock read finds ``job``."""
    db = _db()
    result = MagicMock()
    result.scalar_one_or_none.return_value = job
    db.execute = AsyncMock(return_value=result)
    return db


async def _approve(campaign, job, running=None):
    from app.routers.campaigns import approve_campaign

    user_id = uuid.uuid4()
    db = _lock_db(job)
    scheduler = MagicMock()
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.services.campaign_review.get_scheduled_job", AsyncMock(return_value=job)),
        patch("app.services.campaign_review.get_publish_job_for_campaign", AsyncMock(return_value=running)),
        patch("app.scheduler.scheduler.scheduler", scheduler),
    ):
        resp = await approve_campaign(campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db)
    return resp, db, scheduler


async def test_late_approve_clears_the_time():
    when = utcnow() - timedelta(minutes=5)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    resp, db, scheduler = await _approve(campaign, job)
    assert resp.status == "approved"
    assert campaign.scheduled_at is None
    db.delete.assert_awaited_once_with(job)
    scheduler.remove_job.assert_called_once_with(str(job.id))


async def test_approve_before_the_time_keeps_the_schedule():
    when = utcnow() + timedelta(hours=2)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    resp, db, scheduler = await _approve(campaign, job)
    assert resp.status == "approved"
    assert campaign.scheduled_at == when
    db.delete.assert_not_awaited()
    scheduler.remove_job.assert_not_called()


async def test_approve_just_after_the_time_clears_it():
    """No catch-up margin: the trigger already fired and held, so any past time is dropped."""
    when = utcnow() - timedelta(seconds=1)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    _resp, db, scheduler = await _approve(campaign, job)
    assert campaign.scheduled_at is None
    db.delete.assert_awaited_once_with(job)
    scheduler.remove_job.assert_called_once_with(str(job.id))


async def test_late_approve_of_a_headless_blog_schedule_clears_it():
    """No job row: the time belongs to a headless Blog schedule (trigger ``headless_{id}``)."""
    when = utcnow() - timedelta(minutes=5)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    _resp, db, scheduler = await _approve(campaign, None)
    assert campaign.status == "approved"
    assert campaign.scheduled_at is None
    db.delete.assert_not_awaited()
    scheduler.remove_job.assert_called_once_with(f"headless_{campaign.id}")


async def test_late_approve_leaves_a_running_publish_alone():
    when = utcnow() - timedelta(minutes=5)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    running = SimpleNamespace(status="in_progress")
    _resp, _db_, scheduler = await _approve(campaign, None, running=running)
    assert campaign.scheduled_at == when
    scheduler.remove_job.assert_not_called()


async def test_drop_schedule_fails_closed_when_the_lock_fails():
    from app.services.campaign_review import drop_schedule

    when = utcnow() + timedelta(hours=1)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    db = _db()
    db.execute = AsyncMock(side_effect=RuntimeError("lock timeout"))
    with (
        patch("app.services.campaign_review.get_scheduled_job", AsyncMock(return_value=job)),
        pytest.raises(RuntimeError),
    ):
        await drop_schedule(db, campaign)
    db.delete.assert_not_awaited()
    assert campaign.scheduled_at == when


async def test_drop_schedule_leaves_a_job_that_started():
    from app.services.campaign_review import drop_schedule

    when = utcnow()
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    started = _scheduled_job(campaign.id, when)
    started.id = job.id
    started.status = "in_progress"
    with patch("app.services.campaign_review.get_scheduled_job", AsyncMock(return_value=job)):
        assert await drop_schedule(_lock_db(started), campaign) is None
    assert campaign.scheduled_at == when


async def _reject(campaign, job):
    from app.routers.campaigns import RejectRequest, reject_campaign

    user_id = uuid.uuid4()
    db = _lock_db(job)
    scheduler = MagicMock()
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.services.campaign_review.get_scheduled_job", AsyncMock(return_value=job)),
        patch("app.services.campaign_review.get_publish_job_for_campaign", AsyncMock(return_value=None)),
        patch("app.scheduler.scheduler.scheduler", scheduler),
    ):
        resp = await reject_campaign(
            campaign_id=campaign.id, body=RejectRequest(reason="No"),
            current_user={"user_id": str(user_id)}, db=db,
        )
    return resp, db, scheduler


async def test_reject_cancels_a_held_schedule():
    when = utcnow() + timedelta(hours=2)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    resp, db, scheduler = await _reject(campaign, job)
    assert resp.status == "rejected"
    assert campaign.scheduled_at is None
    db.delete.assert_awaited_once_with(job)
    scheduler.remove_job.assert_called_once_with(str(job.id))


async def test_reject_cancels_a_headless_blog_schedule():
    when = utcnow() + timedelta(hours=2)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    resp, _db_, scheduler = await _reject(campaign, None)
    assert resp.status == "rejected"
    assert campaign.scheduled_at is None
    scheduler.remove_job.assert_called_once_with(f"headless_{campaign.id}")


async def test_unschedule_keeps_a_held_campaign_in_review():
    from app.routers.publishing import cancel_scheduled_publish

    user_id = uuid.uuid4()
    when = utcnow() + timedelta(hours=2)
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    job = _scheduled_job(campaign.id, when)
    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.publishing.get_scheduled_job", AsyncMock(return_value=job)),
        patch("app.routers.publishing._locked_job", AsyncMock(return_value=job)),
        patch("app.routers.publishing.update_campaign_scheduled_at", AsyncMock()),
        patch("app.routers.publishing.scheduler", MagicMock()),
    ):
        resp = await cancel_scheduled_publish(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=_db(),
        )
    assert resp["status"] == "pending_approval"


# ── article autosave revisions ───────────────────────────────────────────────


def _article():
    from app.db.repositories.models import Article

    return Article(
        id=uuid.uuid4(), client_id=uuid.uuid4(), slug="a", title="T", html="<p>Old</p>",
    )


def _revision_db(latest):
    db = AsyncMock()
    db.add = MagicMock()
    latest_result = MagicMock()
    latest_result.scalars.return_value.first.return_value = latest
    max_result = MagicMock()
    max_result.scalar_one_or_none.return_value = latest.revision_number if latest else 0
    db.execute = AsyncMock(side_effect=[latest_result, max_result])
    return db


def _revision(article, source="edit", age=timedelta(minutes=2), number=3):
    return ArticleRevision(
        id=uuid.uuid4(), article_id=article.id, revision_number=number, title=article.title,
        html=article.html, source=source, created_at=utcnow() - age,
    )


async def test_a_save_within_ten_minutes_updates_the_latest_edit_revision():
    from app.db.repositories.articles import update_article_content

    article = _article()
    latest = _revision(article)
    db = _revision_db(latest)
    await update_article_content(
        db, article, {"html": "<p>New</p>"}, source="edit", merge_window=timedelta(minutes=10)
    )
    assert latest.html == "<p>New</p>"
    assert latest.revision_number == 3
    added = [c.args[0] for c in db.add.call_args_list]
    assert not any(isinstance(obj, ArticleRevision) and obj is not latest for obj in added)


@pytest.mark.parametrize("latest_kwargs", [
    {"age": timedelta(minutes=11)},
    {"source": "initial"},
    {"source": "restore"},
])
async def test_an_older_or_other_revision_gets_a_new_revision(latest_kwargs):
    from app.db.repositories.articles import update_article_content

    article = _article()
    latest = _revision(article, **latest_kwargs)
    db = _revision_db(latest)
    await update_article_content(
        db, article, {"html": "<p>New</p>"}, source="edit", merge_window=timedelta(minutes=10)
    )
    assert latest.html == "<p>Old</p>"
    new = [c.args[0] for c in db.add.call_args_list if isinstance(c.args[0], ArticleRevision)]
    assert len(new) == 1 and new[0].revision_number == 4 and new[0].html == "<p>New</p>"


async def test_article_patch_merges_within_ten_minutes():
    from app.routers import articles as routes

    assert routes.REVISION_MERGE_WINDOW == timedelta(minutes=10)
    article = _article()
    update = AsyncMock(return_value=article)
    with (
        patch.object(routes, "_get_owned_article", AsyncMock(return_value=article)),
        patch.object(routes, "update_article_content", update),
    ):
        from app.schemas.article import ArticlePatch

        await routes.patch_article_endpoint(
            article_id=article.id, body=ArticlePatch(title="New title"),
            current_user={"user_id": str(uuid.uuid4())}, db=_db(),
        )
    assert update.await_args.kwargs["merge_window"] == timedelta(minutes=10)


# ── Campaign PATCH on Failed and Partly published Campaigns ──────────────────


async def _patch_campaign_with_legs(campaign, legs, **fields):
    from app.routers.campaigns import patch_campaign
    from app.schemas.campaign import CampaignPatch

    user_id = uuid.uuid4()
    db = _db()
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{CAMPAIGNS}.list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
    ):
        await patch_campaign(
            campaign_id=campaign.id, body=CampaignPatch(**fields),
            current_user={"user_id": str(user_id)}, db=db,
        )
    return db


@pytest.mark.parametrize("status", ["failed", "partially_published"])
async def test_text_autosaves_on_failed_and_partly_published_campaigns(status):
    campaign = _campaign(status=status, linkedin_post="Old")
    x_published = _leg(campaign.id, "x", status=CampaignPostStatus.published)
    db = await _patch_campaign_with_legs(campaign, [x_published], linkedin_post="New")
    assert campaign.linkedin_post == "New"
    assert campaign.status == status
    db.commit.assert_awaited_once()


async def test_text_of_a_published_post_cannot_change():
    from fastapi import HTTPException

    campaign = _campaign(status="partially_published", x_post="Live text")
    published = _leg(campaign.id, "x", status=CampaignPostStatus.published)
    with pytest.raises(HTTPException) as exc:
        await _patch_campaign_with_legs(campaign, [published], x_post="Changed")
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "POST_PUBLISHED"
    assert exc.value.detail["error"]["message"] == "The X post is published, so its text cannot change."
    assert campaign.x_post == "Live text"


async def test_saving_the_same_text_of_a_published_post_is_a_no_op():
    campaign = _campaign(status="partially_published", x_post="Live text")
    published = _leg(campaign.id, "x", status=CampaignPostStatus.published)
    db = await _patch_campaign_with_legs(campaign, [published], x_post="Live text")
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("status", ["published", "rejected"])
async def test_text_cannot_change_on_published_or_rejected_campaigns(status):
    from fastapi import HTTPException

    campaign = _campaign(status=status, x_post="Old")
    with pytest.raises(HTTPException) as exc:
        await _patch_campaign_with_legs(campaign, [], x_post="New")
    assert exc.value.status_code == 400


async def test_text_edit_still_waits_for_a_publish_in_flight():
    from fastapi import HTTPException

    campaign = _campaign(status="failed", x_post="Old")
    in_flight = _leg(
        campaign.id, "x", PostFormat.video,
        meta={"publish_progress": {"phase": "uploading"}},
    )
    with (
        patch(f"{CAMPAIGNS}.refuse_if_leg_in_flight", side_effect=HTTPException(status_code=409, detail="busy")) as guard,
        pytest.raises(HTTPException) as exc,
    ):
        await _patch_campaign_with_legs(campaign, [in_flight], x_post="New")
    assert exc.value.status_code == 409
    guard.assert_called()


# ── review round: more fixes ─────────────────────────────────────────────────


async def _delete_tray_image(campaign, item, legs):
    from app.routers.campaign_media import delete_campaign_media_item

    user_id = uuid.uuid4()
    with (
        patch(f"{MEDIA}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{MEDIA}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{MEDIA}.lock_campaign_media", AsyncMock()),
        patch(f"{MEDIA}.get_media_item", AsyncMock(return_value=item)),
        patch(f"{MEDIA}.list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
        patch(f"{MEDIA}.strip_media_ref_from_posts", AsyncMock()),
        patch(f"{MEDIA}.delete_media_item", AsyncMock()),
    ):
        await delete_campaign_media_item(
            campaign_id=campaign.id, media_item_id=item.id, current_user={"user_id": str(user_id)}, db=_db(),
        )


async def test_deleting_a_tray_image_a_post_uses_needs_review():
    campaign = _campaign(status="approved")
    item = _image(campaign.id)
    leg = _leg(campaign.id, "instagram", PostFormat.carousel, media_refs=[str(item.id)])
    await _delete_tray_image(campaign, item, [leg])
    assert campaign.status == "pending_approval"


async def test_deleting_an_unused_tray_image_keeps_approval():
    campaign = _campaign(status="approved")
    item = _image(campaign.id)
    other = _leg(campaign.id, "instagram", PostFormat.carousel, media_refs=[str(uuid.uuid4())])
    await _delete_tray_image(campaign, item, [other])
    assert campaign.status == "approved"


def test_publish_result_message_covers_rate_limits_interruptions_and_github():
    from app.services.publish_results import publish_result_message

    assert publish_result_message("linkedin", "linkedin returned 429: slow down") == (
        "LinkedIn is limiting posts right now. Wait a few minutes, then retry LinkedIn."
    )
    assert publish_result_message("instagram", "interrupted") == (
        "Publishing to Instagram stopped part way. Retry Instagram to send the rest."
    )
    message = publish_result_message("github_pages", "low_confidence")
    assert "content folder" in message and "low_confidence" not in message
    assert publish_result_message("x", "Instagram refused the video.") == "Instagram refused the video."


def test_job_failure_message_is_plain():
    from app.services.publish_results import job_failure_message

    assert job_failure_message({"general": "Another publish of this campaign was running, so this one was not sent."}) == (
        "Another publish of this campaign was running, so this one was not sent."
    )
    raw = "Publishing stopped because of an unexpected error. Try publishing again."
    assert job_failure_message({"general": "KeyError: 'token'"}) == raw
    assert job_failure_message({"error": "campaign 1234 not found"}) == raw
    assert job_failure_message({"x": "success"}) is None
    assert job_failure_message(None) is None


def test_campaign_detail_carries_the_job_failure_reason():
    from app.routers.campaigns import _job_failure_reason
    from app.schemas.campaign import CampaignDetailResponse

    assert "publish_failure_reason" in CampaignDetailResponse.model_fields
    job = SimpleNamespace(error_details=json.dumps({"general": "This Campaign changed after approval. Approve it again, then publish."}))
    assert _job_failure_reason(job) == "This Campaign changed after approval. Approve it again, then publish."
    assert _job_failure_reason(SimpleNamespace(error_details="not json")) is None
    assert _job_failure_reason(None) is None


def test_a_changed_post_shows_no_stale_publish_error():
    """A leg that is not failed (a new format, a retry under way) has no error, whatever the old job said."""
    campaign = _campaign(status="partially_published", x_post="Hello")
    pending = _leg(campaign.id, "x", PostFormat.poll)
    assert _state(pending, campaign, {"x": "x returned 500: boom"}).publish_error is None
    failed = _leg(campaign.id, "x", status=CampaignPostStatus.failed)
    assert _state(failed, campaign, {"x": "x returned 500: boom"}).publish_error == (
        "X did not accept the post. Retry X to try again."
    )


async def test_revision_with_no_created_at_is_not_merged():
    from app.db.repositories.articles import update_article_content

    article = _article()
    latest = _revision(article)
    latest.created_at = None
    db = _revision_db(latest)
    await update_article_content(
        db, article, {"html": "<p>New</p>"}, source="edit", merge_window=timedelta(minutes=10)
    )
    assert latest.html == "<p>Old</p>"
    new = [c.args[0] for c in db.add.call_args_list if isinstance(c.args[0], ArticleRevision)]
    assert len(new) == 1 and new[0].revision_number == 4


async def _run_headless(campaign, article):
    from contextlib import asynccontextmanager

    from app.workers import publish as worker

    db = _db()

    @asynccontextmanager
    async def _session():
        yield db

    get = campaign if callable(campaign) else AsyncMock(return_value=campaign)
    with (
        patch.object(worker, "get_session_context", _session),
        patch.object(worker, "get_campaign", get),
        patch.object(worker, "get_article_by_campaign_id", AsyncMock(return_value=article)),
    ):
        await worker.run_publish_headless(str(uuid.uuid4()))
    return db


def _hidden_article():
    from app.db.repositories.models import Article, ArticleStatus

    return Article(id=uuid.uuid4(), client_id=uuid.uuid4(), slug="a", title="T", html="<p>x</p>", status=ArticleStatus.hidden)


async def test_headless_blog_is_held_while_the_campaign_needs_review():
    from app.db.repositories.models import ArticleStatus

    when = utcnow()
    campaign = _campaign(status="pending_approval", scheduled_at=when)
    article = _hidden_article()
    await _run_headless(campaign, article)
    assert article.status == ArticleStatus.hidden
    assert campaign.scheduled_at == when


@pytest.mark.parametrize("failure", ["read_error", "missing_row"])
async def test_headless_blog_hold_fails_closed(failure):
    from app.db.repositories.models import ArticleStatus

    article = _hidden_article()
    get = AsyncMock(side_effect=RuntimeError("db")) if failure == "read_error" else AsyncMock(return_value=None)
    await _run_headless(get, article)
    assert article.status == ArticleStatus.hidden


async def test_headless_blog_of_a_rejected_campaign_is_cancelled():
    from app.db.repositories.models import ArticleStatus

    campaign = _campaign(status="rejected", scheduled_at=utcnow())
    article = _hidden_article()
    db = await _run_headless(campaign, article)
    assert article.status == ArticleStatus.hidden
    assert campaign.scheduled_at is None
    db.commit.assert_awaited()


async def test_headless_blog_of_an_approved_campaign_publishes():
    from app.db.repositories.models import ArticleStatus

    campaign = _campaign(status="approved", scheduled_at=utcnow())
    article = _hidden_article()
    await _run_headless(campaign, article)
    assert article.status == ArticleStatus.published


async def _patch_image(campaign, **fields):
    from app.routers.campaigns import CampaignImagePatch, patch_campaign_image

    user_id = uuid.uuid4()
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{CAMPAIGNS}.ensure_media_item_for_url", AsyncMock()),
    ):
        return await patch_campaign_image(
            campaign_id=campaign.id, body=CampaignImagePatch(**fields),
            current_user={"user_id": str(user_id)}, db=_db(),
        )


async def test_a_new_featured_image_needs_review():
    campaign = _campaign(status="approved", image_url="https://cdn/a.png")
    campaign.image_alt = "Old"
    resp = await _patch_image(campaign, image_alt="New")
    assert campaign.status == "pending_approval"
    assert resp.campaign_status == "pending_approval"


async def test_the_same_featured_image_keeps_approval():
    campaign = _campaign(status="approved", image_url="https://cdn/a.png")
    campaign.image_alt = "Alt"
    resp = await _patch_image(campaign, image_alt="Alt")
    assert campaign.status == "approved"
    assert resp.campaign_status == "approved"


async def test_a_regenerated_featured_image_needs_review():
    from app.routers.campaigns import regenerate_campaign_image

    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    db = _db()
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{CAMPAIGNS}.check_trial_not_expired", AsyncMock()),
        patch(f"{CAMPAIGNS}.image_service.regenerate_image", AsyncMock(return_value=("https://cdn/n.png", "Alt", 1))),
    ):
        resp = await regenerate_campaign_image(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )
    assert campaign.status == "pending_approval"
    assert resp.campaign_status == "pending_approval"
    db.commit.assert_awaited()


def _jobs_db(jobs):
    db = _db()
    result = MagicMock()
    result.scalars.return_value.all.return_value = list(jobs)
    db.execute = AsyncMock(return_value=result)
    return db


async def _patch_blog(campaign, legs, jobs, **fields):
    from app.routers.campaigns import patch_campaign
    from app.schemas.campaign import CampaignPatch

    user_id = uuid.uuid4()
    db = _jobs_db(jobs)
    with (
        patch(f"{CAMPAIGNS}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{CAMPAIGNS}.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(f"{CAMPAIGNS}.list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
        patch(f"{CAMPAIGNS}.nh3.clean", side_effect=lambda html, **_: html),
    ):
        await patch_campaign(
            campaign_id=campaign.id, body=CampaignPatch(**fields),
            current_user={"user_id": str(user_id)}, db=db,
        )
    return db


@pytest.mark.parametrize("published_by", ["leg", "publish_job", "github_job"])
async def test_blog_cannot_change_once_published_on_a_blog_destination(published_by):
    from fastapi import HTTPException

    campaign = _campaign(status="partially_published", blog_html="<h1>Title</h1><p>Old</p>")
    legs, jobs = [], []
    if published_by == "leg":
        legs = [_leg(campaign.id, "wordpress", status=CampaignPostStatus.published)]
        platform = "WordPress"
    elif published_by == "publish_job":
        jobs = [Job(job_type="publish", status="failed", campaign_id=campaign.id,
                    error_details=json.dumps({"webflow": "success", "x": "x returned 500: boom"}))]
        platform = "Webflow"
    else:
        jobs = [Job(job_type="github_publish", status="complete", campaign_id=campaign.id,
                    error_details=json.dumps({"pr_url": "https://github.com/a/b/pull/1"}))]
        platform = "GitHub Pages"
    with pytest.raises(HTTPException) as exc:
        await _patch_blog(campaign, legs, jobs, blog_html="<h1>Title</h1><p>New</p>")
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "POST_PUBLISHED"
    assert platform in exc.value.detail["error"]["message"]
    assert campaign.blog_html == "<h1>Title</h1><p>Old</p>"


async def test_blog_title_cannot_change_once_published():
    from fastapi import HTTPException

    campaign = _campaign(status="partially_published", blog_html="<h1>Title</h1><p>Body</p>")
    legs = [_leg(campaign.id, "webflow", status=CampaignPostStatus.published)]
    with pytest.raises(HTTPException) as exc:
        await _patch_blog(campaign, legs, [], blog_title="New title")
    assert exc.value.status_code == 409


async def test_blog_changes_while_no_blog_destination_is_published():
    campaign = _campaign(status="partially_published", blog_html="<h1>Title</h1><p>Old</p>")
    jobs = [Job(job_type="publish", status="failed", campaign_id=campaign.id,
                error_details=json.dumps({"wordpress": "wordpress returned 500: boom", "x": "success"}))]
    db = await _patch_blog(campaign, [], jobs, blog_html="<h1>Title</h1><p>New</p>")
    assert campaign.blog_html == "<h1>Title</h1><p>New</p>"
    db.commit.assert_awaited_once()


# ── a video replaced or deleted (Story 35-1) ─────────────────────────────────


def _video(campaign_id, status="ready", **meta):
    return MediaItem(
        id=uuid.uuid4(), campaign_id=campaign_id, client_id=uuid.uuid4(), url="https://s/v.mp4", media_type="video",
        meta={"status": status, "storage_path": f"{campaign_id}/old.mp4", **meta},
    )


def _video_db(campaign, fresh_status=None):
    """Records the order of the row locks and the status each commit carries."""
    db = _db()
    db.commits, db.locks = [], []

    async def refresh(obj, attribute_names=None, with_for_update=None):
        if obj is campaign:
            assert attribute_names == ["status"] and with_for_update
            db.locks.append("campaign")
            campaign.status = fresh_status or campaign.status

    async def commit():
        db.commits.append(campaign.status)

    db.refresh = AsyncMock(side_effect=refresh)
    db.commit = AsyncMock(side_effect=commit)
    return db


def _video_patches(legs, items=()):
    from app.services import video_assets

    by_id = {i.id: i for i in items}

    async def list_legs(db, _campaign_id, for_update=False):
        db.locks.append("posts" if for_update else "posts read without a lock")
        return legs

    stack = ExitStack()
    stack.enter_context(patch.object(video_assets, "lock_campaign_media", AsyncMock()))
    stack.enter_context(patch.object(video_assets, "delete_video_object", AsyncMock()))
    stack.enter_context(patch.object(
        video_assets, "get_video_item", AsyncMock(side_effect=lambda _db, _cid, item_id: by_id.get(item_id))
    ))
    stack.enter_context(patch.object(
        video_assets, "verify_stored_video", AsyncMock(return_value={"status": "ready"})
    ))
    stack.enter_context(patch("app.db.repositories.campaign_posts.list_campaign_posts_for_campaign", list_legs))
    return stack


def _pending_video(campaign, **meta):
    new = _video(
        campaign.id, status="pending", expires_at=(datetime.now().astimezone() + timedelta(hours=1)).isoformat(), **meta,
    )
    new.meta["storage_path"] = f"{campaign.id}/{new.id}.mp4"
    return new


async def _replace_video(campaign, legs, old, fresh_status=None):
    from app.services import video_assets

    new = _pending_video(campaign, replaces_id=str(old.id))
    db = _video_db(campaign, fresh_status)
    with _video_patches(legs, [old, new]):
        await video_assets.confirm_video_upload(db, campaign, new)
    return new, db


async def test_replacing_the_video_of_an_approved_campaign_holds_its_scheduled_run():
    when = utcnow() + timedelta(days=1)
    campaign = _campaign(status="approved", scheduled_at=when)
    old = _video(campaign.id)
    leg = _leg(campaign.id, "instagram", PostFormat.reel, media_refs=[str(old.id)])
    new, db = await _replace_video(campaign, [leg], old)
    assert leg.media_refs == [str(new.id)]
    assert campaign.status == "pending_approval" and campaign.scheduled_at == when
    assert db.commits == ["pending_approval"]  # the same commit as the edit
    assert db.locks == ["campaign", "posts"]

    job = _scheduled_job(campaign.id, when)
    dispatch, _update, _finalize, _worker = await _run_scheduled(campaign, job)
    dispatch.assert_not_awaited()
    assert job.status == "scheduled"


async def test_replacing_a_video_reads_the_status_again_after_the_slow_check():
    # Loaded as Needs review, approved while the file was being verified.
    campaign = _campaign(status="pending_approval")
    old = _video(campaign.id)
    leg = _leg(campaign.id, "instagram", PostFormat.reel, media_refs=[str(old.id)])
    await _replace_video(campaign, [leg], old, fresh_status="approved")
    assert campaign.status == "pending_approval"


@pytest.mark.parametrize("fresh", ["published", "rejected"])
async def test_a_replacement_checked_after_the_campaign_closed_is_dropped(fresh):
    from app.services import video_assets

    campaign = _campaign(status="approved")
    old = _video(campaign.id)
    leg = _leg(campaign.id, "instagram", PostFormat.reel, media_refs=[str(old.id)])
    new = _pending_video(campaign, replaces_id=str(old.id))
    db = _video_db(campaign, fresh)
    with _video_patches([leg], [old, new]):
        with pytest.raises(video_assets.VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(db, campaign, new)
        video_assets.delete_video_object.assert_awaited_once_with(new.meta["storage_path"])
    assert (exc.value.code, exc.value.status) == ("CAMPAIGN_NOT_EDITABLE", 409)
    assert campaign.status == fresh and leg.media_refs == [str(old.id)]
    # A tombstone, as for any refused upload: it still knows when its link expires.
    assert video_assets.is_tombstone(new) and new.meta["expires_at"]
    db.delete.assert_not_awaited()


async def test_replacing_a_video_no_open_post_uses_keeps_approval():
    campaign = _campaign(status="approved")
    old = _video(campaign.id)
    unused = _leg(campaign.id, "x", PostFormat.video, media_refs=[str(uuid.uuid4())])
    published = _leg(campaign.id, "instagram", PostFormat.reel, status=CampaignPostStatus.published,
                     media_refs=[str(old.id)])
    _new, db = await _replace_video(campaign, [unused, published], old)
    assert campaign.status == "approved" and db.commits == ["approved"]


@pytest.mark.parametrize("used,expected", [(True, "pending_approval"), (False, "approved")])
async def test_deleting_a_video_needs_review_only_when_a_post_used_it(used, expected):
    from app.services import video_assets

    when = utcnow() + timedelta(days=1)
    campaign = _campaign(status="approved", scheduled_at=when)
    item = _video(campaign.id)
    leg = _leg(campaign.id, "instagram", PostFormat.reel, media_refs=[str(item.id if used else uuid.uuid4())])
    db = _video_db(campaign)
    with _video_patches([leg]):
        # The repository's own strip, over the same legs.
        await video_assets.delete_video_asset(db, campaign, item)
    assert campaign.status == expected and campaign.scheduled_at == when
    assert db.commits == [expected]
    assert (leg.media_refs == []) is used
    assert db.locks == ["campaign", "posts", "posts"]


async def test_deleting_a_video_uses_the_status_read_under_the_lock():
    from app.services import video_assets

    for loaded, fresh in (("approved", "published"), ("approved", "rejected")):
        campaign = _campaign(status=loaded)
        item = _video(campaign.id)
        leg = _leg(campaign.id, "instagram", PostFormat.reel, media_refs=[str(item.id)])
        db = _video_db(campaign, fresh)
        with _video_patches([leg]), pytest.raises(video_assets.VideoUploadRefused) as exc:
            await video_assets.delete_video_asset(db, campaign, item)
        assert (exc.value.code, exc.value.status) == ("CAMPAIGN_NOT_EDITABLE", 409)
        assert campaign.status == fresh and leg.media_refs == [str(item.id)]
        db.delete.assert_not_awaited()
    # The other way: approved after it was loaded as Needs review, or as Published before a failed retry.
    for loaded, fresh, after in (("pending_approval", "approved", "pending_approval"), ("published", "failed", "failed")):
        campaign = _campaign(status=loaded)
        item = _video(campaign.id)
        leg = _leg(campaign.id, "instagram", PostFormat.reel, media_refs=[str(item.id)])
        with _video_patches([leg]):
            await video_assets.delete_video_asset(_video_db(campaign, fresh), campaign, item)
        assert campaign.status == after and leg.media_refs == []


async def test_a_video_change_while_another_post_publishes_is_allowed_and_needs_review():
    """The same as a new selection or alt text on one post while another one publishes."""
    from app.services import video_assets

    in_flight = {"publish_continuation": {"job_id": "j", "kind": "uploading", "next_run_at": 9e9}}
    for change in ("replace", "delete", "selection"):
        campaign = _campaign(status="approved")
        video, a = _video(campaign.id), _image(campaign.id)
        edited = _leg(campaign.id, "instagram", PostFormat.reel, media_refs=[str(video.id)])
        publishing = _leg(campaign.id, "x", PostFormat.video, media_refs=[str(uuid.uuid4())], meta=in_flight)
        before = list(publishing.media_refs)
        if change == "replace":
            await _replace_video(campaign, [edited, publishing], video)
        elif change == "delete":
            with _video_patches([edited, publishing]):
                await video_assets.delete_video_asset(_video_db(campaign), campaign, video)
        else:
            carousel = _leg(campaign.id, "instagram", PostFormat.carousel, content={"caption": "Caption", "slides": []})
            await _put_media(campaign, carousel, [{"media_item_id": str(a.id)}], [a], others=[publishing])
        assert campaign.status == "pending_approval", change
        assert publishing.media_refs == before


# ── one lock order, and the status as it is under the lock ───────────────────


class _TracedLegs(list):
    """The legs a route reads; notes when it does."""

    def __init__(self, legs, log):
        super().__init__(legs)
        self.log = log

    def __iter__(self):
        self.log.append("posts")
        return super().__iter__()


async def _run_writer(writer, campaign, log):
    item = _image(campaign.id)
    if writer == "document":
        leg = _leg(campaign.id, "linkedin", PostFormat.document, content={})
        await _redraft_document(campaign, leg, AsyncMock(side_effect=lambda *_a: log.append("posts") or leg))
        return
    leg = _leg(campaign.id, "instagram", PostFormat.carousel, media_refs=[str(item.id)],
               content={"caption": "Old", "slides": [{}]})
    legs = _TracedLegs([leg], log)
    if writer == "image delete":
        await _delete_tray_image(campaign, item, legs)
    elif writer == "alt text":
        await _patch_alt(campaign, item, legs, "New")
    elif writer == "selection":
        await _put_media(campaign, legs, [{"media_item_id": str(item.id)}], [item])
    else:
        await _set_format(campaign, legs, "poll", _leg(campaign.id, "x", PostFormat.poll))


WRITERS = ["image delete", "alt text", "selection", "format", "document"]


@pytest.mark.parametrize("writer", WRITERS)
async def test_every_writer_locks_the_campaign_before_its_posts(writer, monkeypatch):
    campaign = _campaign(status="pending_approval")
    db = _video_db(campaign, "approved")  # approved after the route loaded it
    monkeypatch.setitem(globals(), "_db", lambda: db)
    await _run_writer(writer, campaign, db.locks)
    assert db.locks[:2] == ["campaign", "posts"] and db.locks.count("campaign") == 1
    assert campaign.status == "pending_approval"


@pytest.mark.parametrize("writer,code", [
    ("image delete", "CAMPAIGN_NOT_EDITABLE"), ("selection", "CAMPAIGN_NOT_EDITABLE"), ("document", "DOCUMENT_LOCKED"),
    ("alt text", None), ("format", None),  # allowed in any status; their own checks are per post
])
async def test_no_writer_pulls_back_a_campaign_published_meanwhile(writer, code, monkeypatch):
    from fastapi import HTTPException

    campaign = _campaign(status="approved")
    db = _video_db(campaign, "published")
    monkeypatch.setitem(globals(), "_db", lambda: db)
    if code is None:
        await _run_writer(writer, campaign, db.locks)
    else:
        with pytest.raises(HTTPException) as exc:
            await _run_writer(writer, campaign, db.locks)
        assert (exc.value.status_code, exc.value.detail["error"]["code"]) == (409, code)
        assert db.commits == []
    assert campaign.status == "published"


async def test_the_posts_are_read_again_under_their_lock():
    from sqlalchemy.dialects import postgresql

    from app.db.repositories.campaign_posts import list_campaign_posts_for_campaign
    from app.services.document_render import lock_document_leg

    for read in (
        lambda db: list_campaign_posts_for_campaign(db, uuid.uuid4(), for_update=True),
        lambda db: lock_document_leg(db, uuid.uuid4(), "linkedin"),
    ):
        db = _db()
        await read(db)
        stmt = db.execute.await_args.args[0]
        assert "FOR UPDATE" in str(stmt.compile(dialect=postgresql.dialect()))
        assert stmt.get_execution_options()["populate_existing"] is True


async def test_cancelling_a_pending_video_upload_keeps_approval():
    from app.services import video_assets

    campaign = _campaign(status="approved")
    db = _video_db(campaign)
    with _video_patches([]):
        await video_assets.delete_video_asset(db, campaign, _video(campaign.id, status="pending"))
    assert campaign.status == "approved"


def test_the_status_is_read_again_under_a_row_lock():
    """``lock_status`` on a real session: only the status is read, under a row lock; a deleted Campaign is a 404."""
    import asyncio

    import sqlalchemy as sa
    from sqlalchemy import orm
    from sqlalchemy.dialects import postgresql

    from fastapi import HTTPException

    from app.services.campaign_review import lock_status

    class Base(orm.DeclarativeBase):
        pass

    class Row(Base):
        __tablename__ = "rows"
        id: orm.Mapped[int] = orm.mapped_column(primary_key=True)
        status: orm.Mapped[str]
        title: orm.Mapped[str]

    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    seen = []
    with orm.Session(engine, expire_on_commit=False) as session:
        row = Row(id=1, status="pending_approval", title="kept")
        session.add(row)
        session.commit()
        session.execute(sa.text("UPDATE rows SET status = 'approved', title = 'changed'"))
        sa.event.listen(session, "do_orm_execute", lambda state: seen.append(state.statement))
        async_session = SimpleNamespace(refresh=AsyncMock(side_effect=session.refresh))
        asyncio.run(lock_status(async_session, row))
        assert (row.status, row.title) == ("approved", "kept")
        session.execute(sa.text("DELETE FROM rows"))
        with pytest.raises(HTTPException) as exc:
            asyncio.run(lock_status(async_session, row))
        assert exc.value.status_code == 404 and exc.value.detail["error"]["code"] == "CAMPAIGN_NOT_FOUND"
    assert "FOR NO KEY UPDATE" in str(seen[0].compile(dialect=postgresql.dialect()))
