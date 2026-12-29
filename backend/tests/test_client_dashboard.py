"""GET /clients/{client_id}/dashboard (Story 34-16, Dashboard summary).

The route is tested with the dashboard queries patched; the queries themselves
are checked as compiled Postgres SQL (filter, order and limit), the same way
the clips repository tests read their statements.
"""
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import operators
from sqlalchemy.sql.elements import BooleanClauseList, Grouping

from app.db.repositories import dashboard as repo
from app.db.repositories.jobs import waiting_runs_by_campaign
from app.db.repositories.models import Article, Campaign, CampaignPost, Job, utcnow

ROUTER = "app.routers.clients"


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _client(user_id: uuid.UUID, client_id: uuid.UUID):
    return SimpleNamespace(id=client_id, user_id=user_id)


def _campaign(client_id: uuid.UUID, **overrides) -> Campaign:
    values = {
        "client_id": client_id,
        "brain_dump": "notes",
        "status": "pending_approval",
        "created_at": datetime(2026, 12, 1, 9, 0),
        "updated_at": datetime(2026, 12, 1, 9, 0),
    }
    values.update(overrides)
    return Campaign(**values)


def _post(campaign: Campaign, **overrides) -> CampaignPost:
    values = {
        "campaign_id": campaign.id,
        "client_id": campaign.client_id,
        "platform": "linkedin",
        "post_format": "feed",
        "status": "published",
        "published_at": datetime(2026, 12, 2, 9, 2),
        "permalink": "https://www.linkedin.com/feed/update/urn:li:share:1",
    }
    values.update(overrides)
    return CampaignPost(**values)


def _job(campaign: Campaign, platforms) -> Job:
    """A pending scheduled publish job; ``platforms`` None is an older job with no stored list."""
    result = None if platforms is None else {"scheduled_platforms": platforms}
    return Job(
        campaign_id=campaign.id,
        client_id=campaign.client_id,
        job_type="scheduled_publish",
        status="scheduled",
        result=result,
    )


def _connections(*names):
    return [SimpleNamespace(platform=name) for name in names]


def _db():
    """A session whose every query (the bulk Campaign build) returns no rows."""
    db = AsyncMock()
    result = MagicMock()
    result.all.return_value = []
    result.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(return_value=result)
    return db


class _Patched:
    """Patches the dashboard queries the route calls; each test sets what it needs."""

    def __init__(self, client, *, count=1, review_total=0, review=None, scheduled=None, posts=None,
                 jobs=None, articles=None, connections=None):
        # Each run of a schedule is a row with its own time (Story 36-6a).
        runs = [(c, (jobs or {}).get(c.id), c.scheduled_at) for c in scheduled or []]
        self.patches = [
            patch(f"{ROUTER}.get_client", AsyncMock(return_value=client)),
            patch(f"{ROUTER}.get_campaign_count", AsyncMock(return_value=count)),
            patch(f"{ROUTER}.count_needs_review", AsyncMock(return_value=review_total)),
            patch(f"{ROUTER}.list_needs_review", AsyncMock(return_value=review or [])),
            patch(f"{ROUTER}.list_going_out_next", AsyncMock(return_value=runs)),
            patch(f"{ROUTER}.list_recent_results", AsyncMock(return_value=posts or [])),
            patch(f"{ROUTER}.list_articles_going_out_next", AsyncMock(return_value=articles or [])),
            patch(f"{ROUTER}.get_connections_for_client", AsyncMock(return_value=connections or [])),
        ]
        self.mocks = {}

    def __enter__(self):
        for p in self.patches:
            mock = p.start()
            self.mocks[p.attribute] = mock
        return self.mocks

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()


async def _call(client_id, user_id, db=None):
    from app.routers.clients import get_client_dashboard

    return await get_client_dashboard(client_id=client_id, current_user={"user_id": str(user_id)}, db=db or _db())


# ── Ownership ────────────────────────────────────────────────────────────────

