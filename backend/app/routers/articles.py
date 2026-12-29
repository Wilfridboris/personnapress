"""Article management endpoints — create, read, update, revisions."""

import logging
import uuid
from datetime import datetime, timedelta

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.articles import (
    clear_article_schedule,
    close_open_revision,
    delete_article,
    get_article,
    get_article_by_slug,
    get_revision,
    is_published,
    list_articles,
    live_urls_for_campaigns,
    list_revisions,
    set_article_schedule,
    set_article_status,
    text_version,
    update_article_content,
)
from app.db.repositories.models import ArticleOrigin, ArticleStatus, UnscheduledReason, utcnow
from app.db.repositories.campaigns import campaign_statuses, get_campaign
from app.db.repositories.clients import get_client
from app.core.html_sanitize import _sanitize_html
from app.schemas.article import (
    ArticleCreate,
    ArticleDetail,
    ArticleListResponse,
    ArticlePatch,
    ArticleResponse,
    ArticleSchedule,
    RevisionDetail,
    RevisionListResponse,
)
from app.services.articles import (
    article_error,
    create_direct_article,
    future_utc,
    keep_as_edited,
    lock_article,
    publish_article,
    refuse_rejected,
    refuse_to_empty_scheduled,
    refuse_without_content,
    take_approved_text,
)
from app.services.campaign_list import to_naive_utc
from app.services.subscription_service import check_trial_not_expired

logger = logging.getLogger(__name__)

router = APIRouter(prefix="", tags=["articles"])

# Story 34-22: autosaves within this long of the latest edit revision merge into it.
REVISION_MERGE_WINDOW = timedelta(minutes=10)


def _parse_user_id(current_user: dict) -> uuid.UUID:
    try:
        return uuid.UUID(str(current_user["user_id"]))
    except (KeyError, ValueError) as e:
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "INVALID_TOKEN", "message": "Invalid session.", "detail": {}}},
        ) from e


async def _get_owned_article(article_id: uuid.UUID, user_id: uuid.UUID, db: AsyncSession):
    """Return the article, verifying it belongs to the current user via its client."""
    article = await get_article(db, article_id)
    if not article:
        raise _article_not_found()
    client = await get_client(db, article.client_id)
    if not client or client.user_id != user_id:
        raise _article_not_found()
    return article


def _article_not_found() -> HTTPException:
    return article_error(404, "ARTICLE_NOT_FOUND", "Article not found.")


# ---------------------------------------------------------------------------
# GET /api/v1/articles?client_id=&status=&page=&page_size=
# ---------------------------------------------------------------------------

def _status_value(status) -> str:
    return status.value if hasattr(status, "value") else str(status)


def _answer(article, campaign) -> dict:
    """One article as the app's own routes give it."""
    return ArticleDetail(
        **ArticleResponse.model_validate(article).model_dump(),
        campaign_status=_status_value(campaign.status) if campaign is not None else None,
        text_version=text_version(article),
    ).model_dump()


@router.get("/articles")
async def list_articles_endpoint(
    client_id: uuid.UUID,
    status: str | None = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[str | None, Query(max_length=200)] = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query()] = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """The Client's articles, newest first, with an optional title search (``q``).

    ``from`` (inclusive) and ``to`` (exclusive) keep the articles scheduled or
    published in that range, for the Calendar.
    """
    user_id = _parse_user_id(current_user)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Client not found.", "detail": {}}},
        )

    try:
        start, end = to_naive_utc(from_), to_naive_utc(to)
    except OverflowError as exc:
        raise article_error(422, "INVALID_FILTER", "This date range cannot be used.") from exc
    if start is not None and end is not None and end <= start:
        raise article_error(422, "INVALID_FILTER", "The end of the date range must be after its start.")

    items, total = await list_articles(
        db, client_id, status=status, page=page, page_size=page_size, q=q, start=start, end=end
    )
    campaign_ids = [a.campaign_id for a in items if a.campaign_id]
    live_urls = await live_urls_for_campaigns(db, campaign_ids)
    statuses = await campaign_statuses(db, campaign_ids)
    from app.schemas.article import ArticleListItem, ArticleListRow
    return {
        "items": [
            ArticleListRow(
                **ArticleListItem.model_validate(a).model_dump(),
                # Only a published article has a live page to link to.
                live_url=live_urls.get(a.campaign_id) if _status_value(a.status) == "published" else None,
                campaign_status=statuses.get(a.campaign_id),
            ).model_dump()
            for a in items
        ],
        "total": total,
    }


# ---------------------------------------------------------------------------
# POST /api/v1/articles
# ---------------------------------------------------------------------------

