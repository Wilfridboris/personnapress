"""Tests for POST /api/v1/campaigns/{id}/publish/retry endpoint."""
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest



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


async def _retry(body, clear):
    from app.routers.publishing import retry_platform_publish

    user_id = uuid.uuid4()
    campaign = _make_campaign()
    client = _make_client(user_id=user_id, client_id=campaign.client_id)
    job = _make_job(campaign_id=campaign.id, error_details=json.dumps({"x": "outcome_unknown"}))
    db = AsyncMock()
    db.add = MagicMock()
    with (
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
    await _retry(RetryRequest(platform="x"), clear)
    clear.assert_not_awaited()
