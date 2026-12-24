"""Approve, publish, schedule and retry. All of it needs Full access."""
import json
from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from app.mcp.caller import ApiCaller, ApiError
from app.mcp.guards import (
    EDIT_READS,
    READ_CAMPAIGN,
    READ_POSTS,
    campaign_turn,
    refuse_while_drafting,
    refuse_while_publishing,
    refuse_while_writing,
    utc_time,
)
from app.mcp.registry import tool
from app.mcp.results import pick, with_next
from app.mcp.tools._types import WAIT_FOR_JOB, CampaignId, PublishPlatform, require_timezone
from app.mcp.tools.clients import connection_name
from app.services.publish_results import OUTCOME_UNKNOWN_RESULT, is_failed_result

READ_CONNECTIONS = "GET /clients/{client_id}/connections"

_PLATFORMS_HINT = "Every platform to publish to, by name. Never guess: ask the person, and see get_client for what is connected."


async def _read(api: ApiCaller, campaign_id) -> dict[str, Any]:
    campaign = await api.get("/campaigns/{campaign_id}", campaign_id=campaign_id)
    refuse_while_publishing(campaign)
    return campaign


def _refuse_unapproved(campaign: dict[str, Any]) -> None:
    if campaign["status"] == "pending_approval":
        raise ApiError(
            "NEEDS_APPROVAL", "This Campaign still needs review, so it cannot be published.", status=409,
            next_step="Show the text to the person. When they agree, call approve_campaign first.",
        )


def _blog_waits_until(campaign: dict[str, Any]) -> Optional[datetime]:
    """The time of a blog the person scheduled in PersonPress on its own, past or future, else None.

    Such a schedule sets the Campaign's time without a publish job, so the
    schedule routes cannot move or cancel it.
    """
    if campaign["status"] not in ("approved", "pending_approval"):
        return None
    if (campaign.get("publish_job") or {}).get("status") == "scheduled":
        return None
    return utc_time(campaign.get("scheduled_at"))


def _refuse_blog_schedule(campaign: dict[str, Any]) -> None:
    when = _blog_waits_until(campaign)
    if when is None:
        return
    if when > datetime.now(timezone.utc):
        raise ApiError(
            "BLOG_SCHEDULED",
            f"The person scheduled the blog of this Campaign in PersonPress, for {when:%Y-%m-%d %H:%M} UTC. That schedule "
            "cannot be moved or canceled from here. Nothing was changed.",
            status=409,
            next_step="Tell the person: only they can change it, in PersonPress. After that time the blog is live, and "
                      "publish_campaign can publish the social posts.",
        )
    raise ApiError(
        "BLOG_SCHEDULED",
        f"The blog of this Campaign was scheduled in PersonPress for {when:%Y-%m-%d %H:%M} UTC, which has passed. It cannot "
        "take another time.",
        status=409, next_step="Call publish_campaign to publish its social posts now, if the person agrees.",
    )


def _refuse_scheduled(campaign: dict[str, Any]) -> None:
    """Before publishing now. A blog schedule whose time has passed holds nothing back."""
    when = _blog_waits_until(campaign)
    if when is not None:
        if when > datetime.now(timezone.utc):
            _refuse_blog_schedule(campaign)
    elif campaign.get("scheduled_at"):
        raise ApiError(
            "ALREADY_SCHEDULED", "This Campaign is already scheduled, so publishing now could post it twice.", status=409,
            next_step="To publish now instead, call cancel_schedule first.",
        )


def _require_platforms(platforms: Optional[list[str]]) -> list[str]:
    if not platforms:
        # Our routes read an empty list as every connected platform.
        raise ApiError(
            "PLATFORMS_REQUIRED", "Name the platforms to publish to. Nothing was changed.", status=422,
            next_step="Call get_client to see the connected platforms, and ask the person which ones to use.",
        )
    return list(dict.fromkeys(platforms))


