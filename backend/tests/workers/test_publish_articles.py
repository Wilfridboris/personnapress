"""The sweep that publishes due articles (Story 36-1a), without a database.

Row locks, the backfill and the whole path through the routes are checked on
Postgres in tests/db/test_article_schedule_postgres.py.
"""
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from app.db.repositories.models import Article, ArticleRevision, Campaign, CampaignStatus, utcnow
from app.workers import publish_articles as sweep


def _article(campaign=None, *, html="<p>Text</p>", status="hidden", at=None, **fields):
    return Article(
        id=uuid.uuid4(), client_id=uuid.uuid4(), campaign_id=campaign and campaign.id, slug="a", title="A",
        html=html, status=status, scheduled_at=at or utcnow() - timedelta(hours=9),
        published_at=datetime(2026, 1, 1), updated_at=datetime(2026, 1, 1), **fields,
    )


def _campaign(status="approved", blog_html="<h1>A</h1><p>Text</p>"):
    return Campaign(id=uuid.uuid4(), client_id=uuid.uuid4(), brain_dump="", status=status, blog_html=blog_html)


@pytest.fixture(autouse=True)
def no_earlier_failures(monkeypatch):
    monkeypatch.setattr(sweep, "_failed", {})


async def _run(rows, *, locked=(), revisions=2, posts_left=False, fails=()):
    """Run the sweep over (article, campaign) rows. ``locked`` ids are held by someone else."""
    by_id = {r.id: r for pair in rows for r in pair if r is not None}
    sessions = []

    async def execute(stmt):
        result = MagicMock()
        entity = stmt.column_descriptions[0]["entity"]
        if len(stmt.column_descriptions) == 2:  # the due rows
            result.all.return_value = [(a.id, a.campaign_id) for a, _ in rows]
        elif entity is ArticleRevision:
            result.scalars.return_value.all.return_value = [ArticleRevision(title="", html="")] * revisions
        else:
            [row_id] = [v for v in stmt.compile().params.values() if v in by_id]
            if row_id in fails:
                raise RuntimeError("bad row")
            assert stmt._for_update_arg.skip_locked
            result.scalar_one_or_none.return_value = None if row_id in locked else by_id[row_id]
        return result

    @asynccontextmanager
    async def factory():
        db = AsyncMock()
        db.add = MagicMock()
        db.execute = AsyncMock(side_effect=execute)
        sessions.append(db)
        yield db

    with (
        patch.object(sweep, "async_session_factory", factory),
        patch.object(sweep.sentry_sdk, "capture_message") as sentry,
        patch("app.services.articles._has_posts_to_send", AsyncMock(return_value=posts_left)),
    ):
        count = await sweep.publish_due_articles()
    return count, sessions, sentry


async def test_a_due_article_is_published_now():
    article = _article(first_published_at=datetime(2026, 1, 1))
    count, sessions, _ = await _run([(article, None)])
    assert count == 1
    assert (article.status, article.scheduled_at) == ("published", None)
    now = utcnow()
    assert now - article.published_at < timedelta(minutes=1) and now - article.updated_at < timedelta(minutes=1)
    assert article.first_published_at == datetime(2026, 1, 1)
    sessions[1].commit.assert_awaited_once()


async def test_one_bad_row_does_not_stop_the_others():
    bad, good = _article(), _article()
    count, sessions, sentry = await _run([(bad, None), (good, None)], fails={bad.id})
    assert count == 1
    assert (bad.status, good.status) == ("hidden", "published")
    assert len(sessions) == 3  # each article has its own transaction
    sentry.assert_called_once()


async def test_an_article_that_fails_rests_longer_each_time_and_starts_over_once_it_went_out():
    bad, waits = _article(), []
    for _ in range(8):
        await _run([(bad, None)], fails={bad.id})
        times, retry_at = sweep._failed[bad.id]
        waits.append(round((retry_at - utcnow()).total_seconds() / 60))
    assert waits == [2, 4, 8, 16, 32, 60, 60, 60]
    with patch.object(sweep, "due_articles_statement", side_effect=sweep.due_articles_statement) as due:
        assert (await _run([(bad, None)]))[0] == 1
    assert due.call_args.args[1] == [bad.id]  # still resting, so a real query leaves it out
    assert sweep._failed == {}


async def test_a_locked_row_waits_for_the_next_sweep():
    article = _article()
    count, _, _ = await _run([(article, None)], locked={article.id})
    assert count == 0 and article.scheduled_at is not None


async def test_an_article_moved_meanwhile_is_not_published():
    article = _article(at=utcnow() + timedelta(hours=1))
    count, _, _ = await _run([(article, None)])
    assert count == 0 and article.status == "hidden" and article.scheduled_at is not None


@pytest.mark.parametrize("posts_left,after", [(False, "published"), (True, "approved")])
async def test_a_blog_publishes_its_campaign_unless_social_posts_wait(posts_left, after):
    campaign = _campaign()
    article = _article(campaign)
    count, _, _ = await _run([(article, campaign)], posts_left=posts_left)
    assert count == 1 and article.status == "published"
    assert CampaignStatus(campaign.status).value == after


async def test_a_campaign_in_review_holds_its_blog():
    campaign = _campaign("pending_approval")
    article = _article(campaign)
    count, _, _ = await _run([(article, campaign)])
    assert count == 0 and article.status == "hidden" and article.scheduled_at is not None


@pytest.mark.parametrize("case,reason", [
    ("rejected", "campaign_rejected"), ("blog_removed", "blog_removed"), ("no_text", "empty"), ("already_published", None),
])
async def test_an_article_that_can_not_go_out_loses_its_time_and_says_why(case, reason):
    campaign, revisions = None, 2
    if case == "rejected":
        campaign = _campaign("rejected")
    elif case == "blog_removed":
        campaign, revisions = _campaign(blog_html=None), 1
    status = "published" if case == "already_published" else "hidden"
    article = _article(campaign, html="<p> </p>" if case == "no_text" else "<p>Text</p>", status=status)
    count, sessions, _ = await _run([(article, campaign)], revisions=revisions)
    assert count == 0
    assert (article.status, article.scheduled_at, article.published_at) == (status, None, datetime(2026, 1, 1))
    assert article.unscheduled_reason == reason
    sessions[1].commit.assert_awaited_once()


@pytest.mark.parametrize("revisions,html", [(1, "<h1>New</h1><p>Approved</p>"), (2, "<p>Text</p>")])
async def test_the_approved_text_goes_out_unless_edited_in_blog(revisions, html):
    campaign = _campaign(blog_html="<h1>New</h1><p>Approved</p>")
    article = _article(campaign)
    await _run([(article, campaign)], revisions=revisions)
    assert (article.status, article.html, article.slug) == ("published", html, "a")


async def test_a_database_error_never_raises():
    factory = MagicMock(side_effect=RuntimeError("down"))
    with patch.object(sweep, "async_session_factory", factory), patch.object(sweep.sentry_sdk, "capture_message"):
        assert await sweep.publish_due_articles() == 0


def test_the_due_query_leaves_out_held_articles():
    resting = uuid.uuid4()
    sql = str(sweep.due_articles_statement(datetime(2026, 12, 28, 9), [resting]).compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    ))
    assert "articles.scheduled_at <= '2026-12-28 09:00:00'" in sql
    assert "articles.campaign_id IS NULL OR campaigns.status != 'pending_approval'" in sql
    assert f"articles.id NOT IN ('{resting}')" in sql
    assert "ORDER BY articles.scheduled_at ASC" in sql