@router.post("/articles", status_code=201)
async def create_article_endpoint(
    body: ArticleCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Write an article directly in Blog, without a Campaign. It starts hidden.

    The web page starts with a title and writes the text after. Text that is sent must have something to read.
    """
    user_id = _parse_user_id(current_user)
    client = await get_client(db, body.client_id)
    if not client or client.user_id != user_id:
        raise article_error(404, "NOT_FOUND", "Client not found.")
    await check_trial_not_expired(user_id, db, "write articles")

    html = _sanitize_html(body.html or "")
    if body.html is not None:
        refuse_without_content(html)
    article = await create_direct_article(db, client.id, body.title, html)
    await db.commit()
    return _answer(article, None)


# ---------------------------------------------------------------------------
# GET /api/v1/articles/{id}
# ---------------------------------------------------------------------------

@router.get("/articles/{article_id}")
async def get_article_endpoint(
    article_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    article = await _get_owned_article(article_id, user_id, db)
    return _answer(article, await get_campaign(db, article.campaign_id) if article.campaign_id is not None else None)


# ---------------------------------------------------------------------------
# PATCH /api/v1/articles/{id}
# ---------------------------------------------------------------------------

# Optional text fields that an explicitly sent "" (or null) clears. Title and
# body are required: an empty value for them is never applied.
_CLEARABLE_FIELDS = frozenset({"excerpt", "meta_description", "category", "author"})


@router.patch("/articles/{article_id}")
async def patch_article_endpoint(
    article_id: uuid.UUID,
    body: ArticlePatch,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    article = await _get_owned_article(article_id, user_id, db)
    if body.status == ArticleStatus.published.value and not is_published(article):
        await check_trial_not_expired(user_id, db, "publish")
    campaign = await lock_article(db, article)

    # Separate content fields from status and slug
    content_fields: dict = {}
    for field in ("title", "html", "excerpt", "meta_description", "tags", "category", "author"):
        val = getattr(body, field, None)
        if val is not None:
            content_fields[field] = val
        elif field in _CLEARABLE_FIELDS and field in body.model_fields_set:
            # Sent empty ("" strips to None) or null: clear the optional field.
            # An omitted field is not in model_fields_set and stays unchanged.
            content_fields[field] = None

    # Server-side sanitize incoming html
    if "html" in content_fields:
        content_fields["html"] = _sanitize_html(content_fields["html"])

    sent = dict(content_fields)
    if body.featured_image_url is not None:
        sent["featured_image_url"] = body.featured_image_url
    if "featured_image_alt" in body.model_fields_set:
        sent["featured_image_alt"] = body.featured_image_alt
    if (
        body.base_text_version is not None
        and body.base_text_version != text_version(article)
        and any(getattr(article, field) != value for field, value in sent.items())
    ):
        # Whoever sent this may save it next on top of that text, which then stays in the history.
        close_open_revision(article.id)
        raise article_error(409, "ARTICLE_CHANGED_ELSEWHERE", "This article was changed somewhere else.")

    if "html" in content_fields and body.status is None:
        refuse_to_empty_scheduled(article, content_fields["html"])

    # Handle slug change (not a content/revisioned field — update directly)
    if body.slug is not None and body.slug != article.slug:
        existing = await get_article_by_slug(db, article.client_id, body.slug)
        if existing and existing.id != article_id:
            raise HTTPException(
                status_code=409,
                detail={"error": {"code": "SLUG_TAKEN", "message": "This slug is already used by another article.", "detail": {}}},
            )
        article.slug = body.slug
        article.updated_at = utcnow()
        db.add(article)

    # Apply content changes (creates revision if changed)
    if content_fields:
        # Story 34-22: the editor autosaves, so its edits within
        # REVISION_MERGE_WINDOW of its latest revision update that one instead
        # of adding one revision per save. A save without a base version, such
        # as an agent's, always gets a revision of its own.
        article = await update_article_content(
            db, article, content_fields, source="edit",
            merge_window=REVISION_MERGE_WINDOW if body.base_text_version is not None else None,
        )

    # Handle status change separately (no revision). Hiding a scheduled article,
    # which is hidden already, takes its time away.
    if body.status == ArticleStatus.published.value:
        await publish_article(db, article, campaign)
    elif body.status is not None and (is_published(article) or article.scheduled_at is not None):
        article = await set_article_status(db, article, body.status)

    # Handle featured_image_url separately (no revision; bumps updated_at so ETag changes)
    image_before = (article.featured_image_url, article.featured_image_alt)
    if body.featured_image_url is not None:
        article.featured_image_url = body.featured_image_url
        article.updated_at = utcnow()
        db.add(article)

    # Handle featured_image_alt separately (no revision). Sent empty or null clears it.
    if "featured_image_alt" in body.model_fields_set and body.featured_image_alt != article.featured_image_alt:
        article.featured_image_alt = body.featured_image_alt
        article.updated_at = utcnow()
        db.add(article)

    if article.campaign_id is not None and (article.featured_image_url, article.featured_image_alt) != image_before:
        await keep_as_edited(db, article)

    await db.commit()
    await db.refresh(article)
    return _answer(article, campaign)


# ---------------------------------------------------------------------------
# Publish, schedule, unschedule, delete (Story 36-1a)
#
# These work on every article, one from a Campaign too. The time is the
# article's own: ``publish_articles.publish_due_articles`` publishes what is due.
# ---------------------------------------------------------------------------

@router.post("/articles/{article_id}/publish")
async def publish_article_endpoint(
    article_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Publish the article now, as it is in Blog, or as its Campaign was approved when nobody edited it there.
    One that is already published stays as it is."""
    user_id = _parse_user_id(current_user)
    article = await _get_owned_article(article_id, user_id, db)
    await check_trial_not_expired(user_id, db, "publish")

    campaign = await lock_article(db, article)
    await publish_article(db, article, campaign)
    await db.commit()
    return _answer(article, campaign)


@router.put("/articles/{article_id}/schedule")
async def schedule_article_endpoint(
    article_id: uuid.UUID,
    body: ArticleSchedule,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Schedule a hidden article, or move it to another time."""
    user_id = _parse_user_id(current_user)
    article = await _get_owned_article(article_id, user_id, db)
    await check_trial_not_expired(user_id, db, "schedule publishing")

    campaign = await lock_article(db, article)
    refuse_rejected(campaign)
    if is_published(article):
        raise article_error(409, "ALREADY_PUBLISHED", "This article is already published.")
    scheduled_at = future_utc(body.scheduled_at)
    await take_approved_text(db, article, campaign)
    refuse_without_content(article.html)
    article = await set_article_schedule(db, article, scheduled_at)
    await db.commit()
    return _answer(article, campaign)


@router.delete("/articles/{article_id}/schedule")
async def unschedule_article_endpoint(
    article_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Take the article's time away. It stays hidden."""
    user_id = _parse_user_id(current_user)
    article = await _get_owned_article(article_id, user_id, db)
    campaign = await lock_article(db, article)
    if is_published(article):
        # Its time came before this request did.
        raise article_error(409, "ALREADY_PUBLISHED", "This article is already published.")
    if article.scheduled_at is not None:
        article = await clear_article_schedule(db, article, UnscheduledReason.by_hand)
        await db.commit()
    return _answer(article, campaign)


@router.delete("/articles/{article_id}", status_code=204)
async def delete_article_endpoint(
    article_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Delete an article that was never published and does not come from a Campaign."""
    user_id = _parse_user_id(current_user)
    article = await _get_owned_article(article_id, user_id, db)
    await lock_article(db, article)
    if (
        article.origin == ArticleOrigin.campaign.value
        or is_published(article)
        or article.first_published_at is not None
    ):
        raise article_error(
            409,
            "ARTICLE_NOT_DELETABLE",
            "Only an article that was never published and does not come from a Campaign can be deleted. "
            "You can hide it instead.",
        )
    await delete_article(db, article)
    await db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# GET /api/v1/articles/{id}/revisions
# ---------------------------------------------------------------------------

@router.get("/articles/{article_id}/revisions")
async def list_revisions_endpoint(
    article_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    await _get_owned_article(article_id, user_id, db)

    revisions = await list_revisions(db, article_id)
    from app.schemas.article import RevisionListItem
    return {
        "items": [RevisionListItem.model_validate(r).model_dump() for r in revisions],
    }


# ---------------------------------------------------------------------------
# GET /api/v1/articles/{id}/revisions/{n}
# ---------------------------------------------------------------------------

@router.get("/articles/{article_id}/revisions/{revision_number}")
async def get_revision_endpoint(
    article_id: uuid.UUID,
    revision_number: int,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    await _get_owned_article(article_id, user_id, db)

    revision = await get_revision(db, article_id, revision_number)
    if not revision:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "REVISION_NOT_FOUND", "message": "Revision not found.", "detail": {}}},
        )
    return RevisionDetail.model_validate(revision).model_dump()


# ---------------------------------------------------------------------------
# POST /api/v1/articles/{id}/revisions/{n}/restore
# ---------------------------------------------------------------------------

@router.post("/articles/{article_id}/revisions/{revision_number}/restore")
async def restore_revision_endpoint(
    article_id: uuid.UUID,
    revision_number: int,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    article = await _get_owned_article(article_id, user_id, db)

    revision = await get_revision(db, article_id, revision_number)
    if not revision:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "REVISION_NOT_FOUND", "message": "Revision not found.", "detail": {}}},
        )

    campaign = await lock_article(db, article)
    refuse_to_empty_scheduled(article, revision.html)

    # Build the content dict from the revision
    restore_fields = {
        "title": revision.title,
        "html": revision.html,
        "excerpt": revision.excerpt,
        "meta_description": revision.meta_description,
        "tags": revision.tags,
        "category": revision.category,
        "author": revision.author,
    }
    # update_article_content is a no-op if content is identical (AC 6 — restoring identical = no revision)
    article = await update_article_content(db, article, restore_fields, source="restore")

    await db.commit()
    await db.refresh(article)
    return _answer(article, campaign)
