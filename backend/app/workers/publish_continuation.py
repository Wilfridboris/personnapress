"""Continuations of a durable video publish job (Story 29.3).

A video leg whose upload or platform processing outlasts one short run stops
with the result ``"processing"`` after the engine records
``meta.publish_continuation`` (what to do next, when, and for which ``jobs``
record). The worker that ran it keeps the SAME ``jobs`` record ``in_progress``
and calls ``schedule_publish_continuation``, which registers one APScheduler
date job ``publish_continue_{job_id}`` at the earliest ``next_run_at`` among
that job's pending legs. When it fires, ``run_publish_continuation``
re-dispatches only the legs that are due (through the same per-platform
dispatcher the retry uses, so every publisher check, the run claim,
``post_again_anyway`` and the attempt marker all apply), merges their results
into the job's results, and either schedules the next continuation or
finalizes the job and the Campaign status exactly like ``run_publish``.

Recovery: the APScheduler job store is the SQLAlchemy store (it survives a
plain restart), but a deploy can wipe it and a worker can die mid-slice.
``recover_publish_continuations`` runs as its own 2 minute APScheduler job
(``publish_continuation_recovery``): it finds pending legs whose continuation is
overdue by ``CONTINUATION_RECOVERY_GRACE_SECONDS`` with no live scheduler job
and schedules their job's continuation to run at once. A continuation already
running in this process is never started twice (``_RUNNING``).
"""

import json
import logging
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from app.db.connection import get_session_context
from app.db.repositories.campaign_posts import (
    PUBLISH_CONTINUATION_KEY,
    clear_publish_meta,
    list_campaign_posts_for_campaign,
    list_legs_with_continuation,
)
from app.db.repositories.jobs import get_job, update_job
from app.services import video_publish as vp
from app.services.publish_dispatch import PUBLISH_IN_PROGRESS_RESULT, PUBLISH_PROCESSING_RESULT

logger = logging.getLogger(__name__)

CONTINUATION_JOB_PREFIX = "publish_continue_"
# When a job is in flight but no leg recorded a time (should not happen), check again this soon.
CONTINUATION_FALLBACK_DELAY_SECONDS = 30
# A continuation that met the leg still claimed (a crashed run's lease, or a
# retry running now) tries again this soon.
CONTINUATION_CLAIMED_RETRY_SECONDS = 60
# Run legs due within this window together, instead of one APScheduler job each.
CONTINUATION_BATCH_WINDOW_SECONDS = 5
# A continuation whose dispatch keeps raising (campaign deleted, connection
# revoked, a bug) gives up after this many errors and closes the job failed.
CONTINUATION_MAX_ERRORS = 5
CONTINUATION_GAVE_UP = "Publishing stopped after repeated errors. Try publishing again."
RECOVERY_BATCH_LIMIT = 50

# Job ids whose continuation is running in this process (APScheduler removes a
# date job when it fires, so the sweep cannot see it as live).
_RUNNING: set[str] = set()


def continuation_job_id(job_id) -> str:
    return f"{CONTINUATION_JOB_PREFIX}{job_id}"


def _value(item) -> str:
    return item.value if hasattr(item, "value") else str(item)


def _continuation(leg) -> Optional[dict]:
    meta = leg.meta if isinstance(getattr(leg, "meta", None), dict) else {}
    record = meta.get(PUBLISH_CONTINUATION_KEY)
    return record if isinstance(record, dict) else None


def _next_run_at(record: dict) -> Optional[float]:
    value = record.get("next_run_at")
    return float(value) if isinstance(value, (int, float)) else None


def _job_legs(legs, job_id) -> list:
    """Pending legs whose continuation belongs to this job (stale or foreign rows ignored)."""
    wanted = str(job_id)
    return [
        leg for leg in legs
        if _value(getattr(leg, "status", "")) == "pending"
        and _continuation(leg) is not None
        and str(_continuation(leg).get("job_id")) == wanted
    ]


