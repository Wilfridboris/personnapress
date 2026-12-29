"""Tests for POST /api/v1/campaigns/{id}/publish/retry endpoint."""
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.waiting_runs import waiting


@pytest.fixture(autouse=True)
def _wordpress_is_connected():
    connected = [MagicMock(platform="wordpress")]
    with patch("app.routers.publishing.get_connections_for_client", AsyncMock(return_value=connected)):
        yield


@pytest.fixture(autouse=True)
def _trial_gate_open():
    """The routes now call check_trial_not_expired before the code under test.

    It locks the Subscription row through the DB session, which these mocks do
    not model; the trial gate has its own tests, so it is opened here.
    """
    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        # Epic 29 retro FN-1: the route checks the legs for a publish in flight.
        patch("app.routers.publishing.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        # No older publish job: the results are those of the job a test gives.
        patch("app.routers.publishing.get_last_publish_results", AsyncMock(return_value={})),
        patch("app.routers.publishing.get_finished_publish_job", AsyncMock(return_value=None)),
        waiting(),
    ):
        yield

def _make_campaign(client_id=None, status="failed"):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = client_id or uuid.uuid4()
    c.status = status
    return c


def _make_client(user_id=None, client_id=None):
    cl = MagicMock()
    cl.id = client_id or uuid.uuid4()
    cl.user_id = user_id or uuid.uuid4()
    return cl


def _make_job(job_id=None, campaign_id=None, attempt_count=0, error_details=None, status="failed"):
    j = MagicMock()
    j.id = job_id or uuid.uuid4()
    j.campaign_id = campaign_id
    j.attempt_count = attempt_count
    j.error_details = error_details or json.dumps({"wordpress": "WordPress returned 401 â€” check your Application Password"})
    j.status = status
    return j


async def test_retry_publish_success():
    from app.routers.publishing import retry_platform_publish

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id, attempt_count=0)
    db = AsyncMock()
    db.commit = AsyncMock()
    db.add = MagicMock()
    background_tasks = MagicMock()
    background_tasks.add_task = MagicMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
    ):
        from app.routers.publishing import RetryRequest
        result = await retry_platform_publish(
            campaign_id=campaign.id,
            body=RetryRequest(platform="wordpress"),
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert "job_id" in result
    assert result["job_id"] == str(job.id)
    assert job.attempt_count == 1
    db.commit.assert_called_once()
    background_tasks.add_task.assert_called_once()


async def test_retry_a_partially_published_campaign():
    """A partial publish (one platform live, one cut off) offers a retry of the other."""
    from app.routers.publishing import retry_platform_publish, RetryRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="partially_published")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id, error_details=json.dumps({"x": "interrupted", "instagram": "success"}))
    db = AsyncMock()
    db.add = MagicMock()
    background_tasks = MagicMock()
    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
    ):
        result = await retry_platform_publish(
            campaign_id=campaign.id, body=RetryRequest(platform="x"), background_tasks=background_tasks,
            current_user={"user_id": str(user_id)}, db=db,
        )
    assert result["job_id"] == str(job.id)
    background_tasks.add_task.assert_called_once()


