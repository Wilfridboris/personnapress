"""What agents are told, and what happens then: the approved text, the hosted blog and every waiting time (Story 36-7).

Each answer is checked against the rows it is about, on the real routes with the real end of a publish.
"""
import json
import uuid
from datetime import timedelta

import pytest
import sqlalchemy as sa

from app.db.repositories.jobs import read_scheduled_platforms, set_scheduled_platforms, waiting_runs
from app.db.repositories.models import Article, ArticleRevision, Campaign, Job, utcnow
from app.workers import publish as publish_worker
from app.workers import publish_articles
from tests.mcp.conftest import writes
from tests.mcp.test_publishing import BLOG

NINE, SIX = "2030-01-15T09:00:00+01:00", "2030-01-15T18:00:00+01:00"
NINE_UTC, SIX_UTC = "2030-01-15T08:00:00Z", "2030-01-15T17:00:00Z"
DOWN = "x returned 500: down"
NEW = "<h1>Third bakery</h1><p>We open in Nantes.</p>"


def _in(days: float):
    return (utcnow() + timedelta(days=days)).replace(microsecond=0)


def _said(when) -> str:
    return f"{when:%Y-%m-%d %H:%M} UTC"


#: A Campaign's hidden Article in each of its states.
_ARTICLES = {
    "own_time": lambda: {"scheduled_at": _in(2)},
    "own_time_passed": lambda: {"scheduled_at": _in(-1)},
    "live": lambda: {"status": "published", "first_published_at": utcnow()},
    "was_live": lambda: {"first_published_at": utcnow()},
    "by_hand": lambda: {"unscheduled_reason": "by_hand"},
    "time_passed": lambda: {"unscheduled_reason": "time_passed"},
    "hidden": lambda: {},
}


async def _campaign(world, client_id, *waits, status="approved", done=None, article=None, blog=True, with_blog=True, **fields):
    """``waits``: (days from now, platforms). ``done``: what a run that is over came to. ``article``: see ``_ARTICLES``."""
    now = utcnow().replace(microsecond=0)
    fields = {**(BLOG if blog else {}), "status": status, **fields}
    if waits:
        fields["scheduled_at"] = min(now + timedelta(days=days) for days, _ in waits)
    campaign_id = await world.campaign(client_id, **fields)
    for days, platforms in waits:
        job = Job(
            campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish", status="scheduled",
            scheduled_at=now + timedelta(days=days),
        )
        if platforms is not None:
            set_scheduled_platforms(job, platforms)
        job.result = {**(job.result or {}), "schedule_id": "one", **({} if with_blog else {"with_blog": False})}
        await world.add(job)
    if done:
        await world.add(Job(
            campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish",
            status="complete" if set(done.values()) == {"success"} else "failed", error_details=json.dumps(done),
            completed_at=now, result={"schedule_id": "one", "scheduled_platforms": list(done)},
        ))
    if article:
        await world.add(Article(**{
            "client_id": client_id, "campaign_id": campaign_id, "slug": f"a{uuid.uuid4().hex[:6]}", "title": "Second bakery",
            "html": BLOG["blog_html"], "status": "hidden", "origin": "campaign", **_ARTICLES[article](),
        }))
    return campaign_id


async def _article_of(world, campaign_id):
    async with world.sessions() as s:
        return (await s.execute(sa.select(Article).where(Article.campaign_id == campaign_id))).scalar_one_or_none()


async def _status_of_blog(world, campaign_id):
    article = await _article_of(world, campaign_id)
    return article.status if article is not None else None


async def _ends(world, campaign_id, job_id, **results):
    async with world.sessions() as s:
        await publish_worker.finalize_publish_results(s, uuid.UUID(str(job_id)), uuid.UUID(str(campaign_id)), results)


async def _waiting(world, campaign_id):
    async with world.sessions() as s:
        return [(job.scheduled_at.isoformat() + "Z", read_scheduled_platforms(job)) for job in await waiting_runs(s, campaign_id)]


@pytest.fixture
def sweep(world, monkeypatch):
    """The real sweep of due articles, on this Client only, at a time the test chooses."""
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


# ── The approved text is what goes live ──────────────────────────────────────


async def _stale(world, client_id, **fields):
    """An Article with the text from before the last edit of its Campaign, as the release before left it."""
    campaign_id = await _campaign(world, client_id, article="hidden", **fields)
    article = await _article_of(world, campaign_id)
    await world.add(ArticleRevision(
        article_id=article.id, revision_number=1, title=article.title, html=article.html, source="initial",
    ))
    return campaign_id, article.id


