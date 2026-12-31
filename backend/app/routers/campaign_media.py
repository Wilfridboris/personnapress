"""Campaign media pool and ordered per-post media selection (Story 28.2).

GET    /campaigns/{campaign_id}/media-items                       list the pool
POST   /campaigns/{campaign_id}/media-items                       upload into the pool
PATCH  /campaigns/{campaign_id}/media-items/{media_item_id}       set an image's alt text
DELETE /campaigns/{campaign_id}/media-items/{media_item_id}       remove from the pool
PUT    /campaigns/{campaign_id}/post-formats/{platform}/media     set a post's ordered selection

The pool (``media_items``) is Campaign-owned and shared by every post; each
post's ``campaign_posts.media_refs`` is its authoritative, ordered selection
(AD-2: a list of media_item id strings). Per-slide captions live in
``content.slides``, index-aligned with ``media_refs``. Only the selection PUT
and the pool DELETE write ``media_refs``.

Every route checks ownership (404 for a foreign campaign). Writes require the
campaign to be ``pending_approval``, ``approved``, ``failed``, or
``partially_published`` and, for a selection, an unpublished leg. Pool deletes
never remove the storage object; a failed upload cleans up its own object.
"""
import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi import status as http_status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.campaign_posts import (
    MediaInPublishedPostError,
    format_uses_media,
    list_campaign_posts_for_campaign,
    pick_active_campaign_post,
    set_media_selection,
    strip_media_ref_from_posts,
)
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.clients import get_client
from app.db.repositories.media_items import (
    MEDIA_POOL_MAX_ITEMS,
    append_media_item,
    count_media_items,
    delete_media_item,
    get_media_item,
    get_media_items_by_ids,
    list_media_items_for_campaign,
    lock_campaign_media,
)
from app.db.repositories.models import Campaign, CampaignPostStatus, PostFormat
from app.db.repositories.platform_connections import get_connections_for_client
from app.routers.campaigns import (
    build_post_format_state,
    last_publish_results,
    post_format_file_messages,
    post_format_file_warnings,
    post_state_context,
)
from app.services.campaign_review import is_editable, lock_status, return_to_review
from app.integrations import supabase_storage
from app.routers.images import BUCKET as IMAGE_BUCKET, read_validated_image, store_validated_image
from app.schemas.campaign import (
    CampaignPostFormatState,
    MediaItemAltPatch,
    MediaItemListResponse,
    MediaItemResponse,
    SetMediaSelectionRequest,
)
from app.schemas.content_schemas import (
    COVER_AND_TRIAL_KEYS,
    CarouselContent,
    ReelContent,
    ShortContent,
    parse_content,
    validate_content,
)
from app.services.post_formats import (
    available_formats,
    is_platform_included,
    is_media_selection_format,
    is_single_video_format,
    media_post_subject,
    selection_media_types,
    takes_cover,
    takes_trial,
)
from app.services import youtube_short
from app.services.video_cover import CoverFileError, cover_only_ids, cover_ref, load_cover
from app.services.video_removed import MEDIA_VIDEO_REMOVED, VIDEO_REMOVED_MESSAGE, is_removed
from app.services.pre_publish_validation import (
    leg_video_title,
    media_count_violation,
    selected_item_is_video,
    video_selection_violations,
)
from app.routers.leg_guard import legs_using_media, refuse_if_leg_in_flight, refuse_if_media_in_flight
from app.routers.plan_post_guard import plan_id, plan_post_decision, refuse_if_plan_post_locked

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/campaigns", tags=["campaign-media"])