@pytest.mark.parametrize("status", ["published", "approved", "pending_approval"])
async def test_retry_refused_for_other_statuses(status):
    from app.routers.publishing import retry_platform_publish, RetryRequest
    from fastapi import HTTPException

    user_id = uuid.uuid4()
    campaign = _make_campaign(status=status)
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await retry_platform_publish(
                campaign_id=campaign.id, body=RetryRequest(platform="x"), background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc_info.value.status_code == 400


@pytest.mark.parametrize("result", ["success", "success_text_only", "already_published"])
async def test_retry_refused_for_any_platform_that_posted(result):
    from app.routers.publishing import retry_platform_publish, RetryRequest
    from fastapi import HTTPException

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="partially_published")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id, error_details=json.dumps({"x": result, "linkedin": "boom"}))
    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await retry_platform_publish(
                campaign_id=campaign.id, body=RetryRequest(platform="x"), background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc_info.value.status_code == 400


@pytest.mark.parametrize("job_status", ["pending", "in_progress"])
async def test_retry_refused_while_a_publish_is_running(job_status):
    from app.routers.publishing import retry_platform_publish, RetryRequest
    from fastapi import HTTPException

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="failed")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id, error_details=json.dumps({"x": "retrying"}), status=job_status)
    background_tasks = MagicMock()
    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await retry_platform_publish(
                campaign_id=campaign.id, body=RetryRequest(platform="x"), background_tasks=background_tasks,
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc_info.value.status_code == 409
    background_tasks.add_task.assert_not_called()


async def test_retry_wrong_campaign_status():
    from app.routers.publishing import retry_platform_publish, RetryRequest
    from fastapi import HTTPException

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="published")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await retry_platform_publish(
                campaign_id=campaign.id,
                body=RetryRequest(platform="wordpress"),
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "INVALID_STATUS_TRANSITION"


async def test_retry_max_retries():
    from app.routers.publishing import retry_platform_publish, RetryRequest
    from fastapi import HTTPException

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="failed")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id, attempt_count=3)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await retry_platform_publish(
                campaign_id=campaign.id,
                body=RetryRequest(platform="wordpress"),
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "MAX_RETRIES_REACHED"


async def test_retry_ownership():
    from app.routers.publishing import retry_platform_publish, RetryRequest
    from fastapi import HTTPException

    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    campaign = _make_campaign(status="failed")
    client = _make_client(user_id=other_user_id, client_id=campaign.client_id)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await retry_platform_publish(
                campaign_id=campaign.id,
                body=RetryRequest(platform="wordpress"),
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404


async def test_retry_already_published_platform():
    from app.routers.publishing import retry_platform_publish, RetryRequest
    from fastapi import HTTPException

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="failed")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    # LinkedIn succeeded, wordpress failed
    error_details = json.dumps({"linkedin": "success", "wordpress": "WordPress returned 401"})
    job = _make_job(campaign_id=campaign.id, attempt_count=0, error_details=error_details)
    db = AsyncMock()

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await retry_platform_publish(
                campaign_id=campaign.id,
                body=RetryRequest(platform="linkedin"),
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "PLATFORM_ALREADY_PUBLISHED"


async def _retry(body, clear, result="outcome_unknown", legs=()):
    from app.routers.publishing import retry_platform_publish

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id, error_details=json.dumps({"x": result}))
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.publishing.list_campaign_posts_for_campaign", AsyncMock(return_value=list(legs))),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
        patch("app.routers.publishing.clear_publish_attempt", clear),
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock()),
    ):
        await retry_platform_publish(
            campaign_id=campaign.id,
            body=body,
            background_tasks=MagicMock(),
            current_user={"user_id": str(user_id)},
            db=db,
        )
    return campaign


async def test_retry_post_again_anyway_clears_the_attempt_marker():
    from app.routers.publishing import RetryRequest

    clear = AsyncMock(return_value=1)
    campaign = await _retry(RetryRequest(platform="x", post_again_anyway=True), clear)
    clear.assert_awaited_once()
    assert clear.await_args.kwargs == {"campaign_id": campaign.id, "platform": "x"}


async def test_plain_retry_keeps_the_attempt_marker():
    from app.routers.publishing import RetryRequest

    clear = AsyncMock()
    await _retry(RetryRequest(platform="x"), clear, result="x returned 500: down")
    clear.assert_not_awaited()


async def test_plain_retry_of_an_unknown_result_is_refused():
    from fastapi import HTTPException
    from app.routers.publishing import RetryRequest

    clear = AsyncMock()
    with pytest.raises(HTTPException) as refused:
        await _retry(RetryRequest(platform="x"), clear)
    assert refused.value.status_code == 409 and refused.value.detail["error"]["code"] == "OUTCOME_UNKNOWN"
    clear.assert_not_awaited()


