"""Agents write, publish and schedule articles, and give each platform a time of its own (Story 36-7).

Through the real ``/mcp`` endpoint and the real routes, with the real sweep for what is due.
"""
import uuid
from datetime import timedelta

import pytest
import sqlalchemy as sa

from app.db.repositories.jobs import read_scheduled_platforms, waiting_runs
from app.db.repositories.models import Article, ArticleRevision, Campaign, Job, utcnow
from app.mcp.registry import TOOLS
from app.workers import publish_articles
from tests.mcp.conftest import writes
from tests.mcp.test_publishing import BLOG, scheduled_blog

NINE, SIX = "2030-01-15T09:00:00+01:00", "2030-01-15T18:00:00+01:00"
NINE_UTC, SIX_UTC = "2030-01-15T08:00:00Z", "2030-01-15T17:00:00Z"
TEXT = "<h2>Why we bake at four</h2><p>Bread needs time.</p>"


async def _article(world, client_id, **fields):
    return await world.add(Article(**{
        "client_id": client_id, "slug": "bread", "title": "Bread", "html": TEXT, "status": "hidden", "origin": "app", **fields,
    }))


def _in(days: float):
    return (utcnow() + timedelta(days=days)).replace(microsecond=0)


def _said(when) -> str:
    return f"{when:%Y-%m-%d %H:%M} UTC"


@pytest.fixture
def sweep(world, monkeypatch):
    """The real sweep of due articles, on these Clients only, at a time the test chooses."""
    due = publish_articles.due_articles_statement
    monkeypatch.setattr(publish_articles, "async_session_factory", world.sessions)
    monkeypatch.setattr(publish_articles, "_failed", {})

    async def _run(client_id, at=None):
        monkeypatch.setattr(publish_articles, "utcnow", lambda: at or utcnow())
        monkeypatch.setattr(
            publish_articles, "due_articles_statement", lambda *args: due(*args).where(Article.client_id == client_id),
        )
        return await publish_articles.publish_due_articles()

    return _run


# ── Create ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("level", ["draft", "full"])
async def test_an_agent_writes_a_hidden_article(world, setup, level):
    _, client_id, draft, full = setup
    data = (await world.call(
        "create_article", draft if level == "draft" else full, client_id=client_id, title="Why we bake at four",
        html=TEXT + "<script>alert(1)</script>",
    )).data
    row = await world.load(Article, data["article_id"])
    assert (row.client_id, row.title, row.html, row.status) == (client_id, "Why we bake at four", TEXT, "hidden")
    assert (row.campaign_id, row.scheduled_at, row.first_published_at, row.origin) == (None, None, None, "app")
    assert (data["status"], data["slug"]) == ("hidden", "why-we-bake-at-four") and "hidden" in data["next"]
    # A Draft only agent hears that the person goes on, not of tools that would refuse it.
    if level == "full":
        assert "schedule_article or publish_article" in data["next"] and "agree" in data["next"]
    else:
        assert "The person" in data["next"] and "_article" not in data["next"]
    assert writes(world) == [("POST", "/articles")]


@pytest.mark.parametrize("wrong", [{"title": " "}, {"title": ""}, {"html": ""}, {"html": None}, {"language": "fr"}])
async def test_an_article_needs_a_title_and_text(world, setup, wrong):
    """An argument the route cannot store is refused, never dropped without a word."""
    _, client_id, _, full = setup
    reply = await world.call("create_article", full, **{"client_id": client_id, "title": "Bread", "html": TEXT, **wrong})
    assert reply.error["code"] == "INVALID_INPUT"
    async with world.sessions() as s:
        assert (await s.execute(sa.select(Article).where(Article.client_id == client_id))).first() is None


# ── Schedule, move, cancel ───────────────────────────────────────────────────


