"""How a publish ends: the Campaign's status, the job, and the Blog that follows it.

A Blog that cannot be written never fails the publish.
"""
import json
import uuid
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories.models import Job
from tests.waiting_runs import ending

ARTICLE = "app.services.articles.create_or_update_article_from_campaign"


def _campaign():
    return SimpleNamespace(
        id=uuid.uuid4(), client_id=uuid.uuid4(), blog_html="<h1>Title</h1><p>Body</p>", brain_dump="Some brain dump",
        voice_score=None, image_url=None, status="approved", scheduled_at=None, updated_at=None,
        excluded_platforms=[], github_pr_url=None,
    )


def _job(campaign, status="pending", job_type="publish"):
    return Job(id=uuid.uuid4(), job_type=job_type, status=status, campaign_id=campaign.id)


@contextmanager
def _worker(campaign, job, article=None, **patches):
    article = article or AsyncMock(return_value=None)
    with ExitStack() as stack:
        db = stack.enter_context(ending(campaign, job))
        stack.enter_context(patch("app.workers.publish.get_session_context", MagicMock(return_value=db)))
        stack.enter_context(patch("app.workers.publish.get_campaign", AsyncMock(return_value=campaign)))
        stack.enter_context(patch("app.workers.publish._remember_targets", AsyncMock()))
        stack.enter_context(patch(ARTICLE, article))
        for name, value in patches.items():
            stack.enter_context(patch(f"app.workers.publish.{name}", value))
        yield article


async def _publish(results, article=None):
    from app.workers.publish import run_publish

    campaign = _campaign()
    job = _job(campaign)
    with _worker(campaign, job, article, dispatch_publish=AsyncMock(return_value=results)) as article:
        await run_publish(job.id, campaign.id)
    return campaign, job, article


async def test_article_hook_failure_does_not_fail_publish_job():
    """If article service raises, the publish job must still complete successfully."""
    failing = AsyncMock(side_effect=RuntimeError("DB exploded"))
    campaign, job, article = await _publish({"wordpress": "success"}, failing)
    article.assert_awaited_once()
    assert (campaign.status, job.status) == ("published", "complete")


async def test_article_hook_failure_does_not_fail_github_direct_commit():
    """Article hook failure on GitHub direct-commit path must not raise."""
    from app.core.security import encrypt_credential
    from app.workers.publish import publish_github_job

    creds = {
        "installation_token": "tok",
        "expires_at": "2099-01-01T00:00:00Z",
        "repo_full_name": "owner/repo",
    }
    conn = MagicMock(platform="github_pages", encrypted_credentials=encrypt_credential(json.dumps(creds)))
    campaign = _campaign()
    job = _job(campaign)
    failing = AsyncMock(side_effect=RuntimeError("Article DB error"))
    with (
        _worker(
            campaign, job, failing,
            get_connections_for_client=AsyncMock(return_value=[conn]),
            _refresh_token_if_needed=AsyncMock(return_value=creds),
            generate_github_post_file=AsyncMock(return_value=("_posts/post.md", "content", "commit msg", "Title")),
        ),
        patch("app.workers.publish.github_integration.create_file_commit", AsyncMock(return_value="abc123")),
    ):
        await publish_github_job(job.id, campaign.id, mode="direct")
    failing.assert_awaited_once()
    assert (campaign.status, job.status) == ("published", "complete")
    assert json.loads(job.error_details)["commit_sha"] == "abc123"


@pytest.mark.parametrize("results", [
    {"wordpress": "success", "instagram": "skipped"},
    # X could not take the image and posted the text only.
    {"x": "success_text_only", "facebook_page": "success", "threads": "success", "instagram": "success"},
    {"wordpress": "success", "x": "success"},
])
async def test_a_publish_that_reached_every_platform_is_published_and_writes_the_blog(results):
    campaign, job, article = await _publish(results)
    assert (campaign.status, job.status) == ("published", "complete")
    assert json.loads(job.error_details) == results
    article.assert_awaited_once()


async def test_run_publish_partial_outcome_marks_partially_published():
    """One success + one failure -> campaign partially_published, job failed with results recorded."""
    campaign, job, article = await _publish({"x": "success", "linkedin": "boom"})
    # The job is failed so failed platforms remain visible for retry.
    assert (campaign.status, job.status) == ("partially_published", "failed")
    assert json.loads(job.error_details) == {"x": "success", "linkedin": "boom"}
    article.assert_not_called()


async def test_run_publish_all_skipped_marks_failed():
    """All platforms skipped → campaign failed (nothing was published)."""
    campaign, job, article = await _publish({"instagram": "skipped", "x": "skipped"})
    assert (campaign.status, job.status) == ("failed", "failed")
    article.assert_not_called()
