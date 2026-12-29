"""Checks a tool makes on a Campaign before it changes it.

The REST routes keep their own checks. These add what the web app leaves to
the person looking at the page: a Draft only token touches only work that
waits for review with no time set, and nothing changes while a Campaign is
being published or still being written.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Optional
from uuid import UUID
from weakref import WeakValueDictionary

from app.mcp.caller import ApiCaller, ApiError, keep_running
from app.services import running_work

READ_CAMPAIGN = "GET /campaigns/{campaign_id}"
READ_POSTS = "GET /campaigns/{campaign_id}/post-formats"
#: The routes ``campaign_edit`` reads: every tool that uses it declares them.
EDIT_READS = (READ_CAMPAIGN, "GET /campaigns", "GET /roadmaps/{roadmap_id}")

_OPEN_JOB_STATUSES = ("pending", "in_progress")
#: A run that was cut off leaves its job open for good. Writing takes minutes,
#: a week of posts with images longer. After this long an open job no longer
#: holds the Campaign back.
_WRITING_AT_MOST = timedelta(minutes=30)
_WEEK_AT_MOST = timedelta(hours=3)

# One change at a time per Campaign: agents call tools in parallel, and an edit
# that passed its check must not land after a publish that started meanwhile.
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


@asynccontextmanager
async def campaign_turn(api: ApiCaller, *campaign_ids: UUID | str) -> AsyncIterator[None]:
    """Hold the turn of each Campaign until every route called meanwhile has answered.

    That can be after this tool call: it may run out of time, or the agent may
    go away, while the route goes on and changes the Campaign.
    """
    held: list[asyncio.Lock] = []
    try:
        # Always in the same order, so two calls never wait for each other.
        for key in sorted({str(UUID(str(i))) for i in campaign_ids}):
            lock = _locks.get(key)
            if lock is None:
                lock = _locks[key] = asyncio.Lock()
            try:
                async with asyncio.timeout(api.time_left()):
                    await lock.acquire()
            except TimeoutError:
                raise ApiError(
                    "CAMPAIGN_BUSY", "Another change to this Campaign is still running. Nothing was changed.", status=409,
                    next_step="Wait a minute, then call get_campaign and try again.",
                ) from None
            held.append(lock)
        yield
    finally:
        routes = api.unanswered()
        if routes and held:
            keep_running(_release_after(routes, held))
        else:
            _release(held)


def _release(held: list[asyncio.Lock]) -> None:
    for lock in held:
        lock.release()


async def _release_after(routes: list[asyncio.Event], held: list[asyncio.Lock]) -> None:
    try:
        for answered in routes:
            await answered.wait()
    finally:
        _release(held)


def _wait_for(job_id: str) -> str:
    return f"Call get_job with job_id {job_id} and wait_seconds 25 until it is complete or failed."


def publishing_job_id(campaign: dict[str, Any]) -> Optional[str]:
    """The publish that runs now: to platforms, or to GitHub, which has no place in the Campaign's own answer."""
    job = campaign.get("publish_job") or {}
    if job.get("status") in _OPEN_JOB_STATUSES:
        return str(job["id"])
    return running_work.running_job_id(running_work.GITHUB_PUBLISH, campaign["id"])


def refuse_while_publishing(campaign: dict[str, Any]) -> None:
    job_id = publishing_job_id(campaign)
    if job_id:
        raise ApiError(
            "PUBLISH_IN_PROGRESS",
            "This Campaign is being published now, so it cannot change. Wait until the publish ends.",
            status=409, next_step=_wait_for(job_id),
        )