@pytest.mark.parametrize("tool", ["publish_article", "schedule_article"])
@pytest.mark.parametrize("edited", [False, True])
async def test_what_goes_live_is_the_approved_text_that_get_article_shows(world, setup, sweep, tool, edited):
    _, client_id, _, full = setup
    campaign_id, article_id = await _stale(world, client_id)
    if edited:  # and approved again, by the agent
        await world.call("update_campaign_text", full, campaign_id=campaign_id, blog_html=NEW)
        await world.call("approve_campaign", full, campaign_id=campaign_id)
        shown = (await world.call("get_article", full, article_id=article_id)).data["html"]
        assert "Nantes" in shown
    else:  # approved by the release before, which left the Article as it was
        async with world.sessions() as s:
            (await s.get(Campaign, campaign_id)).blog_html = NEW
            await s.commit()
    more = {"scheduled_at": NINE} if tool == "schedule_article" else {}
    data = (await world.call(tool, full, article_id=article_id, **more)).data
    assert ("approved text of its Campaign" in data["next"]) != edited
    approved = (await world.load(Campaign, campaign_id)).blog_html
    if tool == "schedule_article":
        assert (await world.call("get_article", full, article_id=article_id)).data["html"] == approved
        assert await sweep(client_id, utcnow() + timedelta(days=3650)) == 1
    read = (await world.call("get_article", full, article_id=article_id)).data
    row = await world.load(Article, article_id)
    assert row.status == read["status"] == "published" and row.html == read["html"] == approved and "Nantes" in approved


@pytest.mark.parametrize("tool, more", [
    ("publish_article", {}), ("schedule_article", {"scheduled_at": NINE}), ("update_article", {"status": "published"}),
])
async def test_a_blog_that_was_taken_out_of_its_campaign_does_not_go_live(world, setup, tool, more):
    user_id, client_id, _, full = setup
    _, article_id = await _stale(world, client_id, blog_html=None)
    reply = await world.call(tool, full, article_id=article_id, **more)
    assert reply.error["code"] == "NO_CONTENT" and "taken out of its Campaign" in reply.error["message"]
    assert "update_article" in reply.payload["next"] and (await world.rest_error(user_id))["code"] == "NO_CONTENT"
    row = await world.load(Article, article_id)
    assert (row.status, row.scheduled_at) == ("hidden", None)
    # What the next step says works.
    await world.call("update_article", full, article_id=article_id, html="<p>My own words.</p>")
    assert (await world.call(tool, full, article_id=article_id, **more)).data["next"]


# ── publish_campaign and the hosted blog ─────────────────────────────────────


@pytest.mark.parametrize("with_blog", [True, False, None])
@pytest.mark.parametrize("before", [None, "schedule"])
async def test_publishing_says_what_the_blog_does_and_that_is_true(world, setup, with_blog, before):
    """Also when an earlier schedule left the blog out: that choice was for that schedule."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id)
    if before:
        await world.call(
            "schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=NINE, with_blog=False)
        await world.call("cancel_schedule", full, campaign_id=campaign_id)
    more = {} if with_blog is None else {"with_blog": with_blog}
    data = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"], **more)).data
    assert world.sent[3] == {"platforms": ["x"], **more}
    goes = with_blog is not False
    assert data["with_blog"] is goes
    assert ("goes live on the hosted blog" in data["next"]) == goes
    assert ("does not go live with these posts" in data["next"]) != goes
    await _ends(world, campaign_id, data["job_id"], x="success")
    assert await _status_of_blog(world, campaign_id) == ("published" if goes else "hidden")
    if not goes:  # and what it says next works
        assert "get_campaign" in data["next"] and "publish_article" in data["next"]
        article_id = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["article_id"]
        await world.call("publish_article", full, article_id=article_id)
        assert await _status_of_blog(world, campaign_id) == "published"


async def test_a_blog_waits_for_a_post_that_failed(world, setup, workers):
    """As the answer of publish_campaign says."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id)
    data = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x", "linkedin"])).data
    assert "If one fails, the blog waits until that post is out" in data["next"]
    await _ends(world, campaign_id, data["job_id"], x=DOWN, linkedin="success")
    assert await _status_of_blog(world, campaign_id) is None
    again = (await world.call("retry_publish", full, campaign_id=campaign_id, platform="x")).data
    await _ends(world, campaign_id, again["job_id"], x="success", linkedin="success")
    assert await _status_of_blog(world, campaign_id) == "published"


