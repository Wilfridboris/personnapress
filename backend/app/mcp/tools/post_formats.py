"""Each platform's post: its format, its thread or poll, and whether it is part of the Campaign."""
from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from app.mcp.caller import ApiCaller, ApiError
from app.mcp.guards import EDIT_READS, campaign_edit
from app.mcp.registry import tool
from app.mcp.results import pick, with_next
from app.mcp.tools._types import ASK_FOR_SHORT, WAIT_FOR_JOB, CampaignId, Social
from app.mcp.tools.campaigns import post_view, short_without_time

PostFormatName = Literal["feed", "thread", "poll", "multi_image", "carousel", "document", "story", "reel", "video", "short"]


@tool(
    "Choose a post format", *EDIT_READS, "PATCH /campaigns/{campaign_id}/post-formats/{platform}",
    destructive=True, idempotent=True,
)
async def set_post_format(
    api: ApiCaller,
    campaign_id: CampaignId,
    platform: Social,
    post_format: Annotated[PostFormatName, Field(description="One of the formats get_campaign lists for this platform.")],
) -> dict[str, Any]:
    """Choose how one platform's post is published. X: feed, thread, poll, multi_image, video. LinkedIn: feed, poll,
    multi_image, document, video. Instagram: feed, carousel, story, reel. Facebook: feed, story, reel. Threads: feed,
    carousel, video. YouTube: short. A thread, poll or document is drafted in the background. A reel, video, short,
    story, carousel or multi_image needs media next."""
    async with campaign_edit(api, campaign_id) as campaign:
        data = await api.patch(
            "/campaigns/{campaign_id}/post-formats/{platform}", {"post_format": post_format},
            campaign_id=campaign_id, platform=platform,
        )
    if post_format == "short":
        next_step = f"Call set_post_media to choose the video. {ASK_FOR_SHORT}{short_without_time(campaign, data)}"
    elif data.get("job_id"):
        next_step = f"{WAIT_FOR_JOB} Then call get_campaign to read the draft."
    elif data.get("media_limits") or data.get("video_limits"):
        next_step = "Call set_post_media to choose the images or the video for this post."
    else:
        next_step = "Call get_campaign to check that the post is ready."
    return with_next(post_view(data), next_step)


@tool(
    "Write a thread or a poll", *EDIT_READS, "PUT /campaigns/{campaign_id}/post-formats/{platform}/content",
    destructive=True, idempotent=True,
)
async def set_post_content(
    api: ApiCaller,
    campaign_id: CampaignId,
    platform: Social,
    thread_posts: Annotated[
        Optional[list[str]], Field(min_length=1, max_length=50, description="For a thread: the text of every part, in order.")
    ] = None,
    poll_question: Annotated[Optional[str], Field(max_length=1000, description="For a poll: the question.")] = None,
    poll_options: Annotated[
        Optional[list[str]], Field(min_length=2, max_length=4, description="For a poll: 2 to 4 short answers.")
    ] = None,
    poll_duration_minutes: Annotated[
        Optional[int], Field(ge=5, le=20160, description="For a poll: how long it runs. 1440 is one day. "
                                                         "LinkedIn takes 1440, 4320, 10080 or 20160.")
    ] = None,
) -> dict[str, Any]:
    """Save your own text for a post whose format is already thread or poll. Give thread_posts for a thread, or
    poll_question with poll_options for a poll. It replaces the current thread or poll."""
    poll = poll_question is not None or poll_options is not None or poll_duration_minutes is not None
    if (thread_posts is not None) == poll:
        raise ApiError("INVALID_INPUT", "Give thread_posts for a thread, or poll_question and poll_options for a poll.", status=422)
    if poll:
        if poll_question is None or poll_options is None:
            raise ApiError("INVALID_INPUT", "A poll needs both poll_question and poll_options.", status=422)
        content: dict[str, Any] = {
            "question": poll_question, "options": poll_options, "duration_minutes": poll_duration_minutes or 1440,
        }
    else:
        content = {"posts": [{"text": text} for text in thread_posts or []]}
    async with campaign_edit(api, campaign_id):
        data = await api.put(
            "/campaigns/{campaign_id}/post-formats/{platform}/content", {"content": content},
            campaign_id=campaign_id, platform=platform,
        )
    return with_next(post_view(data), "Call get_campaign to check that every post is ready.")


@tool(
    "Add or remove a platform", *EDIT_READS, "PUT /campaigns/{campaign_id}/post-formats/{platform}/inclusion",
    destructive=True, idempotent=True,
)
async def set_platform_inclusion(
    api: ApiCaller,
    campaign_id: CampaignId,
    platform: Social,
    included: Annotated[bool, Field(description="False leaves this platform out of every publish. True puts it back.")],
) -> dict[str, Any]:
    """Leave a connected platform out of a Campaign, or put it back. Its text is kept. YouTube is part of a Campaign
    only once it has a Short: included true makes one, still without a video."""
    async with campaign_edit(api, campaign_id) as campaign:
        data = await api.put(
            "/campaigns/{campaign_id}/post-formats/{platform}/inclusion", {"included": included},
            campaign_id=campaign_id, platform=platform,
        )
    view = post_view(data)
    if not included:
        next_step = "It stays out of every publish until you call this again with included true."
    elif platform == "youtube" and not view.get("ready"):
        next_step = f"Read problems. set_post_media chooses the video. {ASK_FOR_SHORT}"
    else:
        next_step = "Call get_campaign to check that this post is ready."
    if platform == "youtube":
        next_step += short_without_time(campaign, data)
    return with_next(view, next_step)


@tool(
    "Remake a LinkedIn document", *EDIT_READS,
    "POST /campaigns/{campaign_id}/post-formats/{platform}/document/regenerate", destructive=True,
)
async def regenerate_document(
    api: ApiCaller,
    campaign_id: CampaignId,
    redraft: Annotated[bool, Field(description="True writes new slides. False makes the PDF again from the current ones.")] = False,
) -> dict[str, Any]:
    """Make the PDF of a LinkedIn document post again, when it failed or its text changed. It runs in the
    background."""
    async with campaign_edit(api, campaign_id):
        data = await api.post(
            "/campaigns/{campaign_id}/post-formats/{platform}/document/regenerate", {"redraft": redraft},
            campaign_id=campaign_id, platform="linkedin",
        )
    view = post_view(data)
    return with_next(view, WAIT_FOR_JOB if view.get("job_id") else "Call get_campaign to see the document.")


@tool("Write text for a media Campaign", *EDIT_READS, "POST /campaigns/{campaign_id}/clip-copy")
async def write_media_post_text(api: ApiCaller, campaign_id: CampaignId) -> dict[str, Any]:
    """Draft the missing post text of a Campaign made from the person's own media (create_media_campaign) or from a
    clip. create_media_campaign already does this once, so call it only when that job failed. Text that exists is
    kept."""
    async with campaign_edit(api, campaign_id):
        data = await api.post("/campaigns/{campaign_id}/clip-copy", campaign_id=campaign_id)
    return with_next(pick(data, ("campaign_id", "job_id")), WAIT_FOR_JOB)
