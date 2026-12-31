"""Background jobs, with a short wait so an agent does not have to poll quickly."""
import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Awaitable, Callable, Optional
from uuid import UUID

from pydantic import Field

from app.mcp.caller import ApiCaller, ApiError
from app.mcp.guards import utc_time
from app.mcp.registry import tool
from app.mcp.results import pick
from app.mcp.tools._types import PLAN_MEDIA, USE_IMAGE, USE_VIDEO, WaitSeconds, look_for_short
from app.mcp.tools.clips import (
    CLIP_LIMIT_STEP,
    MAKE_BY_HAND,
    SUGGESTIONS,
    TELL_THE_PERSON,
    TRANSCRIPT,
    TRANSCRIPTION,
    after_failed_transcription,
    why_no_clip,
)
from app.services.clipping import suggestion_job
from app.services.clipping_limits import TRANSCRIPTION_LOST_PENDING_MINUTES
from app.services.publish_results import OUTCOME_UNKNOWN_RESULT, job_failure_message, publish_result_message
from app.services.transcription import job as transcription_job

_PUBLISH_TYPES = ("publish", "scheduled_publish")
_IMPORT_TYPE = "media_import"
_OPEN = ("pending", "in_progress")
_TRANSCRIPTION_TYPE, _SUGGESTION_TYPE = "recording_transcription", "clip_suggestion"
#: Work on a recording: the route that knows how far it is, and what it counts there.
_RECORDING_RUNS = {_TRANSCRIPTION_TYPE: (TRANSCRIPTION, "parts"), _SUGGESTION_TYPE: (SUGGESTIONS, "windows")}
# Seconds between looks. Few enough that several waits stay under the jobs limit.
_STEPS = (1, 2, 3, 4, 5)

_NO_CONTENT = "There was nothing to read: the website gave no text and there are no files. Call submit_voice_questionnaire."
_UNEXPECTED = "It stopped because of an unexpected error. Start it again."
_NO_REASON = (
    "Publishing stopped and PersonPress has no reason for it. A post may be live all the same, so look at the accounts "
    "before anything is sent again."
)
_CODE = re.compile(r"[a-z0-9_]{1,60}")
_LEAKY = ("Traceback", "Error", "Exception", "{", "<", "\n", "://", "::")


async def wait_until(
    read: Callable[[], Awaitable[dict[str, Any]]], is_open: Callable[[dict[str, Any]], bool], seconds: int
) -> dict[str, Any]:
    """Read now, then again until it is no longer open or the time is up."""
    deadline = time.monotonic() + seconds
    data = await read()
    turn = 0
    while is_open(data) and (left := deadline - time.monotonic()) > 0.05:
        # The last pause ends with the time asked for, and one more look follows it.
        await asyncio.sleep(min(_STEPS[min(turn, len(_STEPS) - 1)], left))
        turn += 1
        try:
            data = await read()
        except ApiError as exc:
            if exc.status != 429:
                raise
            # Several waits at once can use up the limit. What was read last still holds.
            left = deadline - time.monotonic()
            if (exc.retry_after or left) >= left:
                await asyncio.sleep(max(0.0, left))
                break
            await asyncio.sleep(exc.retry_after)
    return data


def _failure_text(raw: Optional[str]) -> Optional[str]:
    """A job's stored reason when it was written for people, else one general sentence."""
    if not raw:
        return None
    if raw == "no_content":
        return _NO_CONTENT
    if raw.startswith("Voice extraction failed"):
        # What follows is the provider's own error.
        return "The voice could not be worked out from this content."
    if _CODE.fullmatch(raw) or any(mark in raw for mark in _LEAKY):
        return _UNEXPECTED
    return raw[:500]


def _publish_results(raw: Optional[str], failed: bool) -> dict[str, Any]:
    try:
        results = json.loads(raw or "{}")
    except ValueError:
        results = {}
    if not isinstance(results, dict):
        results = {}
    view: dict[str, Any] = {}
    platforms = {}
    for platform, result in results.items():
        if platform.startswith("_") or platform in ("general", "error") or not isinstance(result, str):
            continue
        message = publish_result_message(platform, result)
        if platform == "youtube" and result == OUTCOME_UNKNOWN_RESULT:
            message = f"{message} {look_for_short(None)}"
        platforms[platform] = {"result": "failed", "message": message} if message else {"result": result}
    if platforms:
        view["platforms"] = platforms
    reason = job_failure_message(results)
    if reason is None and failed and not any(p["result"] == "failed" for p in platforms.values()):
        reason = _NO_REASON
    if reason:
        view["failure"] = reason
    return view


