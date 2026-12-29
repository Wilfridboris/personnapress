"""When a Campaign's social posts go out (Story 36-6a).

A schedule has one run or several, each with its own time and platforms. A run
is a ``scheduled_publish`` job row: it waits while the row is ``scheduled``. The
runs of one schedule carry the same ``schedule_id`` in ``job.result``. A row
without one (written before this story) is a schedule of its own.

``campaigns.scheduled_at`` is the time of the next waiting run, or null.
``set_next_time`` sets it, and nothing else writes it.

The Campaign keeps its status until the last run has finished. Then ``close_run``
works it out from the results of all the runs together, and writes those on the
last job. Everything that ends a publish goes through ``close_run``.

Whoever changes a run locks the Campaign first and then the job, so a run that
starts, one that is moved and one that is cancelled come one after the other.
"""
from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from apscheduler.jobstores.base import JobLookupError
from apscheduler.triggers.date import DateTrigger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.dashboard import stored_job_platforms as platforms_of  # noqa: F401 (used by the routes)
from app.db.repositories.jobs import (
    create_job,
    finished_publish_jobs,
    is_reached_result,
    note_on_job,
    publishes_with_blog,
    read_scheduled_platforms,
    set_scheduled_platforms,
    set_with_blog,
    waiting_runs,
)
from app.db.repositories.models import Campaign, CampaignStatus, Job, utcnow
from app.services.post_formats import excluded_platforms, same_destination
from app.services.publish_results import JOB_LEVEL_KEYS, is_failed_result, is_lasting_result, result_for_each

logger = logging.getLogger(__name__)

RUN_JOB_TYPE = "scheduled_publish"
SCHEDULE_ID_KEY = "schedule_id"
#: On the job whose end put the Campaign's Blog live: once for each schedule.
BLOG_WRITTEN_KEY = "blog_written"
#: A run that is due while another publish of its Campaign is open tries again after this.
TRY_AGAIN_AFTER = timedelta(seconds=30)
#: A run that is later than this is not sent any more (``publish_catchup``).
STILL_SENT = timedelta(hours=24)
#: On every job of a schedule whose results have become the Campaign's status.
SETTLED_KEY = "settled"
#: On the waiting runs of a schedule that was over and got new times (``reopen``): what the Campaign's
#: status was, and what its results came to then.
REOPENED_KEY = "reopened"
#: Such a Campaign can get times for the posts that are not out.
REOPENED_STATUSES = frozenset({
    CampaignStatus.published.value, CampaignStatus.partially_published.value, CampaignStatus.failed.value,
})
OPEN_STATUSES = ("pending", "in_progress")
#: A run that ends now changes nothing about the Campaign: its text waits for somebody, or was refused.
IN_REVIEW_STATUSES = frozenset({CampaignStatus.pending_approval.value, CampaignStatus.rejected.value})


@dataclass(frozen=True)
class Run:
    """What somebody asks for: these platforms at this time ([]: every connected one)."""

    at: datetime
    platforms: list[str]


@dataclass(frozen=True)
class Closed:
    """How a publish job ended."""

    #: The Campaign's Blog goes live now (``write_blog``).
    blog_follows: bool
    with_blog: bool
    #: The job that keeps note of it.
    job_id: Optional[uuid.UUID] = None


# ── Reading ──────────────────────────────────────────────────────────────────


