"""Approve, publish, schedule and retry. All of it needs Full access."""
import json
from collections.abc import Awaitable, Iterable
from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Optional, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.mcp.caller import ApiCaller, ApiError
from app.mcp.guards import (
    EDIT_READS,
    READ_CAMPAIGN,
    READ_POSTS,
    campaign_turn,
    refuse_while_drafting,
    refuse_while_publishing,
    refuse_while_writing,
    say_time,
    utc_time,
)
from app.mcp.registry import tool
from app.mcp.results import pick, with_next
from app.mcp.tools._blog import (
    AFTER_THE_FAILED_POSTS,
    READ_ARTICLE,
    WITH_THE_FIRST_POST,
    WITH_THESE_POSTS,
    blog_line,
    blog_time,
    goes_with_posts,
    has_own_time,
    kept_hidden,
)
from app.mcp.tools._types import (
    ASK_FOR_SHORT,
    MAKE_SHORT_FIRST,
    WAIT_FOR_JOB,
    CampaignId,
    PublishPlatform,
    look_for_short,
    require_timezone,
)
from app.mcp.tools.clients import connection_name
from app.services.post_formats import as_connected
from app.services.publishing import connected_publish_targets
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


def _refuse_scheduled(campaign: dict[str, Any]) -> None:
    """Before sending posts now. A blog with a time of its own holds nothing back."""
    if campaign.get("scheduled_at"):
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


async def _connected(api: ApiCaller, campaign: dict[str, Any]) -> set[str]:
    data = await api.get("/clients/{client_id}/connections", client_id=campaign["client_id"])
    return {connection_name(item) for item in data["items"] if item.get("connected")}


def _check_platforms(
    campaign: dict[str, Any], connected: set[str], platforms: list[str], *, waiting: Iterable[str] = (),
) -> list[str]:
    """The names to publish with. Refuses one our route would drop without a word."""
    names = as_connected(platforms, connected)
    missing = [p for p in names if p not in connected]
    if missing:
        raise ApiError(
            "PLATFORM_NOT_CONNECTED",
            f"Not connected for this Client: {_names(missing)}. The person connects platforms in PersonPress.",
            status=409, detail={"connected": sorted(connected)},
            next_step=f"{_names(missing)} waits for its time and cannot go out now. If the person does not want it any more, "
                      "send it in leave_out." if set(missing) <= set(waiting) else None,
        )
    left_out = [p for p in names if p in (campaign.get("excluded_platforms") or [])]
    if left_out:
        raise ApiError(
            "PLATFORM_NOT_INCLUDED", f"Left out of this Campaign: {_names(left_out)}.", status=409,
            next_step="If the person wants it, call set_platform_inclusion with included true.",
        )
    return names


@tool(
    "Approve a Campaign", *EDIT_READS, READ_POSTS, READ_ARTICLE, "POST /campaigns/{campaign_id}/approve", public=True,
)
async def approve_campaign(api: ApiCaller, campaign_id: CampaignId) -> dict[str, Any]:
    """Approve a Campaign that needs review, so it can be published. PUBLIC when posts or the blog still have a
    scheduled time: they then go out on the person's real accounts and site at that time. Show the person the final
    text and get their agreement first."""
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        await refuse_while_writing(api, campaign)
        await refuse_while_drafting(api, campaign_id)
        data = await api.post("/campaigns/{campaign_id}/approve", campaign_id=campaign_id)
        after = await api.look("/campaigns/{campaign_id}", campaign_id=campaign_id)
        why_hidden = await kept_hidden(api, after)
    view = pick(data, ("id", "status", "client_id", "dropped_platforms"))
    late = _too_late(data, after)
    late_blog = _blog_too_late(campaign, after)
    if after is None:
        said = f"It counts as {data['status']} now." if data["status"] in _OVER else "It is approved."
        return with_next(view, f"{late}{late_blog}{said} Call get_campaign to see whether it has a scheduled time.")
    view |= {**pick(after, ("scheduled_at",)), **blog_time(after)}
    runs = after.get("schedule_runs") or []
    goes = bool(after.get("with_blog")) if runs else goes_with_posts(after, why_hidden)
    when = WITH_THE_FIRST_POST if runs else AFTER_THE_FAILED_POSTS if data["status"] in ("partially_published", "failed") else None
    blog = "" if late_blog else blog_line(after, when if goes else None, why_hidden, stays="stays hidden")
    if data["status"] in _OVER:
        nothing = "None of its posts waits" if has_own_time(after) else "Nothing of it waits"
        return with_next(view, f"{late}{late_blog}{nothing} any more, so the Campaign now counts as {data['status']}.{blog}")
    if after.get("scheduled_at"):
        times = _said_runs(after) or say_time(after["scheduled_at"])
        return with_next(view, f"{late}{late_blog}It is scheduled: {times}.{blog}")
    if has_own_time(after):
        return with_next(
            view, f"{late}{blog.strip()} publish_campaign or schedule_campaign sends the social posts, if it has any.",
        )
    if goes:
        blog = " Both also put the blog live on the hosted blog, unless with_blog is false."
    github = " For a GitHub pull request, call publish_blog before either of them." if after.get("blog_html") else ""
    return with_next(
        view, f"{late}{late_blog}Call publish_campaign to publish now, or schedule_campaign for later.{blog}{github}",
    )


