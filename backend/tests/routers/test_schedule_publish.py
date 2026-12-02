"""Tests for schedule/cancel publish endpoints."""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

@pytest.fixture(autouse=True)
def _no_open_publish():
    """No other publish of the campaign is open (the routes refuse a second one)."""
    from unittest.mock import AsyncMock, patch

    with patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=None)):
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
    j.status = "scheduled"  # what get_scheduled_job returns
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
        patch("app.routers.publishing.create_job", AsyncMock(return_value=job)),
        patch("app.routers.publishing.update_campaign_scheduled_at", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.scheduler", mock_scheduler),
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
        patch("app.routers.publishing.create_job", AsyncMock(return_value=_make_job(campaign_id=campaign.id))),
        patch("app.routers.publishing.update_campaign_scheduled_at", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.scheduler", mock_scheduler),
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
        patch("app.routers.publishing.create_job", create_job_mock),
        patch("app.routers.publishing.scheduler", mock_scheduler),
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
        patch("app.routers.publishing.get_scheduled_job", AsyncMock(return_value=job)),
        patch("app.routers.publishing.update_campaign_scheduled_at", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.scheduler", mock_scheduler),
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
        patch("app.routers.publishing.create_job", AsyncMock(return_value=job)),
        patch("app.routers.publishing.update_campaign_scheduled_at", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.scheduler", mock_scheduler),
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
        patch("app.routers.publishing.get_scheduled_job", AsyncMock(return_value=None)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await cancel_scheduled_publish(
                campaign_id=campaign.id,
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404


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
        patch("app.routers.publishing.get_scheduled_job", AsyncMock(return_value=job)),
        patch("app.routers.publishing.update_campaign_scheduled_at", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.scheduler", mock_scheduler),
    ):
        result = await reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=new_at),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert "job_id" in result
    assert "scheduled_at" in result
    mock_scheduler.reschedule_job.assert_called_once()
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
    """reschedule_job is called instead of add_job, so no second job row is created."""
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
        patch("app.routers.publishing.get_scheduled_job", AsyncMock(return_value=job)),
        patch("app.routers.publishing.update_campaign_scheduled_at", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.scheduler", mock_scheduler),
    ):
        await reschedule_campaign_publish(
            campaign_id=campaign.id,
            body=ScheduleRequest(scheduled_at=_future_dt() + timedelta(hours=2)),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    # reschedule_job used (not add_job), so no extra job row
    mock_scheduler.reschedule_job.assert_called_once()
    mock_scheduler.add_job.assert_not_called()