async def test_an_article_is_scheduled_moved_and_canceled(world, setup):
    _, client_id, _, full = setup
    article = await _article(world, client_id)
    data = (await world.call("schedule_article", full, article_id=article.id, scheduled_at=NINE)).data
    assert (data["article_id"], data["status"], data["scheduled_at"]) == (str(article.id), "hidden", NINE_UTC)
    assert "2030-01-15 08:00 UTC" in data["next"] and "cancel_article_schedule" in data["next"]
    # Again, with the same result. Then to another time.
    assert (await world.call("schedule_article", full, article_id=article.id, scheduled_at=NINE)).data == data
    moved = (await world.call("schedule_article", full, article_id=article.id, scheduled_at=SIX)).data
    assert moved["scheduled_at"] == SIX_UTC
    read = (await world.call("get_article", full, article_id=article.id)).data
    assert read["scheduled_at"] == SIX_UTC
    assert "goes live at scheduled_at" in read["next"] and "cancel_article_schedule" in read["next"]

    data = (await world.call("cancel_article_schedule", full, article_id=article.id)).data
    assert "scheduled_at" not in data and data["status"] == "hidden" and "does not go live" in data["next"]
    row = await world.load(Article, article.id)
    assert (row.status, row.scheduled_at, row.unscheduled_reason) == ("hidden", None, "by_hand")
    assert (await world.call("get_article", full, article_id=article.id)).data["unscheduled_reason"] == "by_hand"

    reply = await world.call("cancel_article_schedule", full, article_id=article.id)
    assert reply.error["code"] == "NOT_SCHEDULED" and "no scheduled time" in reply.error["message"]
    assert "Nothing was changed" in reply.error["message"] and writes(world) == []


@pytest.mark.parametrize("fields, scheduled_at, code", [
    ({}, "2020-01-15T09:00:00Z", "SCHEDULED_TIME_IN_PAST"),
    ({}, "2030-01-15T09:00:00", "INVALID_INPUT"),
    ({"html": "<p> </p>"}, NINE, "NO_CONTENT"),
    ({"status": "published"}, NINE, "ALREADY_PUBLISHED"),
])
async def test_a_time_that_cannot_be_is_refused_with_the_reason(world, setup, fields, scheduled_at, code):
    user_id, client_id, _, full = setup
    article = await _article(world, client_id, **fields)
    reply = await world.call("schedule_article", full, article_id=article.id, scheduled_at=scheduled_at)
    assert reply.error["code"] == code
    if code == "INVALID_INPUT":
        assert "timezone" in reply.error["message"] and world.inner == []
    else:
        assert (await world.rest_error(user_id)).items() <= reply.error.items()
    assert (await world.load(Article, article.id)).scheduled_at is None


async def test_a_live_article_has_no_time_to_cancel(world, setup):
    _, client_id, _, full = setup
    article = await _article(world, client_id, status="published")
    reply = await world.call("cancel_article_schedule", full, article_id=article.id)
    assert reply.error["code"] == "ALREADY_PUBLISHED" and "update_article" in reply.payload["next"]
    assert (await world.load(Article, article.id)).status == "published"


# ── Publish ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("waits", [False, True])
async def test_an_article_is_published_once(world, setup, waits):
    _, client_id, _, full = setup
    when = _in(2) if waits else None
    article = await _article(world, client_id, scheduled_at=when)
    data = (await world.call("publish_article", full, article_id=article.id)).data
    assert (data["article_id"], data["status"], data["slug"]) == (str(article.id), "published", "bread")
    assert "It is live" in data["next"] and "bread" in data["next"]
    assert ("time" in data["next"] and _said(when) in data["next"]) if waits else "UTC" not in data["next"]
    first = await world.load(Article, article.id)
    assert (first.status, first.scheduled_at) == ("published", None) and first.first_published_at

    reply = await world.call("publish_article", full, article_id=article.id)
    assert reply.error["code"] == "ALREADY_PUBLISHED" and "Nothing was changed" in reply.error["message"]
    again = await world.load(Article, article.id)
    assert writes(world) == [] and (again.published_at, again.updated_at) == (first.published_at, first.updated_at)