async def test_another_users_client_is_not_found():
    client = _client(uuid.uuid4(), uuid.uuid4())
    with _Patched(client) as mocks:
        with pytest.raises(HTTPException) as exc:
            await _call(client.id, uuid.uuid4())
    assert exc.value.status_code == 404
    mocks["count_needs_review"].assert_not_awaited()


async def test_a_missing_client_is_not_found():
    with _Patched(None):
        with pytest.raises(HTTPException) as exc:
            await _call(uuid.uuid4(), uuid.uuid4())
    assert exc.value.status_code == 404


async def test_an_invalid_session_is_refused():
    from app.routers.clients import get_client_dashboard

    with pytest.raises(HTTPException) as exc:
        await get_client_dashboard(client_id=uuid.uuid4(), current_user={}, db=_db())
    assert exc.value.status_code == 401


# ── No Campaigns ─────────────────────────────────────────────────────────────

async def test_a_client_with_no_campaigns_gets_empty_sections():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    with _Patched(_client(user_id, client_id), count=0) as mocks:
        result = await _call(client_id, user_id)
    assert result.has_campaigns is False
    assert result.needs_review.items == [] and result.needs_review.total == 0
    assert result.going_out_next == [] and result.recent_results == []
    mocks["count_needs_review"].assert_not_awaited()
    mocks["list_going_out_next"].assert_not_awaited()


# ── Needs review ─────────────────────────────────────────────────────────────

async def test_needs_review_returns_the_rows_and_the_whole_count():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    review = [_campaign(client_id, x_post=f"Post {i}") for i in range(5)]
    with _Patched(_client(user_id, client_id), review_total=7, review=review):
        result = await _call(client_id, user_id)
    assert result.has_campaigns is True
    assert result.needs_review.total == 7
    assert [c.id for c in result.needs_review.items] == [c.id for c in review]
    item = result.needs_review.items[0]
    assert item.status == "pending_approval"
    assert item.published_platforms == []
    assert item.generation_job_status is None


async def test_nothing_to_review_skips_the_list_query():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    with _Patched(_client(user_id, client_id), review_total=0) as mocks:
        result = await _call(client_id, user_id)
    assert result.has_campaigns is True
    assert result.needs_review.items == [] and result.needs_review.total == 0
    mocks["list_needs_review"].assert_not_awaited()


def test_needs_review_query_leaves_out_campaigns_being_written():
    client_id = uuid.uuid4()
    sql = _sql(repo.needs_review_statement(client_id))
    assert f"campaigns.client_id = '{client_id}'" in sql
    assert "campaigns.status = 'pending_approval'" in sql
    # The newest generation job decides, as in the Writing status.
    assert "jobs.job_type = 'generation'" in sql
    assert "ORDER BY jobs.created_at DESC, jobs.id DESC" in sql
    assert "ORDER BY campaigns.created_at DESC, campaigns.id DESC" in sql
    assert sql.rstrip().endswith("LIMIT 5")


def _writing_rule(stmt):
    """The OR clause in the statement's WHERE (no generation job, or one not being written)."""
    # Inside the AND, the OR is wrapped in a Grouping (it compiles in parentheses).
    found = [
        clause.element for clause in stmt.whereclause.clauses
        if isinstance(clause, Grouping)
        and isinstance(clause.element, BooleanClauseList)
        and clause.element.operator is operators.or_
    ]
    assert len(found) == 1
    return found[0]


def test_needs_review_writing_rule_is_one_or_around_the_same_subquery():
    stmt = repo.needs_review_statement(uuid.uuid4())
    rule = _writing_rule(stmt)
    no_job, not_writing = rule.clauses
    # Both sides test the same correlated subquery (the newest generation job).
    assert no_job.left is not_writing.left
    assert no_job.operator is operators.is_
    assert not_writing.operator is operators.not_in_op
    sql = _sql(rule)
    assert " IS NULL OR " in sql
    assert "NOT IN ('pending', 'in_progress')" in sql