@pytest.mark.parametrize("article, words, after", [
    ("live", "live already", "published"),
    ("own_time", "has a time of its own", "hidden"),
    ("by_hand", "unscheduled or hidden on its own", "hidden"),
    ("time_passed", "time passed while the Campaign waited for review", "hidden"),
    ("was_live", "was live before", "hidden"),
    ("hidden", "goes live on the hosted blog", "published"),
])
@pytest.mark.parametrize("tool", ["publish_campaign", "schedule_campaign"])
async def test_the_blog_in_each_of_its_states(world, setup, tool, article, words, after):
    """with_blog true changes nothing for a blog that has its own way: the answer says so, with the reason."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, article=article)
    more = {"scheduled_at": NINE} if tool == "schedule_campaign" else {}
    data = (await world.call(tool, full, campaign_id=campaign_id, platforms=["x"], with_blog=True, **more)).data
    if article == "hidden" and more:
        words = "goes live with the first post"
    assert words in data["next"]
    goes = article == "hidden"
    assert data["with_blog"] is goes
    if not goes and article != "live":
        assert "schedule_article" in data["next"] and str((await _article_of(world, campaign_id)).id) in data["next"]
    await _ends(world, campaign_id, data["job_id"], x="success")
    assert await _status_of_blog(world, campaign_id) == after


async def test_a_campaign_without_a_blog_says_nothing_of_one(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, blog=False)
    data = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])).data
    assert "blog" not in data["next"] and "with_blog" not in data


@pytest.mark.parametrize("destination", ["github_commit", "github_pull_request"])
async def test_a_github_publish_says_what_the_hosted_blog_does(world, setup, workers, monkeypatch, destination):
    from tests.mcp.real_app import router

    user_id, _, _, full = setup
    client_id = await world.client(user_id, "x", "github_pages")
    ready = json.dumps({"repo_full_name": "acme/site", "detected_framework": "astro"})
    monkeypatch.setattr(router("publishing"), "decrypt_credential", lambda _stored: ready)
    campaign_id = await _campaign(world, client_id)
    said = (await world.call("publish_blog", full, campaign_id=campaign_id, destination=destination)).data["next"]
    # A commit puts the blog on the hosted blog as well (publish_github_job); a pull request leaves it alone.
    assert ("goes live on the hosted blog too" in said) == (destination == "github_commit")
    assert ("is not on the hosted blog with this" in said) == (destination == "github_pull_request")


# ── No waiting time is lost without a word ───────────────────────────────────


async def test_one_time_for_all_needs_the_names_when_several_times_wait(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), (4, ["linkedin"]), blog=False)
    before = await _waiting(world, campaign_id)
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, scheduled_at=NINE)
    assert reply.error["code"] == "SEVERAL_TIMES" and reply.error["detail"]["schedule_runs"]
    assert f"x at {_said(_in(3))}"[:12] in reply.error["message"] and "linkedin at " in reply.error["message"]
    assert "name every platform" in reply.payload["next"] and "runs" in reply.payload["next"]
    assert writes(world) == [] and await _waiting(world, campaign_id) == before
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, scheduled_at=NINE, platforms=["linkedin", "x"])).data
    assert sorted(data["platforms"]) == ["linkedin", "x"] and "no_longer_scheduled" not in data
    [(at, names)] = await _waiting(world, campaign_id)
    assert at == NINE_UTC and sorted(names) == ["linkedin", "x"]


@pytest.mark.parametrize("as_runs", [False, True])
@pytest.mark.parametrize("waits", [
    [(3, ["x"]), (4, ["linkedin"])], [(3, ["x", "linkedin"])], [(3, [])], [(3, None)], [(3, ["x"]), (4, [])],
])
async def test_a_waiting_platform_is_named_or_left_out_on_purpose(world, setup, as_runs, waits):
    """With one time as with several. A run for every connected platform waits for each of them."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, *waits, blog=False)
    before = await _waiting(world, campaign_id)
    one = {"scheduled_at": NINE, "platforms": ["x"]}
    arguments = {"campaign_id": campaign_id, **({"runs": [one]} if as_runs else one)}
    reply = await world.call("schedule_campaign", full, **arguments)
    assert reply.error["code"] == "PLATFORMS_LEFT_OUT" and reply.error["detail"]["platforms"] == ["linkedin"]
    assert "linkedin" in reply.error["message"] and "Nothing was changed" in reply.error["message"]
    assert "leave_out" in reply.payload["next"] and "set_platform_inclusion" not in reply.payload["next"]
    assert writes(world) == [] and await _waiting(world, campaign_id) == before

    data = (await world.call("schedule_campaign", full, **arguments, leave_out=["linkedin"])).data
    assert await _waiting(world, campaign_id) == [(NINE_UTC, ["x"])]
    assert (data["platforms"], data["no_longer_scheduled"]) == (["x"], ["linkedin"])
    assert "No longer scheduled: linkedin" in data["next"]
    # It is not a review: the Campaign keeps its approval.
    assert (await world.load(Campaign, campaign_id)).status == "approved"


async def test_a_platform_can_be_left_out_while_the_others_keep_their_names(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x", "linkedin"]), blog=False)
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, scheduled_at=NINE, leave_out=["linkedin"])).data
    assert (data["platforms"], data["no_longer_scheduled"]) == (["x"], ["linkedin"])
    assert await _waiting(world, campaign_id) == [(NINE_UTC, ["x"])]


@pytest.mark.parametrize("waits, arguments, code, words", [
    ([(3, ["x"])], {"platforms": ["x"], "leave_out": ["linkedin"]}, "NOT_SCHEDULED", "linkedin"),
    ([], {"platforms": ["x"], "leave_out": ["linkedin"]}, "NOT_SCHEDULED", "linkedin"),
    ([(3, ["x", "linkedin"])], {"platforms": ["x", "linkedin"], "leave_out": ["linkedin"]}, "INVALID_INPUT", "linkedin"),
    ([(3, ["x"])], {"leave_out": ["x"]}, "INVALID_INPUT", "no post would be left"),
])
async def test_a_name_in_leave_out_must_wait_and_not_be_named(world, setup, waits, arguments, code, words):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, *waits, blog=False)
    before = await _waiting(world, campaign_id)
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, scheduled_at=NINE, **arguments)
    assert reply.error["code"] == code and words in reply.error["message"]
    assert writes(world) == [] and await _waiting(world, campaign_id) == before
    if "platforms" not in arguments:
        assert "cancel_schedule" in reply.payload["next"]


