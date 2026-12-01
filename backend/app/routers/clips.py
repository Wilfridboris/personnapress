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
    ClipCaptionsRequest,
    ClipCropRequest,
    ClipListResponse,
    ClipRangeRequest,
    ClipResponse,
    ClipStatusValue,
    ClipTextRequest,
    ManualClipRequest,
    PauseCleanupRequest,
    SuggestionStatusResponse,
)
from app.services.clipping import clip_review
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
        failure_message=plain_failure_message(failure_code),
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
            status_code=_START_ERROR_STATUS.get(exc.code, 409), detail=_error(exc.code, exc.message)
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
        if reap_if_dead(job):
            await db.commit()
        else:
            await db.rollback()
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
) -> ClipResponse:
    """Restore a discarded clip as accepted (a restored suggestion is kept, never replaced by a new run)."""
    return await _change_status(client_id, recording_id, clip_id, current_user, db, clip_review.restore_clip)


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


__all__ = ["router"]