@pytest.mark.parametrize("meta,says", [
    ({"publish_continuation": {"job_id": "j"}}, "A video is still being processed."),
    ({"publish_claim": {"token": "t", "expires_at": 4102444800}}, "A post of this Campaign is still being sent."),
])
async def test_a_retry_says_what_it_has_to_wait_for(meta, says):
    from types import SimpleNamespace

    from fastapi import HTTPException
    from app.routers.publishing import RetryRequest

    leg = SimpleNamespace(platform="x", status="pending", post_format="feed", meta=meta)
    with pytest.raises(HTTPException) as refused:
        await _retry(RetryRequest(platform="x"), AsyncMock(), result="x returned 500: down", legs=[leg])
    assert refused.value.detail["error"]["message"].startswith(says)


@pytest.mark.parametrize("job_status", ["pending", "in_progress"])
async def test_publish_now_and_schedule_refused_while_a_publish_is_open(job_status):
    from fastapi import HTTPException
    from app.routers import publishing as routes

    open_job = _make_job(status=job_status)
    with patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=open_job)):
        with pytest.raises(HTTPException) as exc_info:
            await routes._refuse_while_publishing(AsyncMock(), uuid.uuid4())
    assert exc_info.value.status_code == 409


@pytest.mark.parametrize("job", [None, "complete", "failed"])
async def test_publish_allowed_when_no_publish_is_open(job):
    from app.routers import publishing as routes

    found = None if job is None else _make_job(status=job)
    with patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=found)):
        await routes._refuse_while_publishing(AsyncMock(), uuid.uuid4())


async def test_publish_now_refused_while_a_publish_is_scheduled():
    from fastapi import HTTPException
    from app.routers import publishing as routes

    with patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=_make_job(status="scheduled"))):
        with pytest.raises(HTTPException) as exc_info:
            await routes._refuse_while_publishing(AsyncMock(), uuid.uuid4())
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "PUBLISH_SCHEDULED"


async def test_publish_now_locks_the_campaign_row_before_checking():
    from app.routers import publishing as routes

    db = AsyncMock()
    with patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=None)):
        await routes._refuse_while_publishing(db, uuid.uuid4())
    sql = str(db.execute.await_args_list[0].args[0])
    assert "FOR UPDATE" in sql and "campaigns" in sql


async def test_post_again_anyway_marks_the_job_pending_before_clearing_the_marker():
    """The job is open (and the lock's transaction committed) before the marker commit frees the lock."""
    from app.routers.publishing import retry_platform_publish, RetryRequest

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="failed")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id, error_details=json.dumps({"wordpress": "outcome_unknown"}))
    order = []
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock(side_effect=lambda: order.append(("commit", job.status)))

    async def clear(*_a, **_k):
        order.append(("clear", job.status))
        return 1

    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
        patch("app.routers.publishing.clear_publish_attempt", clear),
    ):
        await retry_platform_publish(
            campaign_id=campaign.id, body=RetryRequest(platform="wordpress", post_again_anyway=True),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert order[0] == ("commit", "pending") and order[1] == ("clear", "pending")


async def test_cancel_refused_once_the_scheduled_publish_started():
    from fastapi import HTTPException
    from app.db.repositories.models import Job
    from app.routers import publishing as routes

    user_id = uuid.uuid4()
    campaign = _make_campaign(status="approved")
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    started = Job(job_type="scheduled_publish", status="in_progress", campaign_id=campaign.id)
    started.id = uuid.uuid4()
    with (
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.services.campaign_schedule.open_publish", AsyncMock(return_value=started)),
        patch("app.routers.publishing._locked_job", AsyncMock(return_value=started)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await routes.cancel_scheduled_publish(campaign.id, {"user_id": str(user_id)}, AsyncMock())
    assert exc_info.value.status_code == 409