async def test_one_platform_can_take_the_place_of_another(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), blog=False)
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, scheduled_at=NINE, platforms=["linkedin"], leave_out=["x"])).data
    assert (data["platforms"], data["no_longer_scheduled"]) == (["linkedin"], ["x"])
    assert await _waiting(world, campaign_id) == [(NINE_UTC, ["linkedin"])]


@pytest.mark.parametrize("name", ["wordpress", "wordpress-com"])
async def test_a_post_for_wordpress_still_counts_after_a_switch_to_wordpress_com(world, setup, name):
    user_id, _, _, full = setup
    client_id = await world.client(user_id, "x", "wordpress-com")
    campaign_id = await _campaign(world, client_id, (3, ["x"]), (4, ["wordpress"]))
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, runs=[{"scheduled_at": NINE, "platforms": ["x"]}])
    assert reply.error["code"] == "PLATFORMS_LEFT_OUT" and reply.error["detail"]["platforms"] == ["wordpress-com"]
    both = [{"scheduled_at": NINE, "platforms": ["x"]}, {"scheduled_at": SIX, "platforms": [name]}]
    data = (await world.call("schedule_campaign", full, campaign_id=campaign_id, runs=both)).data
    assert "no_longer_scheduled" not in data and "No longer scheduled" not in data["next"]
    assert await _waiting(world, campaign_id) == [(NINE_UTC, ["x"]), (SIX_UTC, ["wordpress-com"])]
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, runs=both[:1], leave_out=[name])).data
    assert data["no_longer_scheduled"] == ["wordpress-com"] and await _waiting(world, campaign_id) == [(NINE_UTC, ["x"])]


async def test_a_waiting_platform_that_is_not_connected_any_more_is_left_out_by_name(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), (4, ["threads"]), blog=False)
    arguments = {"campaign_id": campaign_id, "runs": [{"scheduled_at": NINE, "platforms": ["x"]}]}
    reply = await world.call("schedule_campaign", full, **arguments)
    assert reply.error["code"] == "PLATFORMS_LEFT_OUT" and "threads" in reply.error["message"] and writes(world) == []
    data = (await world.call("schedule_campaign", full, **arguments, leave_out=["threads"])).data
    assert data["no_longer_scheduled"] == ["threads"] and await _waiting(world, campaign_id) == [(NINE_UTC, ["x"])]
    # One time that holds both: naming it cannot work, and the refusal says what does.
    campaign_id = await _campaign(world, client_id, (3, ["x", "threads"]), blog=False)
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, scheduled_at=NINE)
    assert reply.error["code"] == "PLATFORM_NOT_CONNECTED" and "leave_out" in reply.payload["next"]


@pytest.mark.parametrize("fields, done, gone", [
    ({"excluded_platforms": ["linkedin"]}, None, "linkedin"), ({}, {"linkedin": "success"}, "linkedin"),
])
async def test_a_run_for_every_platform_does_not_wait_for_what_is_out_or_removed(world, setup, fields, done, gone):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, []), done=done, blog=False, **fields)
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=NINE)).data
    assert data["platforms"] == ["x"] and "no_longer_scheduled" not in data


async def test_a_platform_that_is_out_is_not_in_the_answer_as_scheduled(world, setup):
    """Our route leaves it out of the time: ``platforms`` and ``runs`` say the same."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["linkedin"]), done={"x": "success"}, blog=False)
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, platforms=["x", "linkedin"], scheduled_at=NINE)).data
    assert data["platforms"] == ["linkedin"] == data["runs"][0]["platforms"]
    assert data["already_published"] == ["x"] and "x is out already" in data["next"]


async def test_several_times_show_what_each_of_them_is_for(world, setup):
    """A run for every connected platform next to one with a name."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), (4, []), blog=False)
    message = (await world.call("schedule_campaign", full, campaign_id=campaign_id, scheduled_at=NINE)).error["message"]
    assert "x at " in message and "every platform at " in message


# ── cancel_schedule ──────────────────────────────────────────────────────────


async def test_a_blog_with_its_own_time_is_canceled_with_the_posts_only_on_purpose(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), article="own_time")
    article = await _article_of(world, campaign_id)
    before = await _waiting(world, campaign_id)
    for more in ({}, {"include_blog": False}):
        reply = await world.call("cancel_schedule", full, campaign_id=campaign_id, **more)
        assert reply.error["code"] == "BLOG_HAS_OWN_TIME" and "Nothing was changed" in reply.error["message"]
        assert _said(article.scheduled_at) in reply.error["message"] and f"x at {before[0][0][:10]}" in reply.error["message"]
        assert "include_blog true" in reply.payload["next"] and "schedule_article" in reply.payload["next"]
        assert str(article.id) in reply.payload["next"]
        assert writes(world) == [] and await _waiting(world, campaign_id) == before
        assert (await _article_of(world, campaign_id)).scheduled_at == article.scheduled_at
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id, include_blog=True)).data
    assert _said(article.scheduled_at) in data["next"] and data["article_id"] == str(article.id)
    assert await _waiting(world, campaign_id) == [] and (await _article_of(world, campaign_id)).scheduled_at is None
    # Its time can come back, as the refusal says.
    at = article.scheduled_at.isoformat() + "Z"
    assert (await world.call("schedule_article", full, article_id=article.id, scheduled_at=at)).data["scheduled_at"] == at


