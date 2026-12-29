"""Tests for run_publish_retry success-logic with skipped/already_published results."""
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.db.repositories.models import Job
from tests.waiting_runs import ending


async def _retry(platform, before, result, status="failed", **rows):
    """The retry of one platform of a job that holds the results ``before``. ``result``: what the platform answers."""
    from app.workers.publish_retry import run_publish_retry

    campaign = SimpleNamespace(
        id=uuid.uuid4(), client_id=uuid.uuid4(), status=status, scheduled_at=None, updated_at=None,
        excluded_platforms=[],
    )
    job = Job(id=uuid.uuid4(), job_type="publish", status="pending", campaign_id=campaign.id,
              error_details=json.dumps(before))
    article = AsyncMock(return_value=None)
    with (
        ending(campaign, job, **rows) as db,
        patch("app.workers.publish_retry.get_session_context", MagicMock(return_value=db)),
        patch("app.workers.publish_retry.dispatch_publish_for_platform", AsyncMock(return_value={platform: result})),
        patch("app.workers.publish_retry.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.articles.create_or_update_article_from_campaign", article),
    ):
        await run_publish_retry(job.id, campaign.id, platform)
    return campaign, job, article


async def test_run_publish_retry_already_published_in_existing_does_not_block_success():
    """already_published in existing results must not prevent a successful retry."""
    campaign, job, article = await _retry("wordpress", {"instagram": "already_published"}, "success")
    assert (campaign.status, job.status) == ("published", "complete")
    article.assert_awaited_once()


async def test_run_publish_retry_skipped_in_existing_does_not_block_success():
    """skipped in existing results must not prevent a successful retry."""
    campaign, _job, _article = await _retry("wordpress", {"instagram": "skipped"}, "success")
    assert campaign.status == "published"


async def test_run_publish_retry_all_skipped_stays_failed():
    """If new result is only skipped (and nothing previously succeeded), stay failed."""
    campaign, job, article = await _retry("instagram", {}, "skipped")
    assert (campaign.status, job.status) == ("failed", "failed")
    article.assert_not_called()


async def test_run_publish_retry_real_failure_stays_failed():
    """A real platform error string must still result in failed status."""
    campaign, _job, _article = await _retry(
        "instagram", {"instagram": "Instagram returned 400"}, "Instagram returned 400")
    assert campaign.status == "failed"


async def test_run_publish_retry_text_only_marks_published():
    """success_text_only from the retry must be treated as a success (prior divergence fix)."""
    campaign, job, _article = await _retry("x", {"x": "X returned 503"}, "success_text_only")
    assert (campaign.status, job.status) == ("published", "complete")


async def test_run_publish_retry_partial_outcome_marks_partially_published():
    """A still-failing platform alongside a prior success -> partially_published."""
    campaign, job, _article = await _retry("x", {"linkedin": "success", "x": "X returned 401"}, "X returned 401")
    assert (campaign.status, job.status) == ("partially_published", "failed")


async def test_run_publish_retry_success_keeps_every_result():
    """The results stay on the complete job: they say where the posts already are."""
    _campaign, job, _article = await _retry(
        "wordpress", {"x": "success", "wordpress": "WordPress returned 401"}, "success")
    assert job.status == "complete"
    assert json.loads(job.error_details) == {"x": "success", "wordpress": "success"}


async def test_a_retry_while_other_runs_wait_leaves_the_campaign_approved():
    """Story 36-6a: the platform of the first run is out now, the other posts still wait for their time."""
    later = Job(id=uuid.uuid4(), job_type="scheduled_publish", status="scheduled")
    campaign, job, article = await _retry(
        "linkedin", {"linkedin": "LinkedIn returned 500"}, "success", status="approved", waits=[later])
    assert (campaign.status, job.status) == ("approved", "complete")
    article.assert_awaited_once()  # the first run that worked puts the Blog live
