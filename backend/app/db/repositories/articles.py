"""Article and ArticleRevision repository — plain async functions over AsyncSession."""

import uuid
from datetime import timedelta
from typing import Optional

from bs4 import BeautifulSoup
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import Article, ArticleRevision, utcnow

_CONTENT_FIELDS = ("title", "html", "excerpt", "meta_description", "tags", "category", "author")

_WORDS_PER_MINUTE = 225


def _reading_time(html: str) -> int:
    """Estimate reading time in minutes from HTML body text (min 1)."""
    text = BeautifulSoup(html, "html.parser").get_text(separator=" ")
    word_count = len(text.split())
    return max(1, round(word_count / _WORDS_PER_MINUTE))


async def create_article(session: AsyncSession, **fields) -> Article:
    article = Article(**fields)
    session.add(article)
    await session.flush()
    await session.refresh(article)
    return article


async def get_article_by_campaign_id(session: AsyncSession, campaign_id: uuid.UUID) -> Optional[Article]:
    result = await session.execute(select(Article).where(Article.campaign_id == campaign_id))
    return result.scalar_one_or_none()


async def get_article(session: AsyncSession, article_id: uuid.UUID) -> Optional[Article]:
    result = await session.execute(select(Article).where(Article.id == article_id))
    return result.scalar_one_or_none()


async def get_article_by_slug(
    session: AsyncSession, client_id: uuid.UUID, slug: str
) -> Optional[Article]:
    result = await session.execute(
        select(Article).where(Article.client_id == client_id, Article.slug == slug)
    )
    return result.scalar_one_or_none()


async def list_articles(
    session: AsyncSession,
    client_id: uuid.UUID,
    status: Optional[str] = None,
    tag: Optional[str] = None,
    category: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    q: Optional[str] = None,
) -> tuple[list[Article], int]:
    query = select(Article).where(Article.client_id == client_id)
    search = (q or "").strip()
    if search:
        # Title search (Story 34-25); %, _ and \ match literally.
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(Article.title.ilike(f"%{escaped}%", escape="\\"))
    if status is not None:
        query = query.where(Article.status == status)
    if tag is not None:
        query = query.where(Article.tags.contains([tag]))
    if category is not None:
        query = query.where(Article.category == category)

    count_query = select(func.count()).select_from(query.subquery())
    total_result = await session.execute(count_query)
    total = total_result.scalar_one()

    items_query = (
        query.order_by(Article.published_at.desc(), Article.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items_result = await session.execute(items_query)
    items = list(items_result.scalars().all())
    return items, total


async def update_article_content(
    session: AsyncSession,
    article: Article,
    fields: dict,
    source: str,
    *,
    merge_window: Optional[timedelta] = None,
) -> Article:
    """Update content fields and create a revision only if content actually changed.

    ``merge_window`` (Story 34-22, autosave): when the latest revision has the
    same ``source`` and was created less than this long ago, it is updated in
    place instead of adding a revision, so a typing session saved every few
    seconds stays one revision. Its ``created_at`` is kept, so a long session
    still starts a new revision once the window has passed.
    """
    changed = False
    html_changed = False
    for field in _CONTENT_FIELDS:
        if field in fields and getattr(article, field) != fields[field]:
            setattr(article, field, fields[field])
            changed = True
            if field == "html":
                html_changed = True

    if not changed:
        return article

    # Reading time is derived from the body; recompute it here (in the shared
    # update path) so both the in-app editor and the ingestion API stay in sync
    # when content is replaced.
    if html_changed:
        article.reading_time_minutes = _reading_time(article.html)

    article.updated_at = utcnow()
    session.add(article)
    await session.flush()
    await session.refresh(article)

    if merge_window is not None:
        latest = (
            await session.execute(
                select(ArticleRevision)
                .where(ArticleRevision.article_id == article.id)
                .order_by(ArticleRevision.revision_number.desc())
                .limit(1)
            )
        ).scalars().first()
        if (
            isinstance(latest, ArticleRevision)
            and latest.source == source
            and latest.created_at is not None
            and latest.created_at > utcnow() - merge_window
        ):
            for field in _CONTENT_FIELDS:
                setattr(latest, field, getattr(article, field))
            session.add(latest)
            await session.flush()
            return article

    max_rev_result = await session.execute(
        select(func.max(ArticleRevision.revision_number)).where(
            ArticleRevision.article_id == article.id
        )
    )
    max_rev = max_rev_result.scalar_one_or_none() or 0

    revision = ArticleRevision(
        article_id=article.id,
        revision_number=max_rev + 1,
        title=article.title,
        html=article.html,
        excerpt=article.excerpt,
        meta_description=article.meta_description,
        tags=article.tags,
        category=article.category,
        author=article.author,
        source=source,
    )
    session.add(revision)
    await session.flush()
    return article


async def set_article_status(
    session: AsyncSession, article: Article, status: str
) -> Article:
    """Change article status without creating a revision."""
    article.status = status
    article.updated_at = utcnow()
    session.add(article)
    await session.flush()
    await session.refresh(article)
    return article


async def list_revisions(
    session: AsyncSession, article_id: uuid.UUID
) -> list[ArticleRevision]:
    result = await session.execute(
        select(ArticleRevision)
        .where(ArticleRevision.article_id == article_id)
        .order_by(ArticleRevision.revision_number.desc())
    )
    return list(result.scalars().all())


async def get_revision(
    session: AsyncSession, article_id: uuid.UUID, revision_number: int
) -> Optional[ArticleRevision]:
    result = await session.execute(
        select(ArticleRevision).where(
            ArticleRevision.article_id == article_id,
            ArticleRevision.revision_number == revision_number,
        )
    )
    return result.scalar_one_or_none()


#: Blog platforms whose live URL the publish job keeps, in the order the Blog
#: list prefers them (``publishing.BLOG_LINK_PLATFORMS``). Webflow returns no
#: URL, so it has none.
LIVE_URL_PLATFORMS = ("wordpress", "wordpress-com")


async def live_urls_for_campaigns(
    session: AsyncSession, campaign_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The live blog post URL per Campaign (Story 34-25), in one query.

    Read from ``jobs.result["permalinks"]`` of the Campaign's publish jobs
    (written by ``publishing._remember_blog_link``); the newest job wins, and
    within a job WordPress, then WordPress.com. Only http(s)
    links are returned. Campaigns without one are absent.
    """
    from app.db.repositories.models import Job

    ids = [cid for cid in campaign_ids if cid is not None]
    if not ids:
        return {}
    result = await session.execute(
        select(Job.campaign_id, Job.result)
        .where(Job.campaign_id.in_(ids), Job.result.has_key("permalinks"))
        .order_by(Job.created_at.asc(), Job.id.asc())
    )
    links: dict[uuid.UUID, str] = {}
    for row in result.all():
        stored = row.result.get("permalinks") if isinstance(row.result, dict) else None
        if not isinstance(stored, dict):
            continue
        for platform in LIVE_URL_PLATFORMS:
            link = stored.get(platform)
            if isinstance(link, str) and link.startswith(("https://", "http://")):
                links[row.campaign_id] = link
                break
    return links