def test_needs_review_count_uses_the_same_filter_without_a_limit():
    client_id = uuid.uuid4()
    stmt = repo.needs_review_count_statement(client_id)
    sql = _sql(stmt)
    assert "count(*)" in sql
    assert "campaigns.status = 'pending_approval'" in sql
    _writing_rule(stmt)
    # The outer count has no LIMIT (only the subquery picks one job).
    assert stmt._limit_clause is None
    assert repo.needs_review_statement(client_id)._limit_clause is not None


# ── Going out next ───────────────────────────────────────────────────────────

def test_going_out_next_query_is_future_only_soonest_first():
    client_id = uuid.uuid4()
    now = datetime(2026, 12, 8, 12, 0)
    sql = _sql(repo.going_out_next_statement(client_id, now))
    assert f"campaigns.client_id = '{client_id}'" in sql
    # By the time of each run; an old row without one counts by its Campaign.
    assert "coalesce(jobs.scheduled_at, campaigns.scheduled_at) > '2026-12-08 12:00:00'" in sql
    # One that waits for review is held.
    assert "campaigns.status = 'approved'" in sql
    assert "ORDER BY coalesce(jobs.scheduled_at, campaigns.scheduled_at) ASC" in sql
    assert sql.rstrip().endswith("LIMIT 5")


async def test_going_out_next_compares_with_naive_utc_now():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    with _Patched(_client(user_id, client_id)) as mocks:
        await _call(client_id, user_id)
    now = mocks["list_going_out_next"].await_args.args[2]
    assert now.tzinfo is None
    assert abs(now - utcnow()) < timedelta(minutes=1)


def _scheduled(client_id, day):
    return _campaign(client_id, status="approved", scheduled_at=datetime(2026, 12, day, 9, 0))


async def test_going_out_next_resolves_platforms():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    chosen, every, every_too, unknown, no_job = (_scheduled(client_id, d) for d in (18, 19, 20, 21, 22))
    jobs = {
        chosen.id: _job(chosen, ["linkedin", "x"]),
        every.id: _job(every, []),
        every_too.id: _job(every_too, []),
        unknown.id: _job(unknown, None),
    }
    connections = _connections("x", "linkedin", "github_pages", "meta_pending", "wordpress", "wordpress-com")
    with _Patched(
        _client(user_id, client_id),
        scheduled=[chosen, every, every_too, unknown, no_job],
        jobs=jobs,
        connections=connections,
    ) as mocks, patch("app.scheduler.scheduler.scheduler.get_job", return_value=None):
        result = await _call(client_id, user_id)

    ids = [chosen.id, every.id, every_too.id, unknown.id, no_job.id]
    assert [item.campaign.id for item in result.going_out_next] == ids
    assert result.going_out_next[0].platforms == ["linkedin", "x"]
    # [] is every connected platform, by the publish rule: no GitHub Pages, WordPress over WordPress.com.
    assert result.going_out_next[1].platforms == ["linkedin", "wordpress", "x"]
    assert result.going_out_next[2].platforms == ["linkedin", "wordpress", "x"]
    # An older job with no stored list and no APScheduler args: date only.
    assert result.going_out_next[3].platforms == []
    # No job: nothing known.
    assert result.going_out_next[4].platforms == []
    assert result.going_out_next[0].scheduled_at == datetime(2026, 12, 18, 9, 0)
    # The jobs come with the Campaigns, and the connections load once for all of them.
    mocks["list_going_out_next"].assert_awaited_once()
    mocks["get_connections_for_client"].assert_awaited_once()


