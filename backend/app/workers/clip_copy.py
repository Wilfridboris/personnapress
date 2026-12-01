"""Clip Campaign post text worker (Epic 31, Story 31.10).

BackgroundTask entry point: opens its own session (the request session is
closed before BackgroundTasks run) and runs the durable job in
``app/services/clipping/clip_copy.py``, which owns every status change.
"""
import logging
import uuid

import sentry_sdk

from app.db.connection import AsyncSessionLocal
from app.services.clipping.clip_copy import run_clip_copy

logger = logging.getLogger(__name__)


async def run_clip_copy_generation(job_id: uuid.UUID) -> None:
    try:
        async with AsyncSessionLocal() as db:
            await run_clip_copy(job_id, db)
    except Exception as exc:  # noqa: BLE001
        logger.error("run_clip_copy_generation: unhandled error for job %s (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
