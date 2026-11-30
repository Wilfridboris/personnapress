"""Clips of a source recording and AI clip suggestions (Epic 31, Story 31.4).

POST /clients/{client_id}/recordings/{recording_id}/clip-suggestions   start (or join) a suggestion run
GET  /clients/{client_id}/recordings/{recording_id}/clip-suggestions   run state, plain failure reason, monthly runs
GET  /clients/{client_id}/recordings/{recording_id}/clips              clips, best score first (?status= filters)
GET  /clients/{client_id}/recordings/{recording_id}/clips/{clip_id}    one clip

Same prefix as ``app/routers/recordings.py`` and the same ownership helpers:
every route returns 404 for a Client, recording or clip the caller does not
own (CA-7). The LLM is never called on the request path; the run is the
durable ``clip_suggestion`` job (``app/services/clipping/suggestion_job.py``).
Story 31.5 adds accept, discard, trim and manual clips here; 31.6 adds pause
cleanup.
"""
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi import status as http_status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.clips import count_clips, get_clip, list_clips
from app.db.repositories.models import ClipStatus, SourceRecording, SourceRecordingStatus
from app.routers.recordings import _error, _get_owned_recording, _user_id
from app.schemas.clip import ClipListResponse, ClipResponse, ClipStatusValue, SuggestionStatusResponse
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


__all__ = ["router"]
