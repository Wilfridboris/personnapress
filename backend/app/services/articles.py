"""Articles made from Campaigns or written in Blog, and the rules for publishing and scheduling them."""

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from bs4 import BeautifulSoup
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.repositories.articles import _reading_time, is_published, set_article_status
from app.db.repositories.campaign_posts import list_campaign_posts_for_campaign
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.jobs import get_campaign_ids_with_live_publish_job, get_published_platforms_for_campaigns
from app.db.repositories.models import (
    Article,
    ArticleOrigin,
    ArticleRevision,
    ArticleStatus,
    Campaign,
    CampaignPostStatus,
    CampaignStatus,
    UnscheduledReason,
    utcnow,
)
from app.integrations.github import slug_from_title
from app.services.campaign_review import lock_status
from app.services.post_formats import VALID_FORMATS_BY_PLATFORM
from app.services.publishing import _extract_meta_description, resolve_platform_text, resolve_publish_targets

logger = logging.getLogger(__name__)

# _reading_time is re-exported from the repository layer (single source of truth,
# shared with update_article_content). Kept importable from here for callers that
# already import it from app.services.articles.
__all__ = ["_reading_time"]


def _extract_excerpt(html: str) -> str:
    """Extract the dedicated <!-- excerpt: ... --> comment.

    Falls back to the first <p> after TL;DR strip for articles generated
    before this story shipped.
    """
    match = re.search(r"<!--\s*excerpt:\s*(.+?)\s*-->", html, re.IGNORECASE | re.DOTALL)
    if match:
        raw = BeautifulSoup(match.group(1), "html.parser").get_text(separator=" ")
        text = " ".join(raw.split())[:300]
        if text:
            return text
    # Legacy fallback: first paragraph after stripping TL;DR
    soup = BeautifulSoup(html, "html.parser")
    tldr = soup.find("div", class_="tldr")
    if tldr:
        tldr.decompose()
    for p in list(soup.find_all("p")):
        if p.get_text(strip=True).lower().startswith("tl;dr:"):
            p.decompose()
    first_p = soup.find("p")
    return first_p.get_text(separator=" ", strip=True)[:300] if first_p else ""


def _extract_title(campaign) -> str:
    soup = BeautifulSoup(campaign.blog_html or "", "html.parser")
    h1 = soup.find("h1")
    if h1:
        return h1.get_text(strip=True)
    return (campaign.brain_dump or "")[:80].strip() or "Untitled"


async def _unique_slug(session: AsyncSession, client_id, base_slug: str) -> str:
    """Return base_slug or base_slug-N where N makes it unique for client."""
    result = await session.execute(
        select(Article.slug).where(
            Article.client_id == client_id,
            Article.slug.like(f"{base_slug}%"),
        )
    )
    existing = {row[0] for row in result.all()}
    if base_slug not in existing:
        return base_slug
    n = 2
    while f"{base_slug}-{n}" in existing:
        n += 1
    return f"{base_slug}-{n}"


def article_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": {"code": code, "message": message, "detail": {}}})


def future_utc(value: datetime) -> datetime:
    """A requested time with its timezone as naive UTC; 400 ``SCHEDULED_TIME_IN_PAST`` unless it is ahead."""
    try:
        at = value.astimezone(timezone.utc).replace(tzinfo=None)
    except OverflowError as exc:
        raise article_error(400, "INVALID_SCHEDULED_TIME", "This time cannot be used. Choose another one.") from exc
    if at <= utcnow():
        raise article_error(400, "SCHEDULED_TIME_IN_PAST", "Scheduled time must be in the future.")
    return at


def has_content(html: Optional[str]) -> bool:
    """Whether there is anything to read or see: text, or an image."""
    soup = BeautifulSoup(html or "", "html.parser")
    return bool(soup.get_text(strip=True)) or soup.find("img") is not None


def refuse_without_content(html: Optional[str]) -> None:
    if not has_content(html):
        raise article_error(400, "NO_CONTENT", "This article is empty. Write something first.")


