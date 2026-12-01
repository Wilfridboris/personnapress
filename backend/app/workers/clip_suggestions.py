"""Clip suggestion worker (Epic 31, Story 31.4).

BackgroundTask entry point: opens its own session (the request session is
closed before BackgroundTasks run) and runs the durable job in
``app/services/clipping/suggestion_job.py``, which owns every status change.
"""
import logging
import uuid

import sentry_sdk

from app.db.connection import AsyncSessionLocal
from app.services.clipping.suggestion_job import run_suggestion_job

logger = logging.getLogger(__name__)


async def run_clip_suggestions(job_id: uuid.UUID) -> None:
    try:
        async with AsyncSessionLocal() as db:
            await run_suggestion_job(db, job_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("run_clip_suggestions: unhandled error for job %s (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