def _add_scheduler_job(job_id, campaign_id, run_at: float) -> None:
    from app.scheduler.scheduler import scheduler

    scheduler.add_job(
        run_publish_continuation,
        trigger="date",
        run_date=datetime.fromtimestamp(run_at, tz=timezone.utc),
        args=[str(job_id), str(campaign_id)],
        id=continuation_job_id(job_id),
        replace_existing=True,
        misfire_grace_time=3600,
    )


async def schedule_publish_continuation(db, job_id, campaign_id, *, delay_seconds: Optional[float] = None) -> float:
    """Register (or move) the job's single continuation; returns its Unix run time."""
    now = vp.wall_now()
    if delay_seconds is not None:
        run_at = now + delay_seconds
    else:
        legs = _job_legs(await list_campaign_posts_for_campaign(db, campaign_id), job_id)
        times = [t for t in (_next_run_at(_continuation(leg)) for leg in legs) if t is not None]
        run_at = min(times) if times else now + CONTINUATION_FALLBACK_DELAY_SECONDS
    run_at = max(run_at, now + 1)
    _add_scheduler_job(job_id, campaign_id, run_at)
    logger.info("publish continuation scheduled job=%s campaign=%s in=%ds", job_id, campaign_id, int(run_at - now))
    return run_at


async def _clear_job_continuations(db, legs) -> None:
    for leg in legs:
        try:
            await clear_publish_meta(
                db, campaign_id=leg.campaign_id, platform=_value(leg.platform),
                post_format=_value(leg.post_format), keys=(PUBLISH_CONTINUATION_KEY,),
            )
        except Exception:
            logger.warning("could not clear a stale publish continuation", exc_info=True)


async def run_publish_continuation(job_id_str: str, campaign_id_str: str) -> None:
    """APScheduler entry point: continue the in-flight legs of one publish job."""
    try:
        job_id = UUID(str(job_id_str))
        campaign_id = UUID(str(campaign_id_str))
    except (ValueError, AttributeError):
        logger.error("run_publish_continuation: invalid ids job=%r campaign=%r", job_id_str, campaign_id_str)
        return
    key = str(job_id)
    if key in _RUNNING:
        logger.info("run_publish_continuation: job=%s already running here", job_id)
        return
    _RUNNING.add(key)
    try:
        await _continue(job_id, campaign_id)
    finally:
        _RUNNING.discard(key)


