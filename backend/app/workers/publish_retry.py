"""Retry worker for single-platform publish failures."""

import json
import logging
from uuid import UUID

from app.db.connection import get_session_context
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.jobs import get_job, read_scheduled_platforms, update_job
from app.db.repositories.models import utcnow
from app.services.publish_results import INTERRUPTED_RESULT, failure_result, is_lasting_result, result_for_each
from app.services.publishing import (
    dispatch_publish_for_platform,
    has_publish_continuation,
    has_publish_in_flight,
)
from app.services.post_formats import excluded_platforms
from app.services.video_publish import publish_job_context
from app.services.youtube_publish import WaitFirst
from app.workers.publish import finalize_publish_results, hold_publish_for_continuation
from app.workers.running_publishes import tracked

logger = logging.getLogger(__name__)


@tracked
async def run_publish_retry(job_id: UUID, campaign_id: UUID, platform: str) -> None:
    """BackgroundTask: retry publishing for a single failed platform."""
    async with get_session_context() as db:
        await update_job(db, job_id, status="in_progress", started_at=utcnow())
        await db.commit()
        result = None
        # Registered until the outcome is written (see run_publish).
        with publish_job_context(job_id):
            try:
                if await get_job(db, job_id) is None:
                    logger.error("run_publish_retry: job %s not found", job_id)
                    return
                result = await dispatch_publish_for_platform(db, campaign_id, platform)
                await _record(db, job_id, campaign_id, platform, result)
            except Exception as exc:
                logger.error("Fatal retry error job=%s: %s", job_id, exc, exc_info=True)
                try:
                    await db.rollback()  # After a failed query nothing else can be written.
                    # A post that is out stays out, whatever failed after it.
                    await _record(
                        db, job_id, campaign_id, platform,
                        result if result is not None else {platform: failure_result(exc)},
                    )
                except Exception:
                    # The job stays open, and ``publish_continuation`` closes it from what the post recorded.
                    logger.exception("Failed to record how the retry ended for job=%s", job_id)


async def _record(db, job_id: UUID, campaign_id: UUID, platform: str, result: dict) -> None:
    """Merge the retried platform's result into the results the job holds, and close the job."""
    job = await get_job(db, job_id)
    existing = json.loads(job.error_details or "{}")
    campaign = await get_campaign(db, campaign_id)
    # Story 34-20: a platform removed from the Campaign is not a destination any more, so its
    # old failure goes. That its post is out, or may be, stays known and never counts.
    removed = excluded_platforms(campaign)
    # When the whole publish had failed, its other posts did not go out either: each keeps the reason.
    targets = (job.result or {}).get("targets") if isinstance(job.result, dict) else None
    named = targets if isinstance(targets, list) else read_scheduled_platforms(job) or []
    existing = result_for_each(existing, [p for p in named if p not in removed], INTERRUPTED_RESULT)
    merged = {
        **{key: value for key, value in existing.items() if key not in removed or is_lasting_result(value)}, **result,
    }
    if isinstance(result.get(platform), WaitFirst) and job.attempt_count:
        job.attempt_count -= 1  # "wait until tomorrow" uses up no attempt (Story 32-5)
    if has_publish_continuation(merged):
        # A video leg is uploading or processing (Story 29.3), this one
        # or another leg of the same job (Epic 29 retro FN-1): the job
        # continues later; never derive a status or close it yet.
        await hold_publish_for_continuation(db, job_id, campaign_id, merged)
        return
    if has_publish_in_flight(result):
        # Another run holds this leg's publish claim and owns its
        # outcome: record the plain token, but never derive a Campaign
        # status (or a failed leg) from a result that is not final.
        logger.info("run_publish_retry: %s already being published campaign=%s", platform, campaign_id)
        await update_job(db, job_id, status="failed", error_details=json.dumps(merged), completed_at=utcnow())
        await db.commit()
        return
    # The results stay on a complete job too: they say where the posts already are.
    await finalize_publish_results(db, job_id, campaign_id, merged, final=True)
