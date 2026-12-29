"""Article and ArticleRevision repository — plain async functions over AsyncSession."""

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

from bs4 import BeautifulSoup
from sqlalchemy import and_, case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import Article, ArticleRevision, ArticleStatus, UnscheduledReason, utcnow

_CONTENT_FIELDS = ("title", "html", "excerpt", "meta_description", "tags", "category", "author")

#: Article id to the id of the revision its editor is still writing to: the only one a save is ever
#: merged into. In memory, so after a restart the next save starts a new revision.
_open_revisions: dict[uuid.UUID, uuid.UUID] = {}
_MAX_OPEN_REVISIONS = 1000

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
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> tuple[list[Article], int]:
    """``start`` (inclusive) and ``end`` (exclusive) are naive UTC, and keep only articles with a date
    in that range: the scheduled time of a waiting one, the publish time of a published one."""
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
    if start is not None or end is not None:
        shown_at = case(
            (Article.status == ArticleStatus.published, Article.published_at),
            else_=Article.scheduled_at,
        )
        query = query.where(shown_at.is_not(None))
        if start is not None:
            query = query.where(shown_at >= start)
        if end is not None:
            query = query.where(shown_at < end)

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


def text_version(article: Article) -> str:
    """A short hash of what an editor can change: the text and the featured image, never status or times."""
    fields = (*_CONTENT_FIELDS, "featured_image_url", "featured_image_alt")
    stored = json.dumps([getattr(article, field) for field in fields], default=str)
    return hashlib.sha256(stored.encode()).hexdigest()[:16]


async def _latest_revision(session: AsyncSession, article: Article) -> Optional[ArticleRevision]:
    result = await session.execute(
        select(ArticleRevision)
        .where(ArticleRevision.article_id == article.id)
        .order_by(ArticleRevision.revision_number.desc())
        .limit(1)
    )
    return result.scalars().first()


def close_open_revision(article_id: uuid.UUID) -> None:
    """Nothing is merged into the article's latest revision any more: its text stays in the history."""
    _open_revisions.pop(article_id, None)


def _keep_open(article_id: uuid.UUID, revision_id: uuid.UUID) -> None:
    _open_revisions[article_id] = revision_id
    if len(_open_revisions) > _MAX_OPEN_REVISIONS:
        del _open_revisions[next(iter(_open_revisions))]


async def update_article_content(
    session: AsyncSession,
    article: Article,
    fields: dict,
    source: str,
    *,
    merge_window: Optional[timedelta] = None,
) -> Article:
    """Update content fields and create a revision only if content actually changed.

    ``merge_window`` (Story 34-22, autosave) is for a save of the editor that
    said which text it changed: when the latest revision is such a save too
    (``_open_revisions``) and was created less than this long ago, it is updated
    in place instead of adding a revision, so a typing session saved every few
    seconds stays one revision. Its ``created_at`` is kept, so a long session
    still starts a new revision once the window has passed.

    The history can bring back every text that is replaced here: a stored text
    that the latest revision does not hold gets a revision of its own first.
    """
    before = {field: getattr(article, field) for field in _CONTENT_FIELDS}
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

    open_revision = _open_revisions.pop(article.id, None)
    latest = await _latest_revision(session, article)
    number = latest.revision_number if latest is not None else 0
    if latest is None or any(getattr(latest, field) != value for field, value in before.items()):
        number += 1
        session.add(ArticleRevision(article_id=article.id, revision_number=number, source="edit", **before))
    elif (
        merge_window is not None
        and latest.id == open_revision
        and latest.created_at is not None
        and latest.created_at > utcnow() - merge_window
    ):
        for field in _CONTENT_FIELDS:
            setattr(latest, field, getattr(article, field))
        session.add(latest)
        await session.flush()
        _keep_open(article.id, latest.id)
        return article

    revision = ArticleRevision(
        article_id=article.id,
        revision_number=number + 1,
        source=source,
        **{field: getattr(article, field) for field in _CONTENT_FIELDS},
    )
    session.add(revision)
    await session.flush()
    if merge_window is not None:
        _keep_open(article.id, revision.id)
    return article


