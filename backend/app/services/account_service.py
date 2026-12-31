"""Account deletion: one wipe shared by account delete, the trial-expiry cron and client delete.

The delete model keeps the ``users`` row: every data row and stored file goes,
then the row is anonymized (random email, no password, no OAuth or Stripe ids),
so the email can register again and an anonymized record of the account stays.

Order of a wipe:
1. ``collect_wipe_targets`` reads what lives outside the database and is
   keyed by rows about to go (recording files, scheduler job ids, YouTube grants).
2. The rows are deleted (``delete_client_rows`` / ``wipe_user``; caller
   commits). ``add_deleted_campaigns`` adds the Campaign ids the delete
   itself returned, so storage and scheduler clean-up follow what was deleted.
3. ``cleanup_after_wipe`` removes stored files and scheduler jobs and ends the
   YouTube access at Google, best effort, only after the commit.
"""
import asyncio
import logging
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Optional, Sequence

import sentry_sdk
import stripe as stripe_sdk
from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

import app.integrations.stripe_client  # noqa: F401  (sets the Stripe API key)
from app.core.open_accounts import DELETED_EMAIL_DOMAIN, end_sessions
from app.db.repositories.clients import delete_client_rows
from app.db.repositories.models import (
    AgentToken,
    Campaign,
    Client,
    ClipSuggestionUsage,
    GenerationLog,
    Job,
    Roadmap,
    SourceRecording,
    Subscription,
    TranscriptionUsage,
    YouTubeUploadDay,
    User,
)
from app.db.repositories.oauth import delete_user_connections
from app.integrations import supabase_storage
from app.integrations.email import send_account_deleted_email
from app.scheduler.job_ids import headless_job_id
from app.services import media_staging, youtube_connection
from app.services.auth_service import _dummy_verify, _hash_password, _verify_password, session_token_for
from app.services.clipping.clip_export import delete_recording_exports
from app.services.document_render import delete_campaign_documents
from app.services.recordings import delete_audio_objects
from app.services.video_assets import delete_campaign_videos

logger = logging.getLogger(__name__)

BRAND_CONTENT_BUCKET = "brand-content"
ARTICLE_IMAGES_BUCKET = "article-images"
GENERATED_IMAGES_BUCKET = "generated-images"

# Subscription statuses that no longer bill, so there is nothing to cancel.
# "canceled" and "incomplete_expired" are Stripe statuses; "trial_expired" is
# this app's own value for a trial that ended without a paid plan.
_NO_LONGER_BILLING_STATUSES = {"canceled", "incomplete_expired", "trial_expired"}

CONFIRMATION_FAILED_MESSAGE = "The email or password does not match this account."
BILLING_CANCEL_FAILED_MESSAGE = (
    "We could not cancel your subscription, so nothing was deleted. Try again or contact support."
)


CURRENT_PASSWORD_INCORRECT_MESSAGE = "The current password is not right."
PASSWORD_NOT_SET_MESSAGE = (
    "This account signs in with Google. Use Forgot password on the sign-in page to set one."
)
PASSWORD_UNCHANGED_MESSAGE = "Choose a password that is different from your current one."
PASSWORD_TOO_LONG_MESSAGE = "Use at most 72 bytes."
_BCRYPT_MAX_BYTES = 72


def _err(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "detail": {}}}


@dataclass
class WipeTargets:
    """What a wipe must clean up outside the database once its rows are gone."""

    client_ids: list[uuid.UUID] = field(default_factory=list)
    campaign_ids: list[uuid.UUID] = field(default_factory=list)
    # (client_id, recording_id) of each source recording.
    recording_keys: list[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=list)
    scheduler_job_ids: list[str] = field(default_factory=list)
    # Encrypted YouTube credentials whose access at Google ends with these Clients.
    youtube_grants: list[str] = field(default_factory=list, repr=False)


def _job_scheduler_ids(job_ids: Sequence[str]) -> list[str]:
    """APScheduler ids of these Job rows: ``str(job.id)`` and its publish continuation."""
    from app.workers.publish_continuation import continuation_job_id

    out: list[str] = []
    for job_id in job_ids:
        out.append(job_id)
        out.append(continuation_job_id(job_id))
    return out


def _scheduler_ids(job_ids: Sequence[str], campaign_ids: Sequence[uuid.UUID]) -> list[str]:
    """APScheduler ids of these jobs and Campaigns (duplicates dropped, order kept)."""
    out = _job_scheduler_ids(job_ids) + [headless_job_id(c) for c in campaign_ids]
    return list(dict.fromkeys(out))