async def test_an_empty_article_is_not_published(world, setup):
    _, client_id, _, full = setup
    article = await _article(world, client_id, html="")
    assert (await world.call("publish_article", full, article_id=article.id)).error["code"] == "NO_CONTENT"
    assert (await world.load(Article, article.id)).status == "hidden"


# ── Who may ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("tool, arguments", [
    ("schedule_article", {"scheduled_at": NINE}), ("publish_article", {}), ("cancel_article_schedule", {}),
])
async def test_draft_only_cannot_put_an_article_live(world, setup, tool, arguments):
    _, client_id, draft, _ = setup
    article = await _article(world, client_id, scheduled_at=_in(2))
    reply = await world.call(tool, draft, article_id=article.id, **arguments)
    assert reply.error["code"] == "FULL_ACCESS_REQUIRED" and world.inner == []
    row = await world.load(Article, article.id)
    assert row.status == "hidden" and row.scheduled_at == article.scheduled_at


async def test_another_persons_client_and_article_do_not_exist(world, setup):
    user_id, _, _, full = setup
    theirs = await world.client(await world.user(), "x")
    article = await _article(world, theirs, title="Private", scheduled_at=_in(2))
    for tool, arguments in (
        ("create_article", {"client_id": theirs, "title": "Mine", "html": TEXT}),
        ("schedule_article", {"article_id": article.id, "scheduled_at": NINE}),
        ("publish_article", {"article_id": article.id}),
        ("cancel_article_schedule", {"article_id": article.id}),
    ):
        reply = await world.call(tool, full, **arguments)
        assert reply.error["code"].endswith("NOT_FOUND") and "Private" not in reply.http.text, tool
        assert (await world.rest_error(user_id)).items() <= reply.error.items(), tool
    row = await world.load(Article, article.id)
    assert (row.status, row.scheduled_at) == ("hidden", article.scheduled_at)


def test_no_tool_deletes_an_article():
    routes = {(route.method, route.path) for spec in TOOLS.values() for route in spec.routes}
    assert {path for method, path in routes if method == "DELETE" and path.startswith("/articles")} == {
        "/articles/{article_id}/schedule",
    }


# ── The article of a Campaign ────────────────────────────────────────────────


async def test_the_posts_go_their_own_way_while_the_blog_waits(world, setup):
    """Scheduling, moving and canceling the posts, with the blog's own time named each time."""
    _, client_id, _, full = setup
    when = _in(2)
    campaign_id = await scheduled_blog(world, client_id, when)
    read = (await world.call("get_campaign", full, campaign_id=campaign_id)).data
    assert _said(when) in read["next"] and "schedule_campaign" in read["next"] and "schedule_article" in read["next"]
    for at, stored in ((NINE, NINE_UTC), (SIX, SIX_UTC)):
        data = (await world.call("schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=at)).data
        assert (data["scheduled_at"], data["platforms"]) == (stored, ["x"])
        assert data["article_scheduled_at"] == when.isoformat() + "Z"
        assert _said(when) in data["next"] and read["article_id"] in data["next"] and "schedule_article" in data["next"]
        assert (await world.load(Article, read["article_id"])).scheduled_at == when
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id, include_blog=True)).data
    assert _said(when) in data["next"] and "schedule_article" in data["next"] and read["article_id"] == data["article_id"]
    assert (await world.load(Article, read["article_id"])).scheduled_at is None


async def test_canceling_a_blog_that_waits_alone_holds_it_back(world, setup):
    _, client_id, _, full = setup
    when = _in(2)
    campaign_id = await scheduled_blog(world, client_id, when)
    article_id = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["article_id"]
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id)).data
    assert data["status"] == "approved" and _said(when) in data["next"]
    assert "stays hidden until" in data["next"] and "schedule_article or publish_article" in data["next"]
    row = await world.load(Article, article_id)
    assert (row.status, row.scheduled_at, row.unscheduled_reason) == ("hidden", None, "by_hand")


