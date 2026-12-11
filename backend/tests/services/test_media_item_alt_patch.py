"""PATCH /campaigns/{id}/media-items/{item_id}: alt text for one pool image (Story 34-19)."""
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.db.repositories.models import CampaignPost, CampaignPostStatus, MediaItem, PostFormat
from app.schemas.campaign import MediaItemAltPatch


def _campaign(status="pending_approval"):
    return SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status=status, image_url=None)


def _owner(user_id):
    return SimpleNamespace(user_id=user_id)


def _item(campaign_id, media_type="image", alt=None):
    return MediaItem(
        id=uuid.uuid4(), campaign_id=campaign_id, client_id=uuid.uuid4(),
        url="https://cdn.example.com/a.png", alt=alt, media_type=media_type, position=0,
    )


def _leg(campaign_id, refs, post_format=PostFormat.carousel, status=CampaignPostStatus.pending, meta=None):
    return CampaignPost(
        campaign_id=campaign_id, platform="instagram", post_format=post_format,
        status=status, content={}, media_refs=refs, meta=meta or {},
    )


def _db():
    db = AsyncMock()
    db.add = MagicMock()
    return db


async def _patch(campaign, user_id, item, legs, alt, db=None, lock=None):
    from app.routers.campaign_media import patch_campaign_media_item

    db = db or _db()
    lock = lock or AsyncMock()
    with (
        patch("app.routers.campaign_media.lock_campaign_media", lock),
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.get_media_item", AsyncMock(return_value=item)),
        patch(
            "app.routers.campaign_media.list_campaign_posts_for_campaign",
            AsyncMock(return_value=legs),
        ),
    ):
        return await patch_campaign_media_item(
            campaign_id=campaign.id,
            media_item_id=item.id if item else uuid.uuid4(),
            body=MediaItemAltPatch(alt=alt),
            current_user={"user_id": str(user_id)},
            db=db,
        )


@pytest.mark.asyncio
async def test_patch_alt_saves_trimmed_text():
    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id)
    db = _db()
    resp = await _patch(campaign, user_id, item, [], "  A red bicycle  ", db=db)
    assert item.alt == "A red bicycle"
    assert resp.alt == "A red bicycle"
    assert resp.id == item.id
    db.add.assert_called_once_with(item)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_patch_alt_blank_clears_it():
    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id, alt="Old text")
    resp = await _patch(campaign, user_id, item, [], "   ")
    assert item.alt is None
    assert resp.alt is None


@pytest.mark.asyncio
async def test_patch_alt_allowed_on_a_published_campaign_for_an_unpublished_image():
    user_id = uuid.uuid4()
    campaign = _campaign(status="published")
    item = _item(campaign.id)
    other = str(uuid.uuid4())
    legs = [_leg(campaign.id, [other], status=CampaignPostStatus.published)]
    resp = await _patch(campaign, user_id, item, legs, "Spring banner")
    assert resp.alt == "Spring banner"


@pytest.mark.asyncio
async def test_patch_alt_refuses_an_image_in_a_published_post_409():
    user_id = uuid.uuid4()
    campaign = _campaign(status="partially_published")
    item = _item(campaign.id, alt="Kept")
    db = _db()
    legs = [_leg(campaign.id, [str(item.id)], status=CampaignPostStatus.published)]
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, user_id, item, legs, "New", db=db)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "MEDIA_ITEM_PUBLISHED"
    assert item.alt == "Kept"
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_patch_alt_ignores_stale_refs_on_a_published_non_media_leg():
    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id)
    legs = [_leg(campaign.id, [str(item.id)], post_format=PostFormat.feed, status=CampaignPostStatus.published)]
    resp = await _patch(campaign, user_id, item, legs, "Fine")
    assert resp.alt == "Fine"


@pytest.mark.asyncio
async def test_patch_alt_allowed_when_only_an_unpublished_post_uses_it():
    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id)
    legs = [_leg(campaign.id, [str(item.id)])]
    resp = await _patch(campaign, user_id, item, legs, "Fine")
    assert resp.alt == "Fine"


