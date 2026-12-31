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
    PUBLISH_CHECKPOINT_KEY,
    PUBLISH_CONTINUATION_KEY,
    clear_publish_meta,
    list_campaign_posts_for_campaign,
    list_legs_with_continuation,
    list_stranded_publish_legs,
    set_publish_failure,
    set_publish_meta,
)
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.jobs import (
    get_finished_publish_job,
    get_job,
    read_scheduled_platforms,
    update_job,
)
from app.services import campaign_schedule
from app.services import video_publish as vp
from app.db.repositories.campaign_posts import (
    PUBLISH_CHECKPOINT_KEY as _CHECKPOINT_KEY,
    PUBLISH_CONTINUATION_KEY as _CONTINUATION_KEY,
)
from app.db.repositories.models import utcnow
from app.services.publish_dispatch import PUBLISH_IN_PROGRESS_RESULT, PUBLISH_PROCESSING_RESULT
from app.services.publish_results import request_began
from app.services import youtube_publish
from app.workers.running_publishes import tracked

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
# FN-4: the continuation's own error count, in the leg's continuation record.
CONTINUATION_ERRORS_FIELD = "errors"
# FN-1: a leg in flight whose job was closed under it.
#: Result of a leg whose publish run was cut off (an API restart or crash).
PUBLISH_INTERRUPTED_RESULT = "interrupted"
#: An open publish job is only judged after this long, so a run that has just
#: started (its job is marked before the run registers) is never touched.
INTERRUPTED_GRACE_SECONDS = 120
CONTINUATION_STRANDED = "Publishing stopped before the video finished, so it was not posted. Try publishing again."
# FN-2: the leg's format changed while its video was publishing.
CONTINUATION_FORMAT_CHANGED = (
    "The post format changed while the video was publishing, so it was not posted. Publish again to post it."
)
# FN-2 (C5): the campaign was deleted or moved out of a publishable state.
CONTINUATION_CAMPAIGN_CHANGED = (
    "Publishing stopped because the campaign changed while the video was publishing. Publish again when it is approved."
)
# A job a continuation may still run under: ``pending`` while a retry is queued.
_OPEN_JOB_STATUSES = frozenset({"in_progress", "pending"})
# Campaign states a continuation may publish in: approved (first publish),
# published (a re-publish), partially_published and failed (a retry).
_PUBLISHABLE_CAMPAIGN_STATUSES = frozenset({"approved", "published", "partially_published", "failed"})
# A pending leg with recorded steps and no continuation, untouched this long,
# was stranded by a closed job (FN-1 recovery).
STRANDED_IDLE_SECONDS = 30 * 60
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


async def _clear_job_continuations(db, legs, keys=(PUBLISH_CONTINUATION_KEY,)) -> None:
    for leg in legs:
        try:
            await clear_publish_meta(
                db, campaign_id=leg.campaign_id, platform=_value(leg.platform),
                post_format=_value(leg.post_format), keys=keys,
            )
        except Exception:
            logger.warning("could not clear a stale publish continuation", exc_info=True)


def _error_count(leg) -> int:
    try:
        return int((_continuation(leg) or {}).get(CONTINUATION_ERRORS_FIELD) or 0)
    except (TypeError, ValueError):
        return 0


async def _record_errors(db, legs, errors: int) -> None:
    """Write the continuation error count into each due leg's record (FN-4)."""
    for leg in legs:
        record = _continuation(leg)
        if record is None:
            continue
        try:
            await set_publish_meta(
                db, campaign_id=leg.campaign_id, platform=_value(leg.platform),
                post_format=_value(leg.post_format), key=PUBLISH_CONTINUATION_KEY,
                value={**record, CONTINUATION_ERRORS_FIELD: errors},
            )
        except Exception:
            logger.warning("could not record a continuation error count", exc_info=True)


@tracked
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


def _format_changed(leg) -> bool:
    """True when the leg's platform or format no longer matches its continuation (FN-2).

    A record written before the fix carries neither field and cannot be checked.
    """
    record = _continuation(leg) or {}
    recorded_format = record.get("post_format")
    recorded_platform = record.get("platform")
    if recorded_format is not None and str(recorded_format) != _value(leg.post_format):
        return True
    return recorded_platform is not None and str(recorded_platform) != _value(leg.platform)


def _results_of(job) -> dict:
    try:
        results = json.loads(getattr(job, "error_details", None) or "{}")
    except (TypeError, ValueError):
        results = {}
    return results if isinstance(results, dict) else {}