@pytest.mark.parametrize("posts, article", [(True, "hidden"), (False, "own_time")])
async def test_what_waits_alone_is_canceled_without_a_question(world, setup, posts, article):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, *([(3, ["x"])] if posts else []), article=article)
    assert (await world.call("cancel_schedule", full, campaign_id=campaign_id)).data["status"] == "approved"
    assert await _waiting(world, campaign_id) == [] and (await _article_of(world, campaign_id)).scheduled_at is None


async def _being_sent(world, client_id, campaign_id, platform="linkedin"):
    return await world.add(Job(
        campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish", status="in_progress",
        started_at=utcnow(), result={"schedule_id": "one", "scheduled_platforms": [platform], "targets": [platform]},
    ))


async def test_the_other_posts_can_be_canceled_while_one_is_being_sent(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), blog=False)
    sending = await _being_sent(world, client_id, campaign_id)
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id)).data
    assert data["publishing"] is True and "A post was already being published and is not stopped" in data["next"]
    assert await _waiting(world, campaign_id) == [] and (await world.load(Job, sending.id)).status == "in_progress"


async def test_a_blog_is_held_back_when_the_schedule_is_canceled_while_a_post_is_being_sent(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), article="own_time")
    sending = await _being_sent(world, client_id, campaign_id)
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id, include_blog=True)).data
    assert data["publishing"] is True and "stays hidden until schedule_article or publish_article" in data["next"]
    await _ends(world, campaign_id, sending.id, linkedin="success")
    assert await _status_of_blog(world, campaign_id) == "hidden"


async def test_nothing_is_canceled_when_the_only_post_is_being_sent(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, blog=False)
    sending = await _being_sent(world, client_id, campaign_id)
    reply = await world.call("cancel_schedule", full, campaign_id=campaign_id)
    assert reply.error["code"] == "PUBLISH_IN_PROGRESS" and str(sending.id) in reply.payload["next"] and writes(world) == []


async def test_canceling_promises_nothing_about_a_blog_that_had_its_turn(world, setup, workers):
    """with_blog false, one post out, the rest canceled: a new schedule does not put the blog live."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id)
    data = (await world.call("schedule_campaign", full, campaign_id=campaign_id, with_blog=False, runs=[
        {"scheduled_at": NINE, "platforms": ["x"]}, {"scheduled_at": SIX, "platforms": ["linkedin"]},
    ])).data
    await _ends(world, campaign_id, data["job_id"], x="success")
    article_id = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["article_id"]
    await world.call("schedule_article", full, article_id=article_id, scheduled_at=NINE)
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id, include_blog=True)).data
    assert "goes live with the posts" not in data["next"] and "schedule_article" in data["next"]
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, platforms=["linkedin"], scheduled_at=SIX)).data
    assert data["with_blog"] is False and "does not go live with these posts" in data["next"]
    await _ends(world, campaign_id, data["job_id"], linkedin="success")
    assert await _status_of_blog(world, campaign_id) == "hidden"


async def test_a_failed_post_with_a_new_time_is_not_sent_again_now(world, setup, workers):
    """It would go out twice: now, and at its time."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), done={"x": DOWN, "linkedin": "success"}, blog=False)
    reply = await world.call("retry_publish", full, campaign_id=campaign_id, platform="x")
    assert reply.error["code"] == "PUBLISH_SCHEDULED" and "schedule_campaign" in reply.payload["next"]
    workers.retry.assert_not_called()
    assert len(await _waiting(world, campaign_id)) == 1


# ── Review and approval ──────────────────────────────────────────────────────


async def test_showing_an_article_through_an_edit_does_not_go_around_the_review(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, status="pending_approval", article="hidden")
    article_id = (await _article_of(world, campaign_id)).id
    for tool, more in (("update_article", {"status": "published"}), ("publish_article", {})):
        reply = await world.call(tool, full, article_id=article_id, **more)
        assert reply.error["code"] == "CAMPAIGN_NEEDS_REVIEW", tool
        said = reply.payload["next"]
        assert "When they agree" in said and "approve_campaign" in said and "posts that wait" in said, tool
    assert await _status_of_blog(world, campaign_id) == "hidden"


async def test_an_article_in_review_says_that_a_person_agrees_first(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, status="pending_approval", article="hidden")
    article_id = (await _article_of(world, campaign_id)).id
    read = (await world.call("get_article", full, article_id=article_id)).data["next"]
    timed = (await world.call("schedule_article", full, article_id=article_id, scheduled_at=NINE)).data["next"]
    for said in (read, timed):
        assert "the person agrees" in said and "approve_campaign" in said and "posts that wait" in said
    assert "publish_article" not in read  # it would be refused


