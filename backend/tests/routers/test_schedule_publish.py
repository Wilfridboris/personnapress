"""Tests for schedule/cancel publish endpoints."""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.db.repositories.models import Article
from tests.waiting_runs import waiting

@pytest.fixture(autouse=True)
def _no_open_publish():
    """No other publish of the campaign is open (the routes refuse a second one)."""
    from unittest.mock import AsyncMock, patch

    with (
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_last_publish_results", AsyncMock(return_value={})),
        patch("app.routers.publishing.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        waiting(),
    ):
        yield



@pytest.fixture(autouse=True)
def _reschedule_gate_clear():
    """Epic 29 retro FN-6: reschedule runs the publish gate; clear by default here."""
    with patch("app.routers.publishing.validate_campaign_for_publish", AsyncMock(return_value=[])):
        yield


def _make_campaign(client_id=None, status="approved", scheduled_at=None):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = client_id or uuid.uuid4()
    c.status = status
    c.scheduled_at = scheduled_at
    return c


def _make_client(user_id=None, client_id=None):
    cl = MagicMock()
    cl.id = client_id or uuid.uuid4()
    cl.user_id = user_id or uuid.uuid4()
    return cl


def _make_job(job_id=None, campaign_id=None):
    j = MagicMock()
    j.id = job_id or uuid.uuid4()
    j.campaign_id = campaign_id
    j.scheduled_at = None
    j.status = "scheduled"  # it waits for its time
    return j


def _future_dt() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=2)


def _past_dt() -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=1)


# ── Schedule endpoint ────────────────────────────────────────────────────────

async def test_schedule_publish_success():
    from app.routers.publishing import schedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    db = AsyncMock()
    db.commit = AsyncMock()
    mock_scheduler = MagicMock()
    scheduled_at = _future_dt()

    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.validate_campaign_for_publish", AsyncMock(return_value=[])),
        patch("app.services.campaign_schedule.create_job", AsyncMock(return_value=job)),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        result = await schedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=scheduled_at),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert "job_id" in result
    assert "scheduled_at" in result
    db.commit.assert_called_once()
    mock_scheduler.add_job.assert_called_once()


async def test_scheduled_run_time_is_utc_whatever_the_machine_time_zone(monkeypatch):
    """A naive UTC time read as local time fired schedules hours late on a non-UTC host."""
    import os
    import time

    from app.routers.publishing import schedule_campaign_publish, ScheduleRequest

    if hasattr(time, "tzset"):
        monkeypatch.setenv("TZ", "America/New_York")
        time.tzset()
    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    mock_scheduler = MagicMock()
    scheduled_at = _future_dt()
    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.validate_campaign_for_publish", AsyncMock(return_value=[])),
        patch("app.services.campaign_schedule.create_job", AsyncMock(return_value=_make_job(campaign_id=campaign.id))),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        await schedule_campaign_publish(
            campaign_id=campaign.id, body=ScheduleRequest(scheduled_at=scheduled_at),
            current_user={"user_id": str(user_id)}, db=AsyncMock(),
        )
    if hasattr(time, "tzset"):
        monkeypatch.delenv("TZ")
        time.tzset()
    run_date = mock_scheduler.add_job.call_args.kwargs["trigger"].run_date
    assert run_date.utcoffset() == timedelta(0)
    assert abs((run_date - scheduled_at).total_seconds()) < 1