#: The last publish is over. What is not out yet can get a time again.
_OVER = ("published", "partially_published", "failed")


def _too_late(data: dict[str, Any], after: Optional[dict[str, Any]]) -> str:
    """The posts whose time passed while the Campaign waited for review, and what sends them. Can be empty.

    They count as failed, unless nothing is out and nothing waits: then the Campaign can go out as a whole.
    """
    dropped = data.get("dropped_platforms") or []
    if not dropped:
        return ""
    said = (
        f"The time of these posts passed while it waited for review, so they did not go out: {_names(dropped)}. "
        "Tell the person. "
    )
    if data["status"] in _OVER or set(dropped) & set((after or {}).get("failed_platforms") or []):
        others = " (send the full list as runs, with the posts that still wait)" if (after or {}).get("schedule_runs") else ""
        return said + f"If they agree, retry_publish sends one now, and schedule_campaign gives them a new time{others}. "
    if after is None:
        return said
    return said + "If they agree, publish_campaign sends them now, and schedule_campaign gives them a new time. "


def _blog_too_late(before: dict[str, Any], after: Optional[dict[str, Any]]) -> str:
    """The blog's own time that approving took away: it passed in review, or the blog is not in the Campaign any more."""
    when = before.get("article_scheduled_at")
    if not when or has_own_time(after) or (after or {}).get("article_status") == "published":
        return ""
    if utc_time(when) > datetime.now(timezone.utc):
        if after is None:
            return ""
        return f"The blog was taken out of the Campaign, so its Article stays hidden and does not go live at {say_time(when)}. "
    return (
        f"The blog's own time, {say_time(when)}, passed while it waited for review, so the blog did not go live. Tell the person. "
        "If they agree, publish_article puts it live now, and schedule_article gives it a new time, with article_id "
        f"{before['article_id']}. "
    )


def _names(platforms: Iterable[str]) -> str:
    return ", ".join(platforms)


def _said_runs(campaign: dict[str, Any]) -> str:
    """Every time of the posts that wait, with what goes out then."""
    return "; ".join(
        f"{_names(run.get('platforms') or ['every platform'])} at {say_time(run['scheduled_at'])}"
        for run in campaign.get("schedule_runs") or []
    )


async def _without_short(api: ApiCaller, campaign: dict[str, Any], connected: set[str]) -> set[str]:
    """A connected YouTube without a Short here: a run for every connected platform does not mean it."""
    if "youtube" not in connected or all(run.get("platforms") for run in campaign.get("schedule_runs") or []):
        return set()
    posts = (await api.get("/campaigns/{campaign_id}/post-formats", campaign_id=campaign["id"]))["posts"]
    return {p["platform"] for p in posts if p["platform"] == "youtube" and not p.get("status")}