async def writing_step(api: ApiCaller, campaign: dict[str, Any]) -> Optional[str]:
    """How to wait for the Campaign's text while it is being written, or None when nothing writes it."""
    if campaign.get("roadmap_id"):
        try:
            plan = await api.get("/roadmaps/{roadmap_id}", roadmap_id=campaign["roadmap_id"])
        except ApiError as exc:
            if exc.status != 404:
                raise
        else:
            if plan["status"] in ("pending", "generating") and not _cut_off(campaign, _WEEK_AT_MOST):
                return f"Call get_week_plan with week_plan_id {plan['id']} and wait_seconds 25 until it is ready."
    if not await _listed_as_writing(api, campaign):
        return None
    job_id = running_work.running_job_id(running_work.GENERATION, campaign["id"])
    if job_id is None and (campaign.get("origin") or {}).get("copy_job_id"):
        job_id = campaign["origin"]["copy_job_id"]
    if job_id:
        return _wait_for(job_id)
    if _cut_off(campaign, _WRITING_AT_MOST):
        return None
    # The server started again meanwhile, so nothing can say which job it was.
    return "Call get_campaign again in a few minutes. After half an hour the writing counts as stopped, and you can change it."


def _cut_off(campaign: dict[str, Any], at_most: timedelta) -> bool:
    """True when the run that made this Campaign started too long ago to still go on."""
    started = utc_time(campaign.get("created_at"))
    return started is not None and datetime.now(timezone.utc) - started > at_most


def utc_time(value: Optional[str]) -> Optional[datetime]:
    """One of our times. They are UTC, with or without saying so."""
    if not value:
        return None
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def say_time(value: str) -> str:
    """One of our times in a sentence, such as 2027-01-15 08:00 UTC."""
    return f"{utc_time(value):%Y-%m-%d %H:%M} UTC"


def say_goes_live(value: str) -> str:
    """When something that waits goes live. Up to a few minutes after its time it can still wait."""
    late = utc_time(value) <= datetime.now(timezone.utc)
    return f"was due at {say_time(value)} and goes live within minutes" if late else f"goes live at {say_time(value)}"


async def _listed_as_writing(api: ApiCaller, campaign: dict[str, Any]) -> bool:
    page, seen = 1, 0
    while True:
        listed = await api.get(
            "/campaigns", {"client_id": campaign["client_id"], "status": "writing", "page": page, "per_page": 100}
        )
        if any(c["id"] == campaign["id"] for c in listed["items"]):
            return True
        seen += len(listed["items"])
        if not listed["items"] or seen >= listed["total"]:
            return False
        page += 1


async def refuse_while_writing(api: ApiCaller, campaign: dict[str, Any]) -> None:
    step = await writing_step(api, campaign)
    if step:
        raise still_writing(step)


async def refuse_while_drafting(api: ApiCaller, campaign_id: UUID | str) -> None:
    """For an approval: a thread, poll or document draft must be done too.

    Edits need no such check: a draft only ever fills a post that is empty.
    """
    formats = await api.get("/campaigns/{campaign_id}/post-formats", campaign_id=campaign_id)
    job_id = next((p["job_id"] for p in formats["posts"] if p.get("job_id")), None)
    if job_id:
        raise still_writing(_wait_for(job_id), detail={"campaign_id": str(campaign_id)})


def still_writing(next_step: str, *, what: str = "Campaign", detail: Optional[dict[str, Any]] = None) -> ApiError:
    return ApiError(
        "STILL_WRITING", f"This {what} is still being written, so it cannot be changed or approved yet. Wait until it is done.",
        status=409, next_step=next_step, detail=detail,
    )


def _refuse_draft_edit(campaign: dict[str, Any]) -> None:
    if campaign.get("scheduled_at") or campaign.get("article_scheduled_at"):
        reason = "This Campaign is scheduled, and a Draft only access token cannot change scheduled work."
    elif campaign.get("status") != "pending_approval":
        reason = "A Draft only access token can change only a Campaign that needs review."
    else:
        return
    raise ApiError(
        "FULL_ACCESS_REQUIRED",
        f"{reason} The person can change it in PersonPress, or give you a Full access token.",
        status=403,
    )


@asynccontextmanager
async def campaign_edit(api: ApiCaller, campaign_id: UUID) -> AsyncIterator[dict[str, Any]]:
    """Hold the Campaign's turn and check that this token may change it now. Yields the Campaign."""
    async with campaign_turn(api, campaign_id):
        campaign = await api.get("/campaigns/{campaign_id}", campaign_id=campaign_id)
        refuse_while_publishing(campaign)
        if not api.full_access:
            _refuse_draft_edit(campaign)
        await refuse_while_writing(api, campaign)
        yield campaign
