"""Clips of a source recording and AI clip suggestions (Epic 31, Story 31.4).

POST /clients/{client_id}/recordings/{recording_id}/clip-suggestions   start (or join) a suggestion run
GET  /clients/{client_id}/recordings/{recording_id}/clip-suggestions   run state, plain failure reason, monthly runs
GET  /clients/{client_id}/recordings/{recording_id}/clips              clips, best score first (?status= filters)
GET  /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}    one clip
PUT  /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/pause-cleanup  turn pause cleanup on or change its threshold (31.6)
DELETE /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/pause-cleanup  turn pause cleanup off (31.6)
POST /clients/{client_id}/recordings/{recording_id}/clips                     manual clip from words or times (31.5)
POST /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/accept    accept (31.5)
POST /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/discard   discard (31.5)
POST /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/restore   restore a discarded clip (31.5)
PUT  /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/range     trim, word-snapped (31.5)
PATCH /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}          title and hook (31.5)
PUT  /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/crop      save the reframe crop (31.7)
DELETE /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/crop    clear it (31.7)
PUT  /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/captions  save caption settings and word corrections (31.8)
DELETE /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/captions clear them (31.8)
GET  /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/export           export record and per-format fit (31.9)
POST /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/export           start: signed upload for the rendered file (31.9)
POST /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/export/confirm   verify the stored file, store its facts (31.9)
POST /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/export/fail      record a plain failure reason (31.9)
POST /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/export/cancel    cancel the export in flight (31.9)
GET  /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/campaign         what "Create Campaign" would do (31.10)
POST /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/campaign         make a Campaign from the export (31.10)

Same prefix as ``app/routers/recordings.py`` and the same ownership helpers:
every route returns 404 for a Client, recording or clip the caller does not
own (CA-7). The LLM is never called on the request path; the run is the
durable ``clip_suggestion`` job (``app/services/clipping/suggestion_job.py``).
Review rules (status machine, snapping, overlap) are in
``app/services/clipping/clip_review.py``. The trim route calls
``recompute_pause_cleanup_for_trim`` after setting the new range and rolls
back with a 422 on ``PauseCleanupError``.
"""
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi import status as http_status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.clips import count_clips, create_manual_clip, get_clip, list_clips
from app.db.repositories.source_transcripts import load_transcript
from app.db.repositories.models import ClipStatus, SourceRecording, SourceRecordingStatus
from app.routers.recordings import _error, _get_owned_recording, _user_id
from app.schemas.clip import (
    ClipCampaignCreateRequest,
    ClipCampaignCreateResponse,
    ClipCampaignPreviewResponse,
    ClipCaptionsRequest,
    ClipExportFailRequest,
    ClipExportRef,
    ClipExportResponse,
    ClipExportStartRequest,
    ClipExportStartResponse,
    ClipCropRequest,
    ClipListResponse,
    ClipRangeRequest,
    ClipRestoreRequest,
    ClipResponse,
    ClipStatusValue,
    ClipTextRequest,
    ManualClipRequest,
    PauseCleanupRequest,
    SuggestionStatusResponse,
)
from app.services.clipping import clip_campaign, clip_export, clip_review
from app.services.clipping.clip_campaign import ClipCampaignRefused
from app.services.subscription_service import check_campaign_limit, check_trial_not_expired
from app.workers.clip_copy import run_clip_copy_generation
from app.services.clipping.clip_export import ExportRefused
from app.services.video_assets import VideoUploadRefused
from app.services.clipping.clip_review import ClipReviewError
from app.services.clipping.captions import out_of_range_corrections, store_captions
from app.services.clipping.reframe import store_crop
from app.services.clipping.pause_cleanup import (
    PauseCleanupError,
    disable_pause_cleanup,
    enable_pause_cleanup,
    recompute_pause_cleanup_for_trim,
)
from app.services.clipping_limits import MAX_CLIPS_PER_RECORDING
from app.services.clipping.suggestion_job import (
    ACTIVE_JOB_STATUSES,
    SuggestionStartError,
    get_latest_suggestion_job,
    plain_failure_message,
    reap_if_dead,
    start_suggestions,
)
from app.services.clipping.suggestion_llm import get_suggestion_llm
from app.services.clipping.suggestion_usage import check_suggestion_allowance
from app.workers.clip_suggestions import run_clip_suggestions

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/clients/{client_id}/recordings", tags=["clips"])

