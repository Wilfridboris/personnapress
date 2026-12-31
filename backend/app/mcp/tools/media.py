"""Images and videos: what a Campaign holds, adding files, and Campaigns made from the person's own media."""
from typing import Annotated, Any, Literal, Optional
from urllib.parse import quote, urlencode
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.mcp.caller import ApiCaller, ApiError
from app.mcp.guards import EDIT_READS, campaign_edit
from app.mcp.registry import tool
from app.mcp.results import pick, with_next
from app.mcp.tools._types import (
    ASK_FOR_SHORT,
    MAKE_SHORT_FIRST,
    PLAN_MEDIA,
    USE_IMAGE,
    USE_VIDEO,
    WAIT_FOR_JOB,
    CampaignId,
    ClientId,
    Social,
    SocialPlatform,
)
from app.mcp.tools.campaigns import post_view
from app.mcp.tools.post_formats import PostFormatName

#: Storage stops accepting a signed upload after two hours, whatever the ticket says.
UPLOAD_MINUTES = 120

MediaId = Annotated[UUID, Field(description="The image's or video's id, from list_campaign_media.")]


def _upload_request(ticket: dict[str, Any]) -> dict[str, Any]:
    """The one PUT request that stores the file (the web app uses the resumable route of the same ticket)."""
    base = ticket["endpoint"].split("/storage/v1/", 1)[0]
    path = quote(f"{ticket['bucket']}/{ticket['object_name']}")
    return {
        "method": "PUT",
        "url": f"{base}/storage/v1/object/upload/sign/{path}?{urlencode({'token': ticket['token']})}",
        "headers": {"Content-Type": ticket["content_type"]},
        "expires_in_minutes": UPLOAD_MINUTES,
    }


def _video_view(video: dict[str, Any]) -> dict[str, Any]:
    view = pick(video, ("id", "status", "filename", "url", "removed_at", "deletes_at"))
    facts = video.get("metadata") or {}
    view.update(pick(facts, ("duration_seconds", "width", "height", "byte_size")))
    view["fits"] = [pick(f, ("platform", "post_format", "fits", "messages", "blocker")) for f in video.get("fits") or []]
    return view


@tool(
    "List a Campaign's media", "GET /campaigns/{campaign_id}/media-items", "GET /campaigns/{campaign_id}/videos",
    read_only=True,
)
async def list_campaign_media(api: ApiCaller, campaign_id: CampaignId) -> dict[str, Any]:
    """List the images and videos a Campaign holds, with their ids, and for each video which platforms and formats
    it fits. An image with cover_only is a video's cover, not a picture for a post. Videos are deleted 7 days after
    they are posted: deletes_at says when, and one with status removed has no url and no post can use it again. Also
    gives the upload rules for videos."""
    media = await api.get("/campaigns/{campaign_id}/media-items", campaign_id=campaign_id)
    videos = await api.get("/campaigns/{campaign_id}/videos", campaign_id=campaign_id)
    return {
        "images": [pick(i, ("id", "url", "alt", "position", "cover_only")) for i in media["items"] if i["media_type"] == "image"],
        "videos": [_video_view(v) for v in videos["items"]],
        "video_upload_rules": pick(videos["upload_limits"], ("max_bytes", "container_summary", "mime_types", "max_items")),
        "next": "Call set_post_media to use them in a post, or import_media_from_link to add an image or a video.",
    }


@tool(
    "Describe an image", *EDIT_READS, "PATCH /campaigns/{campaign_id}/media-items/{media_item_id}",
    destructive=True, idempotent=True,
)
async def update_image_alt(
    api: ApiCaller,
    campaign_id: CampaignId,
    media_id: MediaId,
    alt: Annotated[str, Field(max_length=500, description="What the image shows, for people who cannot see it. Empty clears it.")],
) -> dict[str, Any]:
    """Set the description (alt text) of one image in a Campaign."""
    async with campaign_edit(api, campaign_id):
        data = await api.patch(
            "/campaigns/{campaign_id}/media-items/{media_item_id}", {"alt": alt},
            campaign_id=campaign_id, media_item_id=media_id,
        )
    return with_next(
        pick(data, ("id", "url", "alt", "campaign_status")),
        "Call get_campaign to check that every post is ready. A Campaign that was approved needs approve_campaign again.",
    )


