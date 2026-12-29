"""Campaign Video Assets (Story 29.2).

GET    /campaigns/{campaign_id}/videos                     list videos, upload rules, connected video formats
POST   /campaigns/{campaign_id}/videos/uploads             sign one direct, resumable upload (server-chosen path)
POST   /campaigns/{campaign_id}/videos/{item_id}/confirm   verify the stored object and register it
DELETE /campaigns/{campaign_id}/videos/{item_id}           cancel a pending upload or remove a video

Video bytes never pass through the API. Ownership is checked on every route
(404 for another tenant's campaign or a video of another campaign). Writes use
the media pool's editable statuses. The sign route is rate limited per session
(Epic 29 retro FN-5); the others are not, like the other upload routes.
"""

import hashlib
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi import status as http_status
from slowapi.util import get_remote_address
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.core.rate_limit import limiter

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.campaign_posts import MediaInPublishedPostError
from app.db.repositories.models import Campaign
from app.routers.campaign_media import _get_owned_campaign
from app.routers.plan_post_guard import plan_post_decision, refuse_if_plan_post_locked
from app.schemas.video_assets import (
    VideoAsset,
    VideoAssetListResponse,
    VideoUploadRequest,
    VideoUploadResponse,
)
from app.services import video_assets
from app.services.campaign_review import is_editable
from app.services.video_assets import VideoUploadRefused
from app.services.video_retention import deletion_dates

router = APIRouter(prefix="/campaigns", tags=["campaign-videos"])

# Epic 29 retro FN-5: signing hands out a storage token; 20 per minute per
# signed-in session is far above a person uploading (the cap is 5 videos)
# and stops a loop of sign and cancel.
SIGN_RATE_LIMIT = "20/minute"


def _session_key(request: Request) -> str:
    """Rate-limit key: a hash of the bearer session, else the client address."""
    auth = request.headers.get("authorization") or ""
    if auth:
        return "session:" + hashlib.sha256(auth.encode("utf-8")).hexdigest()[:32]
    return get_remote_address(request)

_VIDEO_NOT_FOUND = {"error": {"code": "VIDEO_NOT_FOUND", "message": "Video not found.", "detail": {}}}


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "detail": {}}}


def _refused(exc: VideoUploadRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=_error(exc.code, exc.message))


def _require_editable(campaign: Campaign) -> None:
    if not is_editable(campaign):
        raise HTTPException(
            status_code=409,
            detail=_error("CAMPAIGN_NOT_EDITABLE", video_assets.NOT_EDITABLE_MESSAGE),
        )


@router.get("/{campaign_id}/videos", response_model=VideoAssetListResponse)
async def list_campaign_videos(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> VideoAssetListResponse:
    """The Campaign's videos with per-format fit, the upload rules, and the connected video formats."""
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    keys = await video_assets.connected_video_formats(db, campaign)
    # Epic 29 retro FN-5: a tombstone (cancelled upload) is never listed.
    items = [i for i in await video_assets.list_video_items(db, campaign.id) if not video_assets.is_tombstone(i)]
    dates = await deletion_dates(db, items)
    return VideoAssetListResponse(
        items=[VideoAsset(**video_assets.video_asset_payload(i, keys, deletes_at=dates.get(i.id))) for i in items],
        upload_limits=video_assets.upload_limits_payload(),
        formats=video_assets.target_formats_payload(keys),
    )


@router.post(
    "/{campaign_id}/videos/uploads",
    response_model=VideoUploadResponse,
    status_code=http_status.HTTP_201_CREATED,
)
@limiter.limit(SIGN_RATE_LIMIT, key_func=_session_key)
async def start_campaign_video_upload(
    campaign_id: uuid.UUID,
    body: VideoUploadRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> VideoUploadResponse:
    """Check type and size, create a pending video, and sign one upload to its server-chosen path.

    Rate limited per signed-in session (Epic 29 retro FN-5).
    """
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    _require_editable(campaign)
    # Batch 13 s40: a week plan post takes a new video only while its plan is
    # in review or it was left unscheduled. The plan lock is held until
    # ``sign_video_upload`` commits its pending row, which it does before it
    # calls Storage, so the decision is taken first and Storage signs after.
    await refuse_if_plan_post_locked(db, campaign)
    # Read before the pending row is created, so a failure here leaves nothing behind.
    keys = await video_assets.connected_video_formats(db, campaign)
    try:
        item, ticket = await video_assets.sign_video_upload(
            db,
            campaign,
            filename=body.filename,
            content_type=body.content_type,
            byte_size=body.byte_size,
            replaces_id=body.replaces_id,
        )
    except VideoUploadRefused as exc:
        await db.rollback()
        raise _refused(exc)
    return VideoUploadResponse(item=VideoAsset(**video_assets.video_asset_payload(item, keys)), upload=ticket)


@router.post("/{campaign_id}/videos/{item_id}/confirm", response_model=VideoAsset)
async def confirm_campaign_video_upload(
    campaign_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> VideoAsset:
    """Verify the uploaded object (exists, real size, MP4 or MOV boxes) and register it as ready.

    A refused file is deleted with its row (422). A storage hiccup keeps the
    pending upload so the confirm can be retried (503).
    """
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    item = await video_assets.get_video_item(db, campaign.id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=_VIDEO_NOT_FOUND)
    if not is_editable(campaign):
        # The campaign locked while the upload ran: drop the unconfirmed upload
        # now instead of leaving it for the sweeper.
        if video_assets.is_pending(item):
            await video_assets.delete_video_asset(db, campaign, item, pending_only=True)
        _require_editable(campaign)
    try:
        # Batch 13 s40: decide under the plan lock, then probe Storage
        # without holding it. A locked week plan post drops the unconfirmed
        # upload like a locked campaign does.
        await plan_post_decision(db, campaign)
    except HTTPException:
        if video_assets.is_pending(item):
            await video_assets.delete_video_asset(db, campaign, item, pending_only=True)
        raise
    try:
        item = await video_assets.confirm_video_upload(db, campaign, item)
    except VideoUploadRefused as exc:
        raise _refused(exc)
    keys = await video_assets.connected_video_formats(db, campaign)
    return VideoAsset(**video_assets.video_asset_payload(item, keys))


@router.delete("/{campaign_id}/videos/{item_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_campaign_video(
    campaign_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Cancel a pending upload or remove a video, its stored file, and its use in unpublished posts."""
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    item = await video_assets.get_video_item(db, campaign.id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=_VIDEO_NOT_FOUND)
    # Cancelling an unconfirmed upload is always allowed; removing a ready
    # video needs an editable campaign.
    if not video_assets.is_pending(item):
        _require_editable(campaign)
        # Batch 13 s40: a scheduled week plan post keeps its video. The
        # Storage delete runs after ``delete_video_asset`` commits (and
        # releases the plan lock).
        await refuse_if_plan_post_locked(db, campaign)
    try:
        # Epic 29 retro FN-3: pending versus ready and the in-flight guard
        # are checked again inside the campaign media lock, and the status
        # under the Campaign's row lock.
        await video_assets.delete_video_asset(db, campaign, item)
    except VideoUploadRefused as exc:
        await db.rollback()
        raise _refused(exc)
    except MediaInPublishedPostError:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail=_error("VIDEO_PUBLISHED", "This video is part of a published post and cannot be removed."),
        )
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)
