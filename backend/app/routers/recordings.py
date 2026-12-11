"""Source recordings for the Video Clipping Studio (Epic 31, Story 31.2).

GET    /clients/{client_id}/recordings/limits                          limits for this user
GET    /clients/{client_id}/recordings                                 list (newest first)
POST   /clients/{client_id}/recordings                                 create from probed metadata (200 if the fingerprint already exists)
GET    /clients/{client_id}/recordings/match?fingerprint=&file_name=   fingerprint match plus same-name mismatches
GET    /clients/{client_id}/recordings/{recording_id}                  one recording
POST   /clients/{client_id}/recordings/{recording_id}/audio/upload-targets     declare parts, get signed upload URLs
POST   /clients/{client_id}/recordings/{recording_id}/audio/parts/{index}/confirm  check the stored object
POST   /clients/{client_id}/recordings/{recording_id}/audio/complete   every part confirmed -> audio_ready
POST   /clients/{client_id}/recordings/{recording_id}/audio/abandon    cancel: delete audio, -> failed
DELETE /clients/{client_id}/recordings/{recording_id}                  delete row and audio
POST   /clients/{client_id}/recordings/{recording_id}/transcription    start (or join) transcription (Story 31.3)
GET    /clients/{client_id}/recordings/{recording_id}/transcription    job state, parts done, plain failure reason
GET    /clients/{client_id}/recordings/{recording_id}/transcript       words by time range or page

Only metadata and extracted audio reach the server; the video never does
(D-2). The browser uploads audio straight to private storage with signed URLs
for paths the server chooses, so audio bytes never pass through the API host.
Every route returns 404 for a Client or recording the caller does not own
(CA-7). See ``app/services/recordings.py`` for the state machine.
"""
import asyncio
import logging
import uuid
from dataclasses import replace
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from fastapi import status as http_status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import CHOOSE_PLAN_PATH
from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.clients import get_client
from app.db.repositories.clips import (
    CLIP_COUNT_KEYS,
    RECORDING_CAMPAIGN_LIMIT,
    campaigns_by_recording,
    clip_counts_by_recording,
)
from app.db.repositories.models import Client, SourceRecording, SourceRecordingStatus, utcnow
from app.db.repositories.source_transcripts import get_transcript_row
from app.db.repositories.source_recordings import (
    count_recordings,
    get_recording,
    get_recording_by_fingerprint,
    list_recordings,
    list_same_name_recordings,
)
from app.integrations import supabase_storage
from app.services.campaign_title import campaign_list_title
from app.schemas.recording import (
    FINGERPRINT_PATTERN,
    AudioUploadPlan,
    RecordingCreate,
    RecordingLimitsResponse,
    RecordingCampaignLink,
    RecordingListResponse,
    RecordingMatchResponse,
    RecordingResponse,
    TranscriptionStartRequest,
    TranscriptionStatusResponse,
    TranscriptResponse,
    TranscriptSegmentResponse,
    TranscriptWord,
    UploadTarget,
    UploadTargetsResponse,
)
from app.services.clipping.clip_export import delete_recording_exports
from app.services.clipping.usage_limits import duration_limit_message, recording_usage_notice
from app.services.clipping_limits import (
    AUDIO_FORMATS,
    AUDIO_SAMPLE_RATE,
    MAX_RECORDINGS_PER_CLIENT,
    DEFAULT_CLIPPING_LIMITS,
    ClippingLimits,
    get_clipping_limits,
)
from app.services.recordings import (
    RECORDING_AUDIO_BUCKET,
    delete_audio_objects,
    UPLOADABLE_STATUSES,
    InvalidTransitionError,
    part_object_path,
    release_recording_audio,
    transition,
)

from app.services.transcription import UnknownTranscriptionProviderError
from app.services.transcription.job import (
    TranscriptionStartError,
    count_done_parts,
    get_latest_transcription_job,
    plain_failure_message,
    reap_if_stale,
    start_transcription,
)
from app.services.transcription.store import StoredTranscript
from app.workers.recording_transcription import run_recording_transcription

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/clients/{client_id}/recordings", tags=["recordings"])

S = SourceRecordingStatus

#: Allowed drift between the declared parts' total length and the probed
#: duration (container durations and audio track lengths differ slightly).
DURATION_TOLERANCE_SECONDS = 5.0
#: Part starts must line up with the previous part's end to this precision.
OFFSET_TOLERANCE_SECONDS = 1e-6