async def _check_platforms(api: ApiCaller, campaign: dict[str, Any], platforms: list[str]) -> list[str]:
    """The names to publish with. Refuses one our route would drop without a word."""
    data = await api.get("/clients/{client_id}/connections", client_id=campaign["client_id"])
    connected = {connection_name(item) for item in data["items"] if item.get("connected")}
    names = [
        "wordpress-com" if p == "wordpress" and p not in connected and "wordpress-com" in connected else p
        for p in platforms
    ]
    missing = [p for p in names if p not in connected]
    if missing:
        raise ApiError(
            "PLATFORM_NOT_CONNECTED",
            f"Not connected for this Client: {', '.join(missing)}. The person connects platforms in PersonPress.",
            status=409, detail={"connected": sorted(connected)},
        )
    left_out = [p for p in names if p in (campaign.get("excluded_platforms") or [])]
    if left_out:
        raise ApiError(
            "PLATFORM_NOT_INCLUDED", f"Left out of this Campaign: {', '.join(left_out)}.", status=409,
            next_step="If the person wants it, call set_platform_inclusion with included true.",
        )
    return list(dict.fromkeys(names))


@tool(
    "Approve a Campaign", *EDIT_READS, READ_POSTS, "POST /campaigns/{campaign_id}/approve", public=True,
)
async def approve_campaign(api: ApiCaller, campaign_id: CampaignId) -> dict[str, Any]:
    """Approve a Campaign that needs review, so it can be published. PUBLIC when it still has a scheduled time: it
    then goes out on the person's real accounts at that time. Show the person the final text and get their agreement
    first."""
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        await refuse_while_writing(api, campaign)
        await refuse_while_drafting(api, campaign_id)
        data = await api.post("/campaigns/{campaign_id}/approve", campaign_id=campaign_id)
        after = await api.look("/campaigns/{campaign_id}", campaign_id=campaign_id)
    view = pick(data, ("id", "status", "client_id"))
    if after is None:
        return with_next(view, "It is approved. Call get_campaign to see whether it has a scheduled time.")
    return with_next(
        {**view, "scheduled_at": after.get("scheduled_at")},
        "It is scheduled and goes out at that time." if after.get("scheduled_at")
        else "Call publish_campaign to publish now, or schedule_campaign for later. Both also put a blog on the "
             "PersonPress hosted blog. For a GitHub pull request, call publish_blog before either of them.",
    )


@tool(
    "Publish now", READ_CAMPAIGN, READ_CONNECTIONS, "POST /campaigns/{campaign_id}/publish", public=True,
)
async def publish_campaign(
    api: ApiCaller,
    campaign_id: CampaignId,
    platforms: Annotated[Optional[list[PublishPlatform]], Field(max_length=10, description=f"Required. {_PLATFORMS_HINT}")] = None,
) -> dict[str, Any]:
    """Publish an approved Campaign now. PUBLIC: it posts to the person's real accounts and cannot be taken back
    from here. Get their agreement on the text and the platforms first. The blog goes to wordpress, wordpress-com or
    webflow; for GitHub or the PersonPress hosted blog use publish_blog. It runs in the background."""
    wanted = _require_platforms(platforms)
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        _refuse_unapproved(campaign)
        _refuse_scheduled(campaign)
        names = await _check_platforms(api, campaign, wanted)
        if set(names) <= set(campaign.get("published_platforms") or []):
            raise ApiError("ALREADY_PUBLISHED", "This Campaign is already published on every platform you named.", status=409)
        data = await api.post("/campaigns/{campaign_id}/publish", {"platforms": names}, campaign_id=campaign_id)
    return {
        "campaign_id": str(campaign_id), "job_id": data["job_id"], "platforms": names,
        "next": f"{WAIT_FOR_JOB} A video can take several minutes.",
    }