def refuse_to_empty_scheduled(article: Article, html: Optional[str]) -> None:
    """An article that waits for its time cannot lose everything it would publish."""
    if article.scheduled_at is not None and not has_content(html):
        raise article_error(
            409, "SCHEDULED_ARTICLE_EMPTY",
            "This article is scheduled, so it cannot be empty. Unschedule it first, or keep some content.",
        )


async def lock_article(session: AsyncSession, article: Article) -> Optional[Campaign]:
    """Lock the article's Campaign, then the article, until the commit, and read them again. Returns the Campaign.

    Everything that publishes, schedules, hides, edits or deletes an article
    starts with this, always in this order: its time may just have come, and
    the sweep that publishes it (``publish_articles``) takes the same locks.
    404 when the article was deleted meanwhile.
    """
    campaign = await get_campaign(session, article.campaign_id) if article.campaign_id is not None else None
    if campaign is not None:
        await lock_status(session, campaign)
    try:
        await session.refresh(article, with_for_update={"key_share": True})
    except InvalidRequestError as exc:
        raise article_error(404, "ARTICLE_NOT_FOUND", "Article not found.") from exc
    return campaign


def refuse_rejected(campaign: Optional[Campaign]) -> None:
    if campaign is not None and campaign.status == CampaignStatus.rejected.value:
        raise article_error(
            409, "CAMPAIGN_REJECTED",
            "The Campaign of this article was rejected, so it cannot be published or scheduled.",
        )


async def publish_article(session: AsyncSession, article: Article, campaign: Optional[Campaign]) -> None:
    """Make an article live now, and settle its Campaign. The one way to publish by hand. Does not commit.

    Call it with both rows locked (``lock_article``). A live article stays as
    it is. One that was never public waits for the approval of its Campaign,
    just as the sweep holds it; one that was public before may be shown again.
    """
    if not is_published(article):
        refuse_rejected(campaign)
        if (
            campaign is not None
            and campaign.status == CampaignStatus.pending_approval.value
            and article.first_published_at is None
        ):
            raise article_error(
                409, "CAMPAIGN_NEEDS_REVIEW", "The Campaign of this article needs review. Approve it first."
            )
        await take_approved_text(session, article, campaign)
        refuse_without_content(article.html)
        await set_article_status(session, article, ArticleStatus.published)
    if campaign is not None:
        await settle_campaign_after_blog(session, campaign)


def _initial_revision(article: Article) -> ArticleRevision:
    return ArticleRevision(
        article_id=article.id,
        revision_number=1,
        title=article.title,
        html=article.html,
        excerpt=article.excerpt,
        meta_description=article.meta_description,
        tags=article.tags,
        category=article.category,
        author=article.author,
        source="initial",
    )


#: How often a new article takes another slug when a simultaneous one took it first.
_SLUG_ATTEMPTS = 5


async def _add_article(session: AsyncSession, client_id: uuid.UUID, title: str, **fields) -> Article:
    """Add an article under a free slug, with its first revision."""
    for attempt in range(1, _SLUG_ATTEMPTS + 1):
        slug = await _unique_slug(session, client_id, slug_from_title(title))
        article = Article(client_id=client_id, slug=slug, title=title, **fields)
        try:
            async with session.begin_nested():
                session.add(article)
        except IntegrityError:
            if attempt == _SLUG_ATTEMPTS:
                raise
            continue
        break
    session.add(_initial_revision(article))
    await session.flush()
    return article


async def create_direct_article(session: AsyncSession, client_id: uuid.UUID, title: str, html: str) -> Article:
    """A hidden article written in Blog, without a Campaign, and its first revision. Does not commit."""
    return await _add_article(
        session, client_id, title,
        html=html,
        status=ArticleStatus.hidden,
        reading_time_minutes=_reading_time(html),
        origin=ArticleOrigin.app.value,
    )