async def test_a_stored_list_is_filtered_by_todays_connections():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    after_x_left, both_wordpress, only_gone = (_scheduled(client_id, d) for d in (18, 19, 20))
    jobs = {
        after_x_left.id: _job(after_x_left, ["linkedin", "x"]),
        both_wordpress.id: _job(both_wordpress, ["wordpress", "wordpress-com", "linkedin"]),
        only_gone.id: _job(only_gone, ["x"]),
    }
    with _Patched(
        _client(user_id, client_id),
        scheduled=[after_x_left, both_wordpress, only_gone],
        jobs=jobs,
        connections=_connections("linkedin", "wordpress", "wordpress-com", "meta_pending"),
    ):
        result = await _call(client_id, user_id)

    # X was disconnected after scheduling: it no longer shows.
    assert result.going_out_next[0].platforms == ["linkedin"]
    # Both WordPress connections chosen: the publish posts to WordPress only.
    assert result.going_out_next[1].platforms == ["linkedin", "wordpress"]
    assert result.going_out_next[2].platforms == []


async def test_an_older_job_reads_its_platforms_from_apscheduler():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    chosen, every = _scheduled(client_id, 18), _scheduled(client_id, 19)
    jobs = {chosen.id: _job(chosen, None), every.id: _job(every, None)}
    aps = {
        str(jobs[chosen.id].id): SimpleNamespace(args=["job", "campaign", ["x", "linkedin"]]),
        str(jobs[every.id].id): SimpleNamespace(args=["job", "campaign", None]),
    }
    with _Patched(
        _client(user_id, client_id),
        scheduled=[chosen, every],
        jobs=jobs,
        connections=_connections("x", "linkedin", "wordpress"),
    ), patch("app.scheduler.scheduler.scheduler.get_job", side_effect=lambda job_id: aps.get(job_id)) as get_job:
        result = await _call(client_id, user_id)

    assert result.going_out_next[0].platforms == ["linkedin", "x"]
    assert result.going_out_next[1].platforms == ["linkedin", "wordpress", "x"]
    assert get_job.call_count == 2


async def test_a_stored_list_skips_apscheduler():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    campaign = _scheduled(client_id, 18)
    with _Patched(
        _client(user_id, client_id),
        scheduled=[campaign],
        jobs={campaign.id: _job(campaign, ["x"])},
        connections=_connections("x"),
    ), patch("app.scheduler.scheduler.scheduler.get_job") as get_job:
        result = await _call(client_id, user_id)
    assert result.going_out_next[0].platforms == ["x"]
    get_job.assert_not_called()


def _article(client_id, day, campaign=None):
    return Article(
        client_id=client_id, campaign_id=campaign and campaign.id, title=f"Article {day}", slug=f"article-{day}",
        html="<p>Text</p>", status="hidden", scheduled_at=datetime(2026, 12, day, 9, 0),
    )


async def test_a_blog_only_schedule_goes_to_the_blog():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    blog = _campaign(client_id, status="approved")
    article = _article(client_id, 18, blog)
    with _Patched(_client(user_id, client_id), articles=[(article, blog)], connections=_connections("linkedin")):
        result = await _call(client_id, user_id)
    [row] = result.going_out_next
    assert (row.campaign.id, row.article.id, row.scheduled_at) == (blog.id, article.id, article.scheduled_at)
    assert row.platforms == ["headless"]


async def test_blog_and_social_share_a_row_only_at_the_same_time():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    together, apart = _scheduled(client_id, 19), _scheduled(client_id, 18)
    direct = _article(client_id, 20)
    articles = [(_article(client_id, 19, together), together), (direct, None), (_article(client_id, 21, apart), apart)]
    with _Patched(
        _client(user_id, client_id),
        scheduled=[apart, together],
        jobs={c.id: _job(c, ["x"]) for c in (apart, together)},
        articles=articles,
        connections=_connections("x"),
    ):
        result = await _call(client_id, user_id)
    rows = [(r.scheduled_at.day, r.campaign and r.campaign.id, r.article and r.article.title, r.platforms)
            for r in result.going_out_next]
    assert rows == [
        (18, apart.id, None, ["x"]),
        (19, together.id, "Article 19", ["x", "headless"]),
        (20, None, "Article 20", ["headless"]),
        (21, apart.id, "Article 21", ["headless"]),
    ]