_START_ERROR_STATUS = {
    "TRANSCRIPT_NOT_READY": 409,
    "TRANSCRIPT_TOO_LONG": 422,
    "SUGGESTION_LIMIT": 422,
    "SUGGESTIONS_UNAVAILABLE": 503,
}
_CLIP_NOT_FOUND = _error("CLIP_NOT_FOUND", "Clip not found.")
_CLIP_DISCARDED = _error("CLIP_DISCARDED", "This clip was discarded. Restore it before editing.")
#: Pause cleanup refusals: error code returned to the client.
_CLEANUP_ERROR_CODES = {
    "no_words": "CLEANUP_NO_WORDS",
    "too_short": "CLEANUP_TOO_SHORT",
    "invalid_threshold": "CLEANUP_INVALID_THRESHOLD",
    "invalid_range": "CLEANUP_INVALID_RANGE",
}


async def _suggestion_status(
    db: AsyncSession, recording: SourceRecording, user_id: uuid.UUID
) -> SuggestionStatusResponse:
    job = await get_latest_suggestion_job(db, recording.client_id, recording.id)
    result = (job.result or {}) if job else {}
    transcript_available = recording.status == SourceRecordingStatus.transcribed.value
    failure_code = (result.get("failure_code") or job.error_details or "internal") if job and job.status == "failed" else None
    allowance = await check_suggestion_allowance(db, user_id)
    windows_total = int(result.get("windows_total") or 0)
    return SuggestionStatusResponse(
        recording_id=recording.id,
        transcript_available=transcript_available,
        suggestions_available=transcript_available and get_suggestion_llm().is_configured(),
        job_id=job.id if job else None,
        job_status=job.status if job else None,
        windows_done=min(int(result.get("windows_done") or 0), windows_total),
        windows_total=windows_total,
        suggested_count=await count_clips(
            db, recording.client_id, recording.id, statuses=[ClipStatus.suggested.value]
        ),
        failure_code=failure_code,
        failure_message=plain_failure_message(failure_code, refunded=bool(result.get("refunded"))),
        runs_used=allowance.used_runs,
        runs_limit=allowance.limit_runs,
    )


