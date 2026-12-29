"""What happens to a Campaign's blog on the PersonPress hosted blog, for the end of an answer about its posts."""
from typing import Any, Optional

from app.mcp.caller import ApiCaller
from app.mcp.guards import say_goes_live
from app.mcp.results import pick

READ_ARTICLE = "GET /articles/{article_id}"

WITH_THESE_POSTS = (
    "goes live on the hosted blog once these posts are out. If one fails, the blog waits until that post is out."
)
WITH_THE_FIRST_POST = (
    "goes live with the first post, on the hosted blog. If a post fails at that time, the blog waits for the next "
    "time that works."
)
AFTER_THE_FAILED_POSTS = (
    "is not live yet. It goes live on the hosted blog when the posts that failed are out, unless it was left out of them."
)

#: Why no post puts a hidden Article live (``articles._goes_with_the_posts``).
_KEPT_HIDDEN = {
    "by_hand": "it was unscheduled or hidden on its own",
    "time_passed": "its time passed while the Campaign waited for review",
}


def has_own_time(campaign: Optional[dict[str, Any]]) -> bool:
    return bool((campaign or {}).get("article_scheduled_at"))


def blog_time(campaign: dict[str, Any]) -> dict[str, Any]:
    return pick(campaign, ("article_id", "article_scheduled_at")) if has_own_time(campaign) else {}


async def kept_hidden(api: ApiCaller, campaign: Optional[dict[str, Any]]) -> Optional[str]:
    """Why no post puts the Campaign's hidden Article live, None when one can. The tool declares ``READ_ARTICLE``."""
    if not campaign or campaign.get("article_status") != "hidden" or has_own_time(campaign):
        return None
    if why := _KEPT_HIDDEN.get(campaign.get("article_unscheduled_reason")):
        return why
    # Only the Article itself says that it was public before.
    article = await api.look(READ_ARTICLE.split(" ")[1], article_id=campaign["article_id"])
    return "it was live before and was taken off the site" if article and article.get("first_published_at") else None


def goes_with_posts(campaign: dict[str, Any], why_hidden: Optional[str]) -> bool:
    """Whether a publish that works puts the blog live, when nobody asked for the posts only."""
    return (
        bool(campaign.get("blog_html")) and campaign.get("article_status") != "published"
        and not has_own_time(campaign) and why_hidden is None
    )


def blog_line(
    campaign: Optional[dict[str, Any]], goes: Optional[str], why_hidden: Optional[str] = None,
    *, stays: str = "does not go live with these posts",
) -> str:
    """One sentence or two with the state of the blog. Empty only without a blog.

    ``goes`` says when it goes live with what was just sent, and is None when it does not.
    """
    if not campaign:
        return ""
    if campaign.get("article_status") == "published":
        return " The blog is live already on the hosted blog."
    article_id = campaign.get("article_id")
    if has_own_time(campaign):
        return (
            f" The blog has a time of its own: it {say_goes_live(campaign['article_scheduled_at'])}. schedule_article "
            f"moves it, with article_id {article_id}."
        )
    if not campaign.get("blog_html"):
        return " The blog was taken out of this Campaign, so its Article stays hidden." if article_id else ""
    if goes:
        return f" The blog {goes}"
    step = (
        f"schedule_article or publish_article puts it live, with article_id {article_id}." if article_id else
        "publish_blog puts it live now. Once a post is out, get_campaign gives its article_id for schedule_article or "
        "publish_article."
    )
    return f" The blog {stays}{f', because {why_hidden}' if why_hidden else ''}. {step}"
