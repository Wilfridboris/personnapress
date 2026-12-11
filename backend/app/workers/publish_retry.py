"""Retry worker for single-platform publish failures."""

import json
import logging
from uuid import UUID

from app.db.connection import get_session_context
from app.db.repositories.campaigns import get_campaign, update_campaign_status
from app.db.repositories.jobs import get_job, update_job
from app.db.repositories.models import CampaignStatus, utcnow
from app.services.articles import create_or_update_article_from_campaign
from app.services.publishing import (
    derive_campaign_status,
    dispatch_publish_for_platform,
    has_publish_continuation,
    has_publish_in_flight,
)
from app.services.post_formats import excluded_platforms
from app.services.video_publish import publish_job_context
from app.workers.publish import hold_publish_for_continuation

logger = logging.getLogger(__name__)


async def run_publish_retry(job_id: UUID, campaign_id: UUID, platform: str) -> None:
    """BackgroundTask: retry publishing for a single failed platform."""
    async with get_session_context() as db:
        await update_job(db, job_id, status="in_progress", started_at=utcnow())
        await db.commit()
        try:
            job = await get_job(db, job_id)
            if job is None:
                logger.error("run_publish_retry: job %s not found", job_id)
                return
            existing = json.loads(job.error_details or "{}")
            # Story 34-20: a platform removed from the Campaign is not a
            # destination any more, so its old result never counts again.
            try:
                removed = excluded_platforms(await get_campaign(db, campaign_id))
            except Exception:
                logger.warning("could not read the removed platforms of campaign=%s", campaign_id, exc_info=True)
                removed = frozenset()
            existing = {key: value for key, value in existing.items() if key not in removed}
            # Registered until the outcome is written (see run_publish).
            with publish_job_context(job_id):
                result = await dispatch_publish_for_platform(db, campaign_id, platform)
                merged = {**existing, **result}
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
                    await update_job(
                        db, job_id, status="failed", error_details=json.dumps(merged), completed_at=utcnow()
                    )
                    await db.commit()
                    return
                campaign_status = derive_campaign_status(merged)

                if campaign_status == CampaignStatus.published:
                    await update_campaign_status(db, campaign_id, campaign_status.value)
                    await update_job(db, job_id, status="complete", error_details=None, completed_at=utcnow())
                    await db.commit()
                    campaign = await get_campaign(db, campaign_id)
                    if campaign is not None:
                        try:
                            await create_or_update_article_from_campaign(db, campaign)
                            await db.commit()
                        except Exception:
                            logger.error("Article creation failed for campaign=%s", campaign_id, exc_info=True)
                else:
                    await update_campaign_status(db, campaign_id, campaign_status.value)
                    await update_job(
                        db,
                        job_id,
                        status="failed",
                        error_details=json.dumps(merged),
                        completed_at=utcnow(),
                    )
                await db.commit()
        except Exception as exc:
            logger.error("Fatal retry error job=%s: %s", job_id, exc, exc_info=True)
            try:
                await update_campaign_status(db, campaign_id, "failed")
                await update_job(
                    db,
                    job_id,
                    status="failed",
                    error_details=json.dumps({platform: f"Unexpected error: {str(exc)[:100]}"}),
                    completed_at=utcnow(),
                )
                await db.commit()
            except Exception:
                logger.exception("Failed to record retry error for job=%s", job_id)