async def test_schedule_publish_past_time():
    from app.routers.publishing import schedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await schedule_campaign_publish(
                campaign_id=campaign.id,
                body=ScheduleRequest(scheduled_at=_past_dt()),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "SCHEDULED_TIME_IN_PAST"


async def test_schedule_publish_not_approved():
    from app.routers.publishing import schedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="pending_approval")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await schedule_campaign_publish(
                campaign_id=campaign.id,
                body=ScheduleRequest(scheduled_at=_future_dt()),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "INVALID_STATUS_TRANSITION"


async def test_schedule_publish_format_validation_failed_422():
    """A leg with a Phase 1 violation blocks scheduling with 422 and schedules nothing."""
    from app.routers.publishing import schedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    db = AsyncMock()
    db.commit = AsyncMock()
    mock_scheduler = MagicMock()
    create_job_mock = AsyncMock()

    violations = [
        {
            "platform": "x",
            "post_format": "thread",
            "messages": ["Thread post 3 is over the 280 character limit for X."],
        }
    ]

    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.validate_campaign_for_publish", AsyncMock(return_value=violations)),
        patch("app.services.campaign_schedule.create_job", create_job_mock),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await schedule_campaign_publish(
                campaign_id=campaign.id,
                body=ScheduleRequest(scheduled_at=_future_dt()),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 422
    detail = exc_info.value.detail["error"]
    assert detail["code"] == "FORMAT_VALIDATION_FAILED"
    assert detail["violations"] == violations
    assert "Thread post 3 is over the 280 character limit for X." in detail["message"]
    # Nothing scheduled: no job, no scheduler registration, no commit.
    create_job_mock.assert_not_awaited()
    mock_scheduler.add_job.assert_not_called()
    db.commit.assert_not_called()


@pytest.fixture(autouse=True)
def no_waiting_blog():
    """No Campaign here has a scheduled Blog, unless a test says so (tests/db/test_article_schedule_postgres.py)."""
    with (
        patch("app.routers.publishing.lock_waiting_article", AsyncMock(return_value=None)),
        patch("app.services.campaign_review.lock_waiting_article", AsyncMock(return_value=None)),
    ):
        yield


# ── Cancel endpoint ──────────────────────────────────────────────────────────

async def test_cancel_schedule_success():
    from app.routers.publishing import cancel_scheduled_publish

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    db = AsyncMock()
    db.commit = AsyncMock()
    db.delete = AsyncMock()
    mock_scheduler = MagicMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        waiting(job),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        result = await cancel_scheduled_publish(
            campaign_id=campaign.id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result["status"] == "approved"
    mock_scheduler.remove_job.assert_called_once_with(str(job.id))
    db.delete.assert_called_once_with(job)
    db.commit.assert_called_once()


async def test_schedule_with_platform_filter():
    """POST with platforms filter passes platforms list as third APScheduler job arg."""
    from app.routers.publishing import schedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    db = AsyncMock()
    db.commit = AsyncMock()
    mock_scheduler = MagicMock()
    scheduled_at = _future_dt()

    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.validate_campaign_for_publish", AsyncMock(return_value=[])),
        patch("app.services.campaign_schedule.create_job", AsyncMock(return_value=job)),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        await schedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=scheduled_at, platforms=["linkedin"]),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    mock_scheduler.add_job.assert_called_once()
    call_kwargs = mock_scheduler.add_job.call_args
    args_passed = call_kwargs.kwargs.get("args") or call_kwargs.args[1] if len(call_kwargs.args) > 1 else call_kwargs.kwargs.get("args")
    # APScheduler args: [job_id_str, campaign_id_str, platforms_list]
    add_job_args = mock_scheduler.add_job.call_args[1]["args"]
    assert add_job_args[2] == ["linkedin"]


async def test_cancel_schedule_not_found():
    from app.routers.publishing import cancel_scheduled_publish

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        waiting(None),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await cancel_scheduled_publish(
                campaign_id=campaign.id,
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404


def _waiting_article(at):
    return Article(client_id=uuid.uuid4(), slug="a", title="T", html="<p>x</p>", status="hidden", scheduled_at=at)


@pytest.mark.parametrize("social", [True, False])
async def test_cancel_drops_the_blog_too(social):
    from app.routers.publishing import cancel_scheduled_publish

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id) if social else None
    article = _waiting_article(datetime(2030, 1, 1))
    db = AsyncMock()
    db.add = MagicMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        waiting(job),
        patch("app.services.campaign_review.lock_waiting_article", AsyncMock(return_value=article)),
        patch("app.scheduler.scheduler.scheduler", MagicMock()),
    ):
        await cancel_scheduled_publish(campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db)

    assert article.scheduled_at is None and article.status == "hidden"
    assert db.delete.await_count == int(social)
    db.commit.assert_awaited_once()


# ── Reschedule endpoint ──────────────────────────────────────────────────────

async def test_reschedule_moves_job_and_updates_scheduled_at():
    """reschedule_campaign_publish moves the APScheduler job and updates scheduled_at."""
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    old_at = _future_dt()
    campaign = _make_campaign(scheduled_at=old_at)
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    db = AsyncMock()
    db.commit = AsyncMock()
    mock_scheduler = MagicMock()
    mock_scheduler.get_job.return_value = None  # treat as no existing args
    new_at = _future_dt() + timedelta(hours=1)

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        waiting(job),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        result = await reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=new_at),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert "job_id" in result
    assert "scheduled_at" in result
    mock_scheduler.add_job.assert_called_once()
    db.commit.assert_called_once()
    # job row's scheduled_at updated
    assert job.scheduled_at is not None