async def create_or_update_article_from_campaign(
    session: AsyncSession,
    campaign,
    status_override: Optional[str] = None,
    *,
    with_blog: bool = True,
) -> Optional[Article]:
    """Create an article from a published campaign, or return the existing one.

    Idempotent: an existing article is returned unchanged, so a social publish
    never touches a Blog scheduled for later, nor one somebody hid. The
    exception is a Blog that lost its time together with the posts
    (``_goes_with_the_posts``): it goes live with them, as a new article would.
    status_override lets the backfill script set status=hidden for existing campaigns.
    Without ``with_blog`` (the publish was asked for without the Blog) a new
    article is hidden and an existing one stays as it is.
    """
    if not with_blog:
        status_override = ArticleStatus.hidden
    if not has_content(campaign.blog_html):
        return None

    # Two publishes at once must not both make an article.
    await lock_status(session, campaign)

    # Idempotency check — multi-platform publishes and re-publishes must be no-ops
    result = await session.execute(
        select(Article).where(Article.campaign_id == campaign.id)
    )
    existing = result.scalar_one_or_none()
    if existing is not None:
        if status_override is None:
            await _publish_with_the_posts(session, existing, campaign)
        return existing

    article_status = status_override if status_override else ArticleStatus.published
    now = utcnow()
    return await _add_article(
        session, campaign.client_id,
        campaign_id=campaign.id,
        **_campaign_content(campaign),
        status=article_status,
        published_at=now,
        first_published_at=now if article_status == ArticleStatus.published else None,
        origin=ArticleOrigin.campaign.value,
    )


def _goes_with_the_posts(article: Article) -> bool:
    """A Blog that was never public and has no time any more. Not when somebody took that time away, or when
    it passed while the Campaign waited for review: then a person gives it a new time or publishes it."""
    return not (
        is_published(article)
        or article.scheduled_at is not None
        or article.first_published_at is not None
        or article.unscheduled_reason in (UnscheduledReason.by_hand.value, UnscheduledReason.time_passed.value)
    )


async def has_article(session: AsyncSession, campaign_id: uuid.UUID) -> bool:
    """The Campaign's Blog has an article, in any state."""
    return (await session.execute(select(Article.id).where(Article.campaign_id == campaign_id))).first() is not None


async def blog_follows_posts(session: AsyncSession, campaign) -> bool:
    """Whether a social publish that works would put the Campaign's Blog live now
    (``create_or_update_article_from_campaign``), when nobody asked for the posts only."""
    if not has_content(campaign.blog_html):
        return False
    article = (await session.execute(select(Article).where(Article.campaign_id == campaign.id))).scalar_one_or_none()
    return article is None or _goes_with_the_posts(article)


async def _publish_with_the_posts(session: AsyncSession, article: Article, campaign) -> None:
    """Put a Blog live that goes out with the posts (``_goes_with_the_posts``)."""
    if is_published(article):
        return
    await session.refresh(article, with_for_update={"key_share": True})
    if (
        not _goes_with_the_posts(article)
        or not await copy_campaign_text(session, article, campaign)
        or not has_content(article.html)
    ):
        return
    await set_article_status(session, article, ArticleStatus.published)


def _campaign_content(campaign) -> dict:
    """The article fields that come from the Campaign."""
    html = campaign.blog_html or ""
    return {
        "title": _extract_title(campaign),
        "html": html,
        "excerpt": campaign.excerpt if campaign.excerpt is not None else _extract_excerpt(html),
        "meta_description": (
            campaign.meta_description if campaign.meta_description is not None else _extract_meta_description(html)
        ),
        "tags": campaign.voice_score.get("tags") if isinstance(campaign.voice_score, dict) else None,
        "featured_image_url": campaign.image_url,
        "featured_image_alt": campaign.image_alt,
        "reading_time_minutes": _reading_time(html),
    }