@tool(
    "Schedule a Campaign", READ_CAMPAIGN, READ_CONNECTIONS, "POST /campaigns/{campaign_id}/publish/schedule",
    "PUT /campaigns/{campaign_id}/publish/schedule", public=True,
)
async def schedule_campaign(
    api: ApiCaller,
    campaign_id: CampaignId,
    scheduled_at: Annotated[datetime, Field(description="When, with the timezone, such as 2027-01-15T09:00:00+01:00.")],
    platforms: Annotated[
        Optional[list[PublishPlatform]],
        Field(max_length=10, description=f"Required for a new schedule. {_PLATFORMS_HINT} Leave out to keep them when you move a schedule."),
    ] = None,
) -> dict[str, Any]:
    """Schedule an approved Campaign, or move one that is scheduled to another time or other platforms. PUBLIC: it
    goes out on the person's real accounts at that time with no further check. Get their agreement on the text, the
    platforms and the time first."""
    when = require_timezone(scheduled_at)
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        _refuse_blog_schedule(campaign)
        moving = bool(campaign.get("scheduled_at"))
        # Kept platforms are checked again: one may be disconnected or left out by
        # now, and a stored empty list means every connected one, which nobody named.
        wanted = _require_platforms(platforms or (campaign.get("scheduled_platforms") if moving else None))
        _refuse_unapproved(campaign)
        names = await _check_platforms(api, campaign, wanted)
        send = api.put if moving else api.post
        data = await send(
            "/campaigns/{campaign_id}/publish/schedule", {"scheduled_at": when, "platforms": names}, campaign_id=campaign_id,
        )
    return {
        "campaign_id": str(campaign_id), "job_id": data["job_id"], "scheduled_at": data["scheduled_at"], "platforms": names,
        "next": "Tell the person when and where it goes out. cancel_schedule stops it.",
    }


@tool("Cancel a schedule", READ_CAMPAIGN, "DELETE /campaigns/{campaign_id}/publish/schedule", destructive=True)
async def cancel_schedule(api: ApiCaller, campaign_id: CampaignId) -> dict[str, Any]:
    """Cancel a Campaign's scheduled time, so it does not go out. The Campaign and its text stay. A blog the person
    scheduled on its own in PersonPress can only be changed there."""
    async with campaign_turn(api, campaign_id):
        _refuse_blog_schedule(await _read(api, campaign_id))
        data = await api.delete("/campaigns/{campaign_id}/publish/schedule", campaign_id=campaign_id)
    return with_next(pick(data, ("campaign_id", "status")), "Call schedule_campaign to give it another time.")


def _last_results(campaign: dict[str, Any]) -> dict[str, Any]:
    """What the last publish recorded for each platform."""
    try:
        results = json.loads((campaign.get("publish_job") or {}).get("error_details") or "{}")
    except ValueError:
        return {}
    return results if isinstance(results, dict) else {}


@tool("Retry a failed post", READ_CAMPAIGN, READ_CONNECTIONS, "POST /campaigns/{campaign_id}/publish/retry", public=True)
async def retry_publish(
    api: ApiCaller,
    campaign_id: CampaignId,
    platform: Annotated[PublishPlatform, Field(description="The one platform that failed.")],
    post_again_anyway: Annotated[
        bool,
        Field(description="Leave false. True only when the person themselves asks for it, after they looked at their "
                          "account and saw that the post is not there. It can publish the same post twice."),
    ] = False,
) -> dict[str, Any]:
    """Publish again to one platform that failed. PUBLIC: it posts to the person's real account. Fix the reason in
    publish_error first (see get_campaign). At most three attempts. When PersonPress does not know whether the post
    went out, this is refused until the person has looked at their account."""
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        [name] = await _check_platforms(api, campaign, [platform])
        result = _last_results(campaign).get(name)
        if name in (campaign.get("published_platforms") or []):
            raise ApiError("ALREADY_PUBLISHED", f"This Campaign is already published on {name}. Nothing was sent.", status=409)
        unknown = result == OUTCOME_UNKNOWN_RESULT
        if unknown and not post_again_anyway:
            raise ApiError(
                "OUTCOME_UNKNOWN",
                f"PersonPress sent this post to {name} but got no answer, so it may already be live. Nothing was sent again.",
                status=409,
                next_step=f"Ask the person to look at their {name} account. Only if they say the post is not there and ask "
                          "you to post it again, call retry_publish with post_again_anyway true.",
            )
        if not is_failed_result(result):
            raise ApiError(
                "NO_RECORDED_FAILURE",
                f"No failure is recorded for {name}, so sending again could post it twice. Nothing was sent.",
                status=409,
                next_step="Call get_campaign to see where each post stands. If a post is missing with no failure shown, "
                          "ask the person to look at their account and publish it in PersonPress.",
            )
        body: dict[str, Any] = {"platform": name}
        if unknown:
            body["post_again_anyway"] = True
        data = await api.post("/campaigns/{campaign_id}/publish/retry", body, campaign_id=campaign_id)
    return {"campaign_id": str(campaign_id), "job_id": data["job_id"], "platform": name, "next": WAIT_FOR_JOB}