async def _is_on_youtube(db, platform: str, campaign_id) -> bool:
    """True when YouTube has this Short's video, so it is published whatever stopped the wait (Story 32-5)."""
    return platform == youtube_publish.PLATFORM and await youtube_publish.settle(db, campaign_id)


async def _fail_stranded_legs(db, job, campaign_id, legs, reason: str = None) -> None:
    """Fail legs whose job closed while they were in flight, and fold that into the job (FN-1).

    Each leg is marked failed with a plain reason (so the retry surface offers
    it), its durable state is cleared, the job's results record the reason, and
    the Campaign is settled again from those results, unless a newer publish decided it.
    """
    from app.workers.publish import finalize_publish_results

    reason = reason or CONTINUATION_STRANDED
    results = _results_of(job)
    for leg in legs:
        platform = _value(leg.platform)
        try:
            if await _is_on_youtube(db, platform, leg.campaign_id):
                results[platform] = "success"
                continue
            await set_publish_failure(
                db, campaign_id=leg.campaign_id, platform=platform, post_format=_value(leg.post_format),
                reason=reason,
            )
            await clear_publish_meta(
                db, campaign_id=leg.campaign_id, platform=platform, post_format=_value(leg.post_format),
                keys=(PUBLISH_CONTINUATION_KEY, PUBLISH_CHECKPOINT_KEY),
            )
        except Exception:
            logger.warning("could not fail a stranded publish leg platform=%s", platform, exc_info=True)
            continue
        results[platform] = reason
    if job is not None and legs:
        if await campaign_schedule.is_superseded(db, job):
            await campaign_schedule.close_job_only(
                db, job, await campaign_schedule.lock_campaign(db, campaign_id), results)
            await db.commit()
        else:
            await finalize_publish_results(db, job.id, campaign_id, results, final=True)
    logger.warning("publish continuation: failed %d stranded leg(s) campaign=%s", len(legs), campaign_id)


async def _continue(job_id: UUID, campaign_id: UUID) -> None:
    from app.services.publishing import dispatch_publish_for_platform, has_publish_continuation
    from app.workers.publish import finalize_publish_results

    async with get_session_context() as db:
        job = await get_job(db, job_id)
        legs = _job_legs(await list_campaign_posts_for_campaign(db, campaign_id), job_id)
        if job is None:
            logger.info("run_publish_continuation: job=%s is gone, clearing its continuations", job_id)
            await _clear_job_continuations(db, legs)
            return
        if job.status not in _OPEN_JOB_STATUSES:
            # FN-1: the job was closed (by a retry finalizing merged results,
            # say) while these legs were still in flight. Never leave them
            # pending forever: fail them plainly so a retry is offered.
            logger.warning("run_publish_continuation: job=%s is %s with legs in flight", job_id, job.status)
            await _fail_stranded_legs(db, job, campaign_id, legs)
            return
        campaign = await get_campaign(db, campaign_id)
        campaign_status = _value(getattr(campaign, "status", "")) if campaign is not None else None
        if campaign_status not in _PUBLISHABLE_CAMPAIGN_STATUSES:
            # FN-2 (C5): the campaign was deleted or moved back to an editable
            # or closed state. Dispatch nothing; close the job without
            # touching the Campaign status the user set. Approving it settles it.
            logger.warning("run_publish_continuation: campaign=%s is %s, stopping job=%s",
                           campaign_id, campaign_status, job_id)
            await _clear_job_continuations(db, legs)
            results = _results_of(job)
            for platform in [_value(leg.platform) for leg in legs]:
                on_youtube = await _is_on_youtube(db, platform, campaign_id)
                results[platform] = "success" if on_youtube else CONTINUATION_CAMPAIGN_CHANGED
            await finalize_publish_results(db, job_id, campaign_id, results, final=True)
            return
        results = _results_of(job)
        # FN-2: a leg whose format changed since its continuation was written
        # is not this job's leg any more; never dispatch the new format here.
        changed = [leg for leg in legs if _format_changed(leg)]
        if changed:
            for leg in changed:
                logger.warning(
                    "run_publish_continuation: format changed, dropping continuation job=%s platform=%s",
                    job_id, _value(leg.platform),
                )
                results[_value(leg.platform)] = CONTINUATION_FORMAT_CHANGED
            await _clear_job_continuations(db, changed, keys=(PUBLISH_CONTINUATION_KEY, PUBLISH_CHECKPOINT_KEY))
            legs = [leg for leg in legs if leg not in changed]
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
                    if isinstance(result.get(platform), youtube_publish.WaitFirst) and job.attempt_count:
                        job.attempt_count -= 1  # "wait until tomorrow" uses up no attempt
        except Exception as exc:
            # FN-4: continuation errors are counted in the legs' continuation
            # records, never in ``jobs.attempt_count`` (the manual retry cap).
            # The engine writes a fresh record (no count) after a good slice.
            target_legs = [leg for leg in legs if _value(leg.platform) in targets]
            errors = max((_error_count(leg) for leg in target_legs), default=0) + 1
            logger.error("run_publish_continuation failed job=%s error=%d: %s", job_id, errors, type(exc).__name__,
                         exc_info=True)
            if errors >= CONTINUATION_MAX_ERRORS:
                for platform in targets:
                    if results.get(platform) == PUBLISH_PROCESSING_RESULT:
                        on_youtube = await _is_on_youtube(db, platform, campaign_id)
                        results[platform] = "success" if on_youtube else CONTINUATION_GAVE_UP
                # FN-10: only the legs that were due give up; the others keep
                # their own wait and deadline.
                await _clear_job_continuations(db, target_legs)
                if not has_publish_continuation(results):
                    await finalize_publish_results(db, job_id, campaign_id, results)
                    return
            else:
                await _record_errors(db, target_legs, errors)
            await update_job(db, job_id, status="in_progress", error_details=json.dumps(results))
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


