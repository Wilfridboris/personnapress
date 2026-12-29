"""Which tools exist and what access level each one needs.

``TOOL_LEVELS`` is the one place a level is set. A tool that is missing there
cannot be built, and an unknown level is refused at call time, so a new tool
is never open to a Draft only token by accident.
"""
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal

from mcp_types import ToolAnnotations

from app.mcp.caller import Route

Level = Literal["draft", "full"]

#: ``draft``: open to every token (Campaign writes still need a Campaign that
#: waits for review and is not scheduled, see ``guards``; a new article is always
#: hidden). ``full``: approves, schedules, publishes or changes articles.
TOOL_LEVELS: dict[str, Level] = {
    # Clients and voice
    "list_clients": "draft",
    "get_client": "draft",
    "create_client": "draft",
    "update_client": "draft",
    "analyze_voice": "draft",
    "submit_voice_questionnaire": "draft",
    "preview_voice": "draft",
    # Campaigns
    "create_campaign": "draft",
    "list_campaigns": "draft",
    "get_campaign": "draft",
    "update_campaign_text": "draft",
    "update_campaign_image": "draft",
    "regenerate_campaign_image": "draft",
    "reject_campaign": "draft",
    "restore_campaign": "draft",
    "regenerate_campaign": "draft",
    # Post formats and content
    "set_post_format": "draft",
    "set_post_content": "draft",
    "set_platform_inclusion": "draft",
    "regenerate_document": "draft",
    "write_media_post_text": "draft",
    # Media
    "list_campaign_media": "draft",
    "update_image_alt": "draft",
    "remove_campaign_media": "draft",
    "set_post_media": "draft",
    "import_media_from_link": "draft",
    "start_video_upload": "draft",
    "confirm_video_upload": "draft",
    "start_image_upload": "draft",
    "confirm_image_upload": "draft",
    "plan_media_campaign": "draft",
    "create_media_campaign": "draft",
    # Clipping studio
    "list_recordings": "draft",
    "transcribe_recording": "draft",
    "get_transcript": "draft",
    "suggest_clips": "draft",
    "list_clips": "draft",
    "create_clip": "draft",
    "edit_clip": "draft",
    "set_clip_status": "draft",
    "set_clip_captions": "draft",
    "set_clip_pause_cleanup": "draft",
    "create_campaign_from_clip": "draft",
    "get_clipping_usage": "draft",
    # Week plans
    "create_week_plan": "draft",
    "list_week_plans": "draft",
    "get_week_plan": "draft",
    "approve_week_plan": "full",
    # Publishing
    "approve_campaign": "full",
    "publish_campaign": "full",
    "schedule_campaign": "full",
    "cancel_schedule": "full",
    "retry_publish": "full",
    "publish_blog": "full",
    # Articles
    "list_articles": "draft",
    "get_article": "draft",
    "create_article": "draft",
    "update_article": "full",
    "restore_article_revision": "full",
    "publish_article": "full",
    "schedule_article": "full",
    "cancel_article_schedule": "full",
    # Results and jobs
    "get_analytics": "draft",
    "get_job": "draft",
}


@dataclass(frozen=True)
class ToolSpec:
    """One tool: its function, the fixed routes it may call and its hints."""

    fn: Callable[..., Awaitable[dict[str, Any]]]
    title: str
    routes: frozenset[Route]
    annotations: ToolAnnotations

    @property
    def name(self) -> str:
        return self.fn.__name__


#: Every tool, in the order an agent sees them. Filled by ``@tool``.
TOOLS: dict[str, ToolSpec] = {}


def tool(
    title: str,
    *routes: str,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    public: bool = False,
    reaches_web: bool = False,
):
    """Register a tool with the REST routes it calls, each as ``"METHOD /path"``.

    ``public``: what it does can be seen on the person's real accounts or live
    blog, so it is marked destructive and open world. ``reaches_web``: it reads
    outside sites, so it is open world only.
    """

    def register(fn):
        if fn.__name__ in TOOLS:
            raise ValueError(f"The tool {fn.__name__} is registered twice")
        TOOLS[fn.__name__] = ToolSpec(
            fn=fn,
            title=title,
            routes=frozenset(Route.parse(r) for r in routes),
            annotations=ToolAnnotations(
                title=title,
                read_only_hint=read_only,
                destructive_hint=destructive or public,
                idempotent_hint=idempotent or read_only,
                open_world_hint=public or reaches_web,
            ),
        )
        return fn

    return register