def _github_result(raw: Optional[str], failed: bool) -> dict[str, Any]:
    try:
        details = json.loads(raw or "{}")
    except ValueError:
        details = {}
    if not isinstance(details, dict):
        details = {}
    if failed:
        message = details.get("message")
        return {"failure": _failure_text(message if isinstance(message, str) else None) or _UNEXPECTED}
    return pick(details, ("pr_url", "commit_sha", "repo_full_name"))


def _import_result(result: Any) -> dict[str, Any]:
    """The imported file. While the job runs, only the Campaign it is for."""
    return pick(result or {}, (
        "campaign_id", "kind", "media_id", "media_token", "byte_size", "duration_seconds", "width", "height", "expires_at",
    ))


def _after_import(job: dict[str, Any]) -> str:
    if job["status"] == "failed":
        return "Read failure. If the link can be corrected, or failure says to try again, call import_media_from_link again."
    file = job.get("result") or {}
    if "media_token" in file:
        return PLAN_MEDIA
    if file.get("kind") == "video":
        return f"Call list_campaign_media to see which platforms and formats this video fits. {USE_VIDEO}"
    return USE_IMAGE


async def _read_job(api: ApiCaller, job_id: UUID) -> dict[str, Any]:
    """The job. For work on a recording also its run, read from the route that ends a run whose worker is gone."""
    job = await api.get("/jobs/{job_id}", job_id=job_id)
    recording_id = (job.get("result") or {}).get("recording_id")
    if job["job_type"] in _RECORDING_RUNS and recording_id and job.get("client_id"):
        route, _ = _RECORDING_RUNS[job["job_type"]]
        run = await api.look(route, client_id=job["client_id"], recording_id=recording_id)
        if run and run.get("job_id") != job["id"]:
            # The route tells about the newest run only.
            return {**job, "newer_job_id": run.get("job_id")}
        if run and run["job_status"] != job["status"]:
            # That look ended it, or it ended just now.
            job = await api.look("/jobs/{job_id}", job_id=job_id) or {**job, "status": run["job_status"]}
        job["run"] = run
    return job


def _run_failure_code(job: dict[str, Any]) -> str:
    """Why this run failed, in the words of the job itself: a newer run has reasons of its own."""
    return (job.get("result") or {}).get("failure_code") or job.get("error_details") or "internal"


def _run_failure(job: dict[str, Any]) -> str:
    code, result = _run_failure_code(job), job.get("result") or {}
    if job["job_type"] == _TRANSCRIPTION_TYPE:
        return transcription_job.plain_failure_message(code) or _UNEXPECTED
    # Its own sentence tells people to remove clips, which counts for nothing here.
    message = (
        "This recording already holds the most clips it can." if code == "clip_limit"
        else suggestion_job.plain_failure_message(code) or _UNEXPECTED
    )
    counted = result.get("counted")
    if counted is None:
        return message
    return f"{message} This run {'counted' if counted and not result.get('refunded') else 'was not counted'}."


def _run_view(job: dict[str, Any]) -> dict[str, Any]:
    """How far the work on a recording is, and why it failed, in plain words."""
    view: dict[str, Any] = {"recording_id": (job.get("result") or {}).get("recording_id")}
    run = job.get("run") or {}
    _, unit = _RECORDING_RUNS[job["job_type"]]
    if job["status"] in _OPEN and run.get(f"{unit}_total"):
        view["progress"] = f"{run[f'{unit}_done']} of {run[f'{unit}_total']} parts done"
    if job["status"] == "complete" and job["job_type"] == _SUGGESTION_TYPE and run:
        view["clips_to_review"] = run["suggested_count"]
    if job["status"] == "failed":
        view["failure"] = _run_failure(job)
    return view


def _after_transcription(job: dict[str, Any]) -> str:
    if job["status"] == "complete":
        if job.get("no_clip"):
            return f"{job['no_clip']} {TELL_THE_PERSON}"
        return "Call suggest_clips to let PersonPress find clips, which uses one run, or read it with get_transcript."
    result = job.get("result") or {}
    return after_failed_transcription(
        _run_failure_code(job), job["client_id"], result.get("recording_id"), result.get("language"),
    )


#: After a suggestion run that another one like it would not mend.
_AFTER_FAILED_SUGGESTIONS = {
    "no_valid_candidates": MAKE_BY_HAND, "too_long": MAKE_BY_HAND, "not_configured": MAKE_BY_HAND,
    "clip_limit": CLIP_LIMIT_STEP,
}


