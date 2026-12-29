"""Plan My Week fixes: guarded approve, explicit platforms, one schedule.

Covers the spec-plan-my-week-fixes matrix rows for the roadmaps router: approve
twice, approve early, per-campaign platforms (social to its own platform, blog
to blog destinations only, X never to Threads), no slot in the past, and the
review preview equal to the scheduled times.
"""
import uuid
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.db.repositories.models import RoadmapStatus
from tests.waiting_runs import waiting

MONDAY = date(2026, 12, 7)  # a Monday


@pytest.fixture(autouse=True)
def _plan_not_blocked():
    """Batch 12: approve runs the blocked-plan gate first; these tests cover what follows it."""
    with patch("app.routers.roadmaps.check_trial_not_expired", AsyncMock()) as gate:
        yield gate


def _campaign(kind: str, status: str = "pending_approval", created_offset: int = 0):
    fields = dict(blog_html=None, linkedin_post=None, x_post=None, instagram_caption=None, facebook_post=None)
    if kind == "blog":
        fields["blog_html"] = "<h1>Title</h1><p>Body</p>"
    elif kind == "linkedin":
        fields["linkedin_post"] = "LinkedIn text"
    elif kind == "x":
        fields["x_post"] = "X text"
    elif kind == "instagram":
        fields["instagram_caption"] = "IG caption"
    elif kind == "facebook":
        fields["facebook_post"] = "FB text"
    return SimpleNamespace(
        id=uuid.uuid4(),
        status=status,
        image_url=None,
        image_alt=None,
        angle=None,
        scheduled_at=None,
        created_at=datetime(2026, 12, 1, 12, 0, created_offset),
        updated_at=None,
        **fields,
    )


def _roadmap(status=RoadmapStatus.ready, week_start=MONDAY):
    return SimpleNamespace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        status=status,
        error_message=None,
        generate_images=True,
        skip_blog=False,
        week_start_date=week_start,
    )


def _scalar(value):
    r = MagicMock()
    r.scalar_one_or_none.return_value = value
    return r


def _rows(items):
    r = MagicMock()
    r.scalars.return_value.all.return_value = list(items)
    return r


def _claim(rowcount):
    r = MagicMock()
    r.rowcount = rowcount
    return r


def _db(*results):
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=list(results))
    db.add = MagicMock()
    return db


def _connections(*names):
    return [SimpleNamespace(platform=n) for n in names]


def _client(zone=None):
    """The roadmap's client; ``zone`` is the stored browser zone (None: UTC)."""
    config = {"timezone": zone} if zone else None
    return SimpleNamespace(id=uuid.uuid4(), roadmap_config=config)