async def collect_wipe_targets(
    db: AsyncSession,
    client_ids: Sequence[uuid.UUID],
    user_id: Optional[uuid.UUID] = None,
) -> WipeTargets:
    """Read, before the delete, the recording keys and Job ids of these Clients (and the user's own jobs).

    Campaign ids are not read here: ``add_deleted_campaigns`` takes them from
    the delete itself.
    """
    ids = list(client_ids)
    recording_keys: list[tuple[uuid.UUID, uuid.UUID]] = []
    conditions = []
    if ids:
        recordings = await db.execute(
            select(SourceRecording.client_id, SourceRecording.id).where(SourceRecording.client_id.in_(ids))
        )
        recording_keys = [(row[0], row[1]) for row in recordings.all()]
        campaign_ids = select(Campaign.id).where(Campaign.client_id.in_(ids))
        conditions.append(Job.client_id.in_(ids) | Job.campaign_id.in_(campaign_ids))
    if user_id is not None:
        conditions.append(Job.user_id == user_id)
    job_ids: list[str] = []
    for condition in conditions:
        result = await db.execute(select(Job.id).where(condition))
        job_ids.extend(str(row[0]) for row in result.all())
    return WipeTargets(
        client_ids=ids,
        recording_keys=recording_keys,
        scheduler_job_ids=_scheduler_ids(job_ids, []),
        youtube_grants=await youtube_connection.grants_of_deleted_clients(db, ids),
    )


def add_deleted_campaigns(targets: WipeTargets, campaign_ids: Sequence[uuid.UUID]) -> WipeTargets:
    """The targets plus the Campaigns the delete actually removed (their files and headless jobs)."""
    deleted = list(campaign_ids or [])
    return replace(
        targets,
        campaign_ids=deleted,
        scheduler_job_ids=list(
            dict.fromkeys(targets.scheduler_job_ids + [headless_job_id(c) for c in deleted])
        ),
    )


def anonymized_email() -> str:
    """A random, unguessable placeholder email (unique, so the real email can register again)."""
    return f"deleted_{uuid.uuid4().hex[:16]}{DELETED_EMAIL_DOMAIN}"