def _after_suggestions(job: dict[str, Any]) -> str:
    if job["status"] == "complete":
        return "Call list_clips with this recording_id, then set_clip_status to keep or discard each one."
    code = _run_failure_code(job)
    if code in _AFTER_FAILED_SUGGESTIONS:
        return _AFTER_FAILED_SUGGESTIONS[code]
    # A stop on our side was counted once; going on with the same run is free a few times.
    free = (
        code in suggestion_job.RESUMABLE_FAILURES
        and int((job.get("result") or {}).get("free_retries") or 0) < suggestion_job.FREE_RETRIES
    )
    cost = "It goes on where this run stopped and normally uses no new run." if free else "That uses one run."
    return f"Call suggest_clips to try again. {cost} Or: {MAKE_BY_HAND}"


def _newer_run(job: dict[str, Any]) -> str:
    return f"This is an older run. Do not start another one before you look at the newer: call get_job with job_id {job['newer_job_id']}."


def _never_started(job: dict[str, Any]) -> bool:
    """A transcription the server lost before it began. Starting it again ends this one and frees its minutes."""
    made = utc_time(job.get("created_at"))
    return (
        job["job_type"] == _TRANSCRIPTION_TYPE and job["status"] == "pending" and made is not None
        and datetime.now(timezone.utc) - made > timedelta(minutes=TRANSCRIPTION_LOST_PENDING_MINUTES)
    )


def _next(job: dict[str, Any]) -> str:
    kind, status = job["job_type"], job["status"]
    campaign = job.get("campaign_id")
    if job.get("newer_job_id"):
        return _newer_run(job)
    if _never_started(job):
        return "It has not started. Call transcribe_recording again; it starts it anew, and no minutes are used twice."
    if status in _OPEN:
        return "Still running. Call get_job again with wait_seconds 25."
    if status == "scheduled":
        return "It waits for its scheduled time. Call get_campaign to see when."
    if kind == _IMPORT_TYPE:
        return _after_import(job)
    if kind == _TRANSCRIPTION_TYPE:
        return _after_transcription(job)
    if kind == _SUGGESTION_TYPE:
        return _after_suggestions(job)
    if kind == "clip_copy_generation" and status == "failed" and campaign:
        return f"Call write_media_post_text with campaign_id {campaign} to try again."
    if kind in ("ingestion", "questionnaire"):
        return (
            "Call get_client to read the voice profile, then preview_voice." if status == "complete"
            else "Call submit_voice_questionnaire, or analyze_voice to try again."
        )
    if kind in _PUBLISH_TYPES and campaign:
        return (
            f"Call get_campaign with campaign_id {campaign} to get the links." if status == "complete"
            else f"Call get_campaign with campaign_id {campaign} to see what each platform needs, then retry_publish for one with a recorded failure."
        )
    if campaign:
        return f"Call get_campaign with campaign_id {campaign}."
    return "Nothing more to wait for."


@tool("Get a job", "GET /jobs/{job_id}", f"GET {TRANSCRIPTION}", f"GET {SUGGESTIONS}", f"GET {TRANSCRIPT}", read_only=True)
async def get_job(
    api: ApiCaller,
    job_id: Annotated[UUID, Field(description="The job_id a tool returned.")],
    wait_seconds: WaitSeconds = 0,
) -> dict[str, Any]:
    """Follow background work: writing, voice analysis, media imports, publishing, transcribing a recording, suggesting
    clips. Give wait_seconds 25 and call it again until status is complete or failed. A publish job lists the result
    for each platform, and an import gives the media_token or media_id. For a week plan use get_week_plan. At most 60
    looks a minute: waiting uses about 8 of them, asking again and again uses more."""
    job = await wait_until(
        lambda: _read_job(api, job_id), lambda j: j["status"] in _OPEN and not j.get("newer_job_id"), wait_seconds
    )
    if job["job_type"] == _TRANSCRIPTION_TYPE and job["status"] == "complete" and job.get("run"):
        job["no_clip"] = await why_no_clip(api, job["client_id"], job["result"]["recording_id"])
    view = pick(job, ("id", "job_type", "status", "campaign_id", "client_id", "scheduled_at", "started_at", "completed_at"))
    raw = job.get("error_details")
    failed = job["status"] == "failed"
    if job["job_type"] in _PUBLISH_TYPES:
        view.update(_publish_results(raw, failed))
    elif job["job_type"] == "github_publish":
        view.update(_github_result(raw, failed))
    elif job["job_type"] in _RECORDING_RUNS:
        view.update(_run_view(job))
    elif failed:
        view["failure"] = _failure_text(raw) or _UNEXPECTED
    if job["job_type"] == _IMPORT_TYPE:
        view.update(_import_result(job.get("result")))
    return {**view, "next": _next(job)}
