"""Recording transcription worker (Epic 31, Story 31.3).

BackgroundTask entry point: opens its own session (the request session is
closed before BackgroundTasks run) and runs the durable job in
``app/services/transcription/job.py``, which owns every status change.
"""
import logging
import uuid

import sentry_sdk

from app.db.connection import AsyncSessionLocal
from app.services.transcription.job import run_transcription_job

logger = logging.getLogger(__name__)


async def run_recording_transcription(job_id: uuid.UUID) -> None:
    try:
        async with AsyncSessionLocal() as db:
            await run_transcription_job(db, job_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("run_recording_transcription: unhandled error for job %s (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