async def _recover_stranded_legs(db, now: float) -> int:
    """Fail pending legs left without a continuation by a closed job (FN-1 recovery rule).

    Before the fix a retry could close the job while a video leg was still
    processing; the leg's continuation then found the job closed, cleared
    itself and left the leg pending forever. Such a leg has recorded steps or
    an upload checkpoint, no continuation, no live claim, and has not moved for
    ``STRANDED_IDLE_SECONDS``. It is failed with a plain reason only when no
    publish of the campaign is open and the last job about this platform either reports it as
    ``processing`` or closed as complete without results (the retry path).
    Never raises; returns the number of legs failed.
    """
    try:
        idle_before = datetime.fromtimestamp(now - STRANDED_IDLE_SECONDS, tz=timezone.utc).replace(tzinfo=None)
        legs = await list_stranded_publish_legs(db, idle_before=idle_before, now_epoch=now, limit=RECOVERY_BATCH_LIMIT)
    except Exception:
        logger.error("publish continuation recovery: stranded leg lookup failed", exc_info=True)
        return 0
    by_campaign: dict = {}
    for leg in legs:
        by_campaign.setdefault(leg.campaign_id, []).append(leg)
    failed = 0
    for campaign_id, campaign_legs in by_campaign.items():
        try:
            if await campaign_schedule.open_publish(db, campaign_id) is not None:
                continue
            for leg in campaign_legs:
                platform = _value(leg.platform)
                job = await get_finished_publish_job(db, campaign_id, platform)
                if job is not None and (
                    _results_of(job).get(platform) == PUBLISH_PROCESSING_RESULT
                    or (job.status == "complete" and not job.error_details)
                ):
                    await _fail_stranded_legs(db, job, campaign_id, [leg])
                    failed += 1
        except Exception:
            logger.error("publish continuation recovery: could not settle campaign=%s", campaign_id, exc_info=True)
    return failed


#: Result values that say nothing final about a platform (it was still going).
#: Any other value, success or error, is the platform's final result.
_OPEN_RESULTS = frozenset({"", "retrying", PUBLISH_IN_PROGRESS_RESULT, PUBLISH_PROCESSING_RESULT})
_NOTHING_SENT = "Publishing did not start, so nothing was posted. Publish again."
_UNKNOWN_GENERAL = (
    "Publishing stopped before it finished. Check each account for posts that went out, then publish again."
)


def _owned(leg, now_epoch: float) -> bool:
    """True when someone still owns this leg: an unexpired claim, or a pending video continuation."""
    meta = leg.meta if isinstance(getattr(leg, "meta", None), dict) else {}
    claim = meta.get("publish_claim")
    if isinstance(claim, dict):
        try:
            if float(claim.get("expires_at") or 0) > now_epoch:
                return True
        except (TypeError, ValueError):
            pass
    # A pending leg with a continuation is in flight (its recovery reschedules it).
    # An upload checkpoint alone is not: a crash can leave one behind, and a
    # retry resumes the upload from it.
    return _value(getattr(leg, "status", "")) == "pending" and bool(meta.get(_CONTINUATION_KEY))