async def test_reschedule_past_time_rejected():
    """reschedule to a past time returns SCHEDULED_TIME_IN_PAST."""
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(scheduled_at=_future_dt())
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        waiting(_make_job(campaign_id=campaign.id)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await reschedule_campaign_publish(
                campaign_id=campaign.id,
                body=ScheduleRequest(scheduled_at=_past_dt()),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "SCHEDULED_TIME_IN_PAST"


async def test_reschedule_non_scheduled_campaign_rejected():
    """reschedule on a campaign that is not scheduled returns NOT_SCHEDULED."""
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(scheduled_at=None)  # no scheduled_at
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await reschedule_campaign_publish(
                campaign_id=campaign.id,
                body=ScheduleRequest(scheduled_at=_future_dt()),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "NOT_SCHEDULED"


async def test_reschedule_no_duplicate_job_row():
    """The waiting job itself moves: no second job row, and its one trigger is replaced."""
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(scheduled_at=_future_dt())
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    db = AsyncMock()
    db.commit = AsyncMock()
    mock_scheduler = MagicMock()
    mock_scheduler.get_job.return_value = None

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        waiting(job),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        await reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=_future_dt() + timedelta(hours=2)),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert {call.args[0] for call in db.add.call_args_list} == {job, campaign}
    mock_scheduler.add_job.assert_called_once()
    trigger = mock_scheduler.add_job.call_args.kwargs
    assert trigger["id"] == str(job.id) and trigger["replace_existing"] is True


@pytest.mark.parametrize("status,social,moved", [
    ("approved", True, True),
    ("approved", False, True),
    ("published", False, True),  # the social posts went out first
    ("pending_approval", False, False),
])
async def test_reschedule_moves_the_blog_too(status, social, moved):
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    old_at, new_at = datetime(2030, 1, 1), datetime(2030, 2, 1, tzinfo=timezone.utc)
    campaign = _make_campaign(scheduled_at=old_at if social else None)
    campaign.status = status
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    article = _waiting_article(old_at)
    db = AsyncMock()
    db.add = MagicMock()
    mock_scheduler = MagicMock()
    mock_scheduler.get_job.return_value = None

    async def move():
        return await reschedule_campaign_publish(
            campaign_id=campaign.id, body=ScheduleRequest(scheduled_at=new_at),
            current_user={"user_id": str(user_id)}, db=db,
        )

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock()),
        waiting(job if social else None),
        patch("app.routers.publishing.validate_campaign_for_publish", AsyncMock(return_value=[])),
        patch("app.routers.publishing.lock_waiting_article", AsyncMock(return_value=article)),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        if moved:
            result = await move()
            assert result["job_id"] == (str(job.id) if social else None)
        else:
            with pytest.raises(HTTPException) as exc_info:
                await move()
            assert exc_info.value.detail["error"]["code"] == "NOT_SCHEDULED"
    assert article.scheduled_at == (datetime(2030, 2, 1) if moved else old_at)
    assert mock_scheduler.add_job.call_count == int(social)


# ── Stored platform list (spec-fix-campaign-publish-readiness) ────────────────

def _schedule_patches(campaign, client, job, mock_scheduler):
    return (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.validate_campaign_for_publish", AsyncMock(return_value=[])),
        patch("app.services.campaign_schedule.create_job", AsyncMock(return_value=job)),
        waiting(job),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    )


async def _run_with(patches, coro_factory):
    from contextlib import ExitStack

    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        return await coro_factory()


@pytest.mark.parametrize(
    "platforms, expected",
    [(["instagram", "linkedin"], ["instagram", "linkedin"]), (None, [])],
)
async def test_schedule_stores_the_platform_list_on_the_job(platforms, expected):
    from app.routers.publishing import schedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    job.result = {"other": 1}
    await _run_with(
        _schedule_patches(campaign, client, job, MagicMock()),
        lambda: schedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=_future_dt(), platforms=platforms),
            current_user={"user_id": str(user_id)},
            db=AsyncMock(),
        ),
    )
    assert job.result == {"other": 1, "scheduled_platforms": expected, "schedule_id": job.result["schedule_id"]}


async def test_reschedule_keeps_the_stored_platform_list():
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(scheduled_at=_future_dt())
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    job.result = {"scheduled_platforms": ["instagram"]}
    mock_scheduler = MagicMock()
    # APScheduler disagrees; the stored list wins.
    mock_scheduler.get_job.return_value = MagicMock(args=[str(job.id), str(campaign.id), ["x"]])
    await _run_with(
        _schedule_patches(campaign, client, job, mock_scheduler),
        lambda: reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=_future_dt() + timedelta(hours=1)),
            current_user={"user_id": str(user_id)},
            db=AsyncMock(),
        ),
    )
    assert job.result == {"scheduled_platforms": ["instagram"]}
    assert mock_scheduler.add_job.call_args.kwargs["args"][2] == ["instagram"]