async def test_the_posts_are_published_now_and_the_blog_keeps_its_time(world, setup, workers):
    _, client_id, _, full = setup
    when = _in(2)
    campaign_id = await scheduled_blog(world, client_id, when)
    data = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])).data
    assert data["job_id"] and data["article_scheduled_at"] == when.isoformat() + "Z" and _said(when) in data["next"]
    workers.publish.assert_awaited_once()


async def test_the_blog_alone_goes_live_before_its_time(world, setup):
    """With the approved text of the Campaign, which the waiting article does not have yet."""
    _, client_id, _, full = setup
    when = _in(2)
    campaign_id = await scheduled_blog(world, client_id, when)
    article_id = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["article_id"]
    await world.add(ArticleRevision(article_id=uuid.UUID(article_id), revision_number=1, title="Old", html="<p>Old</p>", source="initial"))
    data = (await world.call("publish_blog", full, campaign_id=campaign_id, destination="hosted_blog")).data
    assert (data["article_id"], data["status"]) == (article_id, "published") and _said(when) in data["next"]
    row = await world.load(Article, article_id)
    assert (row.status, row.scheduled_at) == ("published", None) and "We open in Lyon" in row.html


async def test_the_blog_goes_live_now_while_the_posts_wait(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, **BLOG)
    await world.call("schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=NINE)
    # A pull request or a commit could come twice, so that one still waits.
    reply = await world.call("publish_blog", full, campaign_id=campaign_id, destination="github_commit")
    assert reply.error["code"] == "ALREADY_SCHEDULED" and writes(world) == []
    data = (await world.call("publish_blog", full, campaign_id=campaign_id, destination="hosted_blog")).data
    assert (data["status"], data["campaign_status"]) == ("published", "approved")
    assert "Its posts still go out at their time" in data["next"] and "can follow" not in data["next"]
    assert (await world.call("get_campaign", full, campaign_id=campaign_id)).data["scheduled_at"] == NINE_UTC


async def test_the_article_of_a_campaign_waits_for_its_review(world, setup, sweep):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, **{**BLOG, "status": "pending_approval"})
    article = await _article(world, client_id, campaign_id=campaign_id, origin="campaign")
    data = (await world.call("schedule_article", full, article_id=article.id, scheduled_at=NINE)).data
    assert data["campaign_status"] == "pending_approval" and "approve_campaign" in data["next"]
    read = (await world.call("get_article", full, article_id=article.id)).data
    assert "approve_campaign" in read["next"]
    assert await sweep(client_id, utcnow() + timedelta(days=3650)) == 0
    reply = await world.call("publish_article", full, article_id=article.id)
    assert reply.error["code"] == "CAMPAIGN_NEEDS_REVIEW" and "approve_campaign" in reply.payload["next"]