def is_published(article: Article) -> bool:
    return article.status == ArticleStatus.published


async def set_article_status(
    session: AsyncSession, article: Article, status: str, *, on_schedule: bool = False
) -> Article:
    """Show or hide an article, without creating a revision. Its scheduled time is cleared either way.

    Hiding a scheduled one counts as taking its time away by hand.

    ``published_at`` becomes now the first time it is published, and when its
    scheduled time came (``on_schedule``). Showing it again keeps the date.
    """
    now = utcnow()
    if is_published(article) and article.first_published_at is None:
        # Published by the release before this column existed, while it was migrating.
        article.first_published_at = article.published_at
    if status == ArticleStatus.published:
        if on_schedule or article.first_published_at is None:
            article.published_at = now
        if article.first_published_at is None:
            article.first_published_at = now
        article.unscheduled_reason = None
    elif article.scheduled_at is not None:
        article.unscheduled_reason = UnscheduledReason.by_hand.value
    article.status = status
    article.scheduled_at = None
    article.updated_at = now
    session.add(article)
    await session.flush()
    await session.refresh(article)
    return article


async def set_article_schedule(
    session: AsyncSession, article: Article, scheduled_at: datetime
) -> Article:
    """Give a hidden article a time (naive UTC)."""
    article.scheduled_at = scheduled_at
    article.unscheduled_reason = None
    article.updated_at = utcnow()
    session.add(article)
    await session.flush()
    return article


async def clear_article_schedule(
    session: AsyncSession, article: Article, reason: Optional[UnscheduledReason]
) -> Article:
    """Take the time of an article away. It stays hidden, and ``reason`` is what the screens can say about it."""
    article.scheduled_at = None
    article.unscheduled_reason = reason.value if reason is not None else None
    article.updated_at = utcnow()
    session.add(article)
    await session.flush()
    return article


async def delete_article(session: AsyncSession, article: Article) -> None:
    """Delete an article and its revisions."""
    await session.execute(delete(ArticleRevision).where(ArticleRevision.article_id == article.id))
    await session.delete(article)
    await session.flush()


class WaitingArticle(NamedTuple):
    campaign_id: uuid.UUID
    id: uuid.UUID
    scheduled_at: datetime


def _waiting():
    return and_(Article.status == ArticleStatus.hidden, Article.scheduled_at.is_not(None))


async def waiting_articles_by_campaign(
    session: AsyncSession, campaign_ids: list[uuid.UUID]
) -> dict[uuid.UUID, WaitingArticle]:
    """The scheduled Blog article of each of these Campaigns that has one."""
    if not campaign_ids:
        return {}
    result = await session.execute(
        select(Article.campaign_id, Article.id, Article.scheduled_at).where(
            Article.campaign_id.in_(campaign_ids), _waiting()
        )
    )
    return {row[0]: WaitingArticle(*row) for row in result.all()}


async def lock_waiting_article(session: AsyncSession, campaign_id: uuid.UUID) -> Optional[Article]:
    """The Campaign's scheduled article, locked until the caller commits, or None.

    Take this lock after those of the Campaign and its jobs.
    """
    return await _lock_article_where(session, Article.campaign_id == campaign_id, _waiting())


async def lock_hidden_article(session: AsyncSession, campaign_id: uuid.UUID) -> Optional[Article]:
    """The Campaign's article when nobody can see it, with or without a time. Locked like ``lock_waiting_article``."""
    return await _lock_article_where(session, Article.campaign_id == campaign_id, Article.status == ArticleStatus.hidden)


async def _lock_article_where(session: AsyncSession, *conditions) -> Optional[Article]:
    result = await session.execute(
        select(Article)
        .where(*conditions)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    return result.scalars().first()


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
