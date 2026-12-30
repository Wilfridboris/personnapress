import asyncio
import logging
from datetime import datetime, timedelta, timezone

import sentry_sdk
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.open_accounts import end_sessions
from app.db.connection import async_session_factory
from app.db.repositories import oauth
from app.db.repositories.models import Subscription, User
from app.integrations.email import send_deletion_warning_email
from app.services.account_service import cleanup_after_wipe, wipe_user
from app.services.clipping.clip_export import sweep_clip_exports
from app.services.image_uploads import sweep_image_uploads
from app.services.media_import import fail_interrupted_imports
from app.services.media_staging import sweep_media_staging
from app.services.video_assets import sweep_expired_video_uploads
from app.services.video_leftovers import sweep_orphan_video_objects
from app.services.video_retention import sweep_posted_videos

logger = logging.getLogger(__name__)
BATCH_LIMIT = 50


async def subscription_cleanup() -> None:
    """
    Daily APScheduler job. Two-phase cleanup:
    Phase 1: Find trial_expired users > 30 days → send warning email, set deletion_scheduled_at
    Phase 2: Find users with deletion_scheduled_at in the past → anonymize and delete
    """
    async with async_session_factory() as db:
        await _phase1_warn(db)
        await _phase2_delete(db)


async def oauth_cleanup() -> None:
    """Hourly APScheduler job (Story 35-5): old sign-in requests, tokens and connections, and apps nobody connected."""
    async with async_session_factory() as db:
        try:
            await oauth.clean_up(db)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            # By type only: the text of a database error holds the values.
            logger.error("Sign-in clean-up failed: %s", type(exc).__name__)


async def video_upload_cleanup() -> None:
    """Hourly APScheduler job (Story 29.2): sweep unconfirmed video and image uploads, posted videos, clip exports and staged media."""
    # Image uploads agents started (Story 35-3) and never confirmed. First, because they need no database:
    # no trouble of another sweep can keep unchecked files in our storage.
    try:
        unconfirmed = await sweep_image_uploads()
        if unconfirmed:
            logger.info("Swept %d unconfirmed image uploads", unconfirmed)
    except Exception as exc:
        sentry_sdk.capture_exception(exc)
        logger.error("Image upload sweep failed: %s", type(exc).__name__)
    async with async_session_factory() as db:
        try:
            removed = await sweep_expired_video_uploads(db)
            if removed:
                logger.info("Swept %d expired video uploads", removed)
            # Epic 29 retro FN-5: objects a cancelled upload's token landed
            # after its tombstone was swept, or with no row at all.
            # It logs what it found.
            await sweep_orphan_video_objects(db)
        except Exception as exc:
            await db.rollback()
            sentry_sdk.capture_exception(exc)
            logger.error("Video upload sweep failed: %s", type(exc).__name__)
        # Videos posted everywhere 7 days ago (Story 36-9). Before the clip exports: it leaves some for that sweep.
        try:
            await sweep_posted_videos(db)
        except Exception as exc:
            await db.rollback()
            sentry_sdk.capture_exception(exc)
            logger.error("Posted video sweep failed: %s", type(exc).__name__)
        # Clip exports (Story 31.9): never left exporting; retry failed object deletes.
        try:
            failed, cleaned = await sweep_clip_exports(db)
            if failed or cleaned:
                logger.info("Clip export sweep: %d expired, %d objects cleaned", failed, cleaned)
        except Exception as exc:
            await db.rollback()
            sentry_sdk.capture_exception(exc)
            logger.error("Clip export sweep failed: %s", type(exc).__name__)
        # Post my media (batch 10): staged files left after 24 hours plus grace.
        try:
            staged = await sweep_media_staging(db)
            if staged:
                logger.info("Swept %d staged media files", staged)
        except Exception as exc:
            await db.rollback()
            sentry_sdk.capture_exception(exc)
            logger.error("Media staging sweep failed: %s", type(exc).__name__)


async def media_import_recovery() -> None:
    """APScheduler job (Story 35-3): end the media imports whose worker is gone, and finish deleting their files."""
    try:
        ended = await fail_interrupted_imports()
        if ended:
            logger.info("Ended %d interrupted media imports", ended)
    except Exception as exc:
        sentry_sdk.capture_exception(exc)
        logger.error("Media import recovery failed: %s", type(exc).__name__)


async def _phase1_warn(db: AsyncSession) -> None:
    """Send warning emails for users whose trial expired > 30 days ago with no deletion date set."""
    cutoff_30d = datetime.now(timezone.utc) - timedelta(days=30)
    result = await db.execute(
        select(Subscription)
        .where(
            Subscription.status == "trial_expired",
            Subscription.deletion_scheduled_at.is_(None),
            Subscription.updated_at <= cutoff_30d.replace(tzinfo=None),
        )
        .limit(BATCH_LIMIT)
        .with_for_update(skip_locked=True)
    )
    subs = result.scalars().all()

    for sub in subs:
        try:
            user_result = await db.execute(
                select(User).where(User.id == sub.user_id)
            )
            user = user_result.scalar_one_or_none()
            if not user:
                continue

            deletion_date = datetime.now(timezone.utc) + timedelta(days=7)
            # Cross-platform: avoids %-d (Linux) vs %#d (Windows) divergence
            deletion_date_str = f"{deletion_date.strftime('%B')} {deletion_date.day}, {deletion_date.year}"

            # Commit deletion date first — email is sent after. If email fails post-commit,
            # deletion_scheduled_at is already set so the next daily run won't re-warn.
            sub.deletion_scheduled_at = deletion_date.replace(tzinfo=None)
            await db.commit()

            await asyncio.to_thread(send_deletion_warning_email, user.email, deletion_date_str)
            logger.info("Deletion warning sent for user %s", str(sub.user_id))
        except Exception as exc:
            await db.rollback()
            sentry_sdk.capture_exception(exc)
            logger.error("Phase1 warning failed for subscription %s: %s", str(sub.id), exc)


async def _phase2_delete(db: AsyncSession) -> None:
    """Delete accounts where deletion_scheduled_at has passed."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    result = await db.execute(
        select(Subscription)
        .where(
            Subscription.status == "trial_expired",
            Subscription.deletion_scheduled_at.is_not(None),
            Subscription.deletion_scheduled_at <= now,
        )
        .limit(BATCH_LIMIT)
        .with_for_update(skip_locked=True)
    )
    subs = result.scalars().all()

    for sub in subs:
        try:
            user_id = sub.user_id
            # Same wipe as a user-requested account delete (account_service).
            targets = await wipe_user(db, user_id)
            await db.commit()
            end_sessions(user_id)
            # Stored files and scheduler jobs go only after the rows are gone.
            await cleanup_after_wipe(targets)
            user_id_str = str(user_id)
            sentry_sdk.capture_message(
                f"Account deleted (audit): user_id={user_id_str}",
                level="info",
            )
            logger.info("Account deleted for user %s", user_id_str)
        except Exception as exc:
            await db.rollback()
            sentry_sdk.capture_exception(exc)
            logger.error("Phase2 delete failed for subscription %s: %s", str(sub.id), exc)
