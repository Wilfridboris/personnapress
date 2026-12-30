from datetime import datetime, timezone

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.config import settings
from app.integrations.linkedin_version import linkedin_version_check
from app.workers.analytics import metrics_poll
from app.workers.cleanup import media_import_recovery, oauth_cleanup, subscription_cleanup, video_upload_cleanup
from app.workers.cut_off_jobs import close_cut_off_jobs
from app.workers.publish_articles import publish_due_articles
from app.workers.publish_catchup import scheduled_publish_catchup
from app.workers.recording_cleanup import recording_audio_sweep
from app.workers.publish_continuation import recover_publish_continuations
from app.workers.reengagement import trial_reengagement_check
from app.workers.youtube_check import check_youtube_connections


def create_scheduler() -> AsyncIOScheduler:
    sync_db_url = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    jobstores = {"default": SQLAlchemyJobStore(url=sync_db_url)}
    scheduler = AsyncIOScheduler(jobstores=jobstores, timezone="UTC")

    # Daily cleanup job — runs at 02:00 UTC every day.
    # replace_existing=True ensures a stale job row from a previous deployment is replaced.
    # misfire_grace_time=3600 allows the job to run up to 1 hour late after server restart.
    scheduler.add_job(
        subscription_cleanup,
        trigger="cron",
        hour=2,
        minute=0,
        id="subscription_cleanup",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    # Orphaned video uploads (Story 29.2): pending uploads never confirmed are
    # removed (object and row) once past their expiry. Hourly.
    scheduler.add_job(
        video_upload_cleanup,
        trigger="interval",
        hours=1,
        id="video_upload_cleanup",
        replace_existing=True,
        misfire_grace_time=1800,
    )

    # Daily re-engagement job — runs at 09:00 UTC every day.
    scheduler.add_job(
        trial_reengagement_check,
        trigger="cron",
        hour=9,
        minute=0,
        id="trial_reengagement_check",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    # LinkedIn ends each API version after about a year (Story 36-2): warn 60
    # days ahead, once a day, before posts start to fail.
    scheduler.add_job(
        linkedin_version_check,
        trigger="cron",
        hour=8,
        minute=0,
        id="linkedin_version_check",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    # YouTube (story 32-4): Google asks us to refresh a channel's name or delete it, and
    # to notice when somebody takes our access away.
    scheduler.add_job(
        check_youtube_connections,
        trigger="cron",
        hour=4,
        minute=30,
        id="youtube_check",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    # Catch-up worker — recovers orphaned scheduled publishes every 5 minutes.
    # next_run_time=datetime.now(timezone.utc) makes it fire once shortly after startup
    # so missed posts during a deploy are recovered without waiting a full 5-minute cycle.
    scheduler.add_job(
        scheduled_publish_catchup,
        trigger="interval",
        minutes=5,
        id="scheduled_publish_catchup",
        replace_existing=True,
        misfire_grace_time=300,
        next_run_time=datetime.now(timezone.utc),
    )

    # Scheduled articles (Story 36-1a): publish the ones whose time has come,
    # every minute and once shortly after startup.
    scheduler.add_job(
        publish_due_articles,
        trigger="interval",
        minutes=1,
        id="publish_due_articles",
        replace_existing=True,
        misfire_grace_time=60,
        next_run_time=datetime.now(timezone.utc),
    )

    # Recording audio sweep (Story 31.2) — hourly: fails stale audio uploads
    # and deletes untranscribed audio after its retention window.
    scheduler.add_job(
        recording_audio_sweep,
        trigger="interval",
        hours=1,
        id="recording_audio_sweep",
        replace_existing=True,
        misfire_grace_time=1800,
    )

    # Durable video publish (Story 29.3): continue processing waits and
    # chunked uploads whose APScheduler continuation was lost (a deploy wiped
    # the job store, or the worker died mid-slice). Every 2 minutes and once
    # shortly after startup.
    scheduler.add_job(
        recover_publish_continuations,
        trigger="interval",
        minutes=2,
        id="publish_continuation_recovery",
        replace_existing=True,
        misfire_grace_time=120,
        next_run_time=datetime.now(timezone.utc),
    )

    # Media imports of AI agents (Story 35-3): end the jobs whose worker gave no
    # sign of life for 3 minutes, in this process or another, and delete the
    # files of failed ones a second time.
    scheduler.add_job(
        media_import_recovery,
        trigger="interval",
        minutes=2,
        id="media_import_recovery",
        replace_existing=True,
        misfire_grace_time=120,
        next_run_time=datetime.now(timezone.utc),
    )

    # Jobs a former process left open (Story 36-4): once shortly after startup,
    # and again in case the database could not be reached then.
    scheduler.add_job(
        close_cut_off_jobs,
        trigger="interval",
        minutes=5,
        id="cut_off_jobs",
        replace_existing=True,
        misfire_grace_time=300,
        next_run_time=datetime.now(timezone.utc),
    )

    # Sign-in for AI apps (Story 35-5): old requests, tokens and connections,
    # and registered apps nobody connected. Also while the switch is off.
    scheduler.add_job(
        oauth_cleanup,
        trigger="interval",
        hours=1,
        id="oauth_cleanup",
        replace_existing=True,
        misfire_grace_time=1800,
    )

    if settings.ANALYTICS_ENABLED:
        # Meta metrics harvest — runs every 30 minutes.
        # Cadence logic inside the worker decides which posts are actually due;
        # the scheduler just ensures a frequent enough trigger window.
        scheduler.add_job(
            metrics_poll,
            trigger="interval",
            minutes=30,
            id="metrics_poll",
            replace_existing=True,
            misfire_grace_time=600,
        )

    return scheduler


scheduler = create_scheduler()
