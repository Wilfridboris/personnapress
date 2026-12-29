"""Images and videos an AI agent brings (Story 35-3): from a public link, or as a signed image upload.

POST /clients/{client_id}/media-imports              import a link for a new Campaign; the job gives a media token
POST /campaigns/{campaign_id}/media-imports          import a link into the Campaign's media; the job gives its id
POST /clients/{client_id}/image-uploads              sign one image upload for a new Campaign
POST /clients/{client_id}/image-uploads/confirm      check the uploaded image; returns its media token
POST /campaigns/{campaign_id}/image-uploads          sign one image upload for the Campaign
POST /campaigns/{campaign_id}/image-uploads/confirm  check the uploaded image and add it to the Campaign's media

Owner-scoped like the routes around them (404 unknown Client or another
owner's Campaign, 403 another owner's Client) and limited per user. A Campaign
takes media under the same rules as a video upload in the web app. The link is
never stored or logged (see ``services/media_import.py``).
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi import status as http_status
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.core.dependencies import get_current_user
from app.core.rate_limit import limiter
from app.core.sentry import mark_private
from app.db.connection import get_session
from app.db.repositories.models import Campaign
from app.routers.account import session_rate_limit_key
from app.routers.campaign_media import _get_owned_campaign
from app.routers.images import _get_owned_client
from app.routers.plan_post_guard import plan_post_decision
from app.schemas.campaign import MediaItemResponse
from app.schemas.media_campaign import StagedImageResponse
from app.schemas.media_import import (
    ImageUploadConfirmRequest,
    ImageUploadRequest,
    ImageUploadResponse,
    MediaImportRequest,
    MediaImportResponse,
)
from app.services import image_uploads, media_import, media_staging
from app.services.campaign_review import is_editable
from app.services.media_import import Target, run_media_import
from app.services.media_staging import StagingRefused


async def _private() -> None:
    """The first step of every route here: a link and an upload token must be in no error report.

    Before the session and the sign-in check, whose own errors are reported too.
    """
    mark_private()


router = APIRouter(tags=["media-imports"], dependencies=[Depends(_private)])

IMPORT_RATE_LIMIT = "20/minute"
#: A batch holds up to 20 images, so allow a full one plus retries.
IMAGE_RATE_LIMIT = "60/minute"
#: Each start allows a file nobody has checked in our storage, so far fewer in an hour.
IMAGE_START_RATE_LIMIT = "60/minute;120/hour"


def _http(exc: StagingRefused) -> HTTPException:
    return HTTPException(
        status_code=exc.status, detail={"error": {"code": exc.code, "message": exc.message, "detail": {}}}
    )


async def _owner(client_id: uuid.UUID, current_user: dict, db: AsyncSession) -> uuid.UUID:
    return (await _get_owned_client(client_id, current_user, db)).user_id


async def _editable_campaign(campaign_id: uuid.UUID, current_user: dict, db: AsyncSession) -> Campaign:
    """The person's own Campaign while it can take media (404 or 409 otherwise)."""
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    if not is_editable(campaign):
        raise _http(StagingRefused(
            "CAMPAIGN_NOT_EDITABLE", "Images and videos cannot change for this Campaign in its current state.", 409
        ))
    await plan_post_decision(db, campaign)
    return campaign


# ── From a link ──────────────────────────────────────────────────────────────


async def _start(target: Target, body: MediaImportRequest, db: AsyncSession) -> MediaImportResponse:
    try:
        if target.campaign_id is not None:
            await media_import.refuse_without_place(db, target.campaign_id)
        job_id = await media_import.open_import(db, target)
    except StagingRefused as exc:
        raise _http(exc)
    media_import.start(run_media_import(job_id, body.link, target))
    return MediaImportResponse(job_id=job_id)