async def test_canceling_the_article_of_a_campaign_keeps_it_from_its_posts(world, setup):
    _, client_id, _, full = setup
    campaign_id = await scheduled_blog(world, client_id, _in(2))
    article_id = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["article_id"]
    data = (await world.call("cancel_article_schedule", full, article_id=article_id)).data
    assert "not with the posts of its Campaign either" in data["next"]
    data = (await world.call("schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=NINE)).data
    assert data["with_blog"] is False and "does not go live with these posts" in data["next"]


async def test_an_approval_tells_the_blogs_time_from_that_of_the_posts(world, setup):
    _, client_id, _, full = setup
    when = _in(2)
    campaign_id = await scheduled_blog(world, client_id, when)
    async with world.sessions() as s:
        (await s.get(Campaign, campaign_id)).status = "pending_approval"
        await s.commit()
    data = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data
    assert "scheduled_at" not in data and data["article_scheduled_at"] == when.isoformat() + "Z"
    assert _said(when) in data["next"] and "schedule_campaign" in data["next"]


async def test_a_blog_without_an_article_says_how_it_gets_one(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, **BLOG)
    step = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["next"]
    assert "no Article yet" in step and "publish_blog" in step and "with_blog" in step
    plain = await world.campaign(client_id, status="approved")
    assert "Article" not in (await world.call("get_campaign", full, campaign_id=plain)).data["next"]


# ── A time for each platform ─────────────────────────────────────────────────


async def _waiting(world, campaign_id):
    async with world.sessions() as s:
        return [(job.scheduled_at.isoformat() + "Z", read_scheduled_platforms(job)) for job in await waiting_runs(s, campaign_id)]


async def test_each_platform_at_its_own_time(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="approved")
    runs = [{"scheduled_at": SIX, "platforms": ["x"]}, {"scheduled_at": NINE, "platforms": ["linkedin"]}]
    data = (await world.call("schedule_campaign", full, campaign_id=campaign_id, runs=runs)).data
    wanted = [(NINE_UTC, ["linkedin"]), (SIX_UTC, ["x"])]
    assert [(run["scheduled_at"], run["platforms"]) for run in data["runs"]] == wanted
    assert await _waiting(world, campaign_id) == wanted
    assert data["scheduled_at"] == NINE_UTC and set(data["platforms"]) == {"x", "linkedin"}
    assert [call[0] for call in writes(world)] == ["POST"]

    # The full list again, one of them at a new time.
    later = "2030-01-16T08:00:00Z"
    runs[0]["scheduled_at"] = later
    data = (await world.call("schedule_campaign", full, campaign_id=campaign_id, runs=runs)).data
    assert await _waiting(world, campaign_id) == [(NINE_UTC, ["linkedin"]), (later, ["x"])]
    assert "no_longer_scheduled" not in data and [call[0] for call in writes(world)] == ["PUT"]


@pytest.mark.parametrize("arguments, code, words", [
    ({"runs": [{"scheduled_at": NINE, "platforms": ["x"]}, {"scheduled_at": SIX, "platforms": ["x"]}]},
     "PLATFORM_SCHEDULED_TWICE", "more than one time"),
    ({"runs": [{"scheduled_at": NINE, "platforms": ["x"]}, {"scheduled_at": SIX, "platforms": ["threads"]}]},
     "PLATFORM_NOT_CONNECTED", "threads"),
    ({"runs": [{"scheduled_at": NINE, "platforms": ["x"]}, {"scheduled_at": SIX, "platforms": ["linkedin"]}]},
     "PLATFORM_NOT_INCLUDED", "linkedin"),
    ({"runs": [{"scheduled_at": NINE, "platforms": []}]}, "INVALID_INPUT", "platforms"),
    ({"runs": [{"scheduled_at": "2030-01-15T09:00:00", "platforms": ["x"]}]}, "INVALID_INPUT", "timezone"),
    ({"runs": [{"scheduled_at": "2020-01-15T09:00:00Z", "platforms": ["x"]}]}, "SCHEDULED_TIME_IN_PAST", "future"),
    ({"runs": []}, "INVALID_INPUT", "runs"),
    ({"runs": [{"scheduled_at": NINE, "platforms": ["x"]}], "scheduled_at": NINE}, "INVALID_INPUT", "not both"),
    ({"runs": [{"scheduled_at": NINE, "platforms": ["x"]}], "platforms": ["x"]}, "INVALID_INPUT", "not both"),
    ({"platforms": ["x"]}, "INVALID_INPUT", "scheduled_at"),
])
async def test_times_that_cannot_be_save_nothing(world, setup, arguments, code, words):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="approved", excluded_platforms=["linkedin"])
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, **arguments)
    assert reply.error["code"] == code and words in reply.error["message"]
    assert await _waiting(world, campaign_id) == []