async def _only_revision(session: AsyncSession, article: Article) -> Optional[ArticleRevision]:
    """The article's first revision when it has no other: nobody edited it in Blog."""
    result = await session.execute(
        select(ArticleRevision)
        .where(ArticleRevision.article_id == article.id)
        .order_by(ArticleRevision.revision_number.desc())
        .limit(2)
    )
    revisions = result.scalars().all()
    return revisions[0] if len(revisions) == 1 else None


async def copy_campaign_text(session: AsyncSession, article: Article, campaign) -> bool:
    """Bring a hidden article up to its approved Campaign, unless it was edited in Blog.

    The article was copied when it was made, and the Campaign may have
    been edited and approved again since. Its first revision, never public,
    changes with it. The slug stays. An article that was public before keeps
    its text, and so does one whose Campaign holds text nobody approved: a
    failed or partly published Campaign can be edited without a new review.

    False when the blog was taken out of the Campaign, so this copy must not
    go out. The article keeps its text then.
    """
    if article.first_published_at is not None or campaign.status not in (
        CampaignStatus.approved.value, CampaignStatus.published.value,
    ):
        return True
    revision = await _only_revision(session, article)
    if revision is None:
        return True
    if not has_content(campaign.blog_html):
        return False
    content = _campaign_content(campaign)
    if all(getattr(article, field) == value for field, value in content.items()):
        return True
    for field, value in content.items():
        setattr(article, field, value)
        if hasattr(revision, field):
            setattr(revision, field, value)
    article.updated_at = utcnow()
    session.add(article)
    session.add(revision)
    await session.flush()
    return True


async def take_approved_text(session: AsyncSession, article: Article, campaign: Optional[Campaign]) -> None:
    """Before a hidden article is published or scheduled by hand: the text its Campaign was approved with.

    Approving copies it already (``settle_blog_on_approve``). This is for articles from before that, and for
    a blog that was taken out of its Campaign. Call it with both rows locked (``lock_article``).
    """
    if campaign is not None and not await copy_campaign_text(session, article, campaign):
        raise article_error(
            409, "NO_CONTENT",
            "The blog of this article was taken out of its Campaign, so it cannot be published or scheduled. "
            "To use it anyway, edit this article in Blog first.",
        )


async def keep_as_edited(session: AsyncSession, article: Article) -> None:
    """Record that a Campaign's article was changed in Blog by something revisions do not hold (its image).

    Without a second revision ``copy_campaign_text`` would put the Campaign's image back.
    """
    revision = await _only_revision(session, article)
    if revision is None:
        return
    edited = _initial_revision(article)
    edited.revision_number = revision.revision_number + 1
    edited.source = "edit"
    session.add(edited)
    await session.flush()


async def _has_posts_to_send(session: AsyncSession, campaign) -> bool:
    """Whether a social post of the Campaign can still go out: one that is running or scheduled, or one
    written for a connected platform of the Campaign that was not published there yet."""
    if await get_campaign_ids_with_live_publish_job(session, [campaign.id]):
        return True
    platforms = [p for p in await resolve_publish_targets(session, campaign, None) if p in VALID_FORMATS_BY_PLATFORM]
    if not platforms:
        return False
    legs = await list_campaign_posts_for_campaign(session, campaign.id)
    sent = {leg.platform for leg in legs if leg.status == CampaignPostStatus.published.value}
    sent |= (await get_published_platforms_for_campaigns(session, [campaign.id])).get(campaign.id, set())
    written = {leg.platform for leg in legs if leg.media_refs or any((leg.content or {}).values())}
    return any(p not in sent and (p in written or resolve_platform_text(campaign, p)) for p in platforms)


async def settle_campaign_after_blog(session: AsyncSession, campaign) -> None:
    """An Approved Campaign whose Blog just went live is published, unless it still has social posts to send.

    With posts left it stays Approved, so that they can still be scheduled.
    """
    if campaign.status != CampaignStatus.approved.value or await _has_posts_to_send(session, campaign):
        return
    campaign.status = CampaignStatus.published.value
    campaign.updated_at = utcnow()
    session.add(campaign)