def _waiting(campaign: dict[str, Any], connected: set[str], idle: Iterable[str] = ()) -> list[str]:
    """The platforms whose post waits for a time, by the names they go out with, the next one first.

    A run without names is for every connected platform, so it waits for each that can still go out. ``idle`` ones
    have no post to send.
    """
    waiting: list[str] = []
    gone = {*(campaign.get("excluded_platforms") or []), *(campaign.get("published_platforms") or []), *idle}
    can_go = [name for name in connected_publish_targets(sorted(connected), None, gone) if name in get_args(PublishPlatform)]
    for run in campaign.get("schedule_runs") or []:
        waiting += as_connected(run.get("platforms") or [], connected) or can_go
    return list(dict.fromkeys(waiting))


def _read_leave_out(leave_out: Optional[list[str]], waiting: list[str], named: list[str], connected: set[str]) -> list[str]:
    """What the person does not want to go out any more, or why that cannot be."""
    names = as_connected(leave_out or [], connected)
    if both := [p for p in names if p in named]:
        raise ApiError("INVALID_INPUT", f"Both named and in leave_out: {_names(both)}. Nothing was changed.", status=422)
    if other := [p for p in names if p not in waiting]:
        raise ApiError(
            "NOT_SCHEDULED", f"In leave_out, but not waiting for a time: {_names(other)}. Nothing was changed.", status=409,
            next_step=f"These wait: {_names(waiting)}." if waiting else "Nothing of this Campaign waits. Send no leave_out.",
        )
    return names


def _refuse_merging_times(campaign: dict[str, Any]) -> None:
    """One new time and no names: that would put posts at one time that wait for several."""
    runs = campaign.get("schedule_runs") or []
    if len(runs) > 1:
        raise ApiError(
            "SEVERAL_TIMES",
            f"The posts of this Campaign wait for several times: {_said_runs(campaign)}. This call has one time. Nothing was changed.",
            status=409, detail={"schedule_runs": runs},
            next_step="To change some of the times, send the full list as runs, with every platform that waits. To move all of "
                      "them to one time, name every platform in platforms.",
        )


def _refuse_losing_a_time(campaign: dict[str, Any], waiting: list[str], names: list[str], left: list[str]) -> None:
    """A post never comes off the schedule because a call forgot it."""
    lost = [p for p in waiting if p not in names and p not in left]
    if lost:
        raise ApiError(
            "PLATFORMS_LEFT_OUT",
            f"These posts of this Campaign wait for their time: {_said_runs(campaign)}. This call does not name {_names(lost)}, "
            "which would then not go out. Nothing was changed.",
            status=409, detail={"platforms": lost, "schedule_runs": campaign["schedule_runs"]},
            next_step=f"To keep it, name every platform that waits: {_names(waiting)}. For different times send the full list as "
                      "runs. Only if the person does not want a post to go out any more, send its platform in leave_out.",
        )


_ANOTHER_VIDEO = (
    "YouTube has this video already and refused it, so it cannot be sent again. Ask the person to look in YouTube Studio, and "
    "for another video. set_post_media chooses it, which sends an approved Campaign back to review."
)


async def _short(api: ApiCaller, campaign_id: UUID) -> Optional[dict[str, Any]]:
    """The youtube post of the Campaign, for a better answer. None when it cannot be read."""
    posts = (await api.look("/campaigns/{campaign_id}/post-formats", campaign_id=campaign_id) or {}).get("posts") or []
    return next((p for p in posts if p["platform"] == "youtube"), None)


async def _look_for(api: ApiCaller, campaign_id: UUID, platforms: list[str]) -> str:
    """Where the person looks for posts that may be live."""
    others = [p for p in platforms if p != "youtube"]
    said = [f"Ask the person to look at their {_names(others)} account."] if others else []
    if "youtube" in platforms:
        said.append(look_for_short(((await _short(api, campaign_id) or {}).get("content") or {}).get("visibility")))
    return " ".join(said)


async def _explain_short(api: ApiCaller, campaign_id: UUID, exc: ApiError) -> None:
    """Why a Short is not ready to go out, and what to do first."""
    post = await _short(api, campaign_id)
    others = [p for p in exc.detail["platforms"] if p != "youtube"]
    rest = f" For {_names(others)}, call get_campaign and read the problems." if others else ""
    if post and not post.get("status"):
        # "Choose a video." is about a Short that is not there.
        exc.message = f"This Campaign has no YouTube Short. {exc.message}" if others else "This Campaign has no YouTube Short."
        exc.next_step = f"Nothing was sent. {MAKE_SHORT_FIRST}{rest}"
    elif post and (post.get("refused_video") or {}).get("on_post"):
        exc.next_step = f"Nothing was sent. {_ANOTHER_VIDEO}{rest}"
    else:
        exc.next_step = f"Nothing was sent. Call get_campaign and read the problems of each post. {ASK_FOR_SHORT}"