async def _continue(job_id: UUID, campaign_id: UUID) -> None:
    from app.services.publishing import dispatch_publish_for_platform, has_publish_continuation
    from app.workers.publish import finalize_publish_results

    async with get_session_context() as db:
        job = await get_job(db, job_id)
        legs = _job_legs(await list_campaign_posts_for_campaign(db, campaign_id), job_id)
        if job is None or job.status != "in_progress":
            # The job is closed (or gone): its legs are not in flight any more.
            logger.info("run_publish_continuation: job=%s is not in progress, clearing its continuations", job_id)
            await _clear_job_continuations(db, legs)
            return
        try:
            results: dict = json.loads(job.error_details or "{}")
        except (TypeError, ValueError):
            results = {}
        now = vp.wall_now()
        in_flight = {_value(leg.platform): _continuation(leg) for leg in legs}
        # Platforms the job reports as processing, plus legs of this job in
        # flight that the results do not mention (the first run died before it
        # stored them). A platform without a continuation any more (finished
        # or failed by another run) is dispatched once so its result lands here.
        candidates = {p for p, v in results.items() if v == PUBLISH_PROCESSING_RESULT} | set(in_flight)
        targets = sorted(
            p for p in candidates
            if p not in in_flight
            or (_next_run_at(in_flight[p]) or 0) <= now + CONTINUATION_BATCH_WINDOW_SECONDS
        )
        for platform in candidates - set(targets):
            results[platform] = PUBLISH_PROCESSING_RESULT
        claimed = False
        try:
            with vp.publish_job_context(job_id):
                for platform in targets:
                    result = await dispatch_publish_for_platform(db, campaign_id, platform)
                    if result.get(platform) == PUBLISH_IN_PROGRESS_RESULT and platform in in_flight:
                        # A crashed run's lease (or a retry running now) holds the leg.
                        results[platform] = PUBLISH_PROCESSING_RESULT
                        claimed = True
                        continue
                    results.update(result)
        except Exception as exc:
            errors = int(getattr(job, "attempt_count", 0) or 0) + 1
            logger.error("run_publish_continuation failed job=%s error=%d: %s", job_id, errors, type(exc).__name__,
                         exc_info=True)
            if errors >= CONTINUATION_MAX_ERRORS:
                for platform in targets:
                    if results.get(platform) == PUBLISH_PROCESSING_RESULT:
                        results[platform] = CONTINUATION_GAVE_UP
                await _clear_job_continuations(db, legs)
                if not has_publish_continuation(results):
                    await finalize_publish_results(db, job_id, campaign_id, results)
                    return
            await update_job(db, job_id, status="in_progress", error_details=json.dumps(results),
                             attempt_count=errors)
            await db.commit()
            await schedule_publish_continuation(db, job_id, campaign_id, delay_seconds=CONTINUATION_CLAIMED_RETRY_SECONDS)
            return
        if has_publish_continuation(results):
            await update_job(db, job_id, status="in_progress", error_details=json.dumps(results))
            await db.commit()
            await schedule_publish_continuation(
                db, job_id, campaign_id,
                delay_seconds=CONTINUATION_CLAIMED_RETRY_SECONDS if claimed else None,
            )
            return
        await finalize_publish_results(db, job_id, campaign_id, results)


async def recover_publish_continuations() -> int:
    """Re-schedule overdue continuations that lost their APScheduler job. Never raises.

    Returns the number of jobs re-scheduled. A leg's continuation is overdue
    when ``next_run_at + CONTINUATION_RECOVERY_GRACE_SECONDS`` has passed, no
    ``publish_continue_{job_id}`` job is live, and it is not running here.
    Each recovered job is scheduled to run at once (never awaited serially, so
    one long upload slice cannot hold the sweep). A leg recorded without a job
    id (a run outside a worker) has its continuation cleared, so the status
    surface stops reporting it in flight; a retry starts it again.
    """
    from app.scheduler.scheduler import scheduler

    recovered = 0
    try:
        now = vp.wall_now()
        async with get_session_context() as db:
            legs = await list_legs_with_continuation(
                db, overdue_before=now - vp.CONTINUATION_RECOVERY_GRACE_SECONDS, limit=RECOVERY_BATCH_LIMIT
            )
            due: dict[str, str] = {}
            orphans = []
            for leg in legs:
                record = _continuation(leg)
                if record is None:
                    continue
                if (_next_run_at(record) or 0) + vp.CONTINUATION_RECOVERY_GRACE_SECONDS > now:
                    continue
                job_id = record.get("job_id")
                if not job_id:
                    orphans.append(leg)
                    continue
                if str(job_id) in _RUNNING or scheduler.get_job(continuation_job_id(job_id)) is not None:
                    continue
                due[str(job_id)] = str(leg.campaign_id)
            if orphans:
                logger.warning("publish continuation recovery: clearing %d continuation(s) without a job", len(orphans))
                await _clear_job_continuations(db, orphans)
        for job_id, campaign_id in due.items():
            try:
                _add_scheduler_job(job_id, campaign_id, vp.wall_now() + 1)
                recovered += 1
            except Exception:
                logger.error("publish continuation recovery failed job=%s", job_id, exc_info=True)
        if recovered:
            logger.warning("publish continuation recovery: re-scheduled %d job(s)", recovered)
    except Exception:
        logger.error("publish continuation recovery failed", exc_info=True)
    return recovered