@router.post(
    "/clients/{client_id}/media-imports", response_model=MediaImportResponse, status_code=http_status.HTTP_202_ACCEPTED
)
@limiter.limit(IMPORT_RATE_LIMIT, key_func=session_rate_limit_key)
async def import_media_for_client(
    client_id: uuid.UUID,
    body: MediaImportRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> MediaImportResponse:
    """Import an image or a video from a public link, to make a new Campaign from it."""
    user_id = await _owner(client_id, current_user, db)
    return await _start(Target(user_id=user_id, client_id=client_id), body, db)


@router.post(
    "/campaigns/{campaign_id}/media-imports", response_model=MediaImportResponse,
    status_code=http_status.HTTP_202_ACCEPTED,
)
@limiter.limit(IMPORT_RATE_LIMIT, key_func=session_rate_limit_key)
async def import_media_for_campaign(
    campaign_id: uuid.UUID,
    body: MediaImportRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> MediaImportResponse:
    """Import an image or a video from a public link into the Campaign's media. No post changes."""
    campaign = await _editable_campaign(campaign_id, current_user, db)
    target = await Target.of_campaign(db, uuid.UUID(current_user["user_id"]), campaign)
    return await _start(target, body, db)


# ── Signed image uploads ─────────────────────────────────────────────────────


async def _sign(body: ImageUploadRequest, db: AsyncSession, **target) -> ImageUploadResponse:
    await db.commit()  # ends the read: no transaction stays open while Storage answers
    try:
        upload, token = await image_uploads.sign_upload(
            filename=body.filename, content_type=body.content_type, **target
        )
    except StagingRefused as exc:
        raise _http(exc)
    return ImageUploadResponse(upload=upload, upload_token=token)


@router.post(
    "/clients/{client_id}/image-uploads", response_model=ImageUploadResponse, status_code=http_status.HTTP_201_CREATED
)
@limiter.limit(IMAGE_START_RATE_LIMIT, key_func=session_rate_limit_key)
async def start_client_image_upload(
    client_id: uuid.UUID,
    body: ImageUploadRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> ImageUploadResponse:
    """Sign one upload to a server-chosen path in a private bucket."""
    user_id = await _owner(client_id, current_user, db)
    return await _sign(body, db, user_id=user_id, client_id=client_id, campaign_id=None)


@router.post("/clients/{client_id}/image-uploads/confirm", response_model=StagedImageResponse)
@limiter.limit(IMAGE_RATE_LIMIT, key_func=session_rate_limit_key)
async def confirm_client_image_upload(
    client_id: uuid.UUID,
    body: ImageUploadConfirmRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> StagedImageResponse:
    """Check the uploaded image and stage it. A file that is not one is deleted (422)."""
    user_id = await _owner(client_id, current_user, db)
    await db.commit()  # ends the read: no connection is held while the file moves
    try:
        upload = image_uploads.read_upload_token(
            body.upload_token, user_id=user_id, client_id=client_id, campaign_id=None
        )
        data, ext, name = await image_uploads.read_uploaded(upload)
        staged = await media_staging.stage_image(
            client_id=client_id, user_id=user_id, filename=name, file_bytes=data, ext=ext
        )
    except StagingRefused as exc:
        raise _http(exc)
    await image_uploads.discard_upload(upload)
    return StagedImageResponse(
        token=staged.token, url=staged.url, name=staged.name, staged_id=staged.staged_id, expires_at=staged.expires_at
    )


@router.post(
    "/campaigns/{campaign_id}/image-uploads", response_model=ImageUploadResponse,
    status_code=http_status.HTTP_201_CREATED,
)
@limiter.limit(IMAGE_START_RATE_LIMIT, key_func=session_rate_limit_key)
async def start_campaign_image_upload(
    campaign_id: uuid.UUID,
    body: ImageUploadRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> ImageUploadResponse:
    """Sign one upload to a server-chosen path in a private bucket, for a Campaign that can take media."""
    campaign = await _editable_campaign(campaign_id, current_user, db)
    return await _sign(
        body, db, user_id=uuid.UUID(current_user["user_id"]), client_id=campaign.client_id, campaign_id=campaign.id
    )


@router.post("/campaigns/{campaign_id}/image-uploads/confirm", response_model=MediaItemResponse)
@limiter.limit(IMAGE_RATE_LIMIT, key_func=session_rate_limit_key)
async def confirm_campaign_image_upload(
    campaign_id: uuid.UUID,
    body: ImageUploadConfirmRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> MediaItemResponse:
    """Check the uploaded image and add it to the Campaign's media. Confirming again returns the same image.

    A file that is not an image is deleted (422), and so is any file when the
    Campaign can no longer change (409). A Campaign that is full keeps the
    upload (422), so that it can be confirmed again once there is a place.
    """
    campaign = await _get_owned_campaign(campaign_id, current_user, db)
    user_id = uuid.UUID(current_user["user_id"])
    try:
        upload = image_uploads.read_upload_token(
            body.upload_token, user_id=user_id, client_id=campaign.client_id, campaign_id=campaign.id,
        )
        known = await image_uploads.confirmed_item(db, campaign.id, upload.upload_id)
        if known is not None:
            return MediaItemResponse.model_validate(known)
        try:
            await _editable_campaign(campaign_id, current_user, db)
        except HTTPException:
            await db.rollback()
            await image_uploads.discard_upload(upload)
            raise
        await db.commit()  # ends the read: no connection is held while the file moves
        data, ext, name = await image_uploads.read_uploaded(upload)
        target = Target(user_id=user_id, client_id=campaign.client_id, campaign_id=campaign.id)
        try:
            item = await media_import.add_uploaded_image(target, data, ext, name, upload.upload_id)
        except (StagingRefused, HTTPException) as exc:
            if getattr(exc, "code", None) not in ("MEDIA_POOL_FULL", "STORAGE_UNAVAILABLE"):
                await image_uploads.discard_upload(upload)
            raise
    except StagingRefused as exc:
        raise _http(exc)
    await image_uploads.discard_upload(upload)
    return MediaItemResponse.model_validate(item)


__all__ = ["router"]