def _never_sent(legs, job_started_at) -> bool:
    """The platform's post holds proof that this job was cut off before it sent anything (Story 36-6a).

    Every publisher of a social post claims the post, and writes ``publish_attempt`` right before the
    request that makes it public. A run that got further leaves that attempt, a recorded step, or a post
    without the claim. So a claim of this run with none of them means that no such request was made.
    A blog has no post row, and one the customer chose to post again may be live from before: no proof.
    YouTube is asked for access before the claim, so there a post without the claim is proof as well.
    """
    metas = [leg.meta if isinstance(getattr(leg, "meta", None), dict) else {} for leg in legs]
    pending = [m for leg, m in zip(legs, metas) if _value(getattr(leg, "status", "")) == "pending"]
    if job_started_at is None or len(pending) != 1 or any(request_began(m) or m.get("publish_progress") for m in metas):
        return False
    if _value(legs[0].platform) == youtube_publish.PLATFORM:
        return True
    claim = pending[0].get("publish_claim")
    try:
        ends = float(claim["expires_at"])
    except (KeyError, TypeError, ValueError):
        return False
    return ends > job_started_at.replace(tzinfo=timezone.utc).timestamp()


def interrupted_results(
    job_results: dict,
    legs,
    targets,
    *,
    job_started_at,
    never_started: bool,
    now_epoch: float,
) -> Optional[dict]:
    """Final per-platform results for a publish job whose run was cut off, or None to leave it.

    None while anyone still owns a leg (see ``_owned``). A ``processing``
    result is judged by the leg like any open result: the continuation that
    would finish it is gone. ``targets`` are the platforms the job was for. A platform
    keeps a final result the job already holds. Otherwise:

    - its post is published: ``success`` (or ``already_published`` when it
      was published before this job started);
    - the run never started: ``interrupted`` (nothing was sent);
    - the engine recorded steps and no attempt is open: ``interrupted`` (a
      retry resumes after the recorded steps, nothing is sent twice);
    - the post proves that nothing was sent (``_never_sent``): ``interrupted``;
    - anything else, including a recorded attempt or a publisher that keeps
      no step record: ``outcome_unknown``, so the user checks the account
      before choosing to post again. A plain retry is never offered without
      proof that nothing went out.
    """
    results = {k: v for k, v in dict(job_results).items() if k != "general"}
    if any(_owned(leg, now_epoch) for leg in legs):
        return None
    by_platform: dict[str, list] = {}
    for leg in legs:
        by_platform.setdefault(_value(leg.platform), []).append(leg)
    platforms = set(targets) | set(results)
    for name, platform_legs in by_platform.items():
        for leg in platform_legs:
            meta = leg.meta if isinstance(getattr(leg, "meta", None), dict) else {}
            if _value(getattr(leg, "status", "")) == "pending" and (
                meta.get("publish_progress") or isinstance(meta.get("publish_attempt"), dict)
            ):
                platforms.add(name)
    for platform in sorted(platforms):
        if platform in results and results[platform] not in _OPEN_RESULTS:
            continue
        platform_legs = by_platform.get(platform, [])
        published = [leg for leg in platform_legs if _value(getattr(leg, "status", "")) == "published"]
        pending = [leg for leg in platform_legs if _value(getattr(leg, "status", "")) == "pending"]
        if published:
            at = getattr(published[0], "published_at", None)
            results[platform] = (
                "already_published" if job_started_at is not None and at is not None and at < job_started_at else "success"
            )
            continue
        if never_started:
            results[platform] = PUBLISH_INTERRUPTED_RESULT
            continue
        metas = [leg.meta if isinstance(leg.meta, dict) else {} for leg in pending]
        if any(isinstance(m.get("publish_attempt"), dict) for m in metas):
            results[platform] = "outcome_unknown"
        elif any(m.get("publish_progress") for m in metas) or _never_sent(platform_legs, job_started_at):
            results[platform] = PUBLISH_INTERRUPTED_RESULT
        else:
            results[platform] = "outcome_unknown"
    if not results:
        results["general"] = _NOTHING_SENT if never_started else _UNKNOWN_GENERAL
    return results


def _job_targets(job) -> list[str]:
    """The platforms the job was for, as recorded when it was created or started.

    Never guessed from the connections: a guess would offer a retry on a
    platform the run never meant to touch (or had already reached). A run that
    could not record them still names the platforms it was scheduled for.
    """
    targets = (job.result or {}).get("targets") if isinstance(job.result, dict) else None
    return [str(p) for p in targets] if isinstance(targets, list) else read_scheduled_platforms(job) or []