def _error(code: str, message: str, detail: Optional[dict] = None) -> dict:
    return {"error": {"code": code, "message": message, "detail": detail or {}}}


_INVALID_SESSION = _error("INVALID_SESSION", "Invalid session.")
_CLIENT_NOT_FOUND = _error("CLIENT_NOT_FOUND", "Client not found.")
_RECORDING_NOT_FOUND = _error("RECORDING_NOT_FOUND", "Recording not found.")
_STORAGE_UNAVAILABLE = _error(
    "STORAGE_UNAVAILABLE", "Audio uploads are not available right now. Try again later."
)


def _user_id(current_user: dict) -> uuid.UUID:
    try:
        return uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)


async def _get_owned_client(client_id: uuid.UUID, current_user: dict, db: AsyncSession) -> Client:
    """The caller's Client, else 404 (a foreign Client is indistinguishable from none)."""
    user_id = _user_id(current_user)
    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_CLIENT_NOT_FOUND)
    return client


async def _get_owned_recording(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    current_user: dict,
    db: AsyncSession,
    *,
    for_update: bool = False,
) -> SourceRecording:
    await _get_owned_client(client_id, current_user, db)
    recording = await get_recording(db, client_id, recording_id, for_update=for_update)
    if recording is None:
        raise HTTPException(status_code=404, detail=_RECORDING_NOT_FOUND)
    return recording


def _duration_limit_message(limits: ClippingLimits) -> str:
    """Story 31.11: names the plan and points to choosing one."""
    return duration_limit_message(limits)


def _duration_limit_detail(limits: ClippingLimits) -> dict:
    return {
        "plan": limits.plan_key,
        "max_recording_seconds": limits.max_recording_seconds,
        "upgrade_url": CHOOSE_PLAN_PATH,
    }


def _transition(recording: SourceRecording, target: str, *, reason: Optional[str] = None) -> None:
    try:
        transition(recording, target, reason=reason)
    except InvalidTransitionError:
        raise HTTPException(
            status_code=409,
            detail=_error("RECORDING_STATE_CONFLICT", "This recording changed meanwhile. Reload and try again."),
        )


def _response(recording: SourceRecording) -> RecordingResponse:
    return RecordingResponse.model_validate(recording)


# ── Read ─────────────────────────────────────────────────────────────────────


