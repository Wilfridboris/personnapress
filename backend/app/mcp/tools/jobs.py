"""Background jobs, with a short wait so an agent does not have to poll quickly."""
import asyncio
import json
import re
import time
from typing import Annotated, Any, Awaitable, Callable, Optional
from uuid import UUID

from pydantic import Field

from app.mcp.caller import ApiCaller, ApiError
from app.mcp.registry import tool
from app.mcp.results import pick
from app.mcp.tools._types import PLAN_MEDIA, USE_IMAGE, USE_VIDEO, WaitSeconds
from app.services.publish_results import job_failure_message, publish_result_message

_PUBLISH_TYPES = ("publish", "scheduled_publish")
_IMPORT_TYPE = "media_import"
_OPEN = ("pending", "in_progress")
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


def _next(job: dict[str, Any]) -> str:
    kind, status = job["job_type"], job["status"]
    campaign = job.get("campaign_id")
    if status in _OPEN:
        return "Still running. Call get_job again with wait_seconds 25."
    if status == "scheduled":
        return "It waits for its scheduled time. Call get_campaign to see when."
    if kind == _IMPORT_TYPE:
        return _after_import(job)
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


@tool("Get a job", "GET /jobs/{job_id}", read_only=True)
async def get_job(
    api: ApiCaller,
    job_id: Annotated[UUID, Field(description="The job_id a tool returned.")],
    wait_seconds: WaitSeconds = 0,
) -> dict[str, Any]:
    """Follow background work: writing, voice analysis, media imports, publishing. Give wait_seconds 25 and call it
    again until status is complete or failed. A publish job lists the result for each platform, and an import gives
    the media_token or media_id. For a week plan use get_week_plan. At most 60 looks a minute: waiting uses about 8
    of them, asking again and again uses more."""
    job = await wait_until(
        lambda: api.get("/jobs/{job_id}", job_id=job_id), lambda j: j["status"] in _OPEN, wait_seconds
    )
    view = pick(job, ("id", "job_type", "status", "campaign_id", "client_id", "scheduled_at", "started_at", "completed_at"))
    raw = job.get("error_details")
    failed = job["status"] == "failed"
    if job["job_type"] in _PUBLISH_TYPES:
        view.update(_publish_results(raw, failed))
    elif job["job_type"] == "github_publish":
        view.update(_github_result(raw, failed))
    elif failed:
        view["failure"] = _failure_text(raw) or _UNEXPECTED
    if job["job_type"] == _IMPORT_TYPE:
        view.update(_import_result(job.get("result")))
    return {**view, "next": _next(job)}