@tool(
    "Remove an image or video", *EDIT_READS, "DELETE /campaigns/{campaign_id}/media-items/{media_item_id}",
    "DELETE /campaigns/{campaign_id}/videos/{item_id}", destructive=True,
)
async def remove_campaign_media(
    api: ApiCaller,
    campaign_id: CampaignId,
    media_id: MediaId,
    media_type: Annotated[Literal["image", "video"], Field(description="What it is.")],
) -> dict[str, Any]:
    """Delete one image or video from a Campaign for good, and take it out of the posts that use it. The file
    cannot be brought back. Media of a published post cannot be removed."""
    async with campaign_edit(api, campaign_id):
        if media_type == "video":
            await api.delete("/campaigns/{campaign_id}/videos/{item_id}", campaign_id=campaign_id, item_id=media_id)
        else:
            await api.delete(
                "/campaigns/{campaign_id}/media-items/{media_item_id}", campaign_id=campaign_id, media_item_id=media_id,
            )
    return {"removed": str(media_id), "next": "Call get_campaign to check that every post still has what it needs."}


class PostMedia(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_id: Annotated[UUID, Field(description="From list_campaign_media.")]
    caption: Annotated[Optional[str], Field(max_length=5000, description="Text for this one image, where the format has it.")] = None


@tool(
    "Choose a post's media", *EDIT_READS, "PUT /campaigns/{campaign_id}/post-formats/{platform}/media",
    destructive=True, idempotent=True,
)
async def set_post_media(
    api: ApiCaller,
    campaign_id: CampaignId,
    platform: Social,
    media: Annotated[
        Optional[list[PostMedia]],
        Field(max_length=50, description="The images or the video, in order. It replaces the current choice. Only for a YouTube "
              "Short you can leave it out, to keep its video."),
    ] = None,
    caption: Annotated[Optional[str], Field(max_length=70_000, description="The post's text. For a YouTube Short its description. Leave out to keep the "
          "current one.")] = None,
    share_to_feed: Annotated[Optional[bool], Field(description="Reels only: also show it in the feed.")] = None,
    cover_image_id: Annotated[
        Optional[UUID | Literal["none"]],
        Field(
            description="The cover of a reel on instagram or a video on x or linkedin: the id of a JPEG image of this "
            "Campaign, up to 5 MB. none takes the cover off. Leave out to keep the current one."
        ),
    ] = None,
    trial_reel: Annotated[
        Optional[Literal["manual", "auto", "off"]],
        Field(
            description="A reel on instagram only: show it first to people who do not follow the account. manual: the "
            "person shares it with followers in the Instagram app. auto: Instagram does when it performs well. off: a "
            "normal reel. Leave out to keep the current choice."
        ),
    ] = None,
    title: Annotated[
        Optional[str],
        Field(max_length=5000, description="YouTube Short only: its title, one line of 100 characters at most. A Short needs one. "
              "Ask the person for it, or show them yours. Leave out to keep the current one."),
    ] = None,
    visibility: Annotated[
        Optional[Literal["public", "unlisted", "private"]],
        Field(description="YouTube Short only: who can watch it. A new Short is public. unlisted: only people with the link. "
              "private: only the person and people they invite on YouTube. Leave out to keep the current choice."),
    ] = None,
    made_for_kids: Annotated[
        Optional[StrictBool | Literal["channel"]],
        Field(description="YouTube Short only: whether children are the main audience of this video. YouTube needs an answer. Only "
              "the person can give it: ask them, never guess. channel uses their answer for the whole channel (see "
              "get_client). Leave out to keep the current answer."),
    ] = None,
    altered_content: Annotated[
        Optional[StrictBool],
        Field(description="YouTube Short only: true when the video shows something that looks real but was changed or made with AI. "
              "Ask the person, never guess. A new Short says false. Leave out to keep the current answer."),
    ] = None,
) -> dict[str, Any]:
    """Choose which images or which video one platform's post uses, and its caption. Set the format first with
    set_post_format: reel, video and short take one video, story takes one image or one video, carousel takes two or more
    images, and multi_image one or more on x and two or more on linkedin. A video must be ready (confirm_video_upload
    or a finished import) and fit the format. Choosing another video takes the cover off. For a YouTube Short also
    set its title, ask the person whether the video is made for kids when the channel has no answer (see get_client),
    and ask whether it was altered or made with AI. A new Short is public."""
    body: dict[str, Any] = {}
    if media is not None:
        body["items"] = [{"media_item_id": str(m.media_id), "caption": m.caption} for m in media]
    elif platform != "youtube":
        raise ApiError("INVALID_INPUT", "Give media: the images or the video this post uses.", status=422)
    if caption is not None:
        body["caption"] = caption
    if share_to_feed is not None:
        body["share_to_feed"] = share_to_feed
    if cover_image_id is not None:
        body["cover_media_id"] = None if cover_image_id == "none" else str(cover_image_id)
        # The stored frame belonged to the earlier cover.
        body["cover_offset_ms"] = None
    if trial_reel is not None:
        body["trial"] = None if trial_reel == "off" else trial_reel
    short = {"title": title, "visibility": visibility, "made_for_kids": made_for_kids, "altered_content": altered_content}
    body |= {name: value for name, value in short.items() if value is not None}
    if made_for_kids == "channel":
        body["made_for_kids"] = None
    if not body:
        raise ApiError("INVALID_INPUT", "Give at least one thing to change, such as the title or the video.", status=422)
    async with campaign_edit(api, campaign_id):
        try:
            data = await api.put(
                "/campaigns/{campaign_id}/post-formats/{platform}/media", body, campaign_id=campaign_id, platform=platform,
            )
        except ApiError as exc:
            if platform == "youtube" and exc.code == "MEDIA_FORMAT_REQUIRED":
                exc.next_step = MAKE_SHORT_FIRST
            raise
    view = post_view(data)
    fix = "Read problems, fix them, then call get_campaign."
    if platform == "youtube":
        fix = f"Read problems and fix them. {ASK_FOR_SHORT}"
    return with_next(view, "This post is ready." if view.get("ready") else fix)


@tool(
    "Start a video upload", *EDIT_READS, "POST /campaigns/{campaign_id}/videos/uploads",
    "POST /clients/{client_id}/media-staging/videos/uploads",
)
async def start_video_upload(
    api: ApiCaller,
    filename: Annotated[str, Field(min_length=1, max_length=255, description="The file's name, ending in .mp4 or .mov.")],
    content_type: Annotated[Literal["video/mp4", "video/quicktime"], Field(description="video/mp4 for .mp4, video/quicktime for .mov.")],
    byte_size: Annotated[int, Field(gt=0, description="The file's exact size in bytes. A different size is refused later.")],
    client_id: Annotated[Optional[UUID], Field(description="To make a new Campaign from the video: its Client.")] = None,
    campaign_id: Annotated[Optional[UUID], Field(description="To add the video to a Campaign that exists.")] = None,
    replaces_video_id: Annotated[
        Optional[UUID], Field(description="With campaign_id only: the video this one takes the place of.")
    ] = None,
) -> dict[str, Any]:
    """Get a private address to upload one MP4 or MOV video to. You need to be able to read the file and send an
    HTTP PUT request yourself, for example with curl. If you cannot send files, use import_media_from_link. Give
    client_id to post the person's own video as a new Campaign, or campaign_id to add it to a Campaign that exists.
    Then send the file and call confirm_video_upload. Videos are deleted 7 days after they are posted."""
    _one_target(client_id, campaign_id)
    if replaces_video_id is not None and campaign_id is None:
        raise ApiError("INVALID_INPUT", "replaces_video_id works only with campaign_id.", status=422)
    file = {"filename": filename, "content_type": content_type, "byte_size": byte_size}
    if campaign_id is not None:
        if replaces_video_id is not None:
            file["replaces_id"] = str(replaces_video_id)
        async with campaign_edit(api, campaign_id):
            data = await api.post("/campaigns/{campaign_id}/videos/uploads", file, campaign_id=campaign_id)
        ids = {"campaign_id": str(campaign_id), "video_id": data["item"]["id"]}
        confirm = "campaign_id and video_id"
    else:
        data = await api.post("/clients/{client_id}/media-staging/videos/uploads", file, client_id=client_id)
        ids = {"client_id": str(client_id), "staged_id": data["staged_id"], "upload_token": data["upload_token"]}
        confirm = "client_id, staged_id and upload_token"
    return {
        **ids,
        "upload": _upload_request(data["upload"]),
        "next": _send_then(filename, content_type, f"confirm_video_upload with {confirm}"),
    }


def _send_then(filename: str, content_type: str, call: str) -> str:
    # -f makes curl fail when Storage refuses the file. Without it a refusal looks like success.
    return (
        f"Send the file within two hours, as the body of one PUT request, for example: curl -f -T {_shell_name(filename)} "
        f"-H 'Content-Type: {content_type}' '<upload.url>'. The PUT must answer 200: any other answer means the file "
        f"was not stored. Then call {call}."
    )


def _one_target(client_id: Optional[UUID], campaign_id: Optional[UUID]) -> None:
    if (client_id is None) == (campaign_id is None):
        raise ApiError("INVALID_INPUT", "Give either client_id for a new Campaign or campaign_id for one that exists.", status=422)


def _shell_name(filename: str) -> str:
    """The file name for the example command, or a placeholder when it is not a plain one."""
    plain = all(ch.isalnum() or ch in "._" for ch in filename)
    return filename if plain else "FILE"


@tool(
    "Finish a video upload", *EDIT_READS, "POST /campaigns/{campaign_id}/videos/{item_id}/confirm",
    "POST /clients/{client_id}/media-staging/videos/{staged_id}/confirm",
)
async def confirm_video_upload(
    api: ApiCaller,
    campaign_id: Annotated[Optional[UUID], Field(description="With video_id: the Campaign the upload was started for.")] = None,
    video_id: Annotated[Optional[UUID], Field(description="From start_video_upload.")] = None,
    client_id: Annotated[Optional[UUID], Field(description="With staged_id and upload_token: the Client.")] = None,
    staged_id: Annotated[Optional[UUID], Field(description="From start_video_upload.")] = None,
    upload_token: Annotated[Optional[str], Field(max_length=8192, description="From start_video_upload.")] = None,
) -> dict[str, Any]:
    """Check an uploaded video after the PUT request succeeded. A file that is not a real MP4 or MOV, or not the
    size you gave, is refused and removed. Use the same ids start_video_upload returned."""
    if campaign_id and video_id and not (client_id or staged_id or upload_token):
        async with campaign_edit(api, campaign_id):
            data = await api.post(
                "/campaigns/{campaign_id}/videos/{item_id}/confirm", campaign_id=campaign_id, item_id=video_id,
            )
        return {
            "campaign_id": str(campaign_id), "video": _video_view(data),
            "next": USE_VIDEO,
        }
    if client_id and staged_id and upload_token and not (campaign_id or video_id):
        data = await api.post(
            "/clients/{client_id}/media-staging/videos/{staged_id}/confirm", {"upload_token": upload_token},
            client_id=client_id, staged_id=staged_id,
        )
        return {
            "client_id": str(client_id), "media_token": data["token"],
            **pick(data, ("name", "duration_seconds", "width", "height", "expires_at")),
            "next": PLAN_MEDIA,
        }
    raise ApiError(
        "INVALID_INPUT",
        "Give campaign_id and video_id, or client_id, staged_id and upload_token, as start_video_upload returned them.",
        status=422,
    )


NewCampaignClient = Annotated[Optional[UUID], Field(description="To make a new Campaign from the file: its Client.")]
ExistingCampaign = Annotated[Optional[UUID], Field(description="To add the file to a Campaign that exists.")]


@tool(
    "Import an image or video from a link", *EDIT_READS, "POST /clients/{client_id}/media-imports",
    "POST /campaigns/{campaign_id}/media-imports", reaches_web=True,
)
async def import_media_from_link(
    api: ApiCaller,
    link: Annotated[
        str,
        Field(min_length=1, max_length=8192, description="A web address that downloads the file itself, without signing in."),
    ],
    client_id: NewCampaignClient = None,
    campaign_id: ExistingCampaign = None,
) -> dict[str, Any]:
    """Bring in one image or video from a public link, without sending the file yourself. PNG, JPG or WEBP up to
    5 MB, or MP4 or MOV up to {max_video}. The link must open the file, not a page that shows it: a Google Drive or
    Dropbox share page, YouTube, TikTok and Instagram do not work. Use only files the person may post. Give client_id
    to make a new Campaign from the file, or campaign_id to add it to a Campaign that exists; it is then in no post
    until you call set_post_media. It runs in the background, one file after the other, with 3 open and 60 a day at
    most. A large video can take half an hour, and longer when it has to wait for others. Videos are deleted 7 days
    after they are posted."""
    _one_target(client_id, campaign_id)
    if campaign_id is not None:
        async with campaign_edit(api, campaign_id):
            data = await api.post("/campaigns/{campaign_id}/media-imports", {"link": link}, campaign_id=campaign_id)
        return {
            "campaign_id": str(campaign_id), "job_id": data["job_id"],
            "next": f"{WAIT_FOR_JOB} The finished job gives a media_id for set_post_media.",
        }
    data = await api.post("/clients/{client_id}/media-imports", {"link": link}, client_id=client_id)
    return {
        "client_id": str(client_id), "job_id": data["job_id"],
        "next": f"{WAIT_FOR_JOB} The finished job gives a media_token for plan_media_campaign.",
    }


@tool(
    "Start an image upload", *EDIT_READS, "POST /clients/{client_id}/image-uploads",
    "POST /campaigns/{campaign_id}/image-uploads",
)
async def start_image_upload(
    api: ApiCaller,
    filename: Annotated[str, Field(min_length=1, max_length=255, description="The file's name.")],
    content_type: Annotated[
        Literal["image/png", "image/jpeg", "image/webp"], Field(description="What the image is. JPG is image/jpeg.")
    ],
    client_id: NewCampaignClient = None,
    campaign_id: ExistingCampaign = None,
) -> dict[str, Any]:
    """Get a private address to upload one PNG, JPG or WEBP image to, 5 MB at most. You need to be able to read the
    file and send an HTTP PUT request yourself, for example with curl. If you cannot send files, use
    import_media_from_link. Give client_id to make a new Campaign from the image, or campaign_id to add it to a
    Campaign that exists. Then send the file and call confirm_image_upload."""
    _one_target(client_id, campaign_id)
    file = {"filename": filename, "content_type": content_type}
    if campaign_id is not None:
        async with campaign_edit(api, campaign_id):
            data = await api.post("/campaigns/{campaign_id}/image-uploads", file, campaign_id=campaign_id)
        ids = {"campaign_id": str(campaign_id)}
    else:
        data = await api.post("/clients/{client_id}/image-uploads", file, client_id=client_id)
        ids = {"client_id": str(client_id)}
    return {
        **ids, "upload_token": data["upload_token"], "upload": data["upload"],
        "next": _send_then(filename, content_type, f"confirm_image_upload with {next(iter(ids))} and upload_token"),
    }


@tool(
    "Finish an image upload", *EDIT_READS, "POST /clients/{client_id}/image-uploads/confirm",
    "POST /campaigns/{campaign_id}/image-uploads/confirm",
)
async def confirm_image_upload(
    api: ApiCaller,
    upload_token: Annotated[str, Field(min_length=1, max_length=8192, description="From start_image_upload.")],
    client_id: Annotated[Optional[UUID], Field(description="The Client, when the upload was started with one.")] = None,
    campaign_id: Annotated[Optional[UUID], Field(description="The Campaign, when the upload was started with one.")] = None,
) -> dict[str, Any]:
    """Check an uploaded image after the PUT request succeeded. A file that is not a real PNG, JPG or WEBP, or is
    over 5 MB, is refused and removed. Give the same client_id or campaign_id as in start_image_upload."""
    _one_target(client_id, campaign_id)
    body = {"upload_token": upload_token}
    if campaign_id is not None:
        async with campaign_edit(api, campaign_id):
            data = await api.post("/campaigns/{campaign_id}/image-uploads/confirm", body, campaign_id=campaign_id)
        return {"campaign_id": str(campaign_id), "media_id": data["id"], "url": data["url"], "next": USE_IMAGE}
    data = await api.post("/clients/{client_id}/image-uploads/confirm", body, client_id=client_id)
    return {
        "client_id": str(client_id), "media_token": data["token"], **pick(data, ("name", "expires_at")), "next": PLAN_MEDIA,
    }


MediaTokens = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=8192)]],
    Field(min_length=1, max_length=25, description="The media_token of each confirmed upload or finished import, in order."),
]