_INVALID_SESSION = {"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}}
_NOT_FOUND = {"error": {"code": "CAMPAIGN_NOT_FOUND", "message": "Campaign not found.", "detail": {}}}
_MEDIA_NOT_FOUND = {"error": {"code": "MEDIA_ITEM_NOT_FOUND", "message": "Image not found.", "detail": {}}}
_MEDIA_NOT_SUPPORTED = {
    "error": {"code": "MEDIA_NOT_SUPPORTED", "message": "Images cannot be selected for this destination.", "detail": {}}
}
# Epic 29 retro FN-6: a video change on a scheduled campaign must fit the post now.
SCHEDULED_CHANGE_MESSAGE = (
    "This change does not fit the scheduled post. Unschedule first or choose another video."
)
# Story 36-8a: covers and Trial Reels.
COVER_NOT_SUPPORTED_MESSAGE = (
    "This post does not take a cover. A cover works on an Instagram Reel, an X Video and a LinkedIn Video."
)
TRIAL_NOT_SUPPORTED_MESSAGE = "Only an Instagram Reel can be shared as a Trial Reel."
COVER_NOT_IN_CAMPAIGN_MESSAGE = "The cover must be one of this campaign's images."
COVER_NEEDS_VIDEO_MESSAGE = "Choose a video before its cover."
COVER_OFFSET_MESSAGE = "The cover frame is outside the video. Choose another moment."
COVER_IMAGE_REQUIRED_MESSAGE = "Choose an image as the cover. Only an Instagram Reel can use a frame of the video."
COVER_NOT_CHECKED_MESSAGE = "This post changed while its cover was being checked. Try again."
# Story 32-5.
SHORT_FIELDS = ("title", "visibility", "made_for_kids", "altered_content")
SHORT_ONLY_MESSAGE = "Only a YouTube Short has a title, a visibility and the choices YouTube asks for."
NOT_FOR_SHORT_MESSAGE = "A YouTube Short has no Feed choice and no text for its video. Use its title and description."
_PLATFORM_NOT_CONNECTED = {
    "error": {"code": "PLATFORM_NOT_CONNECTED", "message": "That platform is not connected for this campaign.", "detail": {}}
}


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "detail": {}}}