async def test_reschedule_of_an_older_job_stores_the_apscheduler_list():
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(scheduled_at=_future_dt())
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    job.result = None
    mock_scheduler = MagicMock()
    mock_scheduler.get_job.return_value = MagicMock(args=[str(job.id), str(campaign.id), ["linkedin"]])
    await _run_with(
        _schedule_patches(campaign, client, job, mock_scheduler),
        lambda: reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=_future_dt() + timedelta(hours=1)),
            current_user={"user_id": str(user_id)},
            db=AsyncMock(),
        ),
    )
    assert job.result == {"scheduled_platforms": ["linkedin"]}


async def test_reschedule_with_a_new_list_stores_it():
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(scheduled_at=_future_dt())
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    job.result = {"scheduled_platforms": ["instagram"]}
    await _run_with(
        _schedule_patches(campaign, client, job, MagicMock()),
        lambda: reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(
                scheduled_at=_future_dt() + timedelta(hours=1), platforms=["x", "linkedin"]
            ),
            current_user={"user_id": str(user_id)},
            db=AsyncMock(),
        ),
    )
    assert job.result == {"scheduled_platforms": ["x", "linkedin"]}


# ── GET /campaigns/{id} returns the scheduled platforms ──────────────────────

def _detail_campaign(scheduled_at):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.brain_dump = "A brain dump long enough for the test."
    for attr in (
        "blog_html", "x_post", "linkedin_post", "image_url", "image_alt", "voice_score",
        "rejection_reason", "github_pr_url", "roadmap_id", "target_word_count",
        "article_template", "generation_mode", "client_name", "generation_job_status",
        "instagram_caption", "facebook_post", "threads_post", "origin",
    ):
        setattr(c, attr, None)
    c.status = "approved"
    c.scheduled_at = scheduled_at
    c.image_regen_count = 0
    c.campaign_type = "social_only"
    c.skip_image = False
    c.created_at = datetime.now(timezone.utc)
    c.updated_at = datetime.now(timezone.utc)
    return c


async def _get_detail(campaign, scheduled_job, aps_job=None, aps_error=False):
    from app.routers.campaigns import get_campaign_by_id

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    db = AsyncMock()
    article_result = MagicMock()
    article_result.first.return_value = None
    db.execute = AsyncMock(return_value=article_result)
    mock_scheduler = MagicMock()
    if aps_error:
        mock_scheduler.get_job.side_effect = RuntimeError("scheduler down")
    else:
        mock_scheduler.get_job.return_value = aps_job
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.get_publish_job_for_campaign", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.get_published_platforms_for_campaigns", AsyncMock(return_value={})),
        waiting(scheduled_job),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        return await get_campaign_by_id(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )


async def test_get_campaign_returns_the_stored_scheduled_platforms():
    campaign = _detail_campaign(_future_dt())
    job = _make_job(campaign_id=campaign.id)
    job.result = {"scheduled_platforms": ["instagram", "linkedin"], "targets": []}
    result = await _get_detail(campaign, job)
    assert result.scheduled_platforms == ["instagram", "linkedin"]


async def test_get_campaign_returns_an_empty_list_for_all_connected():
    campaign = _detail_campaign(_future_dt())
    job = _make_job(campaign_id=campaign.id)
    job.result = {"scheduled_platforms": []}
    result = await _get_detail(campaign, job)
    assert result.scheduled_platforms == []


async def test_get_campaign_falls_back_to_the_apscheduler_args_for_an_older_job():
    campaign = _detail_campaign(_future_dt())
    job = _make_job(campaign_id=campaign.id)
    job.result = None
    aps_job = MagicMock(args=[str(job.id), str(campaign.id), []])
    result = await _get_detail(campaign, job, aps_job=aps_job)
    assert result.scheduled_platforms == []


async def test_get_campaign_returns_none_when_the_apscheduler_lookup_fails():
    campaign = _detail_campaign(_future_dt())
    job = _make_job(campaign_id=campaign.id)
    job.result = None
    result = await _get_detail(campaign, job, aps_error=True)
    assert result.scheduled_platforms is None


async def test_get_campaign_returns_none_when_not_scheduled():
    campaign = _detail_campaign(None)
    result = await _get_detail(campaign, None)
    assert result.scheduled_platforms is None


async def test_get_campaign_reads_apscheduler_none_platforms_as_all_connected():
    campaign = _detail_campaign(_future_dt())
    job = _make_job(campaign_id=campaign.id)
    job.result = None
    aps_job = MagicMock(args=[str(job.id), str(campaign.id), None])
    result = await _get_detail(campaign, job, aps_job=aps_job)
    assert result.scheduled_platforms == []