async def _send(api: ApiCaller, campaign_id: UUID, call: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    """Our route refuses a platform whose last post may already be live. Says what the agent can do then."""
    try:
        return await call
    except ApiError as exc:
        platforms = exc.detail.get("platforms") or [] if isinstance(exc.detail, dict) else []
        if exc.code == "OUTCOME_UNKNOWN":
            look = await _look_for(api, campaign_id, platforms) or "Ask the person to look at that account."
            exc.next_step = (
                f"Nothing was sent. {look} If the post is there, they confirm it "
                "themselves with It is live on the Campaign page. Leave the platform out, or, only if they say "
                "the post is not there and ask you to post it again, call retry_publish with post_again_anyway true."
            )
        elif exc.code == "PUBLISH_SCHEDULED":
            exc.next_step = (
                "Nothing was sent. The post waits for its time, and sending it now too would post it twice. "
                "schedule_campaign moves it."
            )
        elif exc.code == "FORMAT_VALIDATION_FAILED" and "youtube" in platforms:
            await _explain_short(api, campaign_id, exc)
        elif exc.code == "VIDEO_REFUSED":
            exc.next_step = f"Nothing was sent. {_ANOTHER_VIDEO}"
        raise


@tool(
    "Publish now", READ_CAMPAIGN, READ_CONNECTIONS, READ_POSTS, READ_ARTICLE, "POST /campaigns/{campaign_id}/publish", public=True,
)
async def publish_campaign(
    api: ApiCaller,
    campaign_id: CampaignId,
    platforms: Annotated[Optional[list[PublishPlatform]], Field(max_length=10, description=f"Required. {_PLATFORMS_HINT}")] = None,
    with_blog: Annotated[
        Optional[bool],
        Field(description="Whether the Campaign's blog goes live on the hosted blog too. Leave out for yes, also when an earlier "
              "schedule left it out."),
    ] = None,
) -> dict[str, Any]:
    """Publish an approved Campaign now. PUBLIC: it posts to the person's real accounts and cannot be taken back
    from here. Get their agreement on the text and the platforms first. The blog goes to wordpress, wordpress-com or
    webflow when you name them. It also goes live on the PersonPress hosted blog once the posts are out, unless
    with_blog is false, it has a time of its own, or it was unscheduled or hidden before: the answer says which. For
    GitHub, or for only the hosted blog, use publish_blog. A YouTube Short is public unless its visibility says
    otherwise, and it cannot be sent again once YouTube has it. It runs in the background."""
    wanted = _require_platforms(platforms)
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        _refuse_unapproved(campaign)
        _refuse_scheduled(campaign)
        names = _check_platforms(campaign, await _connected(api, campaign), wanted)
        if set(names) <= set(campaign.get("published_platforms") or []):
            raise ApiError("ALREADY_PUBLISHED", "This Campaign is already published on every platform you named.", status=409)
        why_hidden = await kept_hidden(api, campaign)
        body = {"platforms": names} | ({} if with_blog is None else {"with_blog": with_blog})
        data = await _send(api, campaign_id, api.post("/campaigns/{campaign_id}/publish", body, campaign_id=campaign_id))
    goes = with_blog is not False and goes_with_posts(campaign, why_hidden)
    view = {"campaign_id": str(campaign_id), "job_id": data["job_id"], "platforms": names, **blog_time(campaign)}
    if campaign.get("blog_html"):
        view["with_blog"] = goes
    line = blog_line(campaign, WITH_THESE_POSTS if goes else None, why_hidden)
    return with_next(view, f"{WAIT_FOR_JOB} A video can take several minutes.{line}")


class ScheduleRun(BaseModel):
    """Some platforms at one time."""

    model_config = ConfigDict(extra="forbid")

    scheduled_at: Annotated[datetime, Field(description="When, with the timezone.")]
    platforms: Annotated[list[PublishPlatform], Field(min_length=1, max_length=10, description="What goes out then.")]


def _asked_times(
    scheduled_at: Optional[datetime], platforms: Optional[list[str]], runs: Optional[list[ScheduleRun]]
) -> dict[str, Any]:
    """The times as our route takes them, or why they cannot be read."""
    if runs is not None:
        if scheduled_at is not None or platforms is not None:
            raise ApiError("INVALID_INPUT", "Give runs, or scheduled_at with platforms, not both. Nothing was changed.", status=422)
        return {"runs": [{"scheduled_at": require_timezone(run.scheduled_at), "platforms": list(run.platforms)} for run in runs]}
    if scheduled_at is None:
        raise ApiError(
            "INVALID_INPUT", "Give scheduled_at with platforms for one time, or runs for several times.", status=422,
        )
    return {"scheduled_at": require_timezone(scheduled_at)}


@tool(
    "Schedule a Campaign", READ_CAMPAIGN, READ_CONNECTIONS, READ_POSTS, READ_ARTICLE, "POST /campaigns/{campaign_id}/publish/schedule",
    "PUT /campaigns/{campaign_id}/publish/schedule", public=True,
)
async def schedule_campaign(
    api: ApiCaller,
    campaign_id: CampaignId,
    scheduled_at: Annotated[
        Optional[datetime],
        Field(description="One time for all, with the timezone, such as 2027-01-15T09:00:00+01:00. For several times use runs."),
    ] = None,
    platforms: Annotated[
        Optional[list[PublishPlatform]],
        Field(max_length=10, description=f"Goes with scheduled_at. Required for a new schedule. {_PLATFORMS_HINT} "
              "Leave out to keep them when you move a schedule."),
    ] = None,
    runs: Annotated[
        Optional[list[ScheduleRun]],
        Field(min_length=1, max_length=10, description="Instead of scheduled_at and platforms: each platform at its own time. "
              "Name each platform once. To change times later, send the full list again."),
    ] = None,
    with_blog: Annotated[
        Optional[bool],
        Field(description="Whether the Campaign's blog goes live on the hosted blog with the first post. Leave out to keep "
              "the choice made before, which is true for a new schedule. A blog with a time of its own keeps it."),
    ] = None,
    leave_out: Annotated[
        Optional[list[PublishPlatform]],
        Field(max_length=10, description="Platforms that wait for a time and should not go out any more. Every platform that "
              "waits must be named or be in here."),
    ] = None,
) -> dict[str, Any]:
    """Schedule an approved Campaign, at one time (scheduled_at and platforms) or with a time for each platform (runs),
    or change the times and platforms of one that is scheduled. One that was published before, or failed, can get a
    time for the platforms that are not out yet. PUBLIC: it goes out on the person's real accounts at those times with
    no further check. Get their agreement on the text, the platforms and the times first. A YouTube Short is public
    unless its visibility says otherwise, and it cannot be sent again once YouTube has it."""
    body = _asked_times(scheduled_at, platforms, runs)
    if with_blog is not None:
        body["with_blog"] = with_blog
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        _refuse_unapproved(campaign)
        moving = bool(campaign.get("scheduled_at"))
        wanted = platforms if runs is None else [p for run in runs for p in run.platforms]
        kept = not wanted
        if kept:
            _refuse_merging_times(campaign)
            # Kept platforms are checked again: one may be disconnected or left out by
            # now, and a stored empty list means every connected one, which nobody named.
            wanted = _require_platforms(campaign.get("scheduled_platforms") if moving else None)
        connected = await _connected(api, campaign)
        waiting = _waiting(campaign, connected, await _without_short(api, campaign, connected))
        left = _read_leave_out(leave_out, waiting, [] if kept else as_connected(wanted, connected), connected)
        if kept:
            wanted = [p for p in as_connected(wanted, connected) if p not in left]
            if not wanted:
                raise ApiError(
                    "INVALID_INPUT", "With this leave_out no post would be left to schedule. Nothing was changed.", status=422,
                    next_step="To take the time of every post away, call cancel_schedule.",
                )
        names = _check_platforms(campaign, connected, wanted, waiting=waiting)
        _refuse_losing_a_time(campaign, waiting, names, left)
        if runs is None:
            body["platforms"] = names
        send = api.put if moving else api.post
        data = await _send(
            api, campaign_id, send("/campaigns/{campaign_id}/publish/schedule", body, campaign_id=campaign_id),
        )
        after = await api.look("/campaigns/{campaign_id}", campaign_id=campaign_id)
        why_hidden = await kept_hidden(api, after)
    # Our route takes a platform that is out already off the list.
    going = list(dict.fromkeys(p for run in data["runs"] for p in run.get("platforms") or [])) or names
    view = {
        "campaign_id": str(campaign_id), "job_id": data["job_id"], "scheduled_at": data["scheduled_at"], "platforms": going,
        "runs": data["runs"], **pick(after or {}, ("with_blog", "article_id", "article_scheduled_at")),
    }
    step = (
        "Tell the person when each post goes out, and where. cancel_schedule stops all of it." if len(data["runs"]) > 1
        else "Tell the person when and where it goes out. cancel_schedule stops it."
    )
    if out := [p for p in names if p not in going]:
        view["already_published"] = out
        step += f" {_names(out)} is out already, so it does not go out again."
    if left:
        view["no_longer_scheduled"] = left
        step += f" No longer scheduled: {_names(left)}. Tell them that too."
    goes = bool(after and after.get("with_blog"))
    return with_next(view, step + blog_line(after, WITH_THE_FIRST_POST if goes else None, why_hidden))


@tool("Cancel a schedule", READ_CAMPAIGN, "DELETE /campaigns/{campaign_id}/publish/schedule", destructive=True)
async def cancel_schedule(
    api: ApiCaller,
    campaign_id: CampaignId,
    include_blog: Annotated[
        bool,
        Field(description="Needed only when posts wait and the blog has a time of its own: true cancels both."),
    ] = False,
) -> dict[str, Any]:
    """Cancel everything of a Campaign that waits for a time, so it does not go out: the posts at all their times, and
    its blog. When the blog has a time of its own next to posts that wait, this is refused until include_blog is true,
    because the blog cannot be kept. The Campaign and its text stay. A post that is being sent goes on. To cancel only
    the blog, use cancel_article_schedule. To cancel only some posts, use leave_out in schedule_campaign."""
    async with campaign_turn(api, campaign_id):
        campaign = await api.get("/campaigns/{campaign_id}", campaign_id=campaign_id)
        posts_waited = bool(campaign.get("schedule_runs") or campaign.get("scheduled_at"))
        if not posts_waited:
            refuse_while_publishing(campaign)  # nothing else could be canceled
        if posts_waited and has_own_time(campaign) and not include_blog:
            raise _blog_would_go_too(campaign)
        data = await api.delete("/campaigns/{campaign_id}/publish/schedule", campaign_id=campaign_id)
    view = pick(data, ("campaign_id", "status", "publishing", "published_platforms"))
    steps = []
    if data.get("publishing"):
        steps.append("A post was already being published and is not stopped.")
    if posts_waited:
        steps.append(_AFTER_CANCEL.get(data["status"], _AFTER_CANCEL["approved"]))
    if when := campaign.get("article_scheduled_at"):
        view["article_id"] = campaign["article_id"]
        steps.append(f"The blog was to go live at {say_time(when)}. That is canceled too.")
        # Our route holds a blog back that was the only thing waiting (or while a post goes out).
        steps.append(
            "schedule_article gives it a time again, with article_id. If you publish or schedule the posts again, that answer "
            "says whether the blog goes with them."
            if posts_waited and not data.get("publishing") else
            "It stays hidden until schedule_article or publish_article is called for it, with article_id."
        )
    return with_next(view, " ".join(steps) or _AFTER_CANCEL["approved"])


def _blog_would_go_too(campaign: dict[str, Any]) -> ApiError:
    when, article_id = say_time(campaign["article_scheduled_at"]), campaign["article_id"]
    waiting = _said_runs(campaign) or f"the posts at {say_time(campaign['scheduled_at'])}"
    return ApiError(
        "BLOG_HAS_OWN_TIME",
        f"Posts of this Campaign wait ({waiting}), and its blog has a time of its own: {when}. This cancels both. Nothing was "
        "changed.",
        status=409, detail={**blog_time(campaign), "schedule_runs": campaign.get("schedule_runs") or []},
        next_step="Ask the person. If both should stop, call this again with include_blog true. To keep the time of the blog, do "
                  f"that too and then call schedule_article with article_id {article_id} and {when}. To stop only the blog, call "
                  "cancel_article_schedule.",
    )


_AFTER_CANCEL = {
    "approved": "Call schedule_campaign to give it another time.",
    "pending_approval": "The Campaign still needs review. Call approve_campaign when the person agrees, then schedule_campaign.",
    "published": "Some of it went out before, so the Campaign counts as published. For the posts that are not out, "
                 "schedule_campaign gives another time and publish_campaign sends them now.",
    "partially_published": "Some of it went out before and some failed. retry_publish sends one that failed again now, and "
                           "schedule_campaign gives the posts that are not out another time.",
    "failed": "Nothing is out, and the last publish failed. retry_publish sends one that failed again now, and "
              "schedule_campaign gives the posts another time.",
}


def _last_results(campaign: dict[str, Any]) -> dict[str, Any]:
    """What the last publish recorded for each platform."""
    try:
        results = json.loads((campaign.get("publish_job") or {}).get("error_details") or "{}")
    except ValueError:
        return {}
    return results if isinstance(results, dict) else {}


@tool("Retry a failed post", READ_CAMPAIGN, READ_CONNECTIONS, READ_POSTS, "POST /campaigns/{campaign_id}/publish/retry", public=True)
async def retry_publish(
    api: ApiCaller,
    campaign_id: CampaignId,
    platform: Annotated[PublishPlatform, Field(description="The one platform that failed.")],
    post_again_anyway: Annotated[
        bool,
        Field(description="Leave false. True only when the person themselves asks for it, after they looked at their "
                          "account and saw that the post is not there. For a YouTube Short that is YouTube Studio, under "
                          "Content: a private, unlisted or still processing one does not show on the channel page. It can "
                          "publish the same post twice."),
    ] = False,
) -> dict[str, Any]:
    """Publish again to one platform that failed. PUBLIC: it posts to the person's real account. Fix the reason in
    publish_error first (see get_campaign). At most three attempts. When PersonPress does not know whether the post
    went out, this is refused until the person has looked at their account. If the post is there, only they can
    confirm that, on the Campaign page. A YouTube Short cannot be sent again once YouTube has its video: this is then
    refused until another video is chosen."""
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        [name] = _check_platforms(campaign, await _connected(api, campaign), [platform])
        result = _last_results(campaign).get(name)
        if name in (campaign.get("published_platforms") or []):
            raise ApiError("ALREADY_PUBLISHED", f"This Campaign is already published on {name}. Nothing was sent.", status=409)
        # The result of an earlier publish counts too, and the last one may say nothing about it.
        unknown = name in (campaign.get("unknown_result_platforms") or []) or result == OUTCOME_UNKNOWN_RESULT
        if unknown and not post_again_anyway:
            raise ApiError(
                "OUTCOME_UNKNOWN",
                f"PersonPress does not know if this post went out to {name}, so it may already be live. Nothing was sent again.",
                status=409,
                next_step=f"{await _look_for(api, campaign_id, [name])} If the post is there, they confirm it themselves "
                          "with It is live on the Campaign page. Only if they say the post is not there and ask "
                          "you to post it again, call retry_publish with post_again_anyway true.",
            )
        # A post that failed while others wait is on another job than the one shown.
        failed = is_failed_result(result) or name in (campaign.get("failed_platforms") or [])
        if not unknown and not failed:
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
        data = await _send(
            api, campaign_id, api.post("/campaigns/{campaign_id}/publish/retry", body, campaign_id=campaign_id),
        )
    return {"campaign_id": str(campaign_id), "job_id": data["job_id"], "platform": name, "next": WAIT_FOR_JOB}


_NOW_PUBLISHED = (
    "The Campaign now counts as published. If it has social posts that are not out, publish_campaign or "
    "schedule_campaign can still send them."
)
_STILL_APPROVED = "The Campaign stays approved, so publish_campaign or schedule_campaign can follow."
_POSTS_STILL_WAIT = "Its posts still go out at their time."


async def _refuse_existing_article(api: ApiCaller, campaign: dict[str, Any]) -> None:
    """A hidden Article may be hidden on purpose, and our route would show it. A live one stays as it is.

    One with a scheduled time is on its way out already, so it can go now.
    """
    if not campaign.get("article_id"):
        return
    try:
        article = await api.get("/articles/{article_id}", article_id=campaign["article_id"])
    except ApiError as exc:
        if exc.status == 404:
            return
        raise
    known = {"article_id": article["id"], "slug": article.get("slug"), "status": article["status"]}
    if article["status"] == "hidden" and article.get("scheduled_at"):
        return
    if article["status"] == "hidden":
        raise ApiError(
            "ARTICLE_HIDDEN", "This Campaign already has an Article, and it is hidden. Nothing was changed.", status=409, detail=known,
            next_step=f"To show it, call publish_article with article_id {article['id']}, or schedule_article for later, if the "
                      "person agrees.",
        )
    raise ApiError(
        "ALREADY_PUBLISHED", "The Article of this Campaign is already live on the hosted blog. Nothing was changed.",
        status=409, detail=known, next_step=f"To change it, call update_article with article_id {article['id']}.",
    )


@tool(
    "Publish the blog", READ_CAMPAIGN, READ_ARTICLE, "POST /campaigns/{campaign_id}/publish-headless",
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
    appears on the person's live site. Get their agreement first. For the hosted blog at a later time call
    schedule_article with the article_id from get_campaign. github_commit also puts the Article on the hosted blog,
    unless it was unscheduled, hidden or has a time of its own, and sets the whole Campaign to published. hosted_blog
    does that when no social post is left to send. After github_pull_request the Campaign stays approved, so
    publish_campaign or schedule_campaign can follow, which also put the Article on the hosted blog."""
    hosted = destination == "hosted_blog"
    if hosted and (author or categories):
        raise ApiError("INVALID_INPUT", "author and categories work only with GitHub.", status=422)
    async with campaign_turn(api, campaign_id):
        campaign = await _read(api, campaign_id)
        _refuse_unapproved(campaign)
        if hosted:
            # Posts that wait are no reason to refuse: they find the Article live and leave it alone.
            await _refuse_existing_article(api, campaign)
            data = await api.post("/campaigns/{campaign_id}/publish-headless", campaign_id=campaign_id)
            view = {"campaign_id": str(campaign_id), **pick(data, ("article_id", "slug", "status")), "campaign_status": data["campaign_status"]}
            had_time = campaign.get("article_scheduled_at")
            gone = f" Its scheduled time, {say_time(had_time)}, is gone now." if had_time else ""
            rest = (
                _NOW_PUBLISHED if data["campaign_status"] == "published"
                else _POSTS_STILL_WAIT if campaign.get("scheduled_at") else _STILL_APPROVED
            )
            return with_next(view, f"The Article is live.{gone} {rest}")
        _refuse_scheduled(campaign)
        why_hidden = await kept_hidden(api, campaign)
        data = await api.post(
            "/campaigns/{campaign_id}/publish/github",
            {"mode": "pr" if destination == "github_pull_request" else "commit", "author": author, "categories": categories},
            campaign_id=campaign_id,
        )
    if destination == "github_pull_request":
        after = f"{_STILL_APPROVED}{blog_line(campaign, None, why_hidden, stays='is not on the hosted blog with this')}"
    else:
        # The commit puts the Article live as well, like a post that works.
        goes = "goes live on the hosted blog too, when the commit is done." if goes_with_posts(campaign, why_hidden) else None
        after = (
            f"When it is complete: {_NOW_PUBLISHED[0].lower()}{_NOW_PUBLISHED[1:]}"
            f"{blog_line(campaign, goes, why_hidden, stays='does not go live on the hosted blog with the commit')}"
        )
    return {
        "campaign_id": str(campaign_id), "job_id": data["job_id"], **blog_time(campaign),
        "next": f"{WAIT_FOR_JOB} {after}",
    }
