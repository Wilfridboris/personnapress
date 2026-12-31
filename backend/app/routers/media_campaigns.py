"""Post my media: staging and Campaign creation (Stories 34-29 and 34-30, batch 10).

POST   /clients/{client_id}/media-staging/images                       upload one image to staging (multipart ``file``)
POST   /clients/{client_id}/media-staging/videos/uploads               sign one resumable video upload to staging
POST   /clients/{client_id}/media-staging/videos/{staged_id}/confirm   verify the uploaded video, return its ready token
DELETE /clients/{client_id}/media-staging                              remove one staged file (body ``{token}``)
POST   /clients/{client_id}/media-campaigns/plan                       where the staged files can go, per platform
POST   /clients/{client_id}/media-campaigns                            make the Campaign; its post text is written by a job

Every route is owner-scoped (404 unknown Client, 403 another owner's Client)
and rate limited per signed-in session like the Campaign video route.
Staged files have no database row: each is a server-signed token
(``services/media_staging.py``), and plan and create trust only the tokens.

Create is idempotent: the batch's staged ids are stored on
``origin.staged_ids`` and creates of one Client are serialized with a
transaction-scoped advisory lock, so a repeat with any of the same files
returns the existing ``{campaign_id, job_id}`` with 200 (201 when new).

Every 410 ``STAGED_FILE_EXPIRED`` names the exact token strings that expired
or whose file is gone in ``detail.error.detail.tokens``.
"""
import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile
from fastapi import status as http_status
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.core.dependencies import get_current_user
from app.core.rate_limit import limiter
from app.db.connection import get_session
from app.routers.campaign_videos import SIGN_RATE_LIMIT, _session_key
from app.routers.images import _get_owned_client, read_validated_image
from app.schemas.media_campaign import (
    MediaCampaignCreateRequest,
    MediaCampaignCreateResponse,
    MediaPlanRequest,
    MediaPlanResponse,
    StagedDeleteRequest,
    StagedImageResponse,
    StagedVideoConfirmRequest,
    StagedVideoResponse,
    StagedVideoUploadRequest,
    StagedVideoUploadResponse,
)
from app.services import media_campaign, media_staging, youtube_connection
from app.services.clipping.clip_campaign import connected_platforms
from app.services.media_campaign import MediaCampaignRefused
from app.services.media_staging import StagingRefused
from app.services.subscription_service import check_campaign_limit, check_trial_not_expired
from app.services.video_assets import VideoUploadRefused
from app.workers.clip_copy import run_clip_copy_generation

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/clients", tags=["media-campaigns"])

#: Images: a batch holds up to 20, so allow a full batch plus retries per minute.
IMAGE_UPLOAD_RATE_LIMIT = "60/minute"
#: Video confirm: one per signed upload, like the sign route.
CONFIRM_RATE_LIMIT = SIGN_RATE_LIMIT
#: Removing files: a whole batch plus retries.
DELETE_RATE_LIMIT = "60/minute"
#: The plan is asked again after every add or remove in the tray.
PLAN_RATE_LIMIT = "60/minute"
#: Creating a Campaign.
CREATE_RATE_LIMIT = "10/minute"


def _error(code: str, message: str, tokens: list[str] | None = None) -> dict:
    error: dict = {"code": code, "message": message, "detail": {}}
    if tokens:
        # The exact token strings that expired or whose file is gone (the
        # frontend's APIError keeps ``error.detail``, read as ``err.detail.tokens``).
        error["detail"] = {"tokens": list(tokens)}
    return {"error": error}


def _http(exc: StagingRefused | MediaCampaignRefused | VideoUploadRefused) -> HTTPException:
    return HTTPException(
        status_code=exc.status, detail=_error(exc.code, exc.message, getattr(exc, "tokens", None))
    )


async def _owner(client_id: uuid.UUID, current_user: dict, db: AsyncSession) -> uuid.UUID:
    """The signed-in user's id once the Client is theirs (404 or 403 otherwise)."""
    client = await _get_owned_client(client_id, current_user, db)
    return client.user_id


# ── Staging ──────────────────────────────────────────────────────────────────