async def anonymize_user(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Anonymize the users row: random email, no password, no OAuth, GitHub or Stripe ids."""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        logger.error("anonymize_user: no User row found for user_id=%s, data deleted but user not anonymized", str(user_id))
        sentry_sdk.capture_message(f"anonymize_user: missing user row for user_id={user_id}", level="error")
        return
    user.email = anonymized_email()
    user.hashed_password = None
    user.google_sub = None
    user.stripe_customer_id = None
    user.github_installation_id = None
    user.github_installation_proven_at = None
    await db.flush()


async def wipe_user(db: AsyncSession, user_id: uuid.UUID) -> WipeTargets:
    """Delete every data row of the user, then anonymize the users row (caller commits)."""
    clients = await db.execute(select(Client.id).where(Client.user_id == user_id))
    client_ids = [row[0] for row in clients.all()]
    targets = await collect_wipe_targets(db, client_ids, user_id=user_id)
    campaign_ids = await delete_client_rows(db, client_ids)
    # Rows tied to the user rather than to a Client. The users row stays, so an
    # access token would keep working if it were not deleted here.
    await db.execute(delete(AgentToken).where(AgentToken.user_id == user_id))
    await delete_user_connections(db, user_id)
    await db.execute(delete(Roadmap).where(Roadmap.user_id == user_id))
    await db.execute(delete(Job).where(Job.user_id == user_id))
    await db.execute(delete(GenerationLog).where(GenerationLog.user_id == user_id))
    await db.execute(delete(TranscriptionUsage).where(TranscriptionUsage.user_id == user_id))
    await db.execute(delete(ClipSuggestionUsage).where(ClipSuggestionUsage.user_id == user_id))
    await db.execute(delete(YouTubeUploadDay).where(YouTubeUploadDay.user_id == user_id))
    await db.execute(delete(Subscription).where(Subscription.user_id == user_id))
    await db.flush()
    await anonymize_user(db, user_id)
    return add_deleted_campaigns(targets, campaign_ids)


def _remove_scheduler_jobs(job_ids: Sequence[str]) -> None:
    from apscheduler.jobstores.base import JobLookupError

    from app.scheduler.scheduler import scheduler

    for job_id in job_ids:
        try:
            scheduler.remove_job(job_id)
        except JobLookupError:
            pass
        except Exception as exc:
            logger.warning("scheduler job removal failed job=%s: %s", job_id, type(exc).__name__)


async def _delete_prefix(bucket: str, prefix: str) -> None:
    try:
        await supabase_storage.delete_prefix(bucket, prefix)
    except Exception as exc:
        logger.warning("storage cleanup failed bucket=%s prefix=%s: %s", bucket, prefix, type(exc).__name__)


async def _best_effort(what: str, ref, coro) -> None:
    try:
        await coro
    except Exception as exc:
        logger.warning("%s cleanup failed ref=%s: %s", what, ref, type(exc).__name__)


async def cleanup_after_wipe(targets: WipeTargets) -> None:
    """Remove the stored files, scheduler jobs and YouTube access of a committed wipe. Best effort, never raises."""
    try:
        _remove_scheduler_jobs(targets.scheduler_job_ids)
    except Exception as exc:
        logger.warning("scheduler cleanup failed: %s", type(exc).__name__)
    campaign_ids = list(targets.campaign_ids)
    # Rendered LinkedIn Document PDFs (Story 28.9) and uploaded videos (Story 29.2).
    await _best_effort("documents", "campaigns", delete_campaign_documents(campaign_ids))
    await _best_effort("videos", "campaigns", delete_campaign_videos(campaign_ids))
    # Generated featured images.
    for campaign_id in campaign_ids:
        await _delete_prefix(GENERATED_IMAGES_BUCKET, str(campaign_id))
    # Extracted recording audio (Story 31.2) and clip exports (Story 31.9):
    # one failure never skips the other.
    for client_id, recording_id in targets.recording_keys:
        await _best_effort("recording audio", recording_id, delete_audio_objects(client_id, recording_id))
        await _best_effort("clip exports", recording_id, delete_recording_exports(client_id, recording_id))
    # Uploaded brand files and article images.
    for client_id in targets.client_ids:
        await _delete_prefix(BRAND_CONTENT_BUCKET, str(client_id))
        await _delete_prefix(ARTICLE_IMAGES_BUCKET, str(client_id))
        # Images nobody used yet are in a folder below it. Their sweep only visits Clients that exist.
        await _delete_prefix(media_staging.IMAGE_BUCKET, media_staging.image_prefix(client_id))
    # Last: Google may take its time, and the files do not wait for it.
    await _best_effort("youtube access", "clients", youtube_connection.end_grants(targets.youtube_grants))


# Strong references so fire-and-forget tasks are not garbage collected mid-flight.
_background_tasks: set[asyncio.Task] = set()


def _schedule_account_deleted_email(user_id: uuid.UUID, email: str) -> None:
    async def _run() -> None:
        try:
            await asyncio.to_thread(send_account_deleted_email, email)
        except Exception as exc:
            logger.warning("Failed to send account deleted email for user %s: %s", user_id, type(exc).__name__)

    task = asyncio.create_task(_run())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def _confirmation_failed() -> HTTPException:
    return HTTPException(status_code=400, detail=_err("CONFIRMATION_FAILED", CONFIRMATION_FAILED_MESSAGE))


def _same_email(typed: str, actual: Optional[str]) -> bool:
    # Same rule as the Account page: trimmed, lower case.
    return bool(actual) and typed.strip().lower() == actual.strip().lower()


def _password_ok(password: Optional[str], hashed: str) -> bool:
    if not password:
        _dummy_verify()
        return False
    try:
        return _verify_password(password, hashed)
    except ValueError:
        # bcrypt refuses input over 72 bytes: not this account's password.
        return False


async def _mark_subscriptions_canceled(db: AsyncSession, sub_ids: Sequence[uuid.UUID]) -> None:
    """Mirror cancelled Stripe subscriptions locally so the app shows no active plan."""
    if not sub_ids:
        return
    await db.execute(
        update(Subscription)
        .where(Subscription.id.in_(list(sub_ids)))
        .values(status="canceled", updated_at=datetime.now(timezone.utc).replace(tzinfo=None))
    )
    await db.commit()


async def _cancel_stripe_subscriptions(db: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Cancel every still-billing Stripe subscription of the user now (no refund).

    Returns the ids of the local rows whose Stripe subscription was cancelled.
    Raises 502 when Stripe fails; rows cancelled before the failure are marked
    canceled locally first.
    """
    result = await db.execute(select(Subscription).where(Subscription.user_id == user_id))
    subs = list(result.scalars().all())
    cancelled: list[uuid.UUID] = []
    for sub in subs:
        if not sub.stripe_sub_id or sub.status in _NO_LONGER_BILLING_STATUSES:
            continue
        try:
            await asyncio.to_thread(stripe_sdk.Subscription.cancel, sub.stripe_sub_id)
        except Exception as exc:
            if getattr(exc, "code", None) == "resource_missing":
                # Stripe has no such subscription: nothing left to bill.
                logger.info("Stripe subscription already gone for user %s", str(user_id))
                continue
            sentry_sdk.capture_exception(exc)
            logger.error("Stripe cancel failed for user %s: %s", str(user_id), type(exc).__name__)
            if cancelled:
                try:
                    await _mark_subscriptions_canceled(db, cancelled)
                except Exception as mark_exc:
                    await db.rollback()
                    logger.error("Could not mark subscriptions canceled for user %s: %s", str(user_id), type(mark_exc).__name__)
            raise HTTPException(
                status_code=502, detail=_err("BILLING_CANCEL_FAILED", BILLING_CANCEL_FAILED_MESSAGE)
            ) from None
        cancelled.append(sub.id)
    return cancelled


async def delete_account(
    user_id: uuid.UUID,
    email: str,
    password: Optional[str],
    db: AsyncSession,
) -> None:
    """Delete the signed-in account after the typed email (and password, when it has one) match.

    Stripe first: still-billing subscriptions are cancelled before any row is
    touched, and a Stripe failure deletes nothing. No row lock is held during
    the Stripe call; the users row is locked only for the wipe. The caller
    clears the cookie.
    """
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        _dummy_verify()
        raise _confirmation_failed()

    email_ok = _same_email(email, user.email)
    password_ok = _password_ok(password, user.hashed_password) if user.hashed_password else True
    if not (email_ok and password_ok):
        raise _confirmation_failed()
    # Captured before anonymizing: the "account deleted" email goes here.
    address = user.email
    # End the read transaction so nothing is held while Stripe answers.
    await db.rollback()

    cancelled = await _cancel_stripe_subscriptions(db, user_id)

    try:
        await db.execute(select(User.id).where(User.id == user_id).with_for_update())
        targets = await wipe_user(db, user_id)
        await db.commit()
        end_sessions(user_id)
    except Exception:
        await db.rollback()
        if cancelled:
            # Stripe no longer bills: keep the app from showing an active plan.
            try:
                await _mark_subscriptions_canceled(db, cancelled)
            except Exception as mark_exc:
                await db.rollback()
                logger.error("Could not mark subscriptions canceled for user %s: %s", str(user_id), type(mark_exc).__name__)
        logger.error("Account delete failed for user %s (billing cancelled: %s)", str(user_id), bool(cancelled))
        raise

    await cleanup_after_wipe(targets)
    _schedule_account_deleted_email(user_id, address)
    sentry_sdk.capture_message(f"Account deleted by user (audit): user_id={user_id}", level="info")
    logger.info("Account deleted by user %s", str(user_id))


# ── Change password (batch 12, s36) ──────────────────────────────────────────


def _check_password(password: str, hashed: str) -> bool:
    """bcrypt check (constant time); input bcrypt refuses (over 72 bytes) never matches."""
    try:
        return _verify_password(password, hashed)
    except ValueError:
        return False


async def change_password(
    user_id: uuid.UUID,
    current_password: str,
    new_password: str,
    db: AsyncSession,
) -> str:
    """Replace the signed-in user's password and return a fresh session token for this browser.

    The new bcrypt hash changes the reset fingerprint, so outstanding reset
    links stop working at once. Other browsers keep their session cookie until
    it expires (stateless JWT sessions, no token version column).
    """
    result = await db.execute(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await asyncio.to_thread(_dummy_verify)
        await db.rollback()
        raise HTTPException(status_code=404, detail=_err("USER_NOT_FOUND", "User not found."))
    if not user.hashed_password:
        await db.rollback()
        raise HTTPException(status_code=400, detail=_err("PASSWORD_NOT_SET", PASSWORD_NOT_SET_MESSAGE))

    hashed = user.hashed_password
    if not await asyncio.to_thread(_check_password, current_password, hashed):
        await db.rollback()
        raise HTTPException(
            status_code=400,
            detail=_err("CURRENT_PASSWORD_INCORRECT", CURRENT_PASSWORD_INCORRECT_MESSAGE),
        )
    if new_password == current_password:
        await db.rollback()
        raise HTTPException(status_code=400, detail=_err("PASSWORD_UNCHANGED", PASSWORD_UNCHANGED_MESSAGE))
    if len(new_password.encode("utf-8")) > _BCRYPT_MAX_BYTES:
        # The schema refuses this first; kept so a direct caller never gets a 500.
        await db.rollback()
        raise HTTPException(status_code=422, detail=_err("PASSWORD_TOO_LONG", PASSWORD_TOO_LONG_MESSAGE))

    new_hash = await asyncio.to_thread(_hash_password, new_password)
    # Built before the commit: once the new hash is saved the change is done,
    # so nothing after it may turn the response into a failure.
    # Access tokens of AI agents stay: the person is signed in and knows the old
    # password. A reset, for an account out of its owner's hands, revokes them.
    user.hashed_password = new_hash
    token = await session_token_for(user, db)
    await db.commit()
    logger.info("password changed for user %s", user_id)
    return token