def test_set_scheduled_platforms_replaces_a_non_dict_result():
    from app.db.repositories.jobs import set_scheduled_platforms

    job = _make_job()
    job.result = ["unexpected", "list"]
    set_scheduled_platforms(job, ["x"])
    assert job.result == {"scheduled_platforms": ["x"]}


async def test_reschedule_of_an_older_job_without_apscheduler_args_stores_nothing():
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(scheduled_at=_future_dt())
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    job.result = None
    mock_scheduler = MagicMock()
    mock_scheduler.get_job.return_value = None
    await _run_with(
        _schedule_patches(campaign, client, job, mock_scheduler),
        lambda: reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=_future_dt() + timedelta(hours=1)),
            current_user={"user_id": str(user_id)},
            db=AsyncMock(),
        ),
    )
    # Unknown list: nothing guessed is stored, the run still goes to all connected.
    assert job.result is None
    assert mock_scheduler.add_job.call_args.kwargs["args"][2] == []


async def test_reschedule_reregisters_a_lost_job_with_the_stored_list():
    from apscheduler.jobstores.base import JobLookupError
    from app.routers.publishing import reschedule_campaign_publish, ScheduleRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(scheduled_at=_future_dt())
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id)
    job.result = {"scheduled_platforms": ["instagram"]}
    mock_scheduler = MagicMock()
    mock_scheduler.remove_job.side_effect = JobLookupError(str(job.id))
    await _run_with(
        _schedule_patches(campaign, client, job, mock_scheduler),
        lambda: reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=_future_dt() + timedelta(hours=1)),
            current_user={"user_id": str(user_id)},
            db=AsyncMock(),
        ),
    )
    mock_scheduler.add_job.assert_called_once()
    assert mock_scheduler.add_job.call_args.kwargs["args"][2] == ["instagram"]
    assert job.result == {"scheduled_platforms": ["instagram"]}


async def test_approve_roadmap_stores_the_platform_list_on_each_scheduled_job():
    from app.routers.roadmaps import approve_roadmap, RoadmapApproveRequest
    from app.db.repositories.models import RoadmapStatus

    user_id = uuid.uuid4()
    roadmap = MagicMock()
    roadmap.id = uuid.uuid4()
    roadmap.status = RoadmapStatus.ready
    roadmap.week_start_date = datetime.now(timezone.utc).date()
    campaign = MagicMock()
    campaign.id = uuid.uuid4()
    campaign.status = "pending_approval"
    campaign.scheduled_at = None
    campaign.blog_html = None
    campaign.linkedin_post = "A LinkedIn post"

    roadmap_result = MagicMock()
    roadmap_result.scalar_one_or_none.return_value = roadmap
    claim_result = MagicMock()
    claim_result.rowcount = 1
    campaigns_result = MagicMock()
    campaigns_result.scalars.return_value.all.return_value = [campaign]
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[roadmap_result, claim_result, campaigns_result])
    db.add = MagicMock()

    job = _make_job(campaign_id=campaign.id)
    job.result = None
    mock_scheduler = MagicMock()
    with (
        patch("app.routers.roadmaps.check_trial_not_expired", AsyncMock()),
        patch("app.routers.roadmaps.distribute_schedule", return_value={campaign.id: _future_dt()}),
        patch("app.routers.roadmaps.get_client", AsyncMock(return_value=MagicMock(roadmap_config=None))),
        patch("app.routers.roadmaps.get_connections_for_client", AsyncMock(return_value=[MagicMock(platform="linkedin")])),
        patch("app.routers.roadmaps.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set())),
        # Batch 13: the post legs and videos are read in their own query (a feed post here).
        patch("app.routers.roadmaps.load_post_video_states", AsyncMock(return_value={})),
        patch("app.routers.roadmaps.waiting_articles_by_campaign", AsyncMock(return_value={})),
        waiting(made=[job]),
        patch("app.services.campaign_schedule.create_job", AsyncMock(return_value=job)),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
    ):
        response = await approve_roadmap(
            roadmap_id=roadmap.id,
            body=RoadmapApproveRequest(excluded_campaign_ids=[]),
            current_user={"user_id": str(user_id)},
            db=db,
        )
    assert response.scheduled_count == 1
    # Never [] (every connected account): the LinkedIn post goes to LinkedIn only.
    assert job.result["scheduled_platforms"] == ["linkedin"]
    assert mock_scheduler.add_job.call_args.kwargs["args"][2] == ["linkedin"]
    assert mock_scheduler.add_job.call_args.kwargs["misfire_grace_time"] == 3600
