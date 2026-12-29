"""Week plans: a week of Campaigns written from one set of notes."""
import asyncio
from datetime import date
from typing import Annotated, Any, Optional
from uuid import UUID

from pydantic import Field

from app.mcp.caller import ApiCaller, ApiError
from app.mcp.guards import READ_POSTS, campaign_turn, refuse_while_drafting, still_writing
from app.mcp.registry import tool
from app.mcp.results import pick, with_next
from app.mcp.tools._types import ClientId, Page, PageSize, WaitSeconds
from app.mcp.tools.jobs import wait_until

#: A week has up to 57 posts, and each is read on its own.
_CHECKS_AT_ONCE = 5

WeekPlanId = Annotated[UUID, Field(description="The week plan's id.")]
PostCount = Annotated[int, Field(ge=0, le=14, description="How many posts that week, 0 to 14.")]


@tool("Plan a week", "POST /roadmaps")
async def create_week_plan(
    api: ApiCaller,
    client_id: ClientId,
    brain_dump: Annotated[str, Field(min_length=20, max_length=10000, description="What the week is about: news, themes, facts, offers.")],
    linkedin_count: PostCount = 0,
    x_count: PostCount = 0,
    facebook_count: PostCount = 0,
    instagram_count: PostCount = 0,
    blog: Annotated[bool, Field(description="Also write one blog article.")] = True,
    images: Annotated[bool, Field(description="Make images. They count toward the plan's image limit.")] = True,
    week_start_date: Annotated[Optional[date], Field(description="The Monday it starts, such as 2027-01-04. Leave out for the next one.")] = None,
    timezone: Annotated[Optional[str], Field(max_length=64, description="The person's timezone, such as Europe/Paris. Posting times use it.")] = None,
) -> dict[str, Any]:
    """Write a week of posts for a Client from one set of notes, each with a proposed day and time. It runs in the
    background for a few minutes. Nothing is scheduled until the plan is approved. It counts toward the plan's
    limit of week plans."""
    data = await api.post("/roadmaps", {
        "client_id": str(client_id), "brain_dump": brain_dump, "linkedin_count": linkedin_count,
        "twitter_count": x_count, "facebook_count": facebook_count, "instagram_count": instagram_count,
        "blog_enabled": blog, "generate_images": images,
        "week_start_date": week_start_date.isoformat() if week_start_date else None, "timezone": timezone,
    })
    return {
        "week_plan_id": data["roadmap_id"],
        "next": "Call get_week_plan with this week_plan_id and wait_seconds 25, and repeat until status is ready or failed. "
                "It has no job to follow with get_job.",
    }


@tool("List week plans", "GET /roadmaps", read_only=True)
async def list_week_plans(
    api: ApiCaller,
    client_id: Annotated[Optional[UUID], Field(description="Only this Client's week plans.")] = None,
    page: Page = 1,
    page_size: PageSize = 20,
) -> dict[str, Any]:
    """List week plans, newest first, with their status: pending, generating, ready, approved or failed."""
    data = await api.get("/roadmaps", {"client_id": str(client_id) if client_id else None})
    start, total = (page - 1) * page_size, len(data["items"])
    return {
        "week_plans": [
            pick(p, ("id", "status", "week_start_date", "campaign_count", "created_at"))
            for p in data["items"][start:start + page_size]
        ],
        "total": total,
        "next": f"These are not all of them. Call list_week_plans with page {page + 1} for more." if total > start + page_size
        else "Call get_week_plan with an id to read its posts.",
    }


_POST_KEYS = (
    "id", "platform", "post_format", "status", "scheduled_for", "blog_title", "x_post", "linkedin_post",
    "facebook_post", "instagram_caption", "image_url", "image_alt", "angle", "schedulable", "video", "fit",
)
_PLAN_NEXT = {
    "pending": "Still being written. Call get_week_plan again with wait_seconds 25.",
    "generating": "Still being written. Call get_week_plan again with wait_seconds 25.",
    "ready": "Show the week to the person. Edit a post with the Campaign tools, using its id as campaign_id, or "
             "reject_campaign to leave it out. Then approve_week_plan.",
    "approved": "The week is scheduled. Use the Campaign tools with a post's id to change one.",
    "failed": "It did not finish. Call create_week_plan to try again.",
}