@router.get("/limits", response_model=RecordingLimitsResponse)
async def get_recording_limits(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RecordingLimitsResponse:
    """Limits the browser checks before extracting (the server enforces them again)."""
    await _get_owned_client(client_id, current_user, db)
    limits = await get_clipping_limits(db, _user_id(current_user))
    return RecordingLimitsResponse(
        max_recording_seconds=limits.max_recording_seconds,
        max_audio_part_bytes=limits.max_audio_part_bytes,
        max_audio_parts=limits.max_audio_parts,
        max_audio_part_seconds=limits.max_audio_part_seconds,
        sample_rate=AUDIO_SAMPLE_RATE,
    )


@router.get("", response_model=RecordingListResponse)
async def list_client_recordings(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RecordingListResponse:
    await _get_owned_client(client_id, current_user, db)
    recordings = await list_recordings(db, client_id)
    recording_ids = [r.id for r in recordings]
    counts = await clip_counts_by_recording(db, client_id, recording_ids)
    linked = await campaigns_by_recording(db, client_id, recording_ids)
    zero = dict.fromkeys(CLIP_COUNT_KEYS, 0)
    items = []
    for r in recordings:
        item = _response(r)
        item.clip_counts = {**zero, **counts.get(r.id, {})}
        campaigns = linked.get(r.id, [])
        item.campaigns = [
            RecordingCampaignLink(id=c.id, title=campaign_list_title(c))
            for c in campaigns[:RECORDING_CAMPAIGN_LIMIT]
        ]
        item.campaign_count = len(campaigns)
        items.append(item)
    return RecordingListResponse(items=items)


@router.get("/match", response_model=RecordingMatchResponse)
async def match_recording(
    client_id: uuid.UUID,
    fingerprint: str = Query(pattern=FINGERPRINT_PATTERN),
    file_name: Optional[str] = Query(default=None, max_length=255),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RecordingMatchResponse:
    """Find this Client's recording for a re-selected file.

    ``same_name`` holds recordings with the same file name but different
    content, so the UI can say the file has changed instead of silently
    starting over.
    """
    await _get_owned_client(client_id, current_user, db)
    match = await get_recording_by_fingerprint(db, client_id, fingerprint)
    same_name: list[SourceRecording] = []
    if match is None and file_name:
        same_name = await list_same_name_recordings(db, client_id, file_name.strip(), fingerprint)
    return RecordingMatchResponse(
        recording=_response(match) if match else None,
        same_name=[_response(r) for r in same_name],
    )


@router.get("/{recording_id}", response_model=RecordingResponse)
async def get_client_recording(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RecordingResponse:
    return _response(await _get_owned_recording(client_id, recording_id, current_user, db))


# ── Create ───────────────────────────────────────────────────────────────────


@router.post("", response_model=RecordingResponse, status_code=http_status.HTTP_201_CREATED)
async def create_recording(
    client_id: uuid.UUID,
    body: RecordingCreate,
    response: Response,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RecordingResponse:
    """Register a probed local recording. An existing fingerprint returns 200 with that row."""
    client = await _get_owned_client(client_id, current_user, db)
    user_id = _user_id(current_user)

    if not body.has_audio:
        raise HTTPException(
            status_code=422,
            detail=_error("NO_AUDIO_TRACK", "This recording has no sound, so it cannot be transcribed."),
        )
    if body.fingerprint.split(":")[1] != str(body.byte_size):
        raise HTTPException(
            status_code=422,
            detail=_error("FINGERPRINT_MISMATCH", "The file details do not match. Select the file again."),
        )

    # Story 31.11: a recording that already exists reopens whatever the plan
    # says today (a downgrade or a failed plan lookup never locks out work
    # that was accepted); only a new recording is held to the plan's maximum.
    existing = await get_recording_by_fingerprint(db, client.id, body.fingerprint)
    if existing is not None:
        response.status_code = http_status.HTTP_200_OK
        return await _with_usage_notice(db, user_id, existing)

    limits = await get_clipping_limits(db, user_id)
    if body.duration_seconds > limits.max_recording_seconds:
        raise HTTPException(
            status_code=422,
            detail=_error("DURATION_LIMIT", _duration_limit_message(limits), _duration_limit_detail(limits)),
        )

    if await count_recordings(db, client.id) >= MAX_RECORDINGS_PER_CLIENT:
        raise HTTPException(
            status_code=422,
            detail=_error(
                "RECORDING_LIMIT",
                f"This client already has {MAX_RECORDINGS_PER_CLIENT} recordings. Delete one before adding another.",
            ),
        )

    recording = SourceRecording(
        client_id=client.id,
        user_id=user_id,
        **body.model_dump(),
    )
    db.add(recording)
    try:
        await db.commit()
    except IntegrityError:
        # The same file was registered concurrently: return that row.
        await db.rollback()
        existing = await get_recording_by_fingerprint(db, client.id, body.fingerprint)
        if existing is None:
            raise
        response.status_code = http_status.HTTP_200_OK
        return await _with_usage_notice(db, user_id, existing)
    await db.refresh(recording)
    return await _with_usage_notice(db, user_id, recording)


_NO_NOTICE_STATUSES = frozenset({SourceRecordingStatus.transcribed.value, SourceRecordingStatus.transcribing.value})


async def _with_usage_notice(db: AsyncSession, user_id: uuid.UUID, recording: SourceRecording) -> RecordingResponse:
    """Story 31.11: warn (never block) when the recording needs more transcription than is left."""
    payload = _response(recording)
    # A finished or running transcription needs nothing more (a running one
    # already holds its own reservation, which must not count against itself).
    if recording.status in _NO_NOTICE_STATUSES:
        return payload
    try:
        payload.usage_notice = await recording_usage_notice(db, user_id, float(recording.duration_seconds))
    except Exception:  # noqa: BLE001 - a warning must never break opening a recording
        logger.exception("usage notice failed recording=%s", recording.id)
    return payload


# ── Audio upload ─────────────────────────────────────────────────────────────


def _validate_plan(plan: AudioUploadPlan, recording: SourceRecording, limits: ClippingLimits) -> None:
    def bad(code: str, message: str) -> HTTPException:
        return HTTPException(status_code=422, detail=_error(code, message))

    if plan.sample_rate != AUDIO_SAMPLE_RATE:
        raise bad("AUDIO_PLAN_INVALID", "The prepared audio is not in the expected format.")
    if len(plan.parts) > limits.max_audio_parts:
        raise bad("AUDIO_PLAN_INVALID", "The prepared audio has too many parts.")
    expected_start = 0.0
    for position, part in enumerate(sorted(plan.parts, key=lambda p: p.index)):
        if part.index != position:
            raise bad("AUDIO_PLAN_INVALID", "The prepared audio parts are not in order.")
        if abs(part.start_seconds - expected_start) > OFFSET_TOLERANCE_SECONDS:
            raise bad("AUDIO_PLAN_INVALID", "The prepared audio parts do not line up.")
        if part.duration_seconds > limits.max_audio_part_seconds:
            raise bad("AUDIO_PLAN_INVALID", "A prepared audio part is too long.")
        if part.byte_size > limits.max_audio_part_bytes:
            raise bad("AUDIO_PART_TOO_LARGE", "A prepared audio part is too large to transcribe.")
        expected_start = part.start_seconds + part.duration_seconds
    if expected_start > recording.duration_seconds + DURATION_TOLERANCE_SECONDS:
        raise bad("AUDIO_PLAN_INVALID", "The prepared audio is longer than the recording.")
    if expected_start < recording.duration_seconds - DURATION_TOLERANCE_SECONDS:
        raise bad("AUDIO_PLAN_INVALID", "The prepared audio does not cover the whole recording.")
    # The plan's maximum was checked when the recording was created; here only
    # the pipeline's technical cap applies, so a later downgrade or a failed
    # plan lookup never blocks finishing the upload of an accepted recording.
    if expected_start > DEFAULT_CLIPPING_LIMITS.max_recording_seconds + DURATION_TOLERANCE_SECONDS:
        limits = replace(limits, max_recording_seconds=DEFAULT_CLIPPING_LIMITS.max_recording_seconds)
        raise HTTPException(
            status_code=422,
            detail=_error("DURATION_LIMIT", _duration_limit_message(limits), _duration_limit_detail(limits)),
        )


def _same_plan(recording: SourceRecording, plan: AudioUploadPlan) -> bool:
    if recording.audio_format != plan.format or recording.audio_part_count != len(plan.parts):
        return False
    stored = {p.get("index"): p for p in recording.audio_parts or [] if isinstance(p, dict)}
    for part in plan.parts:
        old = stored.get(part.index)
        if (
            old is None
            or abs(float(old.get("start_seconds", -1)) - part.start_seconds) > OFFSET_TOLERANCE_SECONDS
            or abs(float(old.get("duration_seconds", -1)) - part.duration_seconds) > OFFSET_TOLERANCE_SECONDS
        ):
            return False
    return True


@router.post("/{recording_id}/audio/upload-targets", response_model=UploadTargetsResponse)
async def issue_upload_targets(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    plan: AudioUploadPlan,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> UploadTargetsResponse:
    """Store the part plan and return signed upload URLs for parts not yet confirmed.

    Calling it again with the same plan resumes: confirmed parts are kept and
    get no new target. A different plan (other format or boundaries) starts
    the audio over.
    """
    recording = await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
    if recording.status not in UPLOADABLE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=_error("RECORDING_NOT_UPLOADABLE", "The audio for this recording is already prepared."),
        )
    limits = await get_clipping_limits(db, _user_id(current_user))
    _validate_plan(plan, recording, limits)
    if not supabase_storage.storage_configured():
        raise HTTPException(status_code=503, detail=_STORAGE_UNAVAILABLE)

    content_type, extension = AUDIO_FORMATS[plan.format]
    if _same_plan(recording, plan):
        by_index = {p["index"]: p for p in recording.audio_parts}
        parts = []
        for part in plan.parts:
            old = by_index[part.index]
            keep = bool(old.get("confirmed_at")) and old.get("byte_size") == part.byte_size
            parts.append({**old, "byte_size": part.byte_size, "confirmed_at": old.get("confirmed_at") if keep else None})
    else:
        if recording.audio_parts:
            # A different plan starts over. Commit the cleared bookkeeping
            # before anything else can fail, so no row ever lists confirmed
            # parts whose objects were just deleted.
            await release_recording_audio(recording, reason="deleted")
            await db.commit()
        parts = [
            {
                "index": part.index,
                "start_seconds": part.start_seconds,
                "duration_seconds": part.duration_seconds,
                "byte_size": part.byte_size,
                "content_type": content_type,
                "object_path": part_object_path(recording.client_id, recording.id, part.index, extension),
                "confirmed_at": None,
            }
            for part in sorted(plan.parts, key=lambda p: p.index)
        ]

    try:
        await supabase_storage.ensure_private_bucket(
            RECORDING_AUDIO_BUCKET,
            file_size_limit=limits.max_audio_part_bytes,
            allowed_mime_types=sorted({ct for ct, _ in AUDIO_FORMATS.values()}),
        )
        wanted = [p for p in parts if not p.get("confirmed_at")]
        urls = await asyncio.gather(
            *(supabase_storage.create_signed_upload_url(RECORDING_AUDIO_BUCKET, p["object_path"]) for p in wanted)
        )
        targets = [
            UploadTarget(index=p["index"], upload_url=url, content_type=content_type)
            for p, url in zip(wanted, urls)
        ]
    except Exception as exc:
        await db.rollback()
        logger.warning("signed upload URL failed recording=%s: %s", recording_id, exc)
        raise HTTPException(status_code=503, detail=_STORAGE_UNAVAILABLE)

    recording.audio_format = plan.format
    recording.audio_sample_rate = plan.sample_rate
    recording.audio_part_count = len(parts)
    recording.audio_parts = parts
    recording.audio_deleted_at = None
    recording.audio_ready_at = None
    _transition(recording, S.audio_uploading.value)
    await db.commit()
    await db.refresh(recording)
    return UploadTargetsResponse(recording=_response(recording), targets=targets)


@router.post("/{recording_id}/audio/parts/{index}/confirm", response_model=RecordingResponse)
async def confirm_audio_part(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    index: int,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RecordingResponse:
    """Check the uploaded object's size and type, then mark the part confirmed.

    A missing object is 409 (upload again); a wrong size or type deletes the
    object and is 422.
    """
    recording = await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
    if recording.status != S.audio_uploading.value:
        raise HTTPException(
            status_code=409,
            detail=_error("RECORDING_NOT_UPLOADING", "This recording is not waiting for audio."),
        )
    parts = [dict(p) for p in recording.audio_parts or []]
    part = next((p for p in parts if p.get("index") == index), None)
    if part is None:
        raise HTTPException(status_code=404, detail=_error("AUDIO_PART_NOT_FOUND", "Audio part not found."))
    if part.get("confirmed_at"):
        return _response(recording)

    limits = await get_clipping_limits(db, _user_id(current_user))
    try:
        info = await supabase_storage.object_info(RECORDING_AUDIO_BUCKET, part["object_path"])
    except Exception as exc:
        logger.warning("object info failed recording=%s part=%s: %s", recording_id, index, exc)
        raise HTTPException(status_code=503, detail=_STORAGE_UNAVAILABLE)
    if info is None:
        raise HTTPException(
            status_code=409,
            detail=_error("AUDIO_PART_MISSING", "This part of the audio has not arrived yet. Upload it again."),
        )
    size = info.get("size")
    content_type = (info.get("content_type") or "").split(";")[0].strip().lower()
    if (
        size is None
        or size != part.get("byte_size")
        or size > limits.max_audio_part_bytes
        or content_type != part.get("content_type")
    ):
        try:
            await supabase_storage.delete_file(RECORDING_AUDIO_BUCKET, part["object_path"])
        except Exception as exc:
            logger.warning("rejected audio part delete failed recording=%s: %s", recording_id, exc)
        raise HTTPException(
            status_code=422,
            detail=_error("AUDIO_PART_INVALID", "This part of the audio did not upload correctly. Upload it again."),
        )

    part["confirmed_at"] = utcnow().isoformat()
    recording.audio_parts = parts
    recording.updated_at = utcnow()
    await db.commit()
    await db.refresh(recording)
    return _response(recording)


@router.post("/{recording_id}/audio/complete", response_model=RecordingResponse)
async def complete_audio(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RecordingResponse:
    """Mark the audio ready once every declared part is confirmed (idempotent).

    Every stored object is checked again (size and type), so a part replaced
    or removed after its confirm can never reach ``audio_ready``.
    """
    recording = await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
    if recording.status == S.audio_ready.value:
        return _response(recording)
    parts = recording.audio_parts or []
    if (
        recording.status != S.audio_uploading.value
        or not parts
        or len(parts) != recording.audio_part_count
        or not all(p.get("confirmed_at") for p in parts)
    ):
        raise HTTPException(
            status_code=409,
            detail=_error("AUDIO_INCOMPLETE", "Some of the audio has not been uploaded yet."),
        )
    try:
        infos = await asyncio.gather(
            *(supabase_storage.object_info(RECORDING_AUDIO_BUCKET, p["object_path"]) for p in parts)
        )
    except Exception as exc:
        logger.warning("object info failed at complete recording=%s: %s", recording_id, exc)
        raise HTTPException(status_code=503, detail=_STORAGE_UNAVAILABLE)
    fresh = []
    changed = False
    for part, info in zip(parts, infos):
        content_type = ((info or {}).get("content_type") or "").split(";")[0].strip().lower()
        ok = (
            info is not None
            and info.get("size") == part.get("byte_size")
            and content_type == part.get("content_type")
        )
        changed = changed or not ok
        fresh.append(part if ok else {**part, "confirmed_at": None})
    if changed:
        recording.audio_parts = fresh
        recording.updated_at = utcnow()
        await db.commit()
        raise HTTPException(
            status_code=409,
            detail=_error("AUDIO_INCOMPLETE", "Some of the audio has not been uploaded yet."),
        )
    _transition(recording, S.audio_ready.value)
    await db.commit()
    await db.refresh(recording)
    return _response(recording)


@router.post("/{recording_id}/audio/abandon", response_model=RecordingResponse)
async def abandon_audio(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RecordingResponse:
    """The user cancelled: delete uploaded audio and mark the recording failed.

    Ready or expired recordings are left as they are (nothing is in progress).
    """
    recording = await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
    if recording.status in (S.created.value, S.audio_uploading.value):
        await release_recording_audio(recording, reason="cancelled")
        await db.commit()
        await db.refresh(recording)
    return _response(recording)


@router.delete("/{recording_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_recording(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    recording = await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
    owner_client_id, rid = recording.client_id, recording.id
    await db.delete(recording)
    await db.commit()
    # Audio goes after the row, so a failed commit never leaves a row whose
    # audio is gone (best effort; nothing references these objects any more).
    await delete_audio_objects(owner_client_id, rid)
    # Clip exports (Story 31.9) go with their recording the same way.
    await delete_recording_exports(owner_client_id, rid)
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)


# ── Transcription (Story 31.3) ───────────────────────────────────────────────

_START_ERROR_STATUS = {
    "ALREADY_TRANSCRIBED": 409,
    "AUDIO_NOT_READY": 409,
    "TRANSCRIPTION_LIMIT": 422,
    "TRANSCRIPTION_UNAVAILABLE": 503,
}

#: Most words one transcript read returns.
TRANSCRIPT_PAGE_MAX = 5000


async def _transcription_status(db: AsyncSession, recording: SourceRecording) -> TranscriptionStatusResponse:
    job = await get_latest_transcription_job(db, recording.id)
    result = (job.result or {}) if job else {}
    transcript = None
    if recording.status == S.transcribed.value:
        transcript = await get_transcript_row(db, recording.client_id, recording.id)
    failure_code = None
    if recording.status == S.transcription_failed.value:
        failure_code = recording.failure_reason or result.get("failure_code") or "internal"
    parts_total = int(result.get("parts_total") or recording.audio_part_count or 0)
    if transcript is not None:
        parts_done = parts_total
    elif recording.status in (S.transcribing.value, S.transcription_failed.value):
        parts_done = await count_done_parts(db, recording)
    else:
        parts_done = 0
    return TranscriptionStatusResponse(
        recording_id=recording.id,
        recording_status=recording.status,
        job_id=job.id if job else None,
        job_status=job.status if job else None,
        parts_done=min(parts_done, parts_total) if parts_total else parts_done,
        parts_total=parts_total,
        failure_code=failure_code,
        failure_message=plain_failure_message(failure_code),
        transcript_available=transcript is not None,
        word_count=transcript.word_count if transcript else None,
        language=transcript.language if transcript else None,
    )


@router.post(
    "/{recording_id}/transcription",
    response_model=TranscriptionStatusResponse,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def start_recording_transcription(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    body: Optional[TranscriptionStartRequest] = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> TranscriptionStatusResponse:
    """Start transcription, or return the run already in progress (one per recording).

    A retry after a failure resumes: parts already transcribed are not sent again.
    """
    recording = await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
    try:
        job, created = await start_transcription(
            db, recording, _user_id(current_user), language=body.language if body else None
        )
    except TranscriptionStartError as exc:
        await db.commit()  # keeps a stale run that was reaped on the way
        raise HTTPException(
            status_code=_START_ERROR_STATUS.get(exc.code, 409), detail=_error(exc.code, exc.message, exc.detail)
        )
    except UnknownTranscriptionProviderError:
        await db.rollback()
        logger.error("transcription provider misconfigured")
        raise HTTPException(
            status_code=503,
            detail=_error("TRANSCRIPTION_UNAVAILABLE", "Transcription is not available right now. Try again later."),
        )
    await db.commit()
    if created:
        background_tasks.add_task(run_recording_transcription, job.id)
    return await _transcription_status(db, recording)


@router.get("/{recording_id}/transcription", response_model=TranscriptionStatusResponse)
async def get_recording_transcription(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> TranscriptionStatusResponse:
    """Progress of the latest run. A run that died is failed here, never left transcribing."""
    recording = await _get_owned_recording(client_id, recording_id, current_user, db)
    if recording.status == S.transcribing.value:
        recording = await _get_owned_recording(client_id, recording_id, current_user, db, for_update=True)
        if await reap_if_stale(db, recording):
            await db.commit()
    return await _transcription_status(db, recording)


@router.get("/{recording_id}/transcript", response_model=TranscriptResponse)
async def get_recording_transcript(
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    start_seconds: Optional[float] = Query(default=None, ge=0),
    end_seconds: Optional[float] = Query(default=None, ge=0),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=2000, ge=1, le=TRANSCRIPT_PAGE_MAX),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> TranscriptResponse:
    """Words of the transcript, optionally within ``[start_seconds, end_seconds)``, paged.

    ``offset`` counts words from the first word of the range (or of the
    transcript); ``next_offset`` continues the page. Each word's ``i`` is its
    index in the whole transcript.
    """
    await _get_owned_recording(client_id, recording_id, current_user, db)
    if start_seconds is not None and end_seconds is not None and end_seconds <= start_seconds:
        raise HTTPException(
            status_code=422, detail=_error("INVALID_RANGE", "The end of the range must be after its start.")
        )
    row = await get_transcript_row(db, client_id, recording_id)
    if row is None:
        raise HTTPException(
            status_code=404, detail=_error("TRANSCRIPT_NOT_FOUND", "This recording has no transcript yet.")
        )
    transcript = StoredTranscript.from_columns(
        row.words, row.segments, language=row.language, duration_seconds=row.duration_seconds
    )
    lo, hi = 0, len(transcript)
    if start_seconds is not None or end_seconds is not None:
        lo, hi = transcript.word_range(
            start_seconds if start_seconds is not None else 0.0,
            end_seconds if end_seconds is not None else float("inf"),
        )
    first = min(hi, lo + offset)
    last = min(hi, first + limit)
    words = [
        TranscriptWord(
            i=i, start=transcript.starts[i], end=transcript.ends[i], text=transcript.text[i], raw=transcript.raw[i]
        )
        for i in range(first, last)
    ]
    segments = []
    for k, s in enumerate(transcript.segments):
        nxt = transcript.segments[k + 1].first_word if k + 1 < len(transcript.segments) else len(transcript)
        if words and s.first_word < last and nxt > first:  # the segment holds a returned word
            segments.append(
                TranscriptSegmentResponse(start=s.start, end=s.end, text=s.text, first_word=s.first_word)
            )
    return TranscriptResponse(
        recording_id=recording_id,
        provider=row.provider,
        model=row.model,
        language=row.language,
        duration_seconds=row.duration_seconds,
        word_count=row.word_count,
        offset=first - lo,
        next_offset=(last - lo) if last < hi else None,
        words=words,
        segments=segments,
    )


__all__ = ["router"]