async def test_going_out_next_keeps_the_five_soonest_of_both():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    social = [_scheduled(client_id, d) for d in (10, 12, 14, 16, 18)]
    articles = [(_article(client_id, d), None) for d in (11, 13, 15)]
    with _Patched(_client(user_id, client_id), scheduled=social, articles=articles):
        result = await _call(client_id, user_id)
    assert [r.scheduled_at.day for r in result.going_out_next] == [10, 11, 12, 13, 14]


async def test_an_article_of_a_client_without_campaigns_is_going_out_next():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    article = _article(client_id, 18)
    with _Patched(_client(user_id, client_id), count=0, articles=[(article, None)]):
        result = await _call(client_id, user_id)
    assert result.has_campaigns is False
    [row] = result.going_out_next
    assert (row.campaign, row.article.id, row.platforms) == (None, article.id, ["headless"])


async def test_no_scheduled_campaigns_skip_the_platform_queries():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    with _Patched(_client(user_id, client_id)) as mocks:
        await _call(client_id, user_id)
    mocks["get_connections_for_client"].assert_not_awaited()


async def test_the_runs_of_a_campaign_are_rows_of_their_own_built_once():
    from app.routers.campaigns import build_campaign_responses

    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    campaign = _scheduled(client_id, 18)
    evening = datetime(2026, 12, 18, 18, 0)
    runs = [(campaign, _job(campaign, ["linkedin"]), campaign.scheduled_at), (campaign, _job(campaign, ["x"]), evening)]
    article = _article(client_id, 18, campaign)
    with (
        _Patched(_client(user_id, client_id), articles=[(article, campaign)], connections=_connections("x", "linkedin")),
        patch(f"{ROUTER}.list_going_out_next", AsyncMock(return_value=runs)),
        patch(f"{ROUTER}.build_campaign_responses", wraps=build_campaign_responses) as build,
    ):
        result = await _call(client_id, user_id)
    assert [(r.campaign.id, r.scheduled_at, r.platforms, r.article is not None) for r in result.going_out_next] == [
        (campaign.id, campaign.scheduled_at, ["linkedin", "headless"], True),
        (campaign.id, evening, ["x"], False),
    ]
    assert [c.id for c in build.await_args.args[1]] == [campaign.id]


async def test_scheduled_jobs_load_in_one_query():
    campaigns = [_scheduled(uuid.uuid4(), d) for d in (18, 19, 20)]
    jobs = [_job(c, ["x"]) for c in campaigns]
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = jobs
    db.execute = AsyncMock(return_value=result)

    by_campaign = await waiting_runs_by_campaign(db, [c.id for c in campaigns])

    db.execute.assert_awaited_once()
    assert by_campaign == {c.id: [j] for c, j in zip(campaigns, jobs)}
    sql = _sql(db.execute.await_args.args[0])
    for campaign in campaigns:
        assert str(campaign.id) in sql
    assert "jobs.campaign_id IN (" in sql
    assert "jobs.job_type = 'scheduled_publish'" in sql
    assert "jobs.status = 'scheduled'" in sql


async def test_bulk_queries_skip_an_empty_id_list():
    db = AsyncMock()
    assert await waiting_runs_by_campaign(db, []) == {}
    db.execute.assert_not_awaited()


def test_articles_going_out_next_query():
    client_id = uuid.uuid4()
    sql = _sql(repo.articles_going_out_next_statement(client_id, datetime(2026, 12, 8, 12, 0)))
    assert f"articles.client_id = '{client_id}'" in sql
    assert "articles.status = 'hidden'" in sql
    assert "articles.scheduled_at > '2026-12-08 12:00:00'" in sql
    # An article written in Blog has no Campaign; a rejected Campaign's Blog will not go out, one in review is held.
    assert "campaigns.id IS NULL OR (campaigns.status NOT IN ('rejected', 'pending_approval'))" in sql
    assert "ORDER BY articles.scheduled_at ASC" in sql
    assert sql.rstrip().endswith("LIMIT 5")