async def test_an_article_that_was_public_before_and_its_campaigns_review(world, setup, sweep):
    """It can be published by hand without the review. A time it gets is held, like that of any other."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, status="pending_approval", article="was_live")
    article_id = (await _article_of(world, campaign_id)).id
    said = (await world.call("get_article", full, article_id=article_id)).data["next"]
    assert "approve_campaign" not in said and "publish_article" in said
    data = (await world.call("schedule_article", full, article_id=article_id, scheduled_at=NINE)).data
    assert "approve_campaign" in data["next"]
    assert await sweep(client_id, utcnow() + timedelta(days=3650)) == 0
    assert (await world.call("publish_article", full, article_id=article_id)).data["status"] == "published"


async def test_the_article_of_a_rejected_campaign_is_offered_nothing_that_is_refused(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, status="rejected", article="hidden")
    article_id = (await _article_of(world, campaign_id)).id
    said = (await world.call("get_article", full, article_id=article_id)).data["next"]
    assert "was rejected" in said and "schedule_article" not in said and "publish_article" not in said
    for tool, more in (("publish_article", {}), ("schedule_article", {"scheduled_at": NINE})):
        reply = await world.call(tool, full, article_id=article_id, **more)
        assert reply.error["code"] == "CAMPAIGN_REJECTED", tool


@pytest.mark.parametrize("waits, done, status", [
    ([], None, "approved"), ([(3, ["x"])], None, "approved"), ([(-1, ["x"])], {"linkedin": "success"}, "partially_published"),
])
async def test_an_approval_after_the_blogs_own_time(world, setup, waits, done, status):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, *waits, status="pending_approval", done=done, article="own_time_passed")
    was = await _article_of(world, campaign_id)
    data = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data
    assert data["status"] == status
    assert f"The blog's own time, {_said(was.scheduled_at)}, passed" in data["next"]
    assert "publish_article" in data["next"] and "schedule_article" in data["next"] and str(was.id) in data["next"]
    assert "article_scheduled_at" not in data and "Both also put" not in data["next"]
    assert ("It is scheduled: x at " in data["next"]) == (status == "approved" and bool(waits))


async def test_an_approval_of_a_campaign_whose_blog_was_taken_out(world, setup):
    _, client_id, _, full = setup
    campaign_id, article_id = await _stale(world, client_id, status="pending_approval", blog_html=None)
    when = _in(2)
    async with world.sessions() as s:
        (await s.get(Article, article_id)).scheduled_at = when
        await s.commit()
    said = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["next"]
    assert "taken out of this Campaign" in said and "the blog at" not in said
    data = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data
    assert f"was taken out of the Campaign, so its Article stays hidden and does not go live at {_said(when)}" in data["next"]
    row = await world.load(Article, article_id)
    assert (row.status, row.scheduled_at, row.unscheduled_reason) == ("hidden", None, "blog_removed")


async def test_an_approval_says_that_the_blog_still_waits_when_the_posts_do_not(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(
        world, client_id, (-1, ["x"]), status="pending_approval", done={"linkedin": "success"}, article="own_time")
    data = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data
    assert data["status"] == "partially_published" and data["dropped_platforms"] == ["x"]
    assert "Nothing of it waits" not in data["next"] and "None of its posts waits any more" in data["next"]
    assert "has a time of its own" in data["next"] and _said(_in(2))[:10] in data["next"]


async def test_an_approval_after_a_failure_says_when_the_blog_follows(world, setup, workers):
    """The answer said that it stays hidden, but another try that works puts it live."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(
        world, client_id, (-1, ["x"]), status="pending_approval", done={"linkedin": "success", "webflow": "webflow returned 500"})
    data = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data
    assert data["status"] == "partially_published" and await _status_of_blog(world, campaign_id) is None
    assert "The blog is not live yet. It goes live on the hosted blog when the posts that failed are out" in data["next"]
    assert "stays hidden" not in data["next"]
    job = (await world.call("retry_publish", full, campaign_id=campaign_id, platform="x")).data["job_id"]
    await _ends(world, campaign_id, job, linkedin="success", webflow="success", x="success")
    assert await _status_of_blog(world, campaign_id) == "published"


