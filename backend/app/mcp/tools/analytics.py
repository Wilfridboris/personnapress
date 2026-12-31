"""Results of published posts."""
from typing import Any

from app.mcp.caller import ApiCaller
from app.mcp.registry import tool
from app.mcp.results import pick
from app.mcp.tools._types import ClientId, Page, PageSize


@tool(
    "Get results", "GET /analytics/clients/{client_id}/summary", "GET /analytics/clients/{client_id}/posts", read_only=True,
)
async def get_analytics(
    api: ApiCaller,
    client_id: ClientId,
    page: Page = 1,
    page_size: PageSize = 25,
) -> dict[str, Any]:
    """Get how a Client's published posts did: totals, the best post, and the latest numbers for each post on
    Facebook, Instagram, Threads and LinkedIn. X and YouTube give no numbers. A missing number means the platform did not share
    it, not zero. At most 10 calls a minute: the numbers change slowly, so read them once."""
    summary = await api.get("/analytics/clients/{client_id}/summary", client_id=client_id)
    posts = await api.get("/analytics/clients/{client_id}/posts", client_id=client_id)
    keys = (
        "published_post_id", "campaign_id", "platform", "post_format", "trial", "published_at", "campaign_title",
        "latest_impressions", "latest_engagements", "latest_likes", "latest_comments", "latest_shares",
        "latest_reach", "latest_avg_watch_ms", "engagement_rate", "permalink", "captured_at", "last_checked_at",
        "unavailable_reason", "last_reason",
    )
    start, total = (page - 1) * page_size, len(posts["items"])
    return {
        "summary": summary,
        "posts": [pick(p, keys) for p in posts["items"][start:start + page_size]],
        "total_posts": total,
        "next": f"These are not all posts. Call get_analytics with page {page + 1} for more." if total > start + page_size
        else "Use what worked in the next create_campaign or create_week_plan." if total
        else "No post here gives numbers: nothing is published yet, or only on X and YouTube.",
    }