@router.post(
    "/{recording_id}/clip-suggestions",
    response_model=SuggestionStatusResponse,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def start_clip_suggestions(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> SuggestionStatusResponse:
    """Start a suggestion run, or return the run in progress (one per recording).

    A retry after a failure resumes: windows already answered are not sent again.
    """
    user_id = _user_id(current_user)
    recording = await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
    try:
        job, created = await start_suggestions(db, recording, user_id)
    except SuggestionStartError as exc:
        await db.commit()  # keeps a stale or lost run that was failed on the way
        raise HTTPException(
            status_code=_START_ERROR_STATUS.get(exc.code, 409), detail=_error(exc.code, exc.message, exc.detail)
        )
    await db.commit()
    if created:
        background_tasks.add_task(run_clip_suggestions, job.id)
    return await _suggestion_status(db, recording, user_id)


@router.get("/{recording_id}/clip-suggestions", response_model=SuggestionStatusResponse)
async def get_clip_suggestions_status(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> SuggestionStatusResponse:
    """State of the latest run. A run that died (stale or never started) is failed here, never left running."""
    user_id = _user_id(current_user)
    recording = await _get_owned_recording(client_id, recording_id, current_user, db)
    job = await get_latest_suggestion_job(db, client_id, recording.id)
    if job is not None and job.status in ACTIVE_JOB_STATUSES:
        # Re-read under a row lock so a run finishing right now is never overwritten.
        job = await get_latest_suggestion_job(db, client_id, recording.id, for_update=True)
        reap_if_dead(job)
        # Commit either way to release the row lock: a rollback would expire
        # ``recording`` and reading it below would fail on an async session.
        await db.commit()
    return await _suggestion_status(db, recording, user_id)


@router.get("/{recording_id}/clips", response_model=ClipListResponse)
async def list_recording_clips(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    status: Optional[list[ClipStatusValue]] = Query(default=None),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipListResponse:
    """Clips of the recording, best score first; manual clips without a score follow, by start."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    clips = await list_clips(db, client_id, recording_id, statuses=status)
    return ClipListResponse(recording_id=recording_id, clips=[ClipResponse.model_validate(c) for c in clips])


@router.get("/{recording_id}/clips/{clip_id}", response_model=ClipResponse)
async def get_recording_clip(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    await _get_owned_recording(client_id, recording_id, current_user, db)
    clip = await get_clip(db, client_id, recording_id, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail=_CLIP_NOT_FOUND)
    return ClipResponse.model_validate(clip)


async def _get_editable_clip(
    client_id: uuid.UUID, recording_id: uuid.UUID, clip_id: uuid.UUID, current_user: dict, db: AsyncSession
):
    """The caller's clip, locked for the edit; 404 when foreign or unknown, 409 when discarded."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    clip = await get_clip(db, client_id, recording_id, clip_id, for_update=True)
    if clip is None:
        raise HTTPException(status_code=404, detail=_CLIP_NOT_FOUND)
    if clip.status == ClipStatus.discarded.value:
        raise HTTPException(status_code=409, detail=_CLIP_DISCARDED)
    return clip


@router.put("/{recording_id}/clips/{clip_id}/pause-cleanup", response_model=ClipResponse)
async def set_clip_pause_cleanup(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: PauseCleanupRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Remove pauses longer than the threshold (default 0.6 s). The clip is unchanged on a refusal."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    # Read the transcript before locking the clip, so the row lock stays short.
    transcript = await load_transcript(db, client_id, recording_id)
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    try:
        changed = await enable_pause_cleanup(db, clip, body.threshold_seconds, transcript=transcript)
    except PauseCleanupError as exc:
        await db.rollback()
        logger.info("pause cleanup refused clip=%s code=%s", clip_id, exc.code)
        raise HTTPException(
            status_code=422, detail=_error(_CLEANUP_ERROR_CODES.get(exc.code, "CLEANUP_FAILED"), exc.message)
        )
    response = ClipResponse.model_validate(clip)
    await db.commit()
    if changed:
        logger.info("pause cleanup set clip=%s threshold=%s", clip_id, response.pause_threshold)
    return response


@router.delete("/{recording_id}/clips/{clip_id}/pause-cleanup", response_model=ClipResponse)
async def delete_clip_pause_cleanup(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Turn pause cleanup off: the clip plays its continuous range again."""
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    changed = disable_pause_cleanup(clip)
    response = ClipResponse.model_validate(clip)
    await db.commit()
    if changed:
        logger.info("pause cleanup off clip=%s", clip_id)
    return response


# ── Reframe crop (Story 31.7) ─────────────────────────────────────────────────


@router.put("/{recording_id}/clips/{clip_id}/crop", response_model=ClipResponse)
async def set_clip_crop(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipCropRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Store the crop (aspect, auto path or manual position). The path is computed in the browser."""
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    changed = store_crop(clip, body.stored())
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info(
            "clip crop set clip=%s aspect=%s mode=%s keyframes=%d", clip_id, body.aspect, body.mode, len(body.path)
        )
    return response


@router.delete("/{recording_id}/clips/{clip_id}/crop", response_model=ClipResponse)
async def delete_clip_crop(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Clear the crop: the export falls back to a centre crop at 9:16."""
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    changed = store_crop(clip, None)
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info("clip crop cleared clip=%s", clip_id)
    return response


# ── Captions (Story 31.8) ────────────────────────────────────────────────────


@router.put("/{recording_id}/clips/{clip_id}/captions", response_model=ClipResponse)
async def set_clip_captions(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipCaptionsRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Store caption settings and word corrections. Timing and the transcript never change."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    # Read the transcript before locking the clip, so the row lock stays short.
    transcript = await load_transcript(db, client_id, recording_id) if body.corrections else None
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    if body.corrections and transcript is None:
        await db.rollback()
        raise _review_http(ClipReviewError("TRANSCRIPT_NOT_READY"))
    if transcript is not None:
        outside = out_of_range_corrections(
            body.corrections, transcript.word_range(clip.start_seconds, clip.end_seconds)
        )
        if outside:
            await db.rollback()
            raise HTTPException(
                status_code=422,
                detail=_error("CAPTION_WORD_OUT_OF_RANGE", "A corrected word is not part of this clip."),
            )
    changed = store_captions(clip, body.stored())
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info(
            "clip captions set clip=%s enabled=%s style=%s corrections=%d",
            clip_id,
            body.enabled,
            body.style,
            len(body.corrections),
        )
    return response


@router.delete("/{recording_id}/clips/{clip_id}/captions", response_model=ClipResponse)
async def delete_clip_captions(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Clear captions and every correction: the clip exports without captions."""
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    changed = store_captions(clip, None)
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info("clip captions cleared clip=%s", clip_id)
    return response


# ── Review and trim (Story 31.5) ─────────────────────────────────────────────

#: HTTP status per review refusal code (everything else is 422).
_REVIEW_ERROR_STATUS = {"CLIP_DISCARDED": 409, "TRANSCRIPT_NOT_READY": 409}


def _review_http(exc: ClipReviewError) -> HTTPException:
    return HTTPException(status_code=_REVIEW_ERROR_STATUS.get(exc.code, 422), detail=_error(exc.code, exc.message))


async def _transcript_or_409(db: AsyncSession, client_id: uuid.UUID, recording_id: uuid.UUID):
    transcript = await load_transcript(db, client_id, recording_id)
    if transcript is None:
        raise _review_http(ClipReviewError("TRANSCRIPT_NOT_READY"))
    return transcript


async def _finish(db: AsyncSession, changed: bool) -> None:
    """Commit a change; otherwise roll back, which only releases the row lock."""
    if changed:
        await db.commit()
    else:
        await db.rollback()


async def _change_status(client_id, recording_id, clip_id, current_user, db, change) -> ClipResponse:
    await _get_owned_recording(client_id, recording_id, current_user, db)
    clip = await get_clip(db, client_id, recording_id, clip_id, for_update=True)
    if clip is None:
        raise HTTPException(status_code=404, detail=_CLIP_NOT_FOUND)
    try:
        changed = change(clip)
    except ClipReviewError as exc:
        await db.rollback()
        raise _review_http(exc)
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info("clip status clip=%s status=%s", clip_id, response.status)
    return response


@router.post("/{recording_id}/clips/{clip_id}/accept", response_model=ClipResponse)
async def accept_recording_clip(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Accept a suggested clip (no change when already accepted; 409 when discarded)."""
    return await _change_status(client_id, recording_id, clip_id, current_user, db, clip_review.accept_clip)


@router.post("/{recording_id}/clips/{clip_id}/discard", response_model=ClipResponse)
async def discard_recording_clip(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Discard a clip. It stays listed (and keeps new suggestions off its range) until restored."""
    return await _change_status(client_id, recording_id, clip_id, current_user, db, clip_review.discard_clip)


@router.post("/{recording_id}/clips/{clip_id}/restore", response_model=ClipResponse)
async def restore_recording_clip(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    body: Optional[ClipRestoreRequest] = None,
) -> ClipResponse:
    """Restore a discarded clip.

    No body, or ``{"to": "accepted"}``: kept (a restored suggestion is never
    replaced by a new run). ``{"to": "suggested"}``: the Undo of a discard made
    from "To review", back to review only for an untouched suggestion; a clip
    holding any user work (or a manual clip) comes back accepted. A clip that
    is not discarded is returned unchanged.
    """
    to = body.to if body is not None else ClipStatus.accepted.value
    return await _change_status(
        client_id, recording_id, clip_id, current_user, db, lambda clip: clip_review.restore_clip(clip, to)
    )


@router.put("/{recording_id}/clips/{clip_id}/range", response_model=ClipResponse)
async def trim_recording_clip(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipRangeRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Change the start and end: snapped to whole words, 15 to 90 seconds; pause cleanup follows."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    # Read the transcript before locking the clip, so the row lock stays short.
    transcript = await _transcript_or_409(db, client_id, recording_id)
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    try:
        start, end = clip_review.snap_and_bound(transcript, body.start_seconds, body.end_seconds)
        changed = clip_review.set_range(clip, start, end)
        if changed:
            await recompute_pause_cleanup_for_trim(db, clip, transcript=transcript)
    except ClipReviewError as exc:
        await db.rollback()
        raise _review_http(exc)
    except PauseCleanupError as exc:
        await db.rollback()
        logger.info("trim refused by pause cleanup clip=%s code=%s", clip_id, exc.code)
        raise HTTPException(
            status_code=422, detail=_error(_CLEANUP_ERROR_CODES.get(exc.code, "CLEANUP_FAILED"), exc.message)
        )
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info("clip trimmed clip=%s start=%s end=%s", clip_id, start, end)
    return response


@router.patch("/{recording_id}/clips/{clip_id}", response_model=ClipResponse)
async def edit_recording_clip(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipTextRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Edit the title and hook (no emoji, em dash or double hyphen; 80 and 160 characters)."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    try:
        title = clip_review.clean_title(body.title) if body.title is not None else None
        hook_set = "hook" in body.model_fields_set
        hook = clip_review.clean_hook(body.hook) if hook_set else None
    except ClipReviewError as exc:
        raise _review_http(exc)
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    changed = clip_review.set_text(clip, title=title, hook=hook, hook_set=hook_set)
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info("clip text edited clip=%s", clip_id)
    return response


@router.post("/{recording_id}/clips", response_model=ClipResponse, status_code=http_status.HTTP_201_CREATED)
async def create_recording_clip(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    body: ManualClipRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Make a clip from a transcript selection (words) or a time range. Same snapping and bounds as trim."""
    user_id = _user_id(current_user)
    await _get_owned_recording(client_id, recording_id, current_user, db)
    transcript = await _transcript_or_409(db, client_id, recording_id)
    try:
        if body.first_word is not None:
            start, end = clip_review.range_for_words(transcript, body.first_word, body.last_word)
        else:
            start, end = body.start_seconds, body.end_seconds
        start, end = clip_review.snap_and_bound(transcript, start, end)
        title = clip_review.manual_title(body.title, transcript, start, end)
        hook = clip_review.clean_hook(body.hook)
    except ClipReviewError as exc:
        raise _review_http(exc)
    # The recording row lock serialises creates, so the cap holds under parallel requests.
    await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
    if await count_clips(db, client_id, recording_id) >= MAX_CLIPS_PER_RECORDING:
        await db.rollback()
        raise _review_http(ClipReviewError("CLIP_LIMIT"))
    clip = create_manual_clip(
        db, client_id=client_id, recording_id=recording_id, user_id=user_id,
        start=start, end=end, title=title, hook=hook,
    )
    await db.flush()
    response = ClipResponse.model_validate(clip)
    await db.commit()
    logger.info("manual clip created clip=%s recording=%s", clip.id, recording_id)
    return response


# ── Export (Story 31.9) ──────────────────────────────────────────────────────

_EXPORT_GONE = ExportRefused(
    "EXPORT_NOT_IN_PROGRESS", "This export is no longer in progress. Export the clip again.", 409
)


def _export_http(exc: ExportRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=_error(exc.code, exc.message))


async def _get_owned_clip_locked(client_id, recording_id, clip_id, current_user, db):
    """The caller's clip, locked; 404 when foreign or unknown. A discarded clip is allowed (finishing steps)."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    clip = await get_clip(db, client_id, recording_id, clip_id, for_update=True)
    if clip is None:
        raise HTTPException(status_code=404, detail=_CLIP_NOT_FOUND)
    return clip


@router.get("/{recording_id}/clips/{clip_id}/export", response_model=ClipExportResponse)
async def get_clip_export(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipExportResponse:
    """The export record and, once exported, its fit for the Client's connected video formats."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    clip = await get_clip(db, client_id, recording_id, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail=_CLIP_NOT_FOUND)
    return ClipExportResponse(clip=ClipResponse.model_validate(clip), fits=await clip_export.export_fits(db, clip))


@router.post("/{recording_id}/clips/{clip_id}/export", response_model=ClipExportStartResponse)
async def start_clip_export(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipExportStartRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipExportStartResponse:
    """Start an export: suggested or accepted clips only; one in flight at a time (409 until it expires)."""
    clip = await _get_editable_clip(client_id, recording_id, clip_id, current_user, db)
    try:
        export_id = clip_export.start_export(
            clip,
            byte_size=body.byte_size,
            quality=body.quality,
            target=body.target,
            facts=body.render_facts(),
            rendered_edit=body.rendered_edit,
        )
    except ExportRefused as exc:
        await db.rollback()
        raise _export_http(exc)
    response = ClipResponse.model_validate(clip)
    await db.commit()
    logger.info("clip export started clip=%s export=%s quality=%s", clip_id, export_id, body.quality)
    try:
        upload = await clip_export.sign_export_upload(clip)
    except ExportRefused as exc:
        # No upload was handed out: fail the export so it is never left in flight.
        await _fail_and_delete(db, client_id, recording_id, clip_id, export_id, "upload_failed", exc.message)
        raise _export_http(exc)
    return ClipExportStartResponse(export_id=export_id, clip=response, upload=upload)


async def _fail_and_delete(db, client_id, recording_id, clip_id, export_id, code, reason) -> None:
    """Fail the export if it is still the current one, then delete its object (after the commit)."""
    locked = await get_clip(db, client_id, recording_id, clip_id, for_update=True)
    current = locked is not None and clip_export.is_current(locked, export_id)
    path = clip_export.fail_export(locked, export_id, code=code, reason=reason) if current else None
    await _delete_object(locked, path)
    await _finish(db, current)


async def _delete_object(clip, path) -> None:
    """Delete the export object while the row is locked; keep ``pending_delete_path`` only when that failed."""
    if path and await clip_export.delete_export_object(path):
        clip_export.clear_pending_delete(clip, path)


@router.post("/{recording_id}/clips/{clip_id}/export/confirm", response_model=ClipExportResponse)
async def confirm_clip_export(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipExportRef,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipExportResponse:
    """Verify the uploaded file (size, MP4 boxes), store its facts and public URL, return the per-format fit.

    The row lock is released while Storage is read. A temporary storage error
    (503) keeps the export in flight so the confirm can be retried; any other
    refusal fails the export and deletes the object.
    """
    clip = await _get_owned_clip_locked(client_id, recording_id, clip_id, current_user, db)
    try:
        path, declared = clip_export.confirm_target(clip, body.export_id)
    except ExportRefused as exc:
        expired = exc.code == "EXPORT_EXPIRED"
        stale_path = clip_export.fail_export(clip, body.export_id, code="expired", reason=exc.message) if expired else None
        await _delete_object(clip, stale_path)
        await _finish(db, expired)
        raise _export_http(exc)
    render = dict(clip_export.export_record(clip).get("render") or {})
    await db.rollback()  # release the row lock during the Storage reads (expires the instance)

    try:
        facts = await clip_export.verify_export(path, declared)
        clip_export.check_against_render(render, facts)
    except VideoUploadRefused as exc:
        if not exc.retryable:
            await _fail_and_delete(db, client_id, recording_id, clip_id, body.export_id, "check_failed", exc.message)
        raise _export_http(clip_export.refusal_from_video(exc))

    clip = await _get_owned_clip_locked(client_id, recording_id, clip_id, current_user, db)
    if not clip_export.finish_export(clip, body.export_id, facts):
        await db.rollback()
        raise _export_http(_EXPORT_GONE)
    response = ClipResponse.model_validate(clip)
    await db.commit()
    logger.info("clip export confirmed clip=%s export=%s stale=%s", clip_id, body.export_id, response.export_stale)
    # The new file is verified: earlier export objects of this clip go now (best effort).
    await clip_export.delete_clip_objects(clip, keep=path)
    return ClipExportResponse(clip=response, fits=await clip_export.export_fits(db, clip))


@router.post("/{recording_id}/clips/{clip_id}/export/fail", response_model=ClipResponse)
async def fail_clip_export(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipExportFailRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Record a failure with a plain reason; the stored object is deleted. A stale export id changes nothing."""
    clip = await _get_owned_clip_locked(client_id, recording_id, clip_id, current_user, db)
    changed = clip_export.is_current(clip, body.export_id)
    path = clip_export.fail_export(clip, body.export_id, code=body.code, reason=body.reason)
    await _delete_object(clip, path)
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info("clip export failed clip=%s export=%s code=%s", clip_id, body.export_id, body.code)
    return response


@router.post("/{recording_id}/clips/{clip_id}/export/cancel", response_model=ClipResponse)
async def cancel_clip_export(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipExportRef,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipResponse:
    """Cancel the export in flight; the stored object is deleted. A stale export id changes nothing."""
    clip = await _get_owned_clip_locked(client_id, recording_id, clip_id, current_user, db)
    changed = clip_export.is_current(clip, body.export_id)
    path = clip_export.cancel_export(clip, body.export_id)
    await _delete_object(clip, path)
    response = ClipResponse.model_validate(clip)
    await _finish(db, changed)
    if changed:
        logger.info("clip export cancelled clip=%s export=%s", clip_id, body.export_id)
    return response


__all__ = ["router"]


# ── Clip to Campaign (Story 31.10) ───────────────────────────────────────────


def _campaign_http(exc: ClipCampaignRefused) -> HTTPException:
    detail = _error(exc.code, exc.message)
    if exc.campaign_id is not None:
        detail["error"]["detail"] = {"campaign_id": str(exc.campaign_id)}
    return HTTPException(status_code=exc.status, detail=detail)


@router.get("/{recording_id}/clips/{clip_id}/campaign", response_model=ClipCampaignPreviewResponse)
async def get_clip_campaign(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClipCampaignPreviewResponse:
    """The linked Campaign, or which platforms would get the video and which are skipped and why."""
    await _get_owned_recording(client_id, recording_id, current_user, db)
    clip = await get_clip(db, client_id, recording_id, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail=_CLIP_NOT_FOUND)
    return ClipCampaignPreviewResponse.model_validate(
        {**(await clip_campaign.preview(db, clip)), "clip": ClipResponse.model_validate(clip)}
    )


@router.post(
    "/{recording_id}/clips/{clip_id}/campaign",
    response_model=ClipCampaignCreateResponse,
    status_code=http_status.HTTP_201_CREATED,
)
async def create_clip_campaign(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    body: Optional[ClipCampaignCreateRequest] = None,
) -> ClipCampaignCreateResponse:
    """Make a pending social-only Campaign from an exported, fresh clip; draft its text in the background.

    Story 31.12: ``body.platforms`` lists the platforms the user ticked; each
    must be connected for this Client (checked against the plan built from the
    Client's connections, never trusted from the browser). Platforms the video
    fits get the video; others chosen get the post text only; unchosen
    platforms get nothing. Omitted keeps the default (every platform the
    video fits, but not YouTube). At least one chosen platform must take the video.

    The clip row lock makes concurrent clicks safe: the second waits, then sees
    the link and gets 409 ``CLIP_ALREADY_IN_CAMPAIGN`` with the Campaign id. A
    deleted Campaign clears ``clips.campaign_id`` (``ON DELETE SET NULL``), so a
    new one may then be made.
    """
    user_id = _user_id(current_user)
    clip = await _get_owned_clip_locked(client_id, recording_id, clip_id, current_user, db)
    try:
        source = clip_campaign.check_clip(clip)
    except ClipCampaignRefused as exc:
        await db.rollback()
        raise _campaign_http(exc)
    await check_trial_not_expired(user_id, db, "create campaigns")
    plan = clip_campaign.plan_platforms(
        await clip_campaign.connected_platforms(db, client_id), source["video"]
    )
    try:
        plan = clip_campaign.apply_selection(plan, body.platforms if body is not None else None)
    except ClipCampaignRefused as exc:
        await db.rollback()
        raise _campaign_http(exc)

    async def reserve() -> None:
        # Locks the subscription row; runs after the storage copy (see the service).
        await check_campaign_limit(db, user_id)

    try:
        created = await clip_campaign.create_campaign_from_clip(
            db, clip, source=source, plan=plan, reserve=reserve
        )
    except ClipCampaignRefused as exc:
        await db.rollback()
        raise _campaign_http(exc)
    logger.info(
        "clip campaign created clip=%s campaign=%s platforms=%d text_only=%d skipped=%d",
        clip_id, created.campaign.id, len(plan.selected), len(plan.text_only), len(plan.skipped),
    )
    background_tasks.add_task(run_clip_copy_generation, created.job_id)
    return ClipCampaignCreateResponse(
        campaign_id=created.campaign.id,
        job_id=created.job_id,
        platforms=plan.selected,
        text_only=plan.text_only,
        skipped=plan.skipped,
        clip=ClipResponse.model_validate(clip),
    )