async def _get_owned_campaign(
    campaign_id: uuid.UUID, current_user: dict, db: AsyncSession
) -> Campaign:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)
    campaign = await get_campaign(db, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return campaign


def _require_editable(campaign: Campaign) -> None:
    if not is_editable(campaign):
        raise HTTPException(
            status_code=409,
            detail=_error(
                "CAMPAIGN_NOT_EDITABLE",
                "Images cannot change for this campaign in its current state.",
            ),
        )


def _status_value(status) -> str:
    return status.value if hasattr(status, "value") else status


# ── Pool ──────────────────────────────────────────────────────────────────────


@router.get("/{campaign_id}/media-items", response_model=MediaItemListResponse)
async def list_campaign_media_items(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> MediaItemListResponse:
    """Return the Campaign media pool in advisory display order."""
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    items = await list_media_items_for_campaign(db, campaign_id)
    images = [i for i in items if i.media_type == "image"]
    posts = await list_campaign_posts_for_campaign(db, campaign_id) if images else []
    covers = cover_only_ids(images, posts, campaign.image_url)
    return MediaItemListResponse(items=[
        MediaItemResponse.model_validate(i).model_copy(update={"cover_only": str(i.id) in covers}) for i in items
    ])


@router.post(
    "/{campaign_id}/media-items",
    response_model=MediaItemResponse,
    status_code=http_status.HTTP_201_CREATED,
)
async def upload_campaign_media_item(
    campaign_id: uuid.UUID,
    file: UploadFile = File(...),
    alt: Optional[str] = Form(None, max_length=500),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> MediaItemResponse:
    """Upload a PNG, JPG, or WEBP under 5 MB and append it to the pool.

    Reuses the article image upload's validation, so bad type, size, or magic
    bytes reject with the same 400 messages.
    """
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    _require_editable(campaign)
    # Batch 13 s40: decide under the plan lock, then upload to Storage
    # without holding it (an image only joins the tray here, never a post).
    await plan_post_decision(db, campaign)

    if await count_media_items(db, campaign.id) >= MEDIA_POOL_MAX_ITEMS:
        raise HTTPException(
            status_code=422,
            detail=_error(
                "MEDIA_POOL_FULL",
                f"A campaign can hold at most {MEDIA_POOL_MAX_ITEMS} images. Delete an image before uploading another.",
            ),
        )

    file_bytes, ext = await read_validated_image(file)
    url, object_path = await store_validated_image(campaign.client_id, file.filename, file_bytes, ext)

    cleaned_alt = alt.strip() if alt and alt.strip() else None
    try:
        item = await append_media_item(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            url=url,
            alt=cleaned_alt,
        )
        await db.commit()
    except Exception:
        # The object is already stored but no pool row points at it: remove it
        # (best effort) so a failed upload leaves no orphan behind.
        try:
            await db.rollback()
        except Exception:
            pass
        try:
            await supabase_storage.delete_file(IMAGE_BUCKET, object_path)
        except Exception as exc:
            logger.warning(
                "media upload cleanup failed campaign=%s path=%s: %s", campaign.id, object_path, exc
            )
        raise
    return MediaItemResponse.model_validate(item)


@router.patch(
    "/{campaign_id}/media-items/{media_item_id}",
    response_model=MediaItemResponse,
)
async def patch_campaign_media_item(
    campaign_id: uuid.UUID,
    media_item_id: uuid.UUID,
    body: MediaItemAltPatch,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> MediaItemResponse:
    """Set the alt text of one pool image (Story 34-19).

    Allowed in any Campaign status, so a published Campaign can still fix the
    alt text of images no published post uses. An image used by a published
    post keeps its alt text (409), and so does an image used by a post that
    is being published right now (409 ``MEDIA_PUBLISH_IN_PROGRESS``). Videos
    and documents are not pool images here (404). Blank text clears the alt
    text. The Campaign's ``image_alt`` is not touched: the caller sets it
    through ``PATCH /image`` when the image is the featured one.
    """
    campaign = await _get_owned_campaign(campaign_id, current_user, db)

    # Same order as the pool DELETE: media lock, item, Campaign, then the legs.
    await lock_campaign_media(db, campaign.id)
    item = await get_media_item(db, campaign.id, media_item_id)
    if item is None or item.media_type in ("document", "video"):
        raise HTTPException(status_code=404, detail=_MEDIA_NOT_FOUND)

    await lock_status(db, campaign)
    legs = await list_campaign_posts_for_campaign(db, campaign.id, for_update=True)
    # Epic 29 retro FN-3: a post publishing right now still uses this image.
    refuse_if_media_in_flight(
        legs,
        media_item_id,
        message="A post using this image is being published. Wait for the result before changing its alt text.",
    )

    item_ref = str(media_item_id)
    for post in legs:
        if _status_value(post.status) != CampaignPostStatus.published.value:
            continue
        if not format_uses_media(post.post_format):
            continue
        if any(str(ref) == item_ref for ref in (post.media_refs or [])):
            raise HTTPException(
                status_code=409,
                detail=_error(
                    "MEDIA_ITEM_PUBLISHED",
                    "This image is part of a published post, so its alt text cannot change.",
                ),
            )

    cleaned = body.alt.strip()
    new_alt = cleaned or None
    changed = new_alt != item.alt
    item.alt = new_alt
    db.add(item)
    if changed and any(
        any(str(ref) == item_ref for ref in (post.media_refs if isinstance(post.media_refs, list) else []))
        for post in legs
    ):
        # Story 34-24 (D5): the alt text of an image a post uses is part of
        # that post; an image only in the tray is not.
        return_to_review(db, campaign)
    await db.commit()
    await db.refresh(item)
    response = MediaItemResponse.model_validate(item)
    status = getattr(campaign, "status", None)
    status = status.value if hasattr(status, "value") else status
    response.campaign_status = status if isinstance(status, str) else None
    return response


@router.delete(
    "/{campaign_id}/media-items/{media_item_id}",
    status_code=http_status.HTTP_204_NO_CONTENT,
)
async def delete_campaign_media_item(
    campaign_id: uuid.UUID,
    media_item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Remove an image from the pool and from every unpublished post using it.

    The remaining images in each post keep their order and their slide
    captions. An image used by a published post, or the campaign's main image
    (``image_url``), cannot be removed (409). The storage object is never
    deleted.
    """
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    _require_editable(campaign)
    # Batch 13 s40: removing an image can change a scheduled week plan post.
    await refuse_if_plan_post_locked(db, campaign)

    await lock_campaign_media(db, campaign.id)
    item = await get_media_item(db, campaign.id, media_item_id)
    # A rendered LinkedIn Document PDF (Story 28.9) is not a pool image; it is
    # replaced by regenerating the document, never deleted here.
    # Videos (Story 29.2) have their own route and also 404 here.
    if item is None or item.media_type in ("document", "video"):
        raise HTTPException(status_code=404, detail=_MEDIA_NOT_FOUND)
    if campaign.image_url and item.url == campaign.image_url:
        raise HTTPException(
            status_code=409,
            detail=_error(
                "MEDIA_ITEM_IS_MAIN_IMAGE",
                "This image is the campaign's main image. Replace the main image before removing it here.",
            ),
        )

    # The status and the legs as they are now, under their locks.
    await lock_status(db, campaign)
    _require_editable(campaign)
    # Epic 29 retro FN-3: a Threads mixed carousel (or any media post) being
    # published right now still needs this image.
    legs = await list_campaign_posts_for_campaign(db, campaign.id, for_update=True)
    refuse_if_media_in_flight(legs, media_item_id)
    # A video's cover image counts as used (Story 36-8a).
    used_by_a_post = bool(legs_using_media(legs, media_item_id))

    try:
        await strip_media_ref_from_posts(db, campaign.id, media_item_id)
    except MediaInPublishedPostError:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail=_error(
                "MEDIA_ITEM_PUBLISHED",
                "This image is part of a published post and cannot be removed.",
            ),
        )
    await delete_media_item(db, item)
    if used_by_a_post:
        # Story 34-24 (D5): removing an image a post uses changes that post;
        # removing one only in the tray does not.
        return_to_review(db, campaign)
    await db.commit()
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)


# ── Ordered selection ────────────────────────────────────────────────────────


def _cover_error(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=_error(code, message))


def _active_leg(posts: list, platform: str):
    """A platform's active leg and its format value (None, None without one)."""
    leg = pick_active_campaign_post([p for p in posts if p.platform == platform])
    if leg is None:
        return None, None
    return leg, leg.post_format.value if hasattr(leg.post_format, "value") else leg.post_format


async def _get_cover_item(db: AsyncSession, campaign_id: uuid.UUID, cover_id: str):
    """The pool image a cover names, else 422 ``COVER_NOT_IN_CAMPAIGN``."""
    refused = _cover_error("COVER_NOT_IN_CAMPAIGN", COVER_NOT_IN_CAMPAIGN_MESSAGE)
    try:
        wanted = uuid.UUID(cover_id)
    except ValueError:
        raise refused
    item = await get_media_item(db, campaign_id, wanted)
    if item is None or (item.media_type or "image") != "image":
        raise refused
    return item


async def _check_new_cover_file(
    db: AsyncSession, campaign_id: uuid.UUID, platform: str, body: SetMediaSelectionRequest
) -> Optional[str]:
    """Read the file of a cover this post does not have yet: a JPEG up to 5 MB, else 422.

    Runs before the campaign locks, so a slow read holds up no other writer.
    What a lock decides (the format, the pool) is checked again under it, on the
    posts as they are then. Returns the id of the image it read, so a cover
    nobody checked is never stored.
    """
    if not body.cover_media_id:
        return None
    leg, active = _active_leg(await list_campaign_posts_for_campaign(db, campaign_id), platform)
    if leg is None or not takes_cover(platform, active):
        return None
    item = await _get_cover_item(db, campaign_id, body.cover_media_id)
    if cover_ref(leg.content) == str(item.id):
        return None
    try:
        await load_cover(item.url)
    except CoverFileError as exc:
        raise _cover_error(exc.code, exc.message)
    return str(item.id)


async def _cover_and_trial(
    db: AsyncSession,
    campaign_id: uuid.UUID,
    platform: str,
    active: str,
    body: SetMediaSelectionRequest,
    *,
    existing,
    old_refs: list[str],
    video,
    checked_cover: Optional[str],
) -> dict:
    """The cover and trial keys to store: sent values, else the ones the post has.

    Null clears a key. Another video clears the cover unless this request
    chooses one for it. The frame belongs to its image: another image, or null,
    clears it unless the request sends a frame too. Nothing is stored where the
    platform takes none, and only an Instagram Reel takes a frame alone.
    """
    chosen = {
        key: getattr(existing, key) if isinstance(existing, ReelContent) else None for key in COVER_AND_TRIAL_KEYS
    }
    stored_cover = chosen["cover_media_id"]
    if chosen["cover_media_id"] is None and platform != "instagram":
        chosen["cover_offset_ms"] = None
    if video is None or old_refs != [str(video.id)]:
        chosen["cover_media_id"] = chosen["cover_offset_ms"] = None
    earlier_cover = chosen["cover_media_id"]
    for key in COVER_AND_TRIAL_KEYS:
        if key in body.model_fields_set:
            value = getattr(body, key)
            chosen[key] = None if value == "" else value
    if not takes_trial(platform, active):
        chosen["trial"] = None
    if not takes_cover(platform, active):
        chosen["cover_media_id"] = chosen["cover_offset_ms"] = None
    sent_cover = {"cover_media_id", "cover_offset_ms"} & body.model_fields_set
    if chosen["cover_media_id"] is None and chosen["cover_offset_ms"] is None:
        return chosen
    if "cover_media_id" in sent_cover:
        if chosen["cover_media_id"] is not None and video is not None:
            cover_id = str((await _get_cover_item(db, campaign_id, chosen["cover_media_id"])).id)
            if cover_id not in (checked_cover, stored_cover):
                raise HTTPException(status_code=409, detail=_error("COVER_NOT_CHECKED", COVER_NOT_CHECKED_MESSAGE))
            chosen["cover_media_id"] = cover_id
        if chosen["cover_media_id"] is None or chosen["cover_media_id"] != earlier_cover:
            if "cover_offset_ms" not in sent_cover:
                chosen["cover_offset_ms"] = None
    if chosen["cover_media_id"] is None and chosen["cover_offset_ms"] is None:
        return chosen
    if video is None:
        raise _cover_error("COVER_NEEDS_VIDEO", COVER_NEEDS_VIDEO_MESSAGE)
    if chosen["cover_media_id"] is None and platform != "instagram":
        raise _cover_error("COVER_IMAGE_REQUIRED", COVER_IMAGE_REQUIRED_MESSAGE)
    offset = chosen["cover_offset_ms"]
    if "cover_offset_ms" in sent_cover and offset is not None:
        duration = video.meta.get("duration_seconds") if isinstance(video.meta, dict) else None
        known = isinstance(duration, (int, float)) and not isinstance(duration, bool)
        if offset < 0 or (known and offset >= duration * 1000):
            raise _cover_error("COVER_OFFSET_OUT_OF_RANGE", COVER_OFFSET_MESSAGE)
    return chosen


def _short_content(body: SetMediaSelectionRequest, existing) -> dict:
    """The stored content of a Short with what this request changes. 422 when YouTube would refuse a text."""
    current = existing if isinstance(existing, ShortContent) else ShortContent()
    title = youtube_short.one_line(body.title) if body.title is not None else None
    problem = youtube_short.field_error(title=title, description=body.caption)
    if problem is not None:
        raise HTTPException(status_code=422, detail=_error("SHORT_TEXT_NOT_ALLOWED", problem))
    changes: dict = {
        "title": title, "caption": body.caption,
        "visibility": body.visibility, "altered_content": body.altered_content,
    }
    changes = {key: value for key, value in changes.items() if value is not None}
    if "made_for_kids" in body.model_fields_set:
        changes["made_for_kids"] = body.made_for_kids
    return validate_content(PostFormat.short, {**current.model_dump(mode="json"), **changes, "slides": None})


@router.put(
    "/{campaign_id}/post-formats/{platform}/media",
    response_model=CampaignPostFormatState,
)
async def set_post_media_selection(
    campaign_id: uuid.UUID,
    platform: str,
    body: SetMediaSelectionRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignPostFormatState:
    """Replace one post's ordered media selection and its per-slide captions.

    ``items`` is the full ordered selection; each item's optional ``caption``
    becomes the aligned ``content.slides`` entry. ``caption`` replaces the
    post caption when present and keeps it when omitted. A video post may
    also hold a cover and, on an Instagram Reel, a trial (Story 36-8a). A
    YouTube Short also has a title and three choices (Story 32-5), and keeps its
    video when ``items`` is left out (Story 32-6).
    """
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    _require_editable(campaign)
    # Batch 13 s40: a week plan post's media changes only while its plan is
    # in review or it was left unscheduled.
    await refuse_if_plan_post_locked(db, campaign)

    options = available_formats(platform)
    if not options:
        raise HTTPException(status_code=422, detail=_MEDIA_NOT_SUPPORTED)
    connections = await get_connections_for_client(db, campaign.client_id)
    if platform not in {c.platform for c in connections}:
        raise HTTPException(status_code=404, detail=_PLATFORM_NOT_CONNECTED)
    checked_cover = await _check_new_cover_file(db, campaign.id, platform, body)

    # Serialize with pool deletes and other selections for this campaign.
    await lock_campaign_media(db, campaign.id)
    # The Campaign before its posts, like every writer of both.
    await lock_status(db, campaign)
    _require_editable(campaign)

    posts = await list_campaign_posts_for_campaign(db, campaign.id, for_update=True)
    leg = pick_active_campaign_post([p for p in posts if p.platform == platform])
    active = None
    if leg is not None:
        active = leg.post_format.value if hasattr(leg.post_format, "value") else leg.post_format
    if leg is None or not is_media_selection_format(active):
        raise HTTPException(
            status_code=422,
            detail=_error(
                "MEDIA_FORMAT_REQUIRED",
                "Images can only be selected for a Carousel, Multi-image, or Story post, and a video for a Reel, Video or Short post.",
            ),
        )
    if _status_value(leg.status) == CampaignPostStatus.published.value:
        raise HTTPException(
            status_code=409,
            detail=_error("MEDIA_LOCKED", "Images cannot change after publishing."),
        )
    # Story 29.4 and Epic 29 retro FN-3: the video, caption and Feed choice
    # are part of the platform container being processed; an edit now would
    # start a second container. Wait for the result first. An unknown result
    # counts too (Story 36-9): which video went out must stay known.
    refuse_if_leg_in_flight(leg, include_attempt=True)
    if not takes_cover(platform, active) and (body.cover_media_id or body.cover_offset_ms is not None):
        raise _cover_error("COVER_NOT_SUPPORTED", COVER_NOT_SUPPORTED_MESSAGE)
    if body.trial is not None and not takes_trial(platform, active):
        raise _cover_error("TRIAL_NOT_SUPPORTED", TRIAL_NOT_SUPPORTED_MESSAGE)
    if active != PostFormat.short.value and (
        any(getattr(body, field) is not None for field in SHORT_FIELDS) or "made_for_kids" in body.model_fields_set
    ):
        raise HTTPException(status_code=422, detail=_error("SHORT_ONLY", SHORT_ONLY_MESSAGE))
    if active == PostFormat.short.value and (body.share_to_feed is not None or any(i.caption for i in body.items)):
        raise HTTPException(status_code=422, detail=_error("NOT_FOR_SHORT", NOT_FOR_SHORT_MESSAGE))

    not_in_pool = HTTPException(
        status_code=422,
        detail=_error(
            "MEDIA_NOT_IN_POOL",
            "One or more images are not part of this campaign.",
        ),
    )
    old_refs = [str(ref) for ref in (leg.media_refs if isinstance(leg.media_refs, list) else [])]
    is_short = active == PostFormat.short.value
    # Its texts can be saved whatever became of the video, and an old page cannot put an earlier one back.
    keeps_video = is_short and "items" not in body.model_fields_set
    ids: list[str] = []
    for item in body.items:
        try:
            ids.append(str(uuid.UUID(item.media_item_id)))
        except ValueError:
            raise not_in_pool
    if len(set(ids)) != len(ids):
        raise HTTPException(
            status_code=422,
            detail=_error("MEDIA_DUPLICATE", "Each image can be added to a post only once."),
        )

    single_video = is_single_video_format(platform, active)
    if single_video and len(ids) > 1:
        # Epic 29: a Reel holds exactly one video.
        raise HTTPException(
            status_code=422,
            detail=_error(
                "MEDIA_COUNT_EXCEEDED", f"{media_post_subject(platform, active)} needs exactly one video."
            ),
        )
    over_max = media_count_violation(platform, active, len(ids))
    if over_max is not None:
        raise HTTPException(status_code=422, detail=_error("MEDIA_COUNT_EXCEEDED", over_max))

    found = await get_media_items_by_ids(db, campaign.id, [uuid.UUID(i) for i in ids])
    found_by_id = {str(item.id): item for item in found}
    if any(media_id not in found_by_id for media_id in ids):
        raise not_in_pool
    allowed = selection_media_types(platform, active)
    if any((found_by_id[media_id].media_type or "image") not in allowed for media_id in ids):
        if allowed == frozenset({"video"}):
            raise HTTPException(
                status_code=422,
                detail=_error("MEDIA_NOT_VIDEO", "This post takes a video. Choose one of the campaign's videos."),
            )
        raise HTTPException(
            status_code=422,
            detail=_error("MEDIA_NOT_IMAGE", "Only images can be added to this post."),
        )
    for media_id in ids:
        item = found_by_id[media_id]
        meta = getattr(item, "meta", None)
        meta = meta if isinstance(meta, dict) else {}
        if getattr(item, "media_type", None) == "video" and is_removed(item):
            raise HTTPException(status_code=422, detail=_error(MEDIA_VIDEO_REMOVED, VIDEO_REMOVED_MESSAGE))
        if getattr(item, "media_type", None) == "video" and meta.get("status") != "ready":
            # A pending upload cannot be published; choose it once it is checked.
            raise HTTPException(
                status_code=422,
                detail=_error(
                    "MEDIA_VIDEO_NOT_READY",
                    "This video is still uploading. Choose it again once it is ready.",
                ),
            )

    if is_short and ids == old_refs:
        pass  # it is on the post already
    elif isinstance(getattr(campaign, "scheduled_at", None), datetime) and any(
        (found_by_id[media_id].media_type or "image") == "video" for media_id in ids
    ):
        # Epic 29 retro FN-6: the fit check never runs at fire time, so a
        # video chosen after scheduling is checked against the post now.
        fit = await video_selection_violations(db, campaign.id, platform, active, ids)
        if fit:
            raise HTTPException(
                status_code=409,
                detail=_error("SCHEDULED_CHANGE_DOES_NOT_FIT", f"{SCHEDULED_CHANGE_MESSAGE} {' '.join(fit)}"),
            )
    elif plan_id(campaign) is not None and any(
        (found_by_id[media_id].media_type or "image") == "video" for media_id in ids
    ):
        # Batch 13 s40: a week plan post is scheduled with the plan, so an
        # unfit video is refused with the backend's reason and not selected.
        fit = await video_selection_violations(db, campaign.id, platform, active, ids)
        if fit:
            raise HTTPException(status_code=422, detail=_error("VIDEO_DOES_NOT_FIT", " ".join(fit)))

    existing = None
    if leg.content:
        try:
            existing = parse_content(PostFormat(active), leg.content)
        except Exception:
            existing = None
    if body.caption is not None:
        caption = body.caption
    else:
        caption = existing.caption if isinstance(existing, CarouselContent) else ""
    if keeps_video:
        ids = old_refs

    if active == PostFormat.short.value:
        content = _short_content(body, existing)
    elif single_video:
        # A Reel (Story 29.4) has a caption and the share_to_feed choice, and
        # no per-item text.
        share_to_feed = (
            body.share_to_feed
            if body.share_to_feed is not None
            else (existing.share_to_feed if isinstance(existing, ReelContent) else True)
        )
        if platform != "instagram":
            # Only an Instagram Reel has a Feed choice; a Facebook Reel (Story
            # 29.6) sends none, so the stored value stays the unused default.
            share_to_feed = True
        choices = await _cover_and_trial(
            db, campaign.id, platform, active, body,
            existing=existing, old_refs=old_refs, video=found_by_id[ids[0]] if ids else None,
            checked_cover=checked_cover,
        )
        content = validate_content(
            PostFormat(active), {"caption": caption, "share_to_feed": share_to_feed, **choices}
        )
    else:
        content = validate_content(
            PostFormat(active),
            {
                "caption": caption,
                "slides": [
                    {"caption": item.caption}
                    if item.caption and item.caption.strip()
                    else {}
                    for item in body.items
                ],
            },
        )
    try:
        # The stored content in the same validated shape, so defaults the
        # schema fills in never read as a change.
        old_content = validate_content(PostFormat(active), leg.content or {})
    except Exception:
        old_content = leg.content
    changed = old_refs != ids or content != old_content
    set_media_selection(leg, media_refs=ids, content=content)
    db.add(leg)
    if changed:
        # Story 34-24 (D5): a new selection, order or caption is a content edit.
        return_to_review(db, campaign)
    await db.commit()
    await db.refresh(leg)

    return build_post_format_state(
        platform, options, leg,
        extra_messages=await post_format_file_messages(db, campaign_id, platform, leg),
        extra_warnings=await post_format_file_warnings(db, campaign_id, platform, leg),
        selected_is_video=await selected_item_is_video(db, campaign_id, leg),
        video_title=await leg_video_title(db, campaign_id, leg),
        included=is_platform_included(campaign, platform),
        **post_state_context(campaign, platform, await last_publish_results(db, campaign_id)),
    )