@tool("Get a week plan", "GET /roadmaps/{roadmap_id}", read_only=True)
async def get_week_plan(api: ApiCaller, week_plan_id: WeekPlanId, wait_seconds: WaitSeconds = 0) -> dict[str, Any]:
    """Get a week plan with every post, its text and its proposed time. Each post is a Campaign: its id works in
    every Campaign tool. Give wait_seconds 25 while it is still being written."""
    plan = await wait_until(
        lambda: api.get("/roadmaps/{roadmap_id}", roadmap_id=week_plan_id),
        lambda p: p["status"] in ("pending", "generating"),
        wait_seconds,
    )
    view = pick(plan, ("id", "client_id", "status", "week_start_date"))
    if plan["status"] == "failed":
        view["failure"] = "The week plan could not be written."
    return {
        **view,
        "posts": [
            # Only where there is one: a failed post on these platforms may be live.
            pick(c, (*_POST_KEYS, "unknown_result_platforms") if c.get("unknown_result_platforms") else _POST_KEYS)
            for c in plan["campaigns"]
        ],
        "next": _PLAN_NEXT.get(plan["status"], ""),
    }


@tool(
    "Approve a week plan", "GET /roadmaps/{roadmap_id}", READ_POSTS, "POST /roadmaps/{roadmap_id}/approve", public=True,
)
async def approve_week_plan(
    api: ApiCaller,
    week_plan_id: WeekPlanId,
    leave_out_campaign_ids: Annotated[
        Optional[list[UUID]], Field(max_length=100, description="Posts to reject instead of scheduling.")
    ] = None,
) -> dict[str, Any]:
    """Approve and schedule every post of a week plan at once. PUBLIC: the posts go out on the person's real
    accounts at their times with no further check. Show the person the whole week and get their agreement first."""
    plan = await api.get("/roadmaps/{roadmap_id}", roadmap_id=week_plan_id)
    if plan["status"] in ("pending", "generating"):
        raise still_writing(
            f"Call get_week_plan with week_plan_id {week_plan_id} and wait_seconds 25 until it is ready.", what="week plan",
        )
    known = {c["id"] for c in plan["campaigns"]}
    left_out = [str(i) for i in leave_out_campaign_ids or []]
    if set(left_out) - known:
        # A mistyped id would otherwise schedule the post the person wanted left out.
        raise ApiError(
            "INVALID_INPUT", "leave_out_campaign_ids names a post that is not in this week plan. Nothing was scheduled.", status=422,
        )
    # The posts of a written plan are fixed, so their turns can be taken from the first read.
    async with campaign_turn(api, *known):
        plan = await api.get("/roadmaps/{roadmap_id}", roadmap_id=week_plan_id)
        going_out = [c["id"] for c in plan["campaigns"] if c["status"] != "rejected" and c["id"] not in left_out]
        for start in range(0, len(going_out), _CHECKS_AT_ONCE):
            batch = going_out[start:start + _CHECKS_AT_ONCE]
            await asyncio.gather(*(refuse_while_drafting(api, campaign_id) for campaign_id in batch))
        data = await api.post(
            "/roadmaps/{roadmap_id}/approve", {"excluded_campaign_ids": left_out}, roadmap_id=week_plan_id,
        )
    waiting = data.get("unscheduled") or data.get("unscheduled_count")
    return with_next(
        {"week_plan_id": str(week_plan_id), **data},
        "Some posts were not scheduled: fix the reason given, or connect the platform, then use schedule_campaign." if waiting
        else "The week is scheduled. Call get_week_plan to see the times.",
    )