async def test_the_blog_goes_with_the_first_post_unless_told_otherwise(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, **BLOG)
    arguments = {"campaign_id": campaign_id, "platforms": ["x"], "scheduled_at": NINE}

    async def _sent(**more):
        data = (await world.call("schedule_campaign", full, **{**arguments, **more})).data
        return data, world.sent[3]

    data, body = await _sent()
    assert "with_blog" not in body and data["with_blog"] is True and "goes live with the first post" in data["next"]
    data, body = await _sent(with_blog=False)
    assert body["with_blog"] is False and data["with_blog"] is False
    assert "does not go live with these posts" in data["next"] and "publish_blog" in data["next"]
    # Left out, the choice stays.
    data, body = await _sent(scheduled_at=SIX)
    assert "with_blog" not in body and data["with_blog"] is False
    data, _ = await _sent(with_blog=True)
    assert data["with_blog"] is True
    # Without a blog there is nothing to say about one.
    plain = await world.campaign(client_id, status="approved")
    data, _ = await _sent(campaign_id=plain)
    assert "blog" not in data["next"]


# ── From an idea to the live page ────────────────────────────────────────────


async def test_an_article_from_an_agent_goes_live_by_itself_once(world, setup, sweep):
    """Written, scheduled, shown in Blog and on the Calendar, and published by the worker at its time."""
    user_id, client_id, _, full = setup
    made = (await world.call("create_article", full, client_id=client_id, title="Bread", html=TEXT)).data
    article_id = made["article_id"]
    when = _in(1)
    await world.call("schedule_article", full, article_id=article_id, scheduled_at=when.isoformat() + "+00:00")
    [row] = (await world.call("get_client", full, client_id=client_id)).data["going_out_next"]
    assert (row["article_id"], row["scheduled_at"]) == (article_id, when.isoformat() + "Z")
    if world.is_postgres:  # the list is written for Postgres
        around = {"client_id": str(client_id), "from": f"{when - timedelta(hours=1)}Z", "to": f"{when + timedelta(hours=1)}Z"}
        calendar = await world.http.get("/api/v1/articles", params=around, headers=await world.session(user_id))
        assert [a["id"] for a in calendar.json()["items"]] == [article_id]
        [listed] = (await world.call("list_articles", full, client_id=client_id)).data["articles"]
        assert (listed["id"], listed["status"], listed["scheduled_at"]) == (article_id, "hidden", when.isoformat() + "Z")

    assert await sweep(client_id) == 0  # not yet
    after = when + timedelta(minutes=1)
    assert [await sweep(client_id, after), await sweep(client_id, after)] == [1, 0]
    live = (await world.call("get_article", full, article_id=article_id)).data
    assert live["status"] == "published" and "scheduled_at" not in live
    reply = await world.call("schedule_article", full, article_id=article_id, scheduled_at=NINE)
    assert reply.error["code"] == "ALREADY_PUBLISHED"
    assert (await world.load(Article, article_id)).status == "published"


async def test_two_times_from_an_agent_are_two_waiting_runs(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id)
    await world.call("approve_campaign", full, campaign_id=campaign_id)
    await world.call("schedule_campaign", full, campaign_id=campaign_id, runs=[
        {"scheduled_at": NINE, "platforms": ["linkedin"]}, {"scheduled_at": SIX, "platforms": ["x"]},
    ])
    async with world.sessions() as s:
        jobs = (await s.execute(sa.select(Job).where(Job.campaign_id == campaign_id))).scalars().all()
    assert sorted((job.job_type, job.status, job.scheduled_at.hour) for job in jobs) == [
        ("scheduled_publish", "scheduled", 8), ("scheduled_publish", "scheduled", 17),
    ]
    read = (await world.call("get_campaign", full, campaign_id=campaign_id)).data
    assert [run["platforms"] for run in read["schedule_runs"]] == [["linkedin"], ["x"]]