@router.post("/{client_id}/media-staging/images", response_model=StagedImageResponse)
@limiter.limit(IMAGE_UPLOAD_RATE_LIMIT, key_func=_session_key)
async def stage_media_image(
    client_id: uuid.UUID,
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> StagedImageResponse:
    """Check a PNG, JPG or WEBP under 5 MB (type, size, magic bytes) and store it in staging."""
    user_id = await _owner(client_id, current_user, db)
    file_bytes, ext = await read_validated_image(file)
    try:
        staged = await media_staging.stage_image(
            client_id=client_id, user_id=user_id, filename=file.filename, file_bytes=file_bytes, ext=ext
        )
    except StagingRefused as exc:
        raise _http(exc)
    return StagedImageResponse(
        token=staged.token, url=staged.url, name=staged.name, staged_id=staged.staged_id, expires_at=staged.expires_at
    )


@router.post(
    "/{client_id}/media-staging/videos/uploads",
    response_model=StagedVideoUploadResponse,
    status_code=http_status.HTTP_201_CREATED,
)
@limiter.limit(SIGN_RATE_LIMIT, key_func=_session_key)
async def start_media_video_upload(
    client_id: uuid.UUID,
    body: StagedVideoUploadRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> StagedVideoUploadResponse:
    """Check type and size and sign one resumable upload to a server-chosen staging path."""
    user_id = await _owner(client_id, current_user, db)
    try:
        signed = await media_staging.sign_video(
            client_id=client_id, user_id=user_id, filename=body.filename,
            content_type=body.content_type, byte_size=body.byte_size,
        )
    except VideoUploadRefused as exc:
        raise _http(exc)
    return StagedVideoUploadResponse(
        staged_id=signed.staged_id, upload=signed.ticket, upload_token=signed.upload_token, expires_at=signed.expires_at
    )


@router.post("/{client_id}/media-staging/videos/{staged_id}/confirm", response_model=StagedVideoResponse)
@limiter.limit(CONFIRM_RATE_LIMIT, key_func=_session_key)
async def confirm_media_video_upload(
    client_id: uuid.UUID,
    staged_id: str,
    body: StagedVideoConfirmRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> StagedVideoResponse:
    """Verify the uploaded file (exists, real size, MP4 or MOV) and return its ready token.

    A refused file is deleted (422 with the plain reason). A storage hiccup
    keeps it so the confirm can be retried (503).
    """
    user_id = await _owner(client_id, current_user, db)
    try:
        pending = media_staging.read_token(body.upload_token, client_id=client_id, user_id=user_id)
        video = await media_staging.confirm_video(staged=pending, staged_id=staged_id)
    except (StagingRefused, VideoUploadRefused) as exc:
        raise _http(exc)
    return StagedVideoResponse(
        token=video.token,
        name=video.name,
        staged_id=staged_id,
        duration_seconds=video.facts.get("duration_seconds"),
        width=video.facts.get("width"),
        height=video.facts.get("height"),
        expires_at=video.expires_at,
    )


@router.delete("/{client_id}/media-staging", status_code=http_status.HTTP_204_NO_CONTENT)
@limiter.limit(DELETE_RATE_LIMIT, key_func=_session_key)
async def delete_staged_media(
    client_id: uuid.UUID,
    body: StagedDeleteRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> Response:
    """Remove one staged image or video (a ready token or a pending upload token). Expired tokens are accepted."""
    user_id = await _owner(client_id, current_user, db)
    try:
        staged = media_staging.read_token(body.token, client_id=client_id, user_id=user_id, allow_expired=True)
    except StagingRefused as exc:
        raise _http(exc)
    await media_staging.delete_staged_object(staged.bucket, staged.path)
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)


# ── Plan and create ──────────────────────────────────────────────────────────


@router.post("/{client_id}/media-campaigns/plan", response_model=MediaPlanResponse)
@limiter.limit(PLAN_RATE_LIMIT, key_func=_session_key)
async def plan_media_campaign(
    client_id: uuid.UUID,
    body: MediaPlanRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
) -> MediaPlanResponse:
    """One row per connected platform: the chosen and fitting formats, or the plain reason it does not fit."""
    user_id = await _owner(client_id, current_user, db)
    try:
        files = media_staging.read_ready_tokens(body.items, client_id=client_id, user_id=user_id)
    except StagingRefused as exc:
        raise _http(exc)
    plan = media_campaign.plan_media(await connected_platforms(db, client_id), files)
    # Nobody can connect YouTube before it is set up here, so it is not offered.
    offered = [p for p in plan.unconnected if p["platform"] != youtube_connection.PLATFORM or youtube_connection.is_on()]
    return MediaPlanResponse(platforms=[r.as_dict() for r in plan.rows], unconnected=offered)


@router.post(
    "/{client_id}/media-campaigns",
    response_model=MediaCampaignCreateResponse,
    status_code=http_status.HTTP_201_CREATED,
)
@limiter.limit(CREATE_RATE_LIMIT, key_func=_session_key)
async def create_media_campaign(
    client_id: uuid.UUID,
    body: MediaCampaignCreateRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Request = None,
    response: Response = None,
) -> MediaCampaignCreateResponse:
    """Make a pending social-only Campaign from the staged files; write its post text in the background.

    Every choice is checked again against the plan built from the tokens and
    the Client's connections. At least one chosen platform must take the
    media. Trial and monthly Campaign limits apply; on any refusal nothing is
    created and no copied file is left behind.

    Idempotent: under the Client's create lock, a media Campaign that already
    holds any of these staged files is returned with 200 (no new copies).
    """
    user_id = await _owner(client_id, current_user, db)
    try:
        files = media_staging.read_ready_tokens(body.items, client_id=client_id, user_id=user_id)
    except StagingRefused as exc:
        raise _http(exc)
    # Held until this request commits or rolls back.
    await media_campaign.lock_media_create(db, client_id)
    existing = await media_campaign.find_existing_media_campaign(db, client_id, media_campaign.staged_ids(files))
    if existing is not None and existing.job_id is not None:  # a job always exists; else make a new one
        if response is not None:
            response.status_code = http_status.HTTP_200_OK
        return MediaCampaignCreateResponse(campaign_id=existing.campaign_id, job_id=existing.job_id)
    connected = await connected_platforms(db, client_id)
    plan = media_campaign.plan_media(connected, files)
    try:
        choice = media_campaign.apply_choice(plan, [c.model_dump() for c in body.platforms], list(body.text_only))
    except MediaCampaignRefused as exc:
        raise _http(exc)
    await check_trial_not_expired(user_id, db, "create campaigns")

    async def reserve() -> None:
        # Locks the subscription row; runs after the storage copies (see the service).
        await check_campaign_limit(db, user_id)

    try:
        created = await media_campaign.create_media_campaign(
            db, client_id=client_id, connected=connected, files=files, choice=choice,
            note=body.note.strip(), reserve=reserve,
        )
    except MediaCampaignRefused as exc:
        raise _http(exc)
    logger.info(
        "media campaign created client=%s campaign=%s items=%d platforms=%d text_only=%d",
        client_id, created.campaign.id, len(files), len(choice.selected), len(choice.text_only),
    )
    background_tasks.add_task(run_clip_copy_generation, created.job_id)
    return MediaCampaignCreateResponse(campaign_id=created.campaign.id, job_id=created.job_id)


__all__ = ["router"]