@pytest.mark.asyncio
async def test_patch_alt_foreign_campaign_404():
    campaign = _campaign()
    item = _item(campaign.id)
    db = _db()
    with pytest.raises(HTTPException) as exc:
        # The campaign's client belongs to someone else.
        from app.routers.campaign_media import patch_campaign_media_item

        with (
            patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
            patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(uuid.uuid4()))),
            patch("app.routers.campaign_media.get_media_item", AsyncMock(return_value=item)) as get_item,
        ):
            await patch_campaign_media_item(
                campaign_id=campaign.id, media_item_id=item.id, body=MediaItemAltPatch(alt="x"),
                current_user={"user_id": str(uuid.uuid4())}, db=db,
            )
    assert exc.value.status_code == 404
    assert exc.value.detail["error"]["code"] == "CAMPAIGN_NOT_FOUND"
    get_item.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_patch_alt_missing_or_other_campaigns_item_404():
    user_id = uuid.uuid4()
    campaign = _campaign()
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, user_id, None, [], "x")
    assert exc.value.status_code == 404
    assert exc.value.detail["error"]["code"] == "MEDIA_ITEM_NOT_FOUND"


@pytest.mark.asyncio
@pytest.mark.parametrize("media_type", ["video", "document"])
async def test_patch_alt_video_or_document_404(media_type):
    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id, media_type=media_type)
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, user_id, item, [], "x")
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_patch_alt_invalid_session_401():
    from app.routers.campaign_media import patch_campaign_media_item

    with pytest.raises(HTTPException) as exc:
        await patch_campaign_media_item(
            campaign_id=uuid.uuid4(), media_item_id=uuid.uuid4(), body=MediaItemAltPatch(alt="x"),
            current_user={"user_id": "not-a-uuid"}, db=_db(),
        )
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_patch_alt_takes_the_campaign_media_lock():
    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id)
    db = _db()
    lock = AsyncMock()
    await _patch(campaign, user_id, item, [], "Fine", db=db, lock=lock)
    lock.assert_awaited_once_with(db, campaign.id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "meta",
    [
        {"publish_continuation": {"next_run_at": "2026-12-10T00:00:00Z"}},
        {"publish_claim": {"expires_at": 4_102_444_800}},
    ],
    ids=["continuation", "claim"],
)
async def test_patch_alt_refuses_an_image_in_a_post_being_published_409(meta):
    from app.routers.leg_guard import MEDIA_PUBLISH_IN_PROGRESS_CODE

    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id, alt="Kept")
    db = _db()
    legs = [_leg(campaign.id, [str(item.id)], meta=meta)]
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, user_id, item, legs, "New", db=db)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == MEDIA_PUBLISH_IN_PROGRESS_CODE
    assert exc.value.detail["error"]["message"] == "A post using this image is being published. Wait for the result before changing its alt text."
    assert item.alt == "Kept"
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_patch_alt_ignores_a_post_in_flight_with_another_image():
    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id)
    legs = [_leg(campaign.id, [str(uuid.uuid4())], meta={"publish_continuation": {"next_run_at": "x"}})]
    resp = await _patch(campaign, user_id, item, legs, "Fine")
    assert resp.alt == "Fine"


@pytest.mark.asyncio
@pytest.mark.parametrize("as_uuid", [False, True], ids=["str-refs", "uuid-refs"])
async def test_patch_alt_matches_refs_stored_as_strings_or_uuids(as_uuid):
    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _item(campaign.id, alt="Kept")
    ref = item.id if as_uuid else str(item.id)

    published = [_leg(campaign.id, [ref], status=CampaignPostStatus.published)]
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, user_id, item, published, "New")
    assert exc.value.detail["error"]["code"] == "MEDIA_ITEM_PUBLISHED"

    in_flight = [_leg(campaign.id, [ref], meta={"publish_continuation": {"next_run_at": "x"}})]
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, user_id, item, in_flight, "New")
    assert exc.value.detail["error"]["code"] == "MEDIA_PUBLISH_IN_PROGRESS"
    assert item.alt == "Kept"


def test_alt_patch_schema_limits():
    assert MediaItemAltPatch(alt="").alt == ""
    with pytest.raises(ValidationError):
        MediaItemAltPatch(alt="a" * 501)
    with pytest.raises(ValidationError):
        MediaItemAltPatch()


def test_alt_patch_schema_strips_before_the_length_check():
    padded = "   " + "a" * 500 + "  \n"
    assert MediaItemAltPatch(alt=padded).alt == "a" * 500
    with pytest.raises(ValidationError) as exc:
        MediaItemAltPatch(alt="  " + "a" * 501 + "  ")
    assert exc.value.errors()[0]["type"] == "string_too_long"
    assert MediaItemAltPatch(alt="   ").alt == ""


def test_route_is_registered_as_patch():
    from app.routers.campaign_media import router

    routes = [
        r for r in router.routes
        if getattr(r, "path", "") == "/campaigns/{campaign_id}/media-items/{media_item_id}"
    ]
    assert any("PATCH" in r.methods for r in routes)