async def _approve(
    roadmap, campaigns, *, connected=(), now=None, excluded=(), claim_rowcount=1, live=(), zone=None,
    video_states=None, video_reasons=None, video_results=None, blogs=None,
):
    """Run approve_roadmap; return (response, jobs, scheduler mock, db).

    By default the post legs and videos (batch 13) are mocked away:
    ``video_states`` and ``video_reasons`` stand in for the loader and the
    reasons. ``video_results`` (the loader's query results, legs then media
    items) runs the real loader and reasons on mocked queries instead.
    """
    from app.routers.roadmaps import RoadmapApproveRequest, approve_roadmap

    db = _db(_scalar(roadmap), _claim(claim_rowcount), _rows(campaigns), *(video_results or ()))
    jobs: list = []

    async def _create_job(db, **kwargs):
        job = SimpleNamespace(id=uuid.uuid4(), result=None, scheduled_at=None, **kwargs)
        jobs.append(job)
        return job

    mock_scheduler = MagicMock()
    with (
        ExitStack() as stack,
        # Batch 12: the blocked-plan gate runs first; callers from other modules use this helper too.
        patch("app.routers.roadmaps.check_trial_not_expired", AsyncMock()),
        patch("app.routers.roadmaps.utcnow", return_value=now or datetime(2026, 12, 1, 12, 0)),
        patch("app.routers.roadmaps.get_client", AsyncMock(return_value=_client(zone))),
        patch("app.routers.roadmaps.get_connections_for_client", AsyncMock(return_value=_connections(*connected))),
        patch("app.routers.roadmaps.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set(live))),
        patch("app.routers.roadmaps.waiting_articles_by_campaign", AsyncMock(return_value=dict(blogs or {}))),
        waiting(made=jobs),
        patch("app.services.campaign_schedule.create_job", side_effect=_create_job),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        if video_results is None:
            # Batch 13: the post legs and videos are read in their own queries.
            stack.enter_context(
                patch("app.routers.roadmaps.load_post_video_states", AsyncMock(return_value=dict(video_states or {})))
            )
            stack.enter_context(
                patch("app.routers.roadmaps.approval_video_reasons", return_value=dict(video_reasons or {}))
            )
        response = await approve_roadmap(
            roadmap_id=roadmap.id,
            body=RoadmapApproveRequest(excluded_campaign_ids=list(excluded)),
            current_user={"user_id": str(roadmap.user_id)},
            db=db,
        )
    return response, jobs, mock_scheduler, db


def _platforms_by_campaign(jobs):
    return {job.campaign_id: job.result["scheduled_platforms"] for job in jobs}


# ── Guarded approve ──────────────────────────────────────────────────────────

async def test_approve_claims_the_plan_with_one_conditional_update():
    roadmap = _roadmap()
    campaigns = [_campaign("linkedin")]
    _, _, _, db = await _approve(roadmap, campaigns, connected=("linkedin",))
    stmt = db.execute.await_args_list[1].args[0]
    sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert sql.startswith("UPDATE roadmaps SET status=")
    assert "roadmaps.status = 'ready'" in sql
    db.commit.assert_awaited_once()


async def test_second_concurrent_approve_gets_409_already_approved_and_no_jobs():
    from app.routers.roadmaps import RoadmapApproveRequest, approve_roadmap

    roadmap = _roadmap()
    # The loser loaded the plan as ready, but the winner's update came first.
    db = _db(_scalar(roadmap), _claim(0), _scalar(RoadmapStatus.approved))
    create_job = AsyncMock()
    with patch("app.db.repositories.jobs.create_job", create_job):
        with pytest.raises(HTTPException) as exc:
            await approve_roadmap(
                roadmap_id=roadmap.id,
                body=RoadmapApproveRequest(),
                current_user={"user_id": str(roadmap.user_id)},
                db=db,
            )
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "ALREADY_APPROVED"
    create_job.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("status", [RoadmapStatus.pending, RoadmapStatus.generating, RoadmapStatus.failed])
async def test_approve_of_an_unfinished_plan_gets_409_not_ready(status):
    from app.routers.roadmaps import RoadmapApproveRequest, approve_roadmap

    roadmap = _roadmap(status=status)
    db = _db(_scalar(roadmap), _claim(0), _scalar(status))
    create_job = AsyncMock()
    with patch("app.db.repositories.jobs.create_job", create_job):
        with pytest.raises(HTTPException) as exc:
            await approve_roadmap(
                roadmap_id=roadmap.id,
                body=RoadmapApproveRequest(),
                current_user={"user_id": str(roadmap.user_id)},
                db=db,
            )
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "ROADMAP_NOT_READY"
    assert exc.value.detail["error"]["message"] == "This week plan is not ready yet."
    create_job.assert_not_awaited()


async def test_approve_of_a_missing_plan_is_404():
    from app.routers.roadmaps import RoadmapApproveRequest, approve_roadmap

    db = _db(_scalar(None))
    with pytest.raises(HTTPException) as exc:
        await approve_roadmap(
            roadmap_id=uuid.uuid4(),
            body=RoadmapApproveRequest(),
            current_user={"user_id": str(uuid.uuid4())},
            db=db,
        )
    assert exc.value.status_code == 404


# ── Explicit platforms per campaign ──────────────────────────────────────────

async def test_each_social_post_publishes_only_to_its_own_platform():
    roadmap = _roadmap()
    li, x, ig, fb = (_campaign(k, created_offset=i) for i, k in enumerate(["linkedin", "x", "instagram", "facebook"]))
    _, jobs, scheduler, _ = await _approve(
        roadmap, [li, x, ig, fb],
        connected=("linkedin", "x", "threads", "instagram", "facebook_page", "wordpress"),
    )
    platforms = _platforms_by_campaign(jobs)
    assert platforms == {
        li.id: ["linkedin"],
        x.id: ["x"],  # never Threads, even with Threads connected
        ig.id: ["instagram"],
        fb.id: ["facebook_page"],
    }
    for call in scheduler.add_job.call_args_list:
        assert call.kwargs["args"][2] != []
        assert call.kwargs["misfire_grace_time"] == 3600


async def test_blog_publishes_only_to_connected_blog_destinations():
    roadmap = _roadmap()
    blog = _campaign("blog")
    _, jobs, _, _ = await _approve(
        roadmap, [blog],
        connected=("linkedin", "x", "threads", "facebook_page", "instagram", "wordpress", "webflow", "github_pages"),
    )
    assert _platforms_by_campaign(jobs) == {blog.id: ["wordpress", "webflow"]}


async def test_linkedin_only_plan_with_blog_never_reaches_x_threads_facebook_or_instagram():
    roadmap = _roadmap()
    li1, li2, blog = _campaign("linkedin", created_offset=0), _campaign("linkedin", created_offset=1), _campaign("blog", created_offset=2)
    _, jobs, scheduler, _ = await _approve(
        roadmap, [li1, li2, blog],
        connected=("linkedin", "x", "threads", "facebook_page", "instagram", "wordpress-com"),
    )
    reached = {p for job in jobs for p in job.result["scheduled_platforms"]}
    reached |= {p for call in scheduler.add_job.call_args_list for p in call.kwargs["args"][2]}
    assert reached == {"linkedin", "wordpress-com"}
    assert not reached & {"x", "threads", "facebook_page", "instagram"}


async def test_blog_without_a_blog_destination_gets_no_job():
    roadmap = _roadmap()
    blog, li = _campaign("blog", created_offset=0), _campaign("linkedin", created_offset=1)
    response, jobs, _, _ = await _approve(roadmap, [blog, li], connected=("linkedin", "x"))
    assert _platforms_by_campaign(jobs) == {li.id: ["linkedin"]}
    assert response.scheduled_count == 1
    assert response.unscheduled_count == 1
    assert blog.status == "approved"
    assert blog.scheduled_at is None


async def test_excluded_and_rejected_campaigns_get_no_job():
    roadmap = _roadmap()
    kept = _campaign("linkedin", created_offset=0)
    removed = _campaign("linkedin", created_offset=1)
    rejected = _campaign("linkedin", status="rejected", created_offset=2)
    response, jobs, _, _ = await _approve(
        roadmap, [kept, removed, rejected], connected=("linkedin",), excluded=[removed.id],
    )
    assert [job.campaign_id for job in jobs] == [kept.id]
    assert response.excluded_count == 1
    assert removed.status == "rejected"  # the user removed it from the plan
    assert rejected.status == "rejected"


# ── No slot in the past (amended rule) ────────────────────────────────────────

async def test_monday_1000_passed_slots_move_to_the_next_free_hours():
    # Approve on Monday 10:00 UTC: the 08:00 X slot and the 09:00 LinkedIn slot
    # of today move to the next free times from 10:05, never the same minute.
    now = datetime(2026, 12, 7, 10, 0, 0)
    roadmap = _roadmap(week_start=MONDAY)
    x, li = _campaign("x", created_offset=0), _campaign("linkedin", created_offset=1)
    _, jobs, scheduler, _ = await _approve(roadmap, [x, li], connected=("x", "linkedin"), now=now)
    assert x.scheduled_at == datetime(2026, 12, 7, 10, 5)
    assert li.scheduled_at == datetime(2026, 12, 7, 10, 6)
    runs = sorted(call.kwargs["trigger"].run_date.replace(tzinfo=None) for call in scheduler.add_job.call_args_list)
    assert runs == [datetime(2026, 12, 7, 10, 5), datetime(2026, 12, 7, 10, 6)]


async def test_approve_after_the_week_moves_the_plan_to_the_coming_monday():
    now = datetime(2026, 12, 16, 9, 0)  # Wednesday after the plan's Sunday (Dec 13)
    roadmap = _roadmap(week_start=MONDAY)
    li = _campaign("linkedin")
    _, jobs, _, _ = await _approve(roadmap, [li], connected=("linkedin",), now=now)
    assert roadmap.week_start_date == date(2026, 12, 21)
    assert li.scheduled_at == datetime(2026, 12, 21, 9, 0)
    assert len(jobs) == 1


# ── One schedule: preview equals approve ─────────────────────────────────────

_ALL = ("wordpress", "linkedin", "x", "instagram", "facebook_page")


async def _get(roadmap, campaigns, now, connected=_ALL, live=(), zone=None, video_states=None, blogs=None):
    from app.routers.roadmaps import get_roadmap_status

    db = _db(_scalar(roadmap), _rows(campaigns))
    with (
        patch("app.routers.roadmaps.utcnow", return_value=now),
        patch("app.routers.roadmaps.get_client", AsyncMock(return_value=_client(zone))),
        patch("app.routers.roadmaps.get_connections_for_client", AsyncMock(return_value=_connections(*connected))),
        patch("app.routers.roadmaps.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set(live))),
        patch("app.routers.roadmaps.waiting_articles_by_campaign", AsyncMock(return_value=dict(blogs or {}))),
        patch("app.routers.roadmaps.load_post_video_states", AsyncMock(return_value=dict(video_states or {}))),
    ):
        response = await get_roadmap_status(
            roadmap_id=roadmap.id,
            current_user={"user_id": str(roadmap.user_id)},
            db=db,
        )
    return response, db


async def test_a_blog_scheduled_on_its_own_keeps_its_time():
    """Its Campaign has no time of its own, but it is not waiting for one."""
    roadmap, campaign = _roadmap(), _campaign("wordpress")
    at = datetime(2026, 12, 4, 15, 30)
    blogs = {campaign.id: SimpleNamespace(scheduled_at=at)}
    now = datetime(2026, 12, 1, 12, 0)
    response, _ = await _get(roadmap, [campaign], now, blogs=blogs)
    assert response.campaigns[0].scheduled_for == at
    _, jobs, _, _ = await _approve(roadmap, [campaign], connected=("wordpress",), now=now, blogs=blogs)
    assert jobs == []


async def test_get_orders_campaigns_by_created_at_then_id():
    roadmap = _roadmap()
    _, db = await _get(roadmap, [_campaign("linkedin")], datetime(2026, 12, 1, 12, 0))
    sql = str(db.execute.await_args_list[1].args[0])
    assert "ORDER BY campaigns.created_at, campaigns.id" in sql


async def test_preview_shows_the_times_approve_schedules():
    now = datetime(2026, 12, 7, 10, 0, 0)  # Monday morning: some slots are clamped
    kinds = ["blog", "linkedin", "linkedin", "x", "x", "x", "instagram", "facebook"]
    campaigns = [_campaign(k, created_offset=i) for i, k in enumerate(kinds)]
    roadmap = _roadmap()

    preview, _ = await _get(roadmap, campaigns, now)
    previewed = {c.id: c.scheduled_for for c in preview.campaigns}
    assert all(previewed.values())

    _, jobs, _, _ = await _approve(
        roadmap, campaigns,
        connected=("wordpress", "linkedin", "x", "instagram", "facebook_page"),
        now=now,
    )
    scheduled = {job.campaign_id: job.scheduled_at for job in jobs}
    assert scheduled == previewed


async def test_preview_skips_rejected_campaigns():
    now = datetime(2026, 12, 1, 12, 0)
    roadmap = _roadmap()
    rejected = _campaign("linkedin", status="rejected", created_offset=0)
    kept = _campaign("linkedin", created_offset=1)
    preview, _ = await _get(roadmap, [rejected, kept], now)
    by_id = {c.id: c.scheduled_for for c in preview.campaigns}
    assert by_id[rejected.id] is None
    # The kept post takes the first LinkedIn slot (Monday 09:00), not the second.
    assert by_id[kept.id] == datetime(2026, 12, 7, 9, 0)


async def test_approved_plan_shows_the_stored_schedule():
    roadmap = _roadmap(status=RoadmapStatus.approved)
    c = _campaign("linkedin", status="approved")
    c.scheduled_at = datetime(2026, 12, 9, 14, 0)
    preview, _ = await _get(roadmap, [c], datetime(2026, 12, 1, 12, 0))
    assert preview.status == "approved"
    assert preview.campaigns[0].scheduled_for == datetime(2026, 12, 9, 14, 0)


async def test_get_returns_image_alt_schedulable_and_client_id():
    now = datetime(2026, 12, 1, 12, 0)
    roadmap = _roadmap()
    waiting = _campaign("linkedin", created_offset=0)
    waiting.image_alt = "A chart of sales"
    rejected = _campaign("linkedin", status="rejected", created_offset=1)
    published = _campaign("x", status="published", created_offset=2)
    own = _campaign("x", status="approved", created_offset=3)
    own.scheduled_at = datetime(2026, 12, 8, 9, 0)  # scheduled on its own
    preview, _ = await _get(roadmap, [waiting, rejected, published, own], now)
    by_id = {c.id: c for c in preview.campaigns}
    assert preview.client_id == roadmap.client_id
    assert by_id[waiting.id].image_alt == "A chart of sales"
    assert by_id[waiting.id].schedulable is True
    assert by_id[rejected.id].schedulable is False
    assert by_id[published.id].schedulable is False
    assert by_id[own.id].schedulable is False


async def test_approved_plan_has_no_schedulable_posts():
    roadmap = _roadmap(status=RoadmapStatus.approved)
    c = _campaign("linkedin", status="approved")
    preview, _ = await _get(roadmap, [c], datetime(2026, 12, 1, 12, 0))
    assert preview.campaigns[0].schedulable is False


# ── Settings while a plan is generating ──────────────────────────────────────

def _config_body():
    from app.routers.clients import RoadmapConfigRequest

    return RoadmapConfigRequest(
        linkedin_count=2, twitter_count=0, facebook_count=0, instagram_count=0,
        blog_enabled=True, images_enabled=False,
    )


@pytest.mark.parametrize("busy", [True, False])
async def test_roadmap_config_refuses_while_a_plan_is_generating(busy):
    from app.routers.clients import patch_roadmap_config

    user_id = uuid.uuid4()
    client = SimpleNamespace(id=uuid.uuid4(), user_id=user_id, roadmap_config=None, updated_at=None)
    db = _db(_scalar(uuid.uuid4() if busy else None))
    with patch("app.routers.clients.get_client", AsyncMock(return_value=client)):
        if busy:
            with pytest.raises(HTTPException) as exc:
                await patch_roadmap_config(
                    client_id=client.id, body=_config_body(),
                    current_user={"user_id": str(user_id)}, db=db,
                )
            assert exc.value.status_code == 409
            assert exc.value.detail["error"]["code"] == "PLAN_GENERATING"
            assert client.roadmap_config is None
            db.commit.assert_not_awaited()
        else:
            response = await patch_roadmap_config(
                client_id=client.id, body=_config_body(),
                current_user={"user_id": str(user_id)}, db=db,
            )
            assert response.roadmap_config["linkedin_count"] == 2
            assert response.roadmap_config["images_enabled"] is False
            db.commit.assert_awaited_once()
    sql = str(db.execute.await_args_list[0].args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "roadmaps.client_id = " in sql
    assert client.id.hex in sql.replace("-", "")
    assert "roadmaps.status IN ('pending', 'generating')" in sql
    assert "roadmaps.updated_at >=" in sql  # a stuck plan never blocks Save


async def test_preview_week_moves_like_approve():
    roadmap = _roadmap(week_start=MONDAY)
    preview, _ = await _get(roadmap, [_campaign("linkedin")], datetime(2026, 12, 16, 9, 0))
    assert preview.week_start_date == date(2026, 12, 21)
    assert roadmap.week_start_date == MONDAY  # only approve stores the move


async def test_preview_shows_no_time_for_a_post_that_gets_no_job():
    roadmap = _roadmap()
    li, x = _campaign("linkedin", created_offset=0), _campaign("x", created_offset=1)
    preview, _ = await _get(roadmap, [li, x], datetime(2026, 12, 1, 12, 0), connected=("linkedin",))
    by_id = {c.id: c.scheduled_for for c in preview.campaigns}
    assert by_id[li.id] is not None
    assert by_id[x.id] is None


# ── Review fixes: who gets scheduled ──────────────────────────────────────────

async def test_social_post_without_a_connection_gets_no_job():
    roadmap = _roadmap()
    li, ig = _campaign("linkedin", created_offset=0), _campaign("instagram", created_offset=1)
    response, jobs, _, _ = await _approve(roadmap, [li, ig], connected=("linkedin",))
    assert _platforms_by_campaign(jobs) == {li.id: ["linkedin"]}
    assert response.unscheduled_count == 1
    assert ig.status == "approved" and ig.scheduled_at is None


async def test_unknown_lane_is_skipped_without_error():
    roadmap = _roadmap()
    odd = _campaign("linkedin")
    with patch("app.routers.roadmaps._campaign_platform", return_value="tiktok"):
        response, jobs, _, _ = await _approve(roadmap, [odd], connected=("linkedin", "x"))
    assert jobs == []
    assert response.unscheduled_count == 1


@pytest.mark.parametrize("status", ["published", "partially_published", "failed"])
async def test_finished_posts_are_left_alone(status):
    roadmap = _roadmap()
    done, waiting = _campaign("linkedin", status=status, created_offset=0), _campaign("linkedin", created_offset=1)
    response, jobs, _, _ = await _approve(roadmap, [done, waiting], connected=("linkedin",))
    assert [job.campaign_id for job in jobs] == [waiting.id]
    assert done.status == status
    assert done.scheduled_at is None
    assert response.scheduled_count == 1


async def test_posts_already_scheduled_or_with_a_live_job_are_left_alone():
    roadmap = _roadmap()
    timed = _campaign("linkedin", status="approved", created_offset=0)
    timed.scheduled_at = datetime(2026, 12, 9, 15, 0)
    live = _campaign("linkedin", status="approved", created_offset=1)
    waiting_approved = _campaign("linkedin", status="approved", created_offset=2)
    response, jobs, _, _ = await _approve(
        roadmap, [timed, live, waiting_approved], connected=("linkedin",), live={live.id},
    )
    assert [job.campaign_id for job in jobs] == [waiting_approved.id]
    assert timed.scheduled_at == datetime(2026, 12, 9, 15, 0)
    assert live.scheduled_at is None and live.status == "approved"


async def test_approve_update_targets_this_roadmap_id():
    roadmap = _roadmap()
    _, _, _, db = await _approve(roadmap, [_campaign("linkedin")], connected=("linkedin",))
    stmt = db.execute.await_args_list[1].args[0]
    sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert roadmap.id.hex in sql.replace("-", "")


async def test_approve_of_a_roadmap_gone_at_claim_time_is_404():
    from app.routers.roadmaps import RoadmapApproveRequest, approve_roadmap

    roadmap = _roadmap()
    db = _db(_scalar(roadmap), _claim(0), _scalar(None))
    with pytest.raises(HTTPException) as exc:
        await approve_roadmap(
            roadmap_id=roadmap.id,
            body=RoadmapApproveRequest(),
            current_user={"user_id": str(roadmap.user_id)},
            db=db,
        )
    assert exc.value.status_code == 404


async def test_blog_title_unescapes_the_h1_text():
    from app.routers.roadmaps import _blog_title

    c = _campaign("blog")
    c.blog_html = "<h1>Fish &amp; chips &lt;3</h1>"
    assert _blog_title(c) == "Fish & chips <3"


async def test_sunday_2230_approve_schedules_every_post_with_overflow_on_monday():
    now = datetime(2026, 12, 13, 22, 30)  # the plan's Sunday, 22:30 UTC
    roadmap = _roadmap(week_start=MONDAY)
    kinds = ["blog", "linkedin", "linkedin", "linkedin", "x", "x", "x"]
    campaigns = [_campaign(k, created_offset=i) for i, k in enumerate(kinds)]
    response, jobs, _, _ = await _approve(
        roadmap, campaigns, connected=("wordpress", "linkedin", "x"), now=now,
    )
    assert response.scheduled_count == 7
    assert response.unscheduled_count == 0
    times = [c.scheduled_at for c in campaigns]
    assert all(t is not None for t in times)
    assert len(set(times)) == 7
    monday = sorted(t for t in times if t.date() == date(2026, 12, 14))
    assert monday and monday[0] == datetime(2026, 12, 14, 8, 0)
    assert all(t >= datetime(2026, 12, 13, 22, 35) for t in times)
    assert roadmap.week_start_date == MONDAY  # the plan's week was not over


def test_unscheduled_counts_a_waiting_post_with_targets_but_no_slot():
    from app.routers.roadmaps import _Plan

    li = _campaign("linkedin")
    plan = _Plan(week_start=MONDAY, eligible=[li], targets={li.id: ["linkedin"]}, schedule={})
    assert plan.unscheduled == [li]


async def test_approve_is_refused_for_a_blocked_plan_before_any_claim(_plan_not_blocked):
    """Batch 12 s37: a past_due, unpaid or canceled plan cannot schedule a week plan."""
    from app.routers.roadmaps import RoadmapApproveRequest, approve_roadmap

    user_id = uuid.uuid4()
    roadmap = SimpleNamespace(id=uuid.uuid4(), user_id=user_id, status=RoadmapStatus.ready)
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = roadmap
    db.execute = AsyncMock(return_value=result)
    _plan_not_blocked.side_effect = HTTPException(
        status_code=403, detail={"error": {"code": "PAYMENT_DUE", "message": "m", "detail": {"status": "past_due"}}}
    )
    body = RoadmapApproveRequest.model_construct()
    with pytest.raises(HTTPException) as exc:
        await approve_roadmap(roadmap.id, body, {"user_id": str(user_id)}, db)
    assert exc.value.status_code == 403
    assert _plan_not_blocked.await_args.args[0] == user_id
    # Only the ownership read ran: no claim update, no jobs.
    assert db.execute.await_count == 1
    db.commit.assert_not_awaited()