async def _close_interrupted_jobs(db, now: float, scheduler) -> int:
    """Close publish jobs left open by a run that no longer exists. Never raises.

    The API runs publishes in its own process: after a restart or crash their
    jobs stay open for good, and the Campaign page cannot offer anything. A job
    is judged only after ``INTERRUPTED_GRACE_SECONDS`` without a run here, a
    scheduled or running continuation, or a leg someone still owns; the row is
    then re-read under a lock and closed only if nothing changed meanwhile. The
    Campaign is locked first, as everywhere: two orders would end in a deadlock.
    """
    from sqlalchemy import func, or_, select

    from app.db.repositories.models import Campaign, Job
    from app.services.post_formats import excluded_platforms

    closed = 0
    cutoff = datetime.fromtimestamp(now - INTERRUPTED_GRACE_SECONDS, tz=timezone.utc).replace(tzinfo=None)
    try:
        rows = (
            await db.execute(
                select(Job.id, Job.campaign_id)
                .where(
                    Job.job_type.in_(["publish", "scheduled_publish"]),
                    or_(
                        (Job.status == "in_progress") & Job.started_at.is_not(None) & (Job.started_at < cutoff),
                        (Job.status == "pending") & (func.coalesce(Job.started_at, Job.created_at) < cutoff),
                    ),
                )
                .order_by(Job.created_at)
                .limit(RECOVERY_BATCH_LIMIT)
            )
        ).all()
        candidates = [(job_id, campaign_id) for job_id, campaign_id in rows]
    except Exception:
        logger.error("interrupted publish recovery: lookup failed", exc_info=True)
        return 0
    for job_id, campaign_id in candidates:
        key = str(job_id)
        if vp.publish_job_running_here(key) or key in _RUNNING or scheduler.get_job(continuation_job_id(key)) is not None:
            continue
        try:
            await youtube_publish.settle(db, campaign_id, unless_waiting=True)
            await db.rollback()  # so that everything is read again under the locks
            campaign = (
                await db.execute(
                    select(Campaign).where(Campaign.id == campaign_id).with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            job = (
                await db.execute(
                    select(Job).where(Job.id == job_id).with_for_update().execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            # Re-checked under the lock: a run may have started or finished meanwhile.
            if job is None or job.status not in ("pending", "in_progress") or vp.publish_job_running_here(key):
                await db.rollback()
                continue
            stamp = job.started_at or job.created_at
            if stamp is None or stamp >= cutoff or (job.status == "in_progress" and job.started_at is None):
                await db.rollback()
                continue
            legs = await list_campaign_posts_for_campaign(db, job.campaign_id)
            never_started = job.status == "pending"
            removed = excluded_platforms(campaign)  # nothing was sent there
            results = interrupted_results(
                _results_of(job), legs, [p for p in _job_targets(job) if p not in removed],
                job_started_at=job.started_at if not never_started else None,
                never_started=never_started, now_epoch=now,
            )
            if results is None:
                await db.rollback()
                continue
            # Only the newest publish decides the Campaign (the other runs of its schedule count
            # together with it); a run that never started changed nothing, so the Campaign keeps its status.
            ended = None
            decides = campaign is not None and not never_started and set(results) != {"general"}
            if decides and not await campaign_schedule.is_superseded(db, job):
                ended = await campaign_schedule.close_run(db, job.id, job.campaign_id, results, final=True)
            else:
                await campaign_schedule.close_job_only(db, job, campaign, results)
                job.completed_at = utcnow()
                if never_started and job.attempt_count:
                    job.attempt_count -= 1  # a retry that a stopping process refused was not an attempt
            await db.commit()
            closed += 1
            logger.warning(
                "interrupted publish recovery: closed job=%s campaign=%s results=%s",
                key, campaign_id, sorted(set(results.values())),
            )
            if ended is not None and ended.blog_follows:
                await campaign_schedule.write_blog(db, campaign_id, ended.job_id, ended.with_blog)
        except Exception:
            logger.error("interrupted publish recovery: could not close job=%s", key, exc_info=True)
            try:
                await db.rollback()
            except Exception:
                pass
    return closed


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
            await _recover_stranded_legs(db, now)
            await _close_interrupted_jobs(db, now, scheduler)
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