_NOW_PUBLISHED = (
    "The Campaign now counts as published, so schedule_campaign is refused. publish_campaign can still publish its "
    "social posts now."
)


async def _refuse_existing_article(api: ApiCaller, campaign: dict[str, Any]) -> None:
    """Our route answers with the Article that exists and changes nothing in it, so say so instead."""
    if not campaign.get("article_id"):
        return
    try:
        article = await api.get("/articles/{article_id}", article_id=campaign["article_id"])
    except ApiError as exc:
        if exc.status == 404:
            return
        raise
    known = {"article_id": article["id"], "slug": article.get("slug"), "status": article["status"]}
    if article["status"] == "hidden":
        raise ApiError(
            "ARTICLE_HIDDEN", "This Campaign already has an Article, and it is hidden. Nothing was changed.", status=409, detail=known,
            next_step=f"To show it, call update_article with article_id {article['id']} and status published, if the person agrees.",
        )
    raise ApiError(
        "ALREADY_PUBLISHED", "The Article of this Campaign is already live on the hosted blog. Nothing was changed.",
        status=409, detail=known, next_step=f"To change it, call update_article with article_id {article['id']}.",
    )


@tool(
    "Publish the blog", READ_CAMPAIGN, "GET /articles/{article_id}", "POST /campaigns/{campaign_id}/publish-headless",
    "POST /campaigns/{campaign_id}/publish/github", public=True,
)
async def publish_blog(
    api: ApiCaller,
    campaign_id: CampaignId,
    destination: Annotated[
        Literal["hosted_blog", "github_pull_request", "github_commit"],
        Field(description="hosted_blog is the Article PersonPress serves to the person's own site. github_pull_request "
                          "opens a pull request to review. github_commit goes straight to the site's repository."),
    ],
    author: Annotated[Optional[str], Field(max_length=200, description="GitHub only: the author's name.")] = None,
    categories: Annotated[Optional[list[str]], Field(max_length=20, description="GitHub only.")] = None,
) -> dict[str, Any]:
    """Publish now only the blog of an approved Campaign, to the PersonPress hosted blog or to GitHub. PUBLIC: it
    appears on the person's live site. Get their agreement first. hosted_blog and github_commit set the whole Campaign
    to published, and schedule_campaign is then refused. So use the right order: github_pull_request first (the
    Campaign stays approved), then publish_campaign or schedule_campaign for the social posts, WordPress and Webflow,
    which also put the Article on the hosted blog. Use hosted_blog only when nothing has to be scheduled."""
    hosted = destination == "hosted_blog"
    if hosted and (author or categories):
        raise ApiError("INVALID_INPUT", "author and categories work only with GitHub.", status=422)
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        _refuse_unapproved(campaign)
        _refuse_scheduled(campaign)
        if hosted:
            await _refuse_existing_article(api, campaign)
            # Always now: a time set here has no job that cancel_schedule could stop.
            data = await api.post("/campaigns/{campaign_id}/publish-headless", campaign_id=campaign_id)
            view = {"campaign_id": str(campaign_id), **pick(data, ("article_id", "slug", "status")), "campaign_status": "published"}
            if data.get("status") == "hidden":
                return with_next(view, f"The Article is hidden, so nobody sees it yet. update_article can show it. {_NOW_PUBLISHED}")
            return with_next(view, f"The Article is live. {_NOW_PUBLISHED}")
        data = await api.post(
            "/campaigns/{campaign_id}/publish/github",
            {"mode": "pr" if destination == "github_pull_request" else "commit", "author": author, "categories": categories},
            campaign_id=campaign_id,
        )
    after = (
        "The Campaign stays approved, so publish_campaign or schedule_campaign can follow."
        if destination == "github_pull_request" else f"When it is complete: {_NOW_PUBLISHED[0].lower()}{_NOW_PUBLISHED[1:]}"
    )
    return {"campaign_id": str(campaign_id), "job_id": data["job_id"], "next": f"{WAIT_FOR_JOB} {after}"}