@tool("Plan a media Campaign", "POST /clients/{client_id}/media-campaigns/plan", read_only=True)
async def plan_media_campaign(api: ApiCaller, client_id: ClientId, media_tokens: MediaTokens) -> dict[str, Any]:
    """See, for uploaded media, which format each connected platform would use and which others it allows. Nothing
    is created."""
    data = await api.post("/clients/{client_id}/media-campaigns/plan", {"items": media_tokens}, client_id=client_id)
    return {
        "platforms": [
            {**pick(row, ("platform", "chosen_format", "text_only", "reason")),
             "formats": [f["post_format"] for f in row["formats"]]}
            for row in data["platforms"]
        ],
        "not_connected": [p["platform"] for p in data["unconnected"]],
        "next": "Call create_media_campaign with the platforms and formats you choose.",
    }


class MediaPlatform(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: SocialPlatform
    post_format: PostFormatName


@tool("Make a Campaign from your own media", "POST /clients/{client_id}/media-campaigns")
async def create_media_campaign(
    api: ApiCaller,
    client_id: ClientId,
    media_tokens: MediaTokens,
    platforms: Annotated[
        list[MediaPlatform], Field(max_length=10, description="Each platform that gets the media, with a format from plan_media_campaign.")
    ],
    text_only: Annotated[
        Optional[list[SocialPlatform]], Field(max_length=10, description="Platforms that get a post with no media.")
    ] = None,
    note: Annotated[Optional[str], Field(max_length=2000, description="What to say about it. The captions are written from this.")] = None,
) -> dict[str, Any]:
    """Make a Campaign from uploaded media, for example a video as an Instagram Reel. The captions are written in
    the background in the Client's voice; a YouTube Short gets only a title. Nothing is published: the Campaign waits for review. It counts toward the
    plan's Campaign limit. Calling it again with the same media returns the same Campaign. Videos are deleted 7 days
    after they are posted."""
    data = await api.post(
        "/clients/{client_id}/media-campaigns",
        {"items": media_tokens, "platforms": [p.model_dump() for p in platforms], "text_only": text_only or [], "note": note or ""},
        client_id=client_id,
    )
    short = f"{ASK_FOR_SHORT} " if any(p.platform == "youtube" for p in platforms) else ""
    return with_next(
        pick(data, ("campaign_id", "job_id")),
        f"{WAIT_FOR_JOB} Then call get_campaign to read the captions. {short}Then call approve_campaign and publish_campaign.",
    )
