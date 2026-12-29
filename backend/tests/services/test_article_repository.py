"""Tests for db/repositories/articles.py — revision logic and status toggle."""
import uuid
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest


def _make_article(**kwargs):
    a = MagicMock()
    a.id = uuid.uuid4()
    a.title = kwargs.get("title", "Original Title")
    a.html = kwargs.get("html", "<p>Original</p>")
    a.excerpt = kwargs.get("excerpt", "Original excerpt")
    a.meta_description = kwargs.get("meta_description", "Original meta")
    a.tags = kwargs.get("tags", None)
    a.category = kwargs.get("category", None)
    a.author = kwargs.get("author", None)
    a.status = kwargs.get("status", "published")
    a.reading_time_minutes = kwargs.get("reading_time_minutes", 1)
    a.updated_at = None
    return a


def _latest_revision_is(article, number):
    """The article's latest revision holds the stored text, as it does after every save."""
    from app.db.repositories.models import ArticleRevision

    fields = ("title", "html", "excerpt", "meta_description", "tags", "category", "author")
    revision = ArticleRevision(
        article_id=article.id, revision_number=number, source="edit", **{f: getattr(article, f) for f in fields}
    )
    result = MagicMock()
    result.scalars.return_value.first.return_value = revision
    return AsyncMock(return_value=result)


async def test_update_article_content_creates_revision_on_change():
    from app.db.repositories.articles import update_article_content

    article = _make_article(title="Old Title")
    session = AsyncMock()

    session.execute = _latest_revision_is(article, 1)

    added = []
    session.add = lambda obj: added.append(obj)
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    await update_article_content(session, article, {"title": "New Title"}, source="edit")

    assert article.title == "New Title"
    # One ArticleRevision should be added
    from app.db.repositories.models import ArticleRevision
    revisions = [obj for obj in added if isinstance(obj, ArticleRevision)]
    assert len(revisions) == 1
    assert revisions[0].revision_number == 2
    assert revisions[0].source == "edit"


async def test_update_article_content_no_revision_when_unchanged():
    from app.db.repositories.articles import update_article_content

    article = _make_article(title="Same Title")
    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    result = await update_article_content(session, article, {"title": "Same Title"}, source="edit")

    # No execute call for max revision since no change occurred
    session.execute.assert_not_called()
    session.add.assert_not_called()
    assert result is article


async def test_revision_numbers_increment():
    from app.db.repositories.articles import update_article_content
    from app.db.repositories.models import ArticleRevision

    article = _make_article()
    session = AsyncMock()

    session.execute = _latest_revision_is(article, 3)

    added = []
    session.add = lambda obj: added.append(obj)
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    await update_article_content(session, article, {"title": "Updated"}, source="edit")

    revisions = [obj for obj in added if isinstance(obj, ArticleRevision)]
    assert revisions[0].revision_number == 4


async def test_update_article_content_recomputes_reading_time_on_html_change():
    """Replacing the body recomputes reading_time_minutes (shared editor + API path)."""
    from app.db.repositories.articles import update_article_content

    article = _make_article(html="<p>short</p>", reading_time_minutes=1)
    session = AsyncMock()

    session.execute = _latest_revision_is(article, 1)
    session.add = lambda obj: None
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    long_body = "<p>" + " ".join(["word"] * 900) + "</p>"  # ~900 words / 225 wpm -> 4 min
    await update_article_content(session, article, {"html": long_body}, source="edit")

    assert article.reading_time_minutes == 4


async def test_update_article_content_keeps_reading_time_when_html_unchanged():
    """A non-html content change must not touch reading_time_minutes."""
    from app.db.repositories.articles import update_article_content

    article = _make_article(title="Old", html="<p>body</p>", reading_time_minutes=7)
    session = AsyncMock()

    session.execute = _latest_revision_is(article, 1)
    session.add = lambda obj: None
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    await update_article_content(session, article, {"title": "New"}, source="edit")

    assert article.reading_time_minutes == 7


async def test_set_article_status_creates_no_revision():
    from app.db.repositories.articles import set_article_status

    article = _make_article(status="published")
    session = AsyncMock()
    added = []
    session.add = lambda obj: added.append(obj)
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    await set_article_status(session, article, "hidden")

    assert article.status == "hidden"
    from app.db.repositories.models import ArticleRevision
    revisions = [obj for obj in added if isinstance(obj, ArticleRevision)]
    assert len(revisions) == 0
    # execute must NOT be called (no revision logic)
    session.execute.assert_not_called()


async def test_update_article_content_clears_an_optional_field_to_none():
    """A None value (sent "" from the editor) clears the field and is recorded."""
    from app.db.repositories.articles import update_article_content
    from app.db.repositories.models import ArticleRevision

    article = _make_article(excerpt="Old excerpt", category="Tech")
    session = AsyncMock()
    session.execute = _latest_revision_is(article, 1)
    added = []
    session.add = lambda obj: added.append(obj)
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    await update_article_content(session, article, {"excerpt": None, "category": None}, source="edit")

    assert article.excerpt is None
    assert article.category is None
    revisions = [obj for obj in added if isinstance(obj, ArticleRevision)]
    assert len(revisions) == 1
    assert revisions[0].excerpt is None
    assert revisions[0].category is None