async def test_a_campaign_in_both_sections_is_built_once():
    from app.routers.campaigns import build_campaign_responses

    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    both = _campaign(client_id, scheduled_at=datetime(2026, 12, 18, 9, 0))
    with _Patched(_client(user_id, client_id), review_total=1, review=[both], scheduled=[both]):
        with patch(f"{ROUTER}.build_campaign_responses", wraps=build_campaign_responses) as build:
            result = await _call(client_id, user_id)
    assert build.await_count == 1
    assert [c.id for c in build.await_args.args[1]] == [both.id]
    assert result.needs_review.items[0].id == both.id
    assert result.going_out_next[0].campaign.id == both.id


# ── Recent results ───────────────────────────────────────────────────────────

def test_recent_results_query_orders_newest_first_with_no_date_last():
    client_id = uuid.uuid4()
    sql = _sql(repo.recent_results_statement(client_id))
    assert "campaign_posts.status = 'published'" in sql
    assert "JOIN campaigns ON campaigns.id = campaign_posts.campaign_id" in sql
    assert "ORDER BY campaign_posts.published_at DESC NULLS LAST" in sql
    assert sql.rstrip().endswith("LIMIT 5")


def test_recent_results_scope_both_tables_to_the_client():
    client_id = uuid.uuid4()
    where = _sql(repo.recent_results_statement(client_id).whereclause)
    assert f"campaign_posts.client_id = '{client_id}'" in where
    assert f"campaigns.client_id = '{client_id}'" in where


async def test_recent_results_carry_the_link_only_when_there_is_one():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    campaign = _campaign(
        client_id,
        status="published",
        blog_html="<h1>Spring launch</h1>",
        x_post="Spring is here",
        origin={"type": "other"},
    )
    linkedin = _post(campaign)
    x_post = _post(campaign, platform="x", permalink=None, published_at=None)
    with _Patched(_client(user_id, client_id), posts=[(linkedin, campaign), (x_post, campaign)]):
        result = await _call(client_id, user_id)

    first, second = result.recent_results
    assert first.campaign_id == campaign.id
    assert first.platform == "linkedin" and first.post_format == "feed"
    assert first.permalink == "https://www.linkedin.com/feed/update/urn:li:share:1"
    assert first.published_at == datetime(2026, 12, 2, 9, 2)
    assert first.campaign.blog_html == "<h1>Spring launch</h1>"
    assert first.campaign.x_post == "Spring is here"
    assert first.campaign.origin is None
    assert second.platform == "x" and second.permalink is None and second.published_at is None


async def test_recent_results_keep_a_clip_origin_and_serialize_as_naive_times():
    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    campaign = _campaign(client_id, origin={"type": "clip", "title": "Keynote clip"})
    post = _post(campaign, post_format="reel", platform="instagram")
    with _Patched(_client(user_id, client_id), posts=[(post, campaign)]):
        result = await _call(client_id, user_id)
    body = result.model_dump(mode="json")
    item = body["recent_results"][0]
    assert item["campaign"]["origin"]["title"] == "Keynote clip"
    assert item["post_format"] == "reel"
    assert item["published_at"] == "2026-12-02T09:02:00"


class _OtherOrigin(BaseModel):
    type: str = "other"
    title: str = "Not a clip"


def test_a_non_clip_model_origin_is_not_shown():
    from app.schemas.campaign import CampaignOrigin
    from app.schemas.dashboard import DashboardCampaignTitle

    assert DashboardCampaignTitle(origin=_OtherOrigin()).origin is None
    assert DashboardCampaignTitle(origin={"type": "other"}).origin is None
    clip = DashboardCampaignTitle(origin=CampaignOrigin(type="clip", title="Keynote clip")).origin
    assert clip is not None and clip.title == "Keynote clip"