async def test_after_a_late_approval_the_posts_that_wait_are_part_of_the_list(world, setup):
    """``schedule_campaign`` with only the late post would be refused, so the answer says how."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (-1, ["linkedin"]), (3, ["x"]), status="pending_approval", blog=False)
    said = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data["next"]
    assert "full list as runs" in said
    alone = await _campaign(world, client_id, (-1, ["linkedin"]), status="pending_approval", blog=False, done={"x": "success"})
    assert "full list" not in (await world.call("approve_campaign", full, campaign_id=alone)).data["next"]


@pytest.mark.parametrize("article, both", [
    (None, True), ("hidden", True), ("by_hand", False), ("time_passed", False), ("was_live", False), ("live", False),
])
async def test_an_approval_says_whether_the_blog_goes_with_the_posts(world, setup, article, both):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, status="pending_approval", article=article)
    said = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data["next"]
    assert ("Both also put the blog live" in said) == both and "GitHub" in said
    assert ("live already" in said) == (article == "live")
    if article == "time_passed":
        assert "its time passed" in said
    data = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])).data
    assert data["with_blog"] is both


async def test_an_approval_names_each_time(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), (4, ["linkedin"]), status="pending_approval")
    said = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data["next"]
    assert "x at " in said and "linkedin at " in said
    assert "The blog goes live with the first post" in said


@pytest.mark.parametrize("waits, article, coming, passed", [
    ([(3, ["x"])], None, ["x"], []),
    ([(-1, ["x"])], None, [], ["x"]),
    ([(-1, ["linkedin"]), (3, ["x"])], "own_time_passed", ["x"], ["linkedin", "the blog"]),
    ([(-1, ["x"])], "own_time", ["the blog"], ["x"]),
])
async def test_before_an_approval_no_time_is_promised_that_has_passed(world, setup, waits, article, coming, passed):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, *waits, status="pending_approval", article=article)
    said = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["next"]
    assert "edited after it was scheduled" in said and "approve_campaign" in said
    late, _, ahead = said.partition("goes out only if")
    assert bool(ahead) == bool(coming) and ("has passed" in late) == bool(passed)
    for name in coming:
        assert f"{name} at " in ahead and f"{name} at " not in late, said
    for name in passed:
        assert f"{name} at " in late and f"{name} at " not in ahead, said


# ── The Article tools ────────────────────────────────────────────────────────


@pytest.mark.parametrize("tool, more", [
    ("publish_article", {}), ("schedule_article", {"scheduled_at": NINE}), ("cancel_article_schedule", {}),
    ("update_article", {"title": "New"}), ("restore_article_revision", {"revision_number": 1}),
])
async def test_an_article_tool_takes_the_turn_of_its_campaign(world, setup, tool, more):
    from tests.mcp.test_turns import _start

    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, article="own_time")
    article = await _article_of(world, campaign_id)
    await world.add(ArticleRevision(article_id=article.id, revision_number=1, title="Old", html="<p>Old</p>", source="initial"))
    held = world.hold("PATCH", f"/campaigns/{campaign_id}")
    edit = _start(world, full, "update_campaign_text", campaign_id=campaign_id, x_post="Changed")
    import asyncio

    await asyncio.wait_for(held.reached.wait(), 10)
    second = _start(world, full, tool, article_id=article.id, **more)
    await asyncio.sleep(0.4)
    assert not second.done() and [m for m, path in world.inner if m != "GET" and path.startswith("/articles")] == []
    held.release()
    assert (await edit).data["status"] == "pending_approval"
    reply = await second
    if tool == "publish_article":  # it read the Campaign after the edit
        assert reply.error["code"] == "CAMPAIGN_NEEDS_REVIEW"
    else:
        assert reply.data["next"]


async def test_scheduling_a_campaign_waits_for_an_edit_and_then_sees_it(world, setup):
    import asyncio

    from tests.mcp.test_turns import _stays_out, _start

    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, blog=False)
    held = world.hold("PATCH", f"/campaigns/{campaign_id}")
    edit = _start(world, full, "update_campaign_text", campaign_id=campaign_id, x_post="Changed")
    await asyncio.wait_for(held.reached.wait(), 10)
    schedule = _start(world, full, "schedule_campaign", campaign_id=campaign_id, platforms=["x"], scheduled_at=NINE)
    await _stays_out(world, schedule)
    held.release()
    await edit
    assert (await schedule).error["code"] == "NEEDS_APPROVAL" and await _waiting(world, campaign_id) == []


async def test_an_article_that_went_live_before_it_could_be_canceled(world, setup, sweep):
    import asyncio

    from tests.mcp.test_turns import _start

    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, article="own_time")
    article_id = (await _article_of(world, campaign_id)).id
    held = world.hold("DELETE", f"/articles/{article_id}/schedule")
    cancel = _start(world, full, "cancel_article_schedule", article_id=article_id)
    await asyncio.wait_for(held.reached.wait(), 10)
    assert await sweep(client_id, _in(3)) == 1
    held.release()
    reply = await cancel
    assert reply.error["code"] == "ALREADY_PUBLISHED" and "update_article" in reply.payload["next"]


async def test_a_new_time_for_an_article_names_the_old_one(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, article="own_time")
    article = await _article_of(world, campaign_id)
    data = (await world.call("schedule_article", full, article_id=article.id, scheduled_at=NINE)).data
    assert f"instead of at {_said(article.scheduled_at)}" in data["next"]
    data = (await world.call("schedule_article", full, article_id=article.id, scheduled_at=NINE)).data
    assert "instead of" not in data["next"]


@pytest.mark.parametrize("html, status, code", [
    ("   ", 400, "NO_CONTENT"), ("<script>alert(1)</script>", 400, "NO_CONTENT"), ("<p> </p>", 400, "NO_CONTENT"),
    ("<p>One\x00two</p>", 422, None),
])
async def test_a_new_article_needs_something_to_read(world, setup, html, status, code):
    """Through the tool, and for the web page through the route."""
    user_id, client_id, _, full = setup
    reply = await world.call("create_article", full, client_id=client_id, title="Bread", html=html)
    assert reply.error["code"] == (code or "INVALID_INPUT")
    answer = await world.http.post(
        "/api/v1/articles", json={"client_id": str(client_id), "title": "Bread", "html": html}, headers=await world.session(user_id))
    assert answer.status_code == status and (code is None or answer.json()["detail"]["error"]["code"] == code)
    async with world.sessions() as s:
        assert (await s.execute(sa.select(Article).where(Article.client_id == client_id))).first() is None


@pytest.mark.parametrize("field", ["title", "html", "excerpt"])
async def test_a_nul_character_is_refused_in_an_edit_as_well(world, setup, field):
    user_id, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, article="hidden")
    article = await _article_of(world, campaign_id)
    reply = await world.call("update_article", full, article_id=article.id, **{field: "One\x00two"})
    assert reply.error["code"] == "INVALID_INPUT"
    answer = await world.http.patch(
        f"/api/v1/articles/{article.id}", json={field: "One\x00two"}, headers=await world.session(user_id))
    assert answer.status_code == 422 and (await world.load(Article, article.id)).title == article.title


async def test_the_web_page_still_makes_an_article_from_a_title_only(world, setup):
    user_id, client_id, _, _ = setup
    answer = await world.http.post(
        "/api/v1/articles", json={"client_id": str(client_id), "title": "Bread"}, headers=await world.session(user_id))
    assert answer.status_code == 201 and answer.json()["status"] == "hidden"


async def test_an_earlier_version_of_a_scheduled_article_keeps_the_time(world, setup, sweep):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, article="own_time")
    article = await _article_of(world, campaign_id)
    for number, html in ((1, "<p>Old</p>"), (2, article.html)):
        await world.add(ArticleRevision(article_id=article.id, revision_number=number, title="Old", html=html, source="initial"))
    earlier = (await world.call("get_article", full, article_id=article.id, revision_number=1)).data
    assert earlier["html"] == "<p>Old</p>" and "live" not in earlier["next"]
    data = (await world.call("restore_article_revision", full, article_id=article.id, revision_number=1)).data
    assert data["scheduled_at"] == article.scheduled_at.isoformat() + "Z" and data["status"] == "hidden"
    assert "Nobody sees the change yet" in data["next"] and _said(article.scheduled_at) in data["next"]
    assert "The change is live" not in data["next"]
    row = await world.load(Article, article.id)
    assert (row.status, row.scheduled_at, row.html) == ("hidden", article.scheduled_at, "<p>Old</p>")
    assert await sweep(client_id, _in(3)) == 1 and (await world.load(Article, article.id)).html == "<p>Old</p>"
    # Of a live one it is live at once, and the answer says that.
    data = (await world.call("restore_article_revision", full, article_id=article.id, revision_number=2)).data
    assert "The change is live" in data["next"] and "scheduled_at" not in data


async def test_publishing_the_blog_alone_says_what_its_campaign_counts_as(world, setup):
    """Without a social post left to send, the blog was all of it."""
    _, client_id, _, full = setup
    for posts, counts in (({"x_post": None, "linkedin_post": None}, True), ({}, False)):
        campaign_id = await _campaign(world, client_id, article="hidden", **posts)
        article_id = (await _article_of(world, campaign_id)).id
        said = (await world.call("publish_article", full, article_id=article_id)).data["next"]
        assert ("Its Campaign counts as published" in said) == counts
        assert (await world.load(Campaign, campaign_id)).status == ("published" if counts else "approved")


# ── Reading ──────────────────────────────────────────────────────────────────


async def test_a_blog_that_is_due_is_not_called_coming(world, setup):
    """Its time came a moment ago, and the worker is on its way."""
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, article="own_time_passed")
    article = await _article_of(world, campaign_id)
    read = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["next"]
    data = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])).data
    for said in (read, data["next"]):
        assert f"was due at {_said(article.scheduled_at)} and goes live within minutes" in said


@pytest.mark.parametrize("article, words", [
    ("hidden", "schedule_article gives the blog a time of its own"), (None, "has no Article yet"), ("live", None),
])
async def test_get_campaign_says_how_the_blog_gets_a_time(world, setup, article, words):
    _, client_id, _, full = setup
    campaign_id = await _campaign(world, client_id, article=article)
    said = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["next"]
    assert (words in said) if words else ("blog" not in said.lower())


async def test_reading_changes_nothing_and_needs_no_full_access(world, setup):
    _, client_id, draft, _ = setup
    campaign_id = await _campaign(world, client_id, (3, ["x"]), (4, ["linkedin"]), article="own_time")
    article = await _article_of(world, campaign_id)
    read = (await world.call("get_campaign", draft, campaign_id=campaign_id)).data
    assert [run["platforms"] for run in read["schedule_runs"]] == [["x"], ["linkedin"]] and read["with_blog"] is False
    assert (read["article_id"], read["article_scheduled_at"]) == (str(article.id), article.scheduled_at.isoformat() + "Z")
    shown = (await world.call("get_article", draft, article_id=article.id)).data
    assert (shown["campaign_id"], shown["scheduled_at"], shown["campaign_status"]) == (
        str(campaign_id), article.scheduled_at.isoformat() + "Z", "approved")
    assert writes(world) == []


def test_the_instructions_tell_a_direct_article_from_one_of_a_campaign():
    from app.mcp.server import INSTRUCTIONS

    assert "Articles have no review step" not in INSTRUCTIONS
    assert "An Article written directly has no review step" in INSTRUCTIONS
    assert "One from a Campaign waits for its approval" in INSTRUCTIONS