async def lock_campaign(db: AsyncSession, campaign_id: uuid.UUID) -> Optional[Campaign]:
    """The Campaign, read again under its row lock."""
    return (
        await db.execute(
            select(Campaign).where(Campaign.id == campaign_id)
            .with_for_update(key_share=True).execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def schedule_key(job: Job) -> str:
    """Which schedule a publish job belongs to."""
    stored = job.result.get(SCHEDULE_ID_KEY) if isinstance(job.result, dict) else None
    return str(stored) if stored else str(job.id)


def _in_a_schedule(job: Job) -> bool:
    return isinstance(job.result, dict) and bool(job.result.get(SCHEDULE_ID_KEY))


def results_of(job) -> dict[str, str]:
    """The results a publish job holds, {} when there are none."""
    try:
        results = json.loads(getattr(job, "error_details", None) or "{}")
    except (TypeError, ValueError):
        return {}
    return results if isinstance(results, dict) else {}


async def open_publish(db: AsyncSession, campaign_id: uuid.UUID, but: Optional[uuid.UUID] = None) -> Optional[Job]:
    """A publish of the Campaign that has started or is about to, other than the job ``but``."""
    query = select(Job).where(
        Job.campaign_id == campaign_id,
        Job.job_type.in_(["publish", RUN_JOB_TYPE]),
        Job.status.in_(OPEN_STATUSES),
    )
    if but is not None:
        query = query.where(Job.id != but)
    return (await db.execute(query.order_by(Job.created_at).limit(1))).scalars().first()


async def finished_runs(db: AsyncSession, campaign_id: uuid.UUID, key: str) -> list[Job]:
    """The finished publish jobs of one schedule, in the order in which their results count."""
    return [job for job in await finished_publish_jobs(db, [campaign_id]) if schedule_key(job) == key]


def merge_results(
    earlier: Iterable[Mapping[str, str]], own: Mapping[str, str], removed: Collection[str] = (),
) -> dict[str, str]:
    """One result for each platform over the runs of a schedule: the newest, but a post that is out stays out.

    A plain failure of a platform that was removed from the Campaign since does not count any more, nor
    does what an earlier job said of itself and of no post.
    """
    merged: dict[str, str] = {}
    for results in earlier:
        for name, value in results.items():
            if not isinstance(value, str) or name in JOB_LEVEL_KEYS or (name in removed and not is_lasting_result(value)):
                continue
            _take(merged, name, value)
    for name, value in own.items():
        _take(merged, name, value)
    return merged


#: Results that say nothing about the post, so what was known before still counts.
_NO_NEWS = frozenset({"skipped", "already_publishing", "processing", "retrying"})
#: Of those, the ones of a post that is still on its way. A platform without a result is as well.
_STILL_GOING = _NO_NEWS - {"skipped"}


def _take(merged: dict[str, str], name: str, value: str) -> None:
    known = merged.get(name)
    if known is not None and (value in _NO_NEWS or (is_reached_result(known) and not is_reached_result(value))):
        return
    for other in same_destination(name):
        if other in merged and not is_lasting_result(merged[other]):
            del merged[other]  # a failure from before the client switched to the other WordPress
    merged[name] = value


async def results_of_schedule(db: AsyncSession, job: Job) -> dict[str, str]:
    """What is known of each platform over the finished runs of this job's schedule, without the job itself."""
    if job.campaign_id is None or not _in_a_schedule(job):
        return {}
    earlier = [j for j in await finished_runs(db, job.campaign_id, schedule_key(job)) if j.id != job.id]
    return merge_results([results_of(j) for j in earlier], {})


def publishing_platforms(job: Optional[Job], campaign: Campaign) -> list[str]:
    """The platforms whose post a publish is about right now, [] when none is open.

    One whose result is known is left out, although its job goes on for another post.
    """
    if job is None or job.status not in OPEN_STATUSES:
        return []
    results = {name: value for name, value in results_of(job).items() if name not in JOB_LEVEL_KEYS}
    going = {name for name, value in results.items() if value in _STILL_GOING}
    if "retrying" not in results.values():  # a retry is about its own post only
        targets = job.result.get("targets") if isinstance(job.result, dict) else None
        going |= {*(targets if isinstance(targets, list) else read_scheduled_platforms(job) or [])} - set(results)
    return sorted(going - set(excluded_platforms(campaign)))


# ── Changing the waiting runs ────────────────────────────────────────────────


async def set_next_time(db: AsyncSession, campaign: Campaign) -> Optional[datetime]:
    """Set ``campaigns.scheduled_at`` to the time of the next waiting run, or null. The only writer of it.

    The caller holds the Campaign's lock and commits.
    """
    runs = await waiting_runs(db, campaign.id)
    for job in runs:
        if job.scheduled_at is None and campaign.scheduled_at is not None:
            job.scheduled_at = campaign.scheduled_at  # a row of an old release: only its Campaign knows the time
            db.add(job)
    at = min((job.scheduled_at for job in runs if job.scheduled_at is not None), default=None)
    if campaign.scheduled_at != at:
        campaign.scheduled_at = at
        campaign.updated_at = utcnow()
        db.add(campaign)
        await db.flush()
    return at


def is_unsettled(job: Job) -> bool:
    """The job is a run of a schedule whose results are not the Campaign's status yet."""
    return _in_a_schedule(job) and not job.result.get(SETTLED_KEY)


async def unsettled_schedule(db: AsyncSession, campaign_id: uuid.UUID) -> Optional[str]:
    """The schedule what is sent next belongs to, or None when it starts one of its own.

    A schedule can be over without being settled: a run ended, and the others were
    cancelled or dropped. A failure in it still counts when the Campaign is sent again.
    """
    runs = await waiting_runs(db, campaign_id) or (await finished_publish_jobs(db, [campaign_id]))[-1:]
    return schedule_key(runs[0]) if runs and is_unsettled(runs[0]) else None


async def current_key(db: AsyncSession, campaign_id: uuid.UUID) -> Optional[str]:
    """The schedule the Campaign is in, or was in last."""
    runs = await waiting_runs(db, campaign_id) or [await open_publish(db, campaign_id)]
    last = runs[0] or next(iter((await finished_publish_jobs(db, [campaign_id]))[-1:]), None)
    return schedule_key(last) if last is not None else None


async def is_superseded(db: AsyncSession, job: Job) -> bool:
    """A newer publish of the Campaign ended, and not one of the same schedule: that one decides its status."""
    return any(
        other.created_at > job.created_at and schedule_key(other) != schedule_key(job)
        for other in await finished_publish_jobs(db, [job.campaign_id])
    )


async def schedule_id_for(db: AsyncSession, campaign: Campaign) -> str:
    """The id for new runs of a Campaign."""
    return await unsettled_schedule(db, campaign.id) or str(uuid.uuid4())


async def reopen(db: AsyncSession, campaign: Campaign) -> tuple[str, dict[str, str]]:
    """Back to Approved with some posts out, so that others can get a time. Under the Campaign's lock, before
    ``add_run`` with both answers: the schedule's id, and what cancelling the new runs brings back.

    Every publish the Campaign had becomes part of this one schedule again. So a post that is out or
    failed still counts, and the Blog that had its turn does not get another one: a person may have
    hidden or deleted it since.
    """
    from app.services.articles import has_article

    before = _value(campaign.status)
    published = await finished_publish_jobs(db, [campaign.id])
    on_github = (
        await db.execute(
            select(Job).where(
                Job.campaign_id == campaign.id, Job.job_type == "github_publish", Job.status == "complete"
            ).order_by(Job.created_at)
        )
    ).scalars().all()
    earlier = [*on_github, *published]
    key = schedule_key(earlier[-1]) if earlier else str(uuid.uuid4())
    had_its_turn = before == CampaignStatus.published.value and not await has_article(db, campaign.id)
    for job in earlier:
        kept = {name: value for name, value in (job.result or {}).items() if name not in (SETTLED_KEY, REOPENED_KEY)}
        job.result = {**kept, SCHEDULE_ID_KEY: key}
        db.add(job)
    if had_its_turn and earlier:
        note_on_job(earlier[-1], BLOG_WRITTEN_KEY, True)
    campaign.status = CampaignStatus.approved.value
    campaign.updated_at = utcnow()
    db.add(campaign)
    await db.flush()
    _, _, status = await _outcome(db, campaign, key)
    return key, {"from": before, "as": status.value}


def reopened_from(runs: Iterable[Job]) -> Optional[dict[str, str]]:
    """What ``reopen`` said about the schedule of these waiting runs, None when it was not over before."""
    notes = (job.result.get(REOPENED_KEY) for job in runs if isinstance(job.result, dict))
    return next((note for note in notes if note), None)


def join_schedule(job: Job, schedule_id: str) -> None:
    job.result = {**(job.result or {}), SCHEDULE_ID_KEY: schedule_id}


async def add_run(
    db: AsyncSession, campaign: Campaign, run: Run, schedule_id: str, *, with_blog: bool = True,
    reopened: Optional[dict[str, str]] = None,
) -> Job:
    """A waiting run. The caller sets the Campaign's time, registers the trigger and commits."""
    job = await create_job(db, job_type=RUN_JOB_TYPE, status="scheduled", campaign_id=campaign.id)
    job.scheduled_at = run.at
    set_scheduled_platforms(job, run.platforms)
    join_schedule(job, schedule_id)
    if not with_blog:
        set_with_blog(job, False)
    if reopened:
        job.result = {**job.result, REOPENED_KEY: reopened}
    db.add(job)
    return job


async def cancel_runs(db: AsyncSession, campaign: Campaign, jobs: Iterable[Job]) -> list[str]:
    """Delete these waiting runs, which the caller read under the Campaign's lock.

    Returns the ids for ``unregister``, to call after the commit: a failed commit
    must not leave a run without its trigger.
    """
    ids = []
    for job in jobs:
        ids.append(str(job.id))
        await db.delete(job)
    await db.flush()
    await set_next_time(db, campaign)
    return ids


async def close_unsent(
    db: AsyncSession, campaign: Campaign, runs: Collection[tuple[Job, Collection[str]]], reason: str
) -> list[str]:
    """End these waiting runs without sending them. Each of their platforms gets ``reason`` as its result, so its
    post shows as failed and can be retried. Under the Campaign's lock, and like ``cancel_runs`` otherwise."""
    for job, platforms in runs:
        join_schedule(job, schedule_key(job))
        job.status = "failed"
        job.error_details = json.dumps(dict.fromkeys(platforms, reason))
        job.completed_at = utcnow()
        db.add(job)
    await db.flush()
    await set_next_time(db, campaign)
    return [str(job.id) for job, _ in runs]


def merge_same_minute(runs: Iterable[Run]) -> list[Run]:
    """The runs in time order, those of the same minute as one, at the earliest of their times."""
    merged: list[Run] = []
    for run in sorted(runs, key=lambda r: r.at):
        last = merged[-1] if merged else None
        if last is not None and last.at.replace(second=0, microsecond=0) == run.at.replace(second=0, microsecond=0):
            merged[-1] = Run(last.at, list(dict.fromkeys([*last.platforms, *run.platforms])))
        else:
            merged.append(Run(run.at, list(dict.fromkeys(run.platforms))))
    return merged


# ── Triggers ─────────────────────────────────────────────────────────────────


def register(job: Job, *, at: Optional[datetime] = None, platforms: Optional[list[str]] = None) -> None:
    """Set (or move) the trigger of a waiting run. Raises when the scheduler refuses it."""
    from app.scheduler.scheduler import scheduler
    from app.workers.publish import run_publish

    if platforms is None:
        platforms = read_scheduled_platforms(job) or []
    scheduler.add_job(
        run_publish,
        trigger=DateTrigger(run_date=at or job.scheduled_at, timezone=timezone.utc),
        args=[str(job.id), str(job.campaign_id), list(platforms)],
        id=str(job.id),
        replace_existing=True,
        misfire_grace_time=3600,
    )


def register_all(jobs: Iterable[Job]) -> None:
    """Set the triggers of these runs, or none of them: what was set is taken back when one is refused."""
    done: list[str] = []
    try:
        for job in jobs:
            register(job)
            done.append(str(job.id))
    except Exception:
        unregister(done)
        raise


def unregister(trigger_ids: Iterable[str]) -> None:
    """Take the triggers of cancelled runs away. Never raises: a trigger without its job sends nothing."""
    from app.scheduler.scheduler import scheduler

    for trigger_id in trigger_ids:
        try:
            scheduler.remove_job(str(trigger_id))
        except JobLookupError:
            pass
        except Exception:
            logger.warning("could not remove the scheduler trigger %s", trigger_id, exc_info=True)


# ── The end of a run ─────────────────────────────────────────────────────────


async def has_other_runs(db: AsyncSession, job: Job) -> bool:
    """Whether this job is one of several runs: another one waits, or has ended."""
    if not _in_a_schedule(job):
        return False
    if any(other.id != job.id for other in await waiting_runs(db, job.campaign_id)):
        return True
    return any(other.id != job.id for other in await finished_runs(db, job.campaign_id, schedule_key(job)))


async def for_each_platform(db: AsyncSession, job_id: uuid.UUID, results: dict[str, str], reason: str) -> dict[str, str]:
    """The results of a run, with one for each platform it names when they say nothing of any (``result_for_each``).

    Only for one of several runs: the others may still wait, so its posts have to show at once what
    happened. A single publish shows it for the whole Campaign.
    """
    job = await db.get(Job, job_id)
    named = read_scheduled_platforms(job) if job is not None else None
    if not named or not await has_other_runs(db, job):
        return results
    campaign = await db.get(Campaign, job.campaign_id)
    if campaign is None:
        return results
    removed = excluded_platforms(campaign)
    return result_for_each(results, [p for p in named if p not in removed], reason)


async def close_run(
    db: AsyncSession, job_id: uuid.UUID, campaign_id: uuid.UUID, results: dict[str, str], *, final: bool = False,
) -> Closed:
    """Close a publish job with its FINAL results and settle the Campaign. The caller commits.

    While other runs wait (or one is open), the Campaign keeps its status and only the job
    says how this run went. The last one to end holds the results of all of them, and the
    Campaign's status is worked out from those. A Campaign that was edited meanwhile waits for
    review, or was rejected: then its status and its Blog stay as they are, and approving it
    settles them (``settle_without_runs``). ``final``: the caller made sure that no other run
    is still publishing one of these posts.
    """
    from app.services.publishing import campaign_status_after, derive_campaign_status, has_publish_in_flight

    campaign = await lock_campaign(db, campaign_id)
    job = (
        await db.execute(
            select(Job).where(Job.id == job_id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if job is None:
        logger.warning("close_run: job=%s is gone, campaign=%s keeps its status", job_id, campaign_id)
        return Closed(False, True)
    job.completed_at = utcnow()
    job.status = "failed"
    job.error_details = json.dumps(results)
    db.add(job)
    if campaign is None:
        await db.flush()
        return Closed(False, True)
    with_blog = publishes_with_blog(job)
    if not final and has_publish_in_flight(results):
        # Another run is still publishing a post of this one: these results are not
        # final, and the Campaign's status is for the run that holds the post.
        logger.info("close_run: a post is already being published campaign=%s", campaign_id)
        await set_next_time(db, campaign)
        return Closed(False, with_blog)

    removed = excluded_platforms(campaign)
    own = derive_campaign_status({name: value for name, value in results.items() if name not in removed})
    earlier = [j for j in await finished_runs(db, campaign_id, schedule_key(job)) if j.id != job.id]
    worked = own == CampaignStatus.published
    others = [j for j in await waiting_runs(db, campaign_id) if j.id != job.id]
    in_review = _value(campaign.status) in IN_REVIEW_STATUSES
    is_last = not others and await open_publish(db, campaign_id, but=job.id) is None
    if is_last and earlier:
        results = merge_results([results_of(j) for j in earlier], results, removed)
        job.error_details = json.dumps(results)
    if in_review or not is_last:
        job.status = "complete" if worked else "failed"
        if in_review:
            worked = False  # its text is not published before somebody approves it
            join_schedule(job, schedule_key(job))  # a publish now is settled on approval too
    else:
        status = await campaign_status_after(db, campaign, results)
        job.status = "complete" if status == CampaignStatus.published else "failed"
        _mark_settled([job, *earlier])
        campaign.status = status.value
        campaign.updated_at = utcnow()
        db.add(campaign)
        # A run before it worked, or its Blog went to GitHub, and the Campaign waited for review just then.
        worked = (
            worked or status == CampaignStatus.published or any(j.status == "complete" for j in earlier)
            or await _on_github(db, campaign_id, schedule_key(job))
        )
    await db.flush()
    await set_next_time(db, campaign)
    return Closed(worked and not await blog_written(db, campaign_id, schedule_key(job)), with_blog, job.id)


async def blog_written(db: AsyncSession, campaign_id: uuid.UUID, key: Optional[str]) -> bool:
    """The Blog went live once for this schedule, or was committed to GitHub in it. It is not put there again:
    a person may have hidden or deleted it since. Without a key: for any."""
    jobs = await db.execute(
        select(Job).where(Job.campaign_id == campaign_id, Job.job_type.in_(["publish", RUN_JOB_TYPE, "github_publish"]))
    )
    return any(
        isinstance(job.result, dict) and bool(job.result.get(BLOG_WRITTEN_KEY)) and key in (None, schedule_key(job))
        for job in jobs.scalars().all()
    )


async def _on_github(db: AsyncSession, campaign_id: uuid.UUID, key: str) -> bool:
    """The Blog was committed to GitHub while this schedule went on."""
    jobs = await db.execute(
        select(Job).where(Job.campaign_id == campaign_id, Job.job_type == "github_publish", Job.status == "complete")
    )
    return any("commit_sha" in (job.error_details or "") and schedule_key(job) == key for job in jobs.scalars().all())


async def close_job_only(db: AsyncSession, job: Job, campaign: Optional[Campaign], results: dict[str, str]) -> None:
    """Close a publish job that decides nothing about its Campaign: a newer one did, or it never started.

    The caller commits.
    """
    from app.services.publishing import derive_campaign_status

    removed = excluded_platforms(campaign)
    own = derive_campaign_status({name: value for name, value in results.items() if name not in removed})
    job.status = "complete" if own == CampaignStatus.published else "failed"
    job.error_details = json.dumps(results)
    job.completed_at = job.completed_at or utcnow()
    db.add(job)
    if campaign is not None:
        await set_next_time(db, campaign)


def _mark_settled(jobs: Iterable[Job]) -> None:
    for job in jobs:
        if _in_a_schedule(job):
            note_on_job(job, SETTLED_KEY, True)


async def write_blog(db: AsyncSession, campaign_id: uuid.UUID, job_id: Optional[uuid.UUID], with_blog: bool) -> None:
    """The Blog follows the first run that worked. Never raises: the posts are out. Commits.

    Called after the results are committed, so a failure here never undoes them. Somebody may have edited
    the Campaign since: nobody approved that text, so the Blog waits. It is not noted as written, and
    whatever ends next in this schedule writes it: a run, or approving when none is left.
    """
    from app.services.articles import create_or_update_article_from_campaign, is_published

    try:
        campaign = await lock_campaign(db, campaign_id)
        if campaign is None or _value(campaign.status) in IN_REVIEW_STATUSES:
            await db.commit()  # gives the lock back
            return
        article = await create_or_update_article_from_campaign(db, campaign, with_blog=with_blog)
        job = await db.get(Job, job_id) if job_id is not None else None
        # One that waits for a time of its own is not done yet.
        if article is not None and job is not None and (is_published(article) or not with_blog):
            note_on_job(job, BLOG_WRITTEN_KEY, True)
            db.add(job)
        await db.commit()
    except Exception:
        await db.rollback()
        logger.error("Article creation failed for campaign=%s", campaign_id, exc_info=True)


async def something_is_out(db: AsyncSession, campaign: Campaign, key: Optional[str]) -> bool:
    """A post of the schedule ``key`` is out, or its Blog: on GitHub, or live next to posts that failed."""
    from app.services.publishing import blog_is_live, blog_was_committed

    done = await finished_runs(db, campaign.id, key) if key else []
    removed = excluded_platforms(campaign)
    results = merge_results([results_of(job) for job in done], {}, removed)
    return (
        any(is_reached_result(value) for name, value in results.items() if name not in removed)
        or await blog_was_committed(db, campaign.id)
        or (bool(done) and await blog_is_live(db, campaign.id))
    )


async def _outcome(
    db: AsyncSession, campaign: Campaign, key: Optional[str]
) -> tuple[list[Job], dict[str, str], CampaignStatus]:
    """The finished runs of the schedule ``key``, their results together, and the status these make."""
    from app.services.publishing import campaign_status_after

    done = await finished_runs(db, campaign.id, key) if key else []
    removed = excluded_platforms(campaign)
    results = merge_results([results_of(job) for job in done], {}, removed)
    counted = [value for name, value in results.items() if name not in removed]
    status = CampaignStatus.published
    if any(is_reached_result(value) or is_failed_result(value) for value in counted):
        status = await campaign_status_after(db, campaign, results)
    return done, results, status


async def settle_without_runs(
    db: AsyncSession, campaign: Campaign, key: Optional[str], *, with_blog: Optional[bool] = None,
    reopened: Optional[dict[str, str]] = None,
) -> Closed:
    """When no run waits any more: what the schedule ``key`` came to. The caller commits, then calls ``write_blog``.

    With a post out, the Campaign's status is worked out from the results so far, and a Blog that a run
    in review held back follows now. The Blog counts as well: once it is on GitHub, or live next to
    posts that failed. With none out the Campaign stays Approved, so it can be scheduled or published
    again. One that waits for review stays there, and one with an open run is settled when that run ends.
    ``with_blog`` is what was chosen for the runs that were cancelled, and ``reopened`` what they knew of
    the time before them (``reopened_from``): when nothing came of them, the Campaign is what it was then.
    """
    nothing = Closed(False, True)
    if (
        _value(campaign.status) != CampaignStatus.approved.value
        or await waiting_runs(db, campaign.id)
        or await open_publish(db, campaign.id) is not None
    ):
        return nothing
    done, results, status = await _outcome(db, campaign, key)
    if reopened and status.value == reopened["as"] and not any(REOPENED_KEY in job.result for job in done):
        _mark_settled(done)
        campaign.status = reopened["from"]
        campaign.updated_at = utcnow()
        db.add(campaign)
        await db.flush()
        return nothing
    if not reopened and not await something_is_out(db, campaign, key):
        return nothing
    worked = (
        status == CampaignStatus.published or any(job.status == "complete" for job in done)
        or bool(key and await _on_github(db, campaign.id, key))
    )
    last = done[-1] if done else None
    if last is not None:
        last.error_details = json.dumps(results)
        last.status = "complete" if status == CampaignStatus.published else "failed"
        _mark_settled(done)
        db.add(last)
    campaign.status = status.value
    campaign.updated_at = utcnow()
    db.add(campaign)
    await db.flush()
    return Closed(
        worked and not await blog_written(db, campaign.id, key),
        publishes_with_blog(last) if with_blog is None else with_blog,
        last.id if last is not None else None,
    )


def _value(item) -> str:
    return item.value if hasattr(item, "value") else str(item or "")
