"""
Publishing service â€” the ONLY place that calls decrypt_credential().
Dispatches publish tasks to each connected platform integration.
"""

import asyncio
import hashlib
import json
import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Mapping, Optional
from uuid import UUID, uuid4

import httpx

from sqlalchemy import inspect, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_credential, encrypt_credential
from app.core.exceptions import PlatformError
from app.core.safe_fetch import MEDIA_FETCH_MAX_IMAGE_BYTES, fetch_media
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.models import (
    Article,
    ArticleStatus,
    CampaignPost,
    CampaignPostStatus,
    CampaignStatus,
    Job,
    Platform,
    PostFormat,
    utcnow,
)
from app.db.repositories.jobs import get_last_publish_results, get_published_platforms_for_campaign
from app.db.repositories.media_items import DOCUMENT_MEDIA_TYPE, get_media_items_by_ids
from app.services.document_render import (
    DOCUMENT_PDF_MISSING_MESSAGE,
    DOCUMENT_POST_STEP_PREFIX,
    document_publish_blocker,
    render_state,
)
from app.services.github_connection import change_github_credential
from app.db.repositories.platform_connections import (
    get_connection_for_platform,
    get_connections_for_client,
    RECONNECT_CLEARABLE_ON_SUCCESS,
    clear_reconnect_mark,
    mark_reconnect_needed,
    upsert_connection,
)
from app.services.connection_health import (
    RECONNECT_REFRESH_FAILED,
    RECONNECT_SIGNED_OUT,
    is_refresh_refused,
    is_signed_out_error,
    parse_scopes,
    threads_token_expiry,
)
from app.db.repositories.published_posts import upsert_published_post
from app.db.repositories.campaign_posts import (
    PUBLISH_CHECKPOINT_KEY,
    PUBLISH_CONTINUATION_KEY,
    PUBLISH_SENT_BEFORE_KEY,
    PUBLISH_TIMEOUT_KEY,
    SENT_MEDIA_KEY,
    _record_is_post,
    abandon_feed_publish,
    acquire_publish_claim,
    clear_publish_attempt,
    clear_publish_meta,
    close_feed_publish,
    format_uses_media,
    note_sent_media,
    open_feed_publish,
    set_publish_meta,
    pick_active_campaign_post,
    release_publish_claim,
    set_publish_attempt,
    clear_publish_failure,
    count_publish_drift,
    get_campaign_post,
    list_publish_drift,
    set_publish_failure,
    set_publish_progress,
    upsert_campaign_post,
)
from app.schemas import content_schemas
from app.services.publish_dispatch import (
    INSTAGRAM_DEAD_CONTAINER_STATUSES,
    FacebookVideoProcessingError,
    InstagramCarouselError,
    InstagramPublishError,
    InstagramVideoProcessingError,
    ThreadsContainerError,
    LinkedInDocumentError,
    LinkedInMultiImageError,
    LinkedInPublishError,
    LinkedInCoverRefusedError,
    LinkedInVideoError,
    LinkedInVideoProcessingError,
    PUBLISH_IN_PROGRESS_RESULT,
    PUBLISH_OUTCOME_UNKNOWN_RESULT,
    PUBLISH_PROCESSING_RESULT,
    PublishAlreadyRunningError,
    PublishContinuationScheduled,
    PublishHalted,
    PublishOutcomeUnknownError,
    PublishStoppedError,
    X_VIDEO_MEDIA_EXPIRED,
    XMultiImageError,
    XVideoProcessingError,
    is_outcome_unknown,
    is_definite_linkedin_refusal,
    is_duplicate_refusal,
    open_linkedin_video_session,
    resolve_reconcile,
    resolve_step,
)
from app.integrations.public_request import nothing_public_yet
from app.services.publish_results import (
    INTERRUPTED_RESULT, failure_result, not_connected_message, publish_result_message,
)
from app.services.pre_publish_validation import (
    facebook_story_image_format_violations,
    linkedin_image_format_violations,
    not_drafted_message,
    validate_post,
)
from app.services.post_formats import (
    as_connected,
    same_destination,
    available_formats,
    excluded_platforms,
    format_not_publishable_message,
    is_format_publishable,
    is_platform_included,
    platform_display_name,
    unpublishable_formats,
)
from bs4 import BeautifulSoup
from app.integrations import github as github_integration
from app.integrations import linkedin as linkedin_integration
from app.integrations import meta as meta_integration
from app.integrations.meta import FacebookVideoRefusedError, InstagramMediaRefusedError
from app.integrations import threads_auth as threads_auth_integration
from app.integrations import twitter as twitter_integration
from app.integrations import webflow as webflow_integration
from app.integrations import wordpress as wordpress_integration
from app.integrations import wordpress_com as wordpress_com_integration
from app.services import video_publish as vp
from app.services import youtube_publish
from app.services.video_removed import VIDEO_REMOVED_MESSAGE, is_removed
from app.services.video_cover import (
    LINKEDIN_VIDEO_COVER_PREFIX,
    NO_COVER_MARK,
    X_VIDEO_COVER_PREFIX,
    without_failed_cover,
)
from app.services.platform_limits import (
    LINKEDIN_POLL_DURATION_LABELS,
    linkedin_poll_duration_enum,
    over_limit,
)

logger = logging.getLogger(__name__)


def _extract_meta_description(blog_html: str) -> str:
    """Extract the <!-- meta: ... --> comment.

    Returns empty string if the comment is absent rather than falling back
    to the first paragraph -- the fallback previously caused meta description
    and excerpt to share identical content.
    """
    match = re.search(r"<!--\s*meta:\s*(.+?)\s*-->", blog_html, re.IGNORECASE | re.DOTALL)
    if match:
        return " ".join(match.group(1).split())[:160]
    return ""


# Result strings that count as a published outcome for a platform leg.
_SUCCESS_RESULTS = frozenset({"success", "success_text_only", "already_published"})
# A neutral result: the platform had no content for this format. Never a
# destination, never a failure. "already_publishing" (another run holds the
# leg's claim) is neutral too: that run owns the outcome.
# "processing" (Story 29.3) is neutral too: a video leg is uploading or the
# platform is processing it, and a continuation of the same job will finish it.
_NEUTRAL_RESULTS = frozenset({"skipped", PUBLISH_IN_PROGRESS_RESULT, PUBLISH_PROCESSING_RESULT})

# The run-level publish claim lease (engine hardening). Must exceed the longest
# single step: the LinkedIn Document readiness wait is 300 seconds and the
# Instagram container wait 4 minutes. Renewed before every step, between the
# inline polls of a processing wait, and after every chunk of a chunked upload
# (Story 29.3), whose slices (``video_publish``) stay far below it.
PUBLISH_CLAIM_TTL_SECONDS = 15 * 60


def has_publish_in_flight(results: Mapping[str, str]) -> bool:
    """True when a leg was skipped because another run is publishing it.

    The workers then leave the Campaign status to that run instead of
    deriving a status from a result set that is not final.
    """
    return any(value == PUBLISH_IN_PROGRESS_RESULT for value in results.values())


def has_publish_continuation(results: Mapping[str, str]) -> bool:
    """True when a leg is still uploading or processing (Story 29.3).

    The result set is not final: the worker keeps the same ``jobs`` record
    ``in_progress``, leaves the Campaign status alone, and schedules a
    continuation that finishes the leg and then derives the status.
    """
    return any(value == PUBLISH_PROCESSING_RESULT for value in results.values())


async def _publish_halted(db: AsyncSession, campaign, *, platform: str, fmt: str, halt: PublishHalted) -> str:
    """Turn an engine stop into the publisher's result token.

    Already publishing: nothing was posted and another run owns the leg, so the
    leg is left exactly as it is (never flipped to failed). Unknown outcome: the
    leg is marked failed with the plain "check before posting again" reason so
    the retry surface can offer "It is live" and "Post again anyway". When that
    cannot be stored the result is still unknown: the attempt on the leg stays,
    and the card reads the reason from the job.
    """
    # Never read from the Campaign itself: a rollback may have emptied it.
    state = inspect(campaign, raiseerr=False)
    campaign_id = state.identity[0] if state is not None and state.identity else campaign.id
    if isinstance(halt, PublishOutcomeUnknownError):
        logger.error(
            "publish outcome unknown campaign=%s platform=%s format=%s step=%s",
            campaign_id, platform, fmt, halt.step,
        )
        try:
            await set_publish_failure(
                db, campaign_id=campaign_id, platform=platform, post_format=fmt, reason=halt.message
            )
        except Exception:
            logger.warning(
                "could not store the unknown result campaign=%s platform=%s", campaign_id, platform, exc_info=True
            )
        return PUBLISH_OUTCOME_UNKNOWN_RESULT
    if isinstance(halt, PublishContinuationScheduled):
        # Progress and the continuation are persisted; the leg stays pending.
        logger.info(
            "publish continues later campaign=%s platform=%s format=%s kind=%s",
            campaign_id, platform, fmt, halt.kind,
        )
        return PUBLISH_PROCESSING_RESULT
    logger.warning(
        "publish skipped, already being published campaign=%s platform=%s format=%s",
        campaign_id, platform, fmt,
    )
    return PUBLISH_IN_PROGRESS_RESULT


def derive_campaign_status(results: Mapping[str, str]) -> CampaignStatus:
    """Derive the campaign-level publish status from per-platform results.

    This is the single authority for mapping the per-platform results dict the
    orchestrator produces to a campaign-level status. Both run_publish and
    run_publish_retry call it; no inline results-dict derivation exists anywhere
    else.

    Success vocabulary is exactly {"success", "success_text_only",
    "already_published"}. "skipped" is neutral (a platform with no content for
    this format, never a destination). Every other value (including
    "over_limit" and any error string) is a failure.

    Rules:
      - all-success -> published
      - all-failed -> failed
      - at least one success and at least one failure -> partially_published
      - nothing accomplished (no successes and no failures, e.g. all skipped or
        empty) -> failed (preserves prior behavior)
    """
    has_success = False
    has_failure = False
    for value in results.values():
        if value in _SUCCESS_RESULTS:
            has_success = True
        elif value in _NEUTRAL_RESULTS:
            continue
        else:
            has_failure = True

    if has_success and has_failure:
        return CampaignStatus.partially_published
    if has_success:
        return CampaignStatus.published
    # No successes: failed whether some leg failed or nothing was accomplished
    # (all-skipped and empty results both preserve the prior failed behavior).
    return CampaignStatus.failed


async def blog_is_live(db: AsyncSession, campaign_id: UUID) -> bool:
    """The Campaign's Blog is published."""
    rows = await db.execute(
        select(Article.id).where(Article.campaign_id == campaign_id, Article.status == ArticleStatus.published).limit(1)
    )
    return rows.first() is not None


async def blog_was_committed(db: AsyncSession, campaign_id: UUID) -> bool:
    """The Campaign's blog was committed to GitHub, so it is on its site. A pull request may still wait."""
    rows = await db.execute(
        select(Job.error_details).where(
            Job.campaign_id == campaign_id, Job.job_type == "github_publish", Job.status == "complete"
        )
    )
    return any("commit_sha" in (details or "") for details in rows.scalars().all())


async def campaign_status_after(db: AsyncSession, campaign, results: Mapping[str, str]) -> CampaignStatus:
    """The Campaign status after a publish job that ended with ``results`` (Story 36-8a).

    ``derive_campaign_status`` knows only this job. A platform removed from the Campaign
    does not count, and a Campaign never becomes ``failed`` while something of it is out:
    a post of an earlier publish, or its Blog (on GitHub: the status, or the commit
    while other runs still waited).
    """
    removed = excluded_platforms(campaign)
    derived = derive_campaign_status({key: value for key, value in results.items() if key not in removed})
    if derived != CampaignStatus.failed or campaign is None:
        return derived
    status = getattr(campaign, "status", None)
    something_is_out = (
        getattr(status, "value", status) in (CampaignStatus.published.value, CampaignStatus.partially_published.value)
        or bool(await get_published_platforms_for_campaign(db, campaign.id))
        or await blog_is_live(db, campaign.id)
        or await blog_was_committed(db, campaign.id)
    )
    return CampaignStatus.partially_published if something_is_out else derived


@dataclass
class _LoadedConnection:
    """The connection row a publish loaded: its ``updated_at`` (race guard) and mark."""

    updated_at: object
    reconnect_reason: Optional[str]


@dataclass
class _PublishConnections:
    """What the running publish loaded: the Client and each platform's connection row."""

    client_id: Optional[UUID] = None
    by_platform: Optional[dict] = None


# Set by ``dispatch_publish`` and ``dispatch_publish_for_platform`` (Story 34-33)
# so a mark or clear from deep inside a format publisher applies only to the
# credentials that publish actually used.
_loaded_connections: ContextVar[Optional[_PublishConnections]] = ContextVar("loaded_connections", default=None)


def _remember_loaded_connection(client_id, platform: str, conn) -> None:
    state = _loaded_connections.get()
    if state is None:
        return
    state.client_id = client_id
    if state.by_platform is None:
        state.by_platform = {}
    reason = getattr(conn, "reconnect_reason", None)
    state.by_platform[platform] = _LoadedConnection(
        updated_at=getattr(conn, "updated_at", None),
        reconnect_reason=reason if isinstance(reason, str) else None,
    )


def _loaded_connection(platform: str) -> Optional[_LoadedConnection]:
    state = _loaded_connections.get()
    if state is None or not state.by_platform:
        return None
    return state.by_platform.get(platform)


async def _mark_reconnect_quietly(client_id: UUID, platform: str, reason: str) -> None:
    """Mark a connection for reconnect without ever failing the publish path.

    Applies only to the credentials this publish loaded (``updated_at`` guard);
    with no loaded row on record it does nothing. Runs in its own session.
    """
    loaded = _loaded_connection(platform)
    if loaded is None or not isinstance(loaded.updated_at, datetime):
        logger.info("No loaded %s connection to mark for reconnect client=%s", platform, client_id)
        return
    try:
        if await mark_reconnect_needed(client_id, platform, reason, loaded_updated_at=loaded.updated_at):
            loaded.reconnect_reason = reason
    except Exception:
        logger.warning("Could not mark %s for reconnect client=%s", platform, client_id, exc_info=True)


async def _note_signed_out(db: AsyncSession, client_id: UUID, platform: str, exc: Exception) -> None:
    """A publish the platform refused as signed out marks ``signed_out``.

    HTTP 401, or a Meta OAuthException code 190 (``is_signed_out_error``).
    Called after the failure is recorded; never raises, never touches ``db``.
    """
    if is_signed_out_error(exc):
        await _mark_reconnect_quietly(client_id, platform, RECONNECT_SIGNED_OUT)


async def _clear_marks_after_success(client_id: UUID, results: Mapping[str, str]) -> None:
    """A successful publish proves the token works: clear ``refresh_failed`` or ``signed_out``."""
    for platform, value in results.items():
        if value not in ("success", "success_text_only"):
            continue
        loaded = _loaded_connection(platform)
        if loaded is None or loaded.reconnect_reason not in RECONNECT_CLEARABLE_ON_SUCCESS:
            continue
        if not isinstance(loaded.updated_at, datetime):
            continue
        try:
            await clear_reconnect_mark(client_id, platform, loaded_updated_at=loaded.updated_at)
        except Exception:
            logger.warning("Could not clear the %s reconnect mark client=%s", platform, client_id, exc_info=True)


def _remember_refreshed_connection(platform: str, conn) -> None:
    """A refresh stored new credentials and cleared the mark: guard on the new row."""
    loaded = _loaded_connection(platform)
    if loaded is None:
        return
    updated_at = getattr(conn, "updated_at", None)
    if isinstance(updated_at, datetime):
        loaded.updated_at = updated_at
    loaded.reconnect_reason = None


async def _refresh_x_token_if_needed(cred: dict, db: AsyncSession, client_id: UUID) -> dict:
    """Refresh the X access token using the stored refresh token, then persist the new tokens.

    A refused refresh (400, 401, 403) marks the connection ``refresh_failed``;
    a successful one clears any reconnect mark in the same write as the new
    tokens. Neither ever fails the publish path. X stores no blocking expiry.
    """
    refresh_token = cred.get("refresh_token")
    if not refresh_token:
        return cred
    try:
        tokens = await twitter_integration.refresh_access_token(refresh_token)
    except (PlatformError, httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning("X token refresh failed for client %s: %s", client_id, exc)
        if is_refresh_refused(exc):
            await _mark_reconnect_quietly(client_id, "x", RECONNECT_REFRESH_FAILED)
        return cred
    updated = dict(cred)
    updated["access_token"] = tokens["access_token"]
    if tokens.get("refresh_token"):
        updated["refresh_token"] = tokens["refresh_token"]
    encrypted = encrypt_credential(json.dumps(updated))
    health: dict = {"token_expires_at": None, "clear_reconnect": True}
    scopes = parse_scopes(tokens.get("scope"))
    if scopes is not None:
        health["granted_scopes"] = scopes
    stored = await upsert_connection(db, client_id, "x", encrypted, **health)
    _remember_refreshed_connection("x", stored)
    return updated


async def _refresh_threads_token_if_needed(cred: dict, db: AsyncSession, client_id: UUID) -> dict:
    """Renew Threads long-lived token if within 7 days of 60-day expiry.

    Token is renewed proactively when >= 53 days old (60 - 7 buffer).
    Non-fatal on failure -- returns original cred so publish attempt still proceeds.
    """
    token_acquired_at = cred.get("token_acquired_at")
    if not token_acquired_at:
        return cred
    try:
        acquired = datetime.fromisoformat(token_acquired_at)
        days_old = (datetime.now(timezone.utc) - acquired).days
        if days_old < 53:
            return cred
    except (ValueError, TypeError):
        return cred

    user_access_token = cred.get("user_access_token")
    if not user_access_token:
        return cred

    try:
        new_token = await threads_auth_integration.renew_long_lived_token(user_access_token)
        updated = dict(cred)
        updated["user_access_token"] = new_token
        acquired_at = datetime.now(timezone.utc)
        updated["token_acquired_at"] = acquired_at.isoformat()
        encrypted = encrypt_credential(json.dumps(updated))
        stored = await upsert_connection(
            db, client_id, "threads", encrypted,
            token_expires_at=threads_token_expiry(acquired_at),
            clear_reconnect=True,
        )
        logger.info("Threads token renewed for client %s", client_id)
    except Exception as exc:
        logger.warning("Threads token renewal failed for client %s: %s", client_id, exc)
        if is_refresh_refused(exc):
            await _mark_reconnect_quietly(client_id, "threads", RECONNECT_REFRESH_FAILED)
        return cred
    _remember_refreshed_connection("threads", stored)
    return updated


def _resolve_platform_content(campaign, platform: str) -> str:
    """Resolve the text actually published for a platform, applying the publisher fallback.

    Mirrors the fallback chains used by dispatch_publish exactly:
      instagram   <- instagram_caption or linkedin_post
      facebook_page <- facebook_post or linkedin_post
      threads     <- threads_post or x_post
      x           <- x_post
      linkedin    <- linkedin_post

    A whitespace-only column counts as absent (falls through to the fallback),
    matching the migration backfill's _resolve_text so a re-published post
    resolves identically to a backfilled one.
    """
    def _first(*vals):
        for v in vals:
            if v and str(v).strip():
                return v
        return ""
    if platform == "instagram":
        return _first(campaign.instagram_caption, campaign.linkedin_post)
    if platform == "facebook_page":
        return _first(campaign.facebook_post, campaign.linkedin_post)
    if platform == "threads":
        return _first(campaign.threads_post, campaign.x_post)
    if platform == "x":
        return _first(campaign.x_post)
    if platform == "linkedin":
        return _first(campaign.linkedin_post)
    return ""


def resolve_platform_text(campaign, platform: str) -> str:
    """Public alias of the publisher fallback chain (Story 28.2).

    The format switch seeds a carousel/multi-image caption from exactly the
    text a feed publish would have used for that platform.
    """
    return _resolve_platform_content(campaign, platform)


async def _atomic_dual_write(
    db: AsyncSession,
    *,
    campaign,
    platform: str,
    post_format: str,
    content: dict,
    platform_post_id: str,
    permalink: Optional[str],
    published_at: datetime,
) -> None:
    """Atomically write the PublishedPost row and the campaign_posts leg (Story 27.2).

    Both upserts run with ``commit=False`` under ONE shared transaction: the
    ``db.commit()`` persists both or, on any failure, ``db.rollback()`` persists
    neither (no silent half-write). On a failed commit we log exactly ONE
    divergence line carrying enough context to reconcile (campaign_id, platform,
    post_format, platform_post_id, permalink) and swallow -- capture stays
    best-effort and never raises. The log line carries ids/permalinks only,
    never a token or credential.

    Only a ``published`` result ever reaches this path: PublishedPost records
    successes only, so the campaign_posts leg is written with
    ``status='published'``. Pending/failed legs write neither row.
    """
    campaign_id = campaign.id  # The rollback empties the Campaign.
    try:
        await upsert_published_post(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            platform_post_id=platform_post_id,
            permalink=permalink,
            published_at=published_at,
            commit=False,
        )
        await upsert_campaign_post(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=post_format,
            content=content,
            status="published",
            platform_post_id=platform_post_id,
            permalink=permalink,
            published_at=published_at,
            commit=False,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        logger.warning(
            "publish_dual_write_divergence campaign_id=%s platform=%s post_format=%s "
            "platform_post_id=%s permalink=%s",
            campaign_id, platform, post_format, platform_post_id, permalink,
            exc_info=True,
        )


async def run_resumable_publish(
    db: AsyncSession,
    *,
    campaign_id: UUID,
    client_id: UUID,
    platform: str,
    post_format: PostFormat,
    content: dict,
    step_calls: list[dict],
    permalink_resolver=None,
    primary_ref_index: int = -1,
    claim_ttl_seconds: int = PUBLISH_CLAIM_TTL_SECONDS,
    media_refs: Optional[list] = None,
) -> None:
    """Run an ordered multi-step publish that records progress and resumes safely.

    Engine guarantees (engine hardening before Epic 29; see the "Engine
    guarantees" section of epic-28-context.md):

    - Run-level claim: a lease in ``meta.publish_claim`` is taken with one
      conditional UPDATE before any step, renewed before every step, released
      in ``finally``, and expires on its own after ``claim_ttl_seconds`` (so a
      crashed worker blocks nobody for long). A run that cannot take it raises
      ``PublishAlreadyRunningError`` before any platform call; publishers
      return ``"already_publishing"`` and do NOT mark the leg failed.
    - Attempt marker: a ``step_call`` flagged ``non_idempotent: True`` (the
      call that creates the visible post) gets ``meta.publish_attempt``
      committed BEFORE the platform call and cleared once the outcome is known.
      A definite refusal (4xx with a clear error, connection never made)
      clears it and re-raises, so a normal retry stays available. An unknown
      outcome (timeout or connection loss after sending, 5xx, 408, an
      unreadable 2xx) keeps it; the registered reconcile callable
      (``register_reconcile``), if any, may settle it (found: recorded and
      stamped published; not created: ordinary failure). Otherwise, and on any
      later run that finds the marker, ``PublishOutcomeUnknownError`` stops
      the run: the post may be live and only an explicit "post again anyway"
      (the retry route clears the marker) runs the step again.
    - ``claim_ttl_seconds`` must exceed the longest single step (the
      LinkedIn Document wait is 300 seconds; the default is 15 minutes).

    The reusable resumable-publish engine (Story 27.5). Stories 27.9/27.10 pass
    their poll/thread ``step_calls`` into this function; the live dispatcher is
    intentionally left untouched, mirroring how Story 27.3 shipped the registry.

    Flow:
      0. Validate the step plan (non-empty, unique step names) and the ``content``
         shape before any DB write.
      1. Resolve the ``(platform, post_format)`` step ONCE via ``resolve_step``
         (raises ``StepNotRegisteredError`` before any step runs when the pair is
         unregistered, so no leg is stamped).
      2. Load any existing leg first; create a ``pending`` leg only when none
         exists so a retry never clobbers an already-published leg's result
         fields or downgrades its status.
      3. For each ordered entry in ``step_calls`` (``{name, kwargs}``): if a
         record with that ``step`` name is already present in
         ``meta.publish_progress``, skip it and reuse its recorded ``ref``;
         otherwise invoke the resolved step once, append a
         ``{step, ref, done_at}`` record, and persist the whole progress list
         immediately (crash-safe) via ``set_publish_progress``.
      4. After the terminal step succeeds, fetch the permalink via
         ``permalink_resolver`` (best-effort, fault-isolated) and stamp the leg
         ``status=published, platform_post_id=<terminal ref>, permalink,
         published_at`` via ``upsert_campaign_post``, preserving the original
         ``published_at`` on a full resume.

    A step raising mid-sequence re-raises: earlier progress is already persisted,
    the leg stays ``pending`` (no published stamp), and a retry resumes at the
    first step absent from ``publish_progress``.

    ``permalink_resolver`` is an optional async callable ``(ref) -> str | None``.
    This engine writes ``campaign_posts`` only; it never writes ``PublishedPost``.

    Reply chaining (Story 27.10): when a ``step_call`` carries
    ``chain_from_prior: True``, the prior completed step's ref is injected as its
    ``in_reply_to_tweet_id`` kwarg (None before the first live step), so each
    thread post replies to the previous one on both a fresh run and a resume.
    Feed and poll ``step_calls`` omit the flag, so their kwargs are unchanged.

    ``primary_ref_index`` selects which recorded step's ref is stamped as the
    canonical ``platform_post_id``/permalink. The default ``-1`` keeps the
    terminal-ref behavior for single-step feed/poll; a thread passes ``0`` so the
    ROOT tweet (the shareable permalink X shows the whole thread from) is stamped.

    Ref injection (Story 28.3): a ``step_call`` may carry ``refs_from``, a map of
    ``{kwarg_name: step_name | [step_name, ...]}``. Before the step runs, the
    engine sets that kwarg to the recorded ref of the named earlier step (or the
    list of refs, in the listed order), on a fresh run and on a resume alike. A
    named step must appear EARLIER in ``step_calls`` and an injected kwarg must
    not also be a static kwarg (or the chained reply id); both are checked before
    any DB write. The Instagram carousel uses it to pass its child container ids to
    the parent container and the parent id to the readiness and publish steps;
    multi-image publishers can pass uploaded media ids to the final post.
    """
    platform_value = platform.value if isinstance(platform, Platform) else platform
    post_format_value = (
        post_format.value if isinstance(post_format, PostFormat) else post_format
    )

    # Validate the step plan up front: at least one step, and step names (the
    # resume keys) must be unique so a duplicate name can never silently skip a
    # real leg. Raised before any DB write.
    if not step_calls:
        raise ValueError("run_resumable_publish requires at least one step call")
    names = [step_call["name"] for step_call in step_calls]
    if len(names) != len(set(names)):
        raise ValueError("run_resumable_publish step_calls names must be unique")
    for position, step_call in enumerate(step_calls):
        if step_call.get("non_idempotent") and (
            step_call.get("processing_wait") or step_call.get("chunked_upload")
        ):
            # A post-creating step is never a wait or an upload (Story 29.3).
            raise ValueError(
                "run_resumable_publish non_idempotent steps cannot be processing_wait or chunked_upload"
            )
        earlier = set(names[:position])
        refs_from = step_call.get("refs_from") or {}
        static_kwargs = set(step_call.get("kwargs", {}))
        if step_call.get("chain_from_prior"):
            static_kwargs.add("in_reply_to_tweet_id")
        if static_kwargs & set(refs_from):
            raise ValueError(
                "run_resumable_publish refs_from must not overwrite a step kwarg"
            )
        for source in refs_from.values():
            sources = [source] if isinstance(source, str) else list(source)
            if not sources or any(name not in earlier for name in sources):
                raise ValueError(
                    "run_resumable_publish refs_from must name earlier steps only"
                )

    # 1. Validate content shape before writing any leg.
    validated_content = content_schemas.validate_content(post_format, content)

    # 2. Resolve the step ONCE for the (platform, post_format) pair. An
    #    unregistered pair raises StepNotRegisteredError here, before any leg is
    #    written or stamped.
    step = resolve_step(platform, post_format)

    # 3. Load any existing leg FIRST so a retry never clobbers it. Create a fresh
    #    pending leg only when none exists; never downgrade an already-published
    #    leg back to pending or wipe its result fields. Prior progress lets a
    #    retry skip already-completed steps.
    existing = await get_campaign_post(
        db, campaign_id, platform_value, post_format_value, for_update=True
    )
    if existing is None:
        await upsert_campaign_post(
            db,
            campaign_id=campaign_id,
            client_id=client_id,
            platform=platform_value,
            post_format=post_format_value,
            content=validated_content,
            status=CampaignPostStatus.pending.value,
        )
        meta: dict = {}
        prior_published_at = None
    else:
        meta = existing.meta if isinstance(existing.meta, dict) else {}
        # Preserve the original publish timestamp so a full resume is idempotent.
        prior_published_at = (
            existing.published_at
            if existing.status == CampaignPostStatus.published.value
            else None
        )

    # Run-level claim (engine hardening): acquired while the row lock from the
    # read above is still held, so the progress just read is the progress this
    # run owns. It survives the per-step commits; a second run (retry racing the
    # scheduler, a double click) stops here without any platform call.
    claim_token = uuid4().hex
    claimed = await acquire_publish_claim(
        db,
        campaign_id=campaign_id,
        platform=platform_value,
        post_format=post_format_value,
        token=claim_token,
        ttl_seconds=claim_ttl_seconds,
    )
    if not claimed:
        logger.warning(
            "run_resumable_publish: leg already claimed campaign=%s platform=%s format=%s",
            campaign_id, platform_value, post_format_value,
        )
        raise PublishAlreadyRunningError()
    try:
        await _run_claimed_steps(
            db,
            campaign_id=campaign_id,
            client_id=client_id,
            platform_value=platform_value,
            post_format=post_format,
            post_format_value=post_format_value,
            validated_content=validated_content,
            step=step,
            step_calls=step_calls,
            meta=meta,
            prior_published_at=prior_published_at,
            permalink_resolver=permalink_resolver,
            primary_ref_index=primary_ref_index,
            claim_token=claim_token,
            claim_ttl_seconds=claim_ttl_seconds,
            media_refs=media_refs,
        )
    finally:
        await _release_claim_quietly(
            db, campaign_id=campaign_id, platform=platform_value,
            post_format=post_format_value, token=claim_token,
        )


async def _release_claim_quietly(db: AsyncSession, **kwargs) -> None:
    """Release the run-level claim; never mask the run's own outcome.

    A failure here only delays the next run until the lease expires.
    """
    try:
        await release_publish_claim(db, **kwargs)
    except Exception:
        logger.warning("run_resumable_publish: could not release the publish claim", exc_info=True)
        try:
            await db.rollback()
            await release_publish_claim(db, **kwargs)
        except Exception:
            logger.warning("run_resumable_publish: claim release retry failed; lease will expire", exc_info=True)


async def _reconcile_unknown(reconcile, kwargs: dict, *, campaign_id, platform: str, step_name: str):
    """Ask the registered reconcile callable about an unknown step; None if it cannot tell."""
    if reconcile is None:
        return None
    try:
        return await reconcile(**kwargs)
    except Exception:
        logger.warning(
            "run_resumable_publish: reconcile failed campaign=%s platform=%s step=%s",
            campaign_id, platform, step_name, exc_info=True,
        )
        return None


def _names_before(step_calls: list[dict], name: str) -> list[str]:
    """The names of the steps a plan runs before ``name``."""
    names = [step_call["name"] for step_call in step_calls]
    return names[: names.index(name)]


async def _run_claimed_steps(
    db: AsyncSession,
    *,
    campaign_id: UUID,
    client_id: UUID,
    platform_value: str,
    post_format: PostFormat,
    post_format_value: str,
    validated_content: dict,
    step,
    step_calls: list[dict],
    meta: dict,
    prior_published_at,
    permalink_resolver,
    primary_ref_index: int,
    claim_token: str,
    claim_ttl_seconds: int,
    media_refs: Optional[list] = None,
) -> None:
    """The body of ``run_resumable_publish`` that runs while this run holds the claim.

    ``media_refs`` (Story 36-9): the media this plan sends, noted with the attempt.
    """
    progress: list = list(meta.get("publish_progress", []) or [])
    done_by_name = {record["step"]: record for record in progress}
    attempt = meta.get("publish_attempt") if isinstance(meta.get("publish_attempt"), dict) else None
    # The step the customer chose to run again although its post may be live.
    sent_before = meta.get(PUBLISH_SENT_BEFORE_KEY)
    sent_before = sent_before.get("step") if isinstance(sent_before, dict) else None
    plan_names = {step_call["name"] for step_call in step_calls}
    leg_keys = {"campaign_id": campaign_id, "platform": platform_value, "post_format": post_format_value}
    format_enum = post_format if isinstance(post_format, PostFormat) else PostFormat(post_format_value)
    reconcile = resolve_reconcile(platform_value, format_enum)

    if attempt is not None:
        attempted = attempt.get("step")
        if attempted in done_by_name:
            # The step finished and was recorded; only the marker cleanup was lost.
            await clear_publish_attempt(db, **leg_keys)
            attempt = None
        elif attempted not in plan_names:
            # Started under an earlier plan (the post was edited since): the old
            # version may be live and there is nothing to reconcile it against.
            raise PublishOutcomeUnknownError(platform_value, str(attempted))
        elif any(name not in done_by_name for name in _names_before(step_calls, attempted)):
            # Every earlier step was recorded when that post started. Making a
            # container or an upload again would give a new one that was never
            # posted, and reading that one says nothing about the first post.
            raise PublishOutcomeUnknownError(platform_value, str(attempted))

    # Durable video publish state (Story 29.3): when a processing wait or a
    # chunked upload continues in a later run, these carry where it stands.
    continuation = meta.get(PUBLISH_CONTINUATION_KEY)
    continuation = continuation if isinstance(continuation, dict) else None
    checkpoint = meta.get(PUBLISH_CHECKPOINT_KEY)
    checkpoint = checkpoint if isinstance(checkpoint, dict) else None
    engine_keys_present = bool(continuation or checkpoint or meta.get(PUBLISH_TIMEOUT_KEY))
    if meta.get(PUBLISH_TIMEOUT_KEY):
        # A new run is a new attempt: an earlier timeout no longer describes
        # this leg (a later failure must never read as "timed out").
        await clear_publish_meta(db, **leg_keys, keys=(PUBLISH_TIMEOUT_KEY,))

    async def _renew() -> None:
        still_held = await acquire_publish_claim(
            db, **leg_keys, token=claim_token, ttl_seconds=claim_ttl_seconds,
        )
        if not still_held:
            logger.warning(
                "run_resumable_publish: claim lost mid-step campaign=%s platform=%s",
                campaign_id, platform_value,
            )
            raise PublishAlreadyRunningError()

    post_steps = {step_call["name"] for step_call in step_calls if step_call.get("non_idempotent")}

    async def _refused() -> None:
        """The platform has nothing of this step. The note of what was sent stays only for a post on record."""
        await clear_publish_attempt(db, **leg_keys, nothing_sent=not any(map(_record_is_post, progress)))

    async def _record(name: str, ref: str, sent=media_refs) -> None:
        record = {"step": name, "ref": ref, "done_at": utcnow().isoformat()}
        if name in post_steps:
            # Epic 29 retro FN-2: a format switch keeps only the records of
            # steps that created a post.
            record["posted"] = True
            if sent and isinstance(sent, list):
                record["media"] = [str(ref) for ref in sent]  # Story 36-9
        progress.append(record)
        done_by_name[name] = record
        # Persist immediately after each success so a crash is recoverable.
        await set_publish_progress(
            db,
            campaign_id=campaign_id,
            platform=platform_value,
            post_format=post_format_value,
            progress=progress,
        )

    terminal_ref: Optional[str] = None
    for step_call in step_calls:
        name = step_call["name"]
        kwargs = step_call.get("kwargs", {})
        if name in done_by_name:
            # Already completed on a prior attempt: skip, reuse its ref.
            terminal_ref = done_by_name[name]["ref"]
            continue
        if step_call.get("chain_from_prior"):
            # Reply chaining (Story 27.10) is the engine's job, not the step's:
            # copy the kwargs and point this post at the prior completed step's
            # ref (None before the first live step, so the root post is a plain
            # tweet). On a resume, terminal_ref is the last recorded tweet, so the
            # chain reconnects correctly after skipping already-posted tweets.
            kwargs = {**kwargs, "in_reply_to_tweet_id": terminal_ref}
        refs_from = step_call.get("refs_from") or {}
        if refs_from:
            # Every named source ran earlier in this plan (checked up front), so
            # its record is present whether it ran now or on a prior attempt.
            injected = {}
            for kwarg_name, source in refs_from.items():
                if isinstance(source, str):
                    injected[kwarg_name] = done_by_name[source]["ref"]
                else:
                    injected[kwarg_name] = [done_by_name[name]["ref"] for name in source]
            kwargs = {**kwargs, **injected}

        # Renew the lease before every step, so a long wait in the previous
        # step never lets a second run take over mid-publish.
        still_ours = await acquire_publish_claim(
            db, **leg_keys, token=claim_token, ttl_seconds=claim_ttl_seconds,
        )
        if not still_ours:
            logger.warning(
                "run_resumable_publish: claim lost before step %s campaign=%s platform=%s",
                name, campaign_id, platform_value,
            )
            raise PublishAlreadyRunningError()

        non_idempotent = bool(step_call.get("non_idempotent"))
        if non_idempotent and attempt is not None and attempt.get("step") == name:
            # A previous run started this post and never learned the outcome.
            # Never re-execute silently: reconcile, or stop for confirmation.
            found = await _reconcile_unknown(
                reconcile, kwargs, campaign_id=campaign_id, platform=platform_value, step_name=name,
            )
            attempt = None
            if found is not None and found.posted and found.ref:
                await _record(name, found.ref, meta.get(SENT_MEDIA_KEY))  # what that run sent
                await clear_publish_attempt(db, **leg_keys)
                terminal_ref = found.ref
                continue
            if found is None or found.posted:
                raise PublishOutcomeUnknownError(platform_value, name)
            # Confirmed not created: run it again below.
            await _refused()

        if non_idempotent:
            await set_publish_attempt(db, **leg_keys, step=name, media_refs=media_refs)
        kind = vp.step_kind(step_call)
        step_started = vp.monotonic()
        durable = bool(step_call.get("processing_wait") or step_call.get("chunked_upload"))
        if durable:
            engine_keys_present = True

        def _metric(outcome: str, error: Optional[BaseException] = None) -> None:
            try:
                vp.record_step(
                    platform=platform_value, post_format=post_format_value, step=kind,
                    outcome=outcome, duration_seconds=vp.monotonic() - step_started,
                    campaign_id=campaign_id, error=error,
                )
            except Exception:  # metrics never break a publish
                logger.debug("publish step metric failed", exc_info=True)

        try:
            if step_call.get("processing_wait"):
                result = await _run_processing_wait(
                    db, step=step, kwargs=kwargs, name=name, leg_keys=leg_keys,
                    platform_value=platform_value, post_format_value=post_format_value,
                    continuation=continuation, renew=_renew,
                )
            elif step_call.get("chunked_upload"):
                result = await _run_chunked_step(
                    db, step=step, kwargs=kwargs, name=name, leg_keys=leg_keys,
                    platform_value=platform_value, post_format_value=post_format_value,
                    continuation=continuation, checkpoint=checkpoint, renew=_renew,
                )
            else:
                result = await step(**kwargs)
        except PublishContinuationScheduled:
            _metric("continued")
            raise
        except PublishHalted as halt:
            _metric("halted", halt)
            raise
        except vp.ProcessingTimeoutError as exc:
            _metric("timeout", exc)
            raise
        except Exception as exc:
            unknown = non_idempotent and is_outcome_unknown(exc)
            _metric("unknown" if unknown else "failed", exc)
            if not non_idempotent:
                raise
            if not unknown and name == sent_before and is_duplicate_refusal(exc):
                # The platform has the post of the earlier run. The attempt stays.
                raise PublishOutcomeUnknownError(platform_value, name, already_there=True) from exc
            if not unknown:
                # A definite refusal before acceptance: nothing was posted, so a
                # normal retry (no confirmation) stays available.
                await _refused()
                raise
            logger.warning(
                "run_resumable_publish: outcome unknown campaign=%s platform=%s step=%s: %s",
                campaign_id, platform_value, name, type(exc).__name__,
            )
            found = await _reconcile_unknown(
                reconcile, kwargs, campaign_id=campaign_id, platform=platform_value, step_name=name,
            )
            if found is not None and found.posted and found.ref:
                await _record(name, found.ref)
                await clear_publish_attempt(db, **leg_keys)
                terminal_ref = found.ref
                continue
            if found is not None and not found.posted:
                # The platform confirms nothing was created: an ordinary failure.
                await _refused()
                raise
            raise PublishOutcomeUnknownError(platform_value, name) from exc
        _metric("ok")
        terminal_ref = result.ref
        await _record(name, result.ref)
        if step_call.get("chunked_upload"):
            # Only now that the step is recorded may its chunk checkpoint go:
            # a crash in between resumes from the record, never from zero.
            await clear_publish_meta(db, **leg_keys, keys=(PUBLISH_CHECKPOINT_KEY,))
        if non_idempotent:
            await clear_publish_attempt(db, **leg_keys)

    # 4. Terminal success: the engine (not the integration) fetches the permalink
    #    and stamps the leg published. Permalink resolution is best-effort and
    #    fault-isolated (AD-A10): a permalink failure must never undo or block the
    #    published stamp (it can be backfilled), so an externally-published post is
    #    never left marked pending.
    # Select the canonical ref to stamp. primary_ref_index defaults to -1 (the
    # terminal step) for feed/poll; a thread passes 0 to stamp the ROOT tweet.
    # Fall back to terminal_ref if progress is somehow empty.
    if progress and -len(progress) <= primary_ref_index < len(progress):
        primary_ref = progress[primary_ref_index]["ref"]
    else:
        primary_ref = terminal_ref

    permalink: Optional[str] = None
    if permalink_resolver is not None and primary_ref is not None:
        try:
            permalink = await permalink_resolver(primary_ref)
        except Exception as exc:
            logger.warning(
                "run_resumable_publish: permalink resolution failed for "
                "campaign=%s platform=%s format=%s: %s",
                campaign_id,
                platform_value,
                post_format_value,
                exc,
            )
            permalink = None

    await upsert_campaign_post(
        db,
        campaign_id=campaign_id,
        client_id=client_id,
        platform=platform_value,
        post_format=post_format_value,
        content=validated_content,
        status=CampaignPostStatus.published.value,
        platform_post_id=primary_ref,
        permalink=permalink,
        published_at=prior_published_at or utcnow(),
    )

    # A leg that failed a prior attempt carries meta.publish_failure; now that it
    # is published, clear that stale record so a published leg never surfaces a
    # misleading failure (the jsonb delete is a no-op when the key is absent).
    await clear_publish_failure(
        db,
        campaign_id=campaign_id,
        platform=platform_value,
        post_format=post_format_value,
    )
    if engine_keys_present:
        # The durable video state is finished with (Story 29.3).
        await clear_publish_meta(
            db, **leg_keys,
            keys=(PUBLISH_CONTINUATION_KEY, PUBLISH_CHECKPOINT_KEY, PUBLISH_TIMEOUT_KEY),
        )


def _continuation_record(
    *, kind: str, step: str, started_at: float, next_run_at: float, polls: int = 0,
    continuations: int = 0, deadline_at: Optional[float] = None, percent: Optional[int] = None,
    platform: Optional[str] = None, post_format: Optional[str] = None,
) -> dict:
    """The ``meta.publish_continuation`` value: no token, credential or URL."""
    record = {
        "kind": kind,
        "step": step,
        "started_at": started_at,
        "next_run_at": next_run_at,
        "polls": polls,
        "continuations": continuations,
        "job_id": vp.current_publish_job_id(),
        "updated_at": vp.wall_now(),
    }
    if platform is not None:
        # Epic 29 retro FN-2: the continuation runs only while the leg still
        # has this platform and format.
        record["platform"] = platform
    if post_format is not None:
        record["post_format"] = post_format
    if deadline_at is not None:
        record["deadline_at"] = deadline_at
    if percent is not None:
        record["percent"] = percent
    return record


async def _run_processing_wait(
    db: AsyncSession,
    *,
    step,
    kwargs: dict,
    name: str,
    leg_keys: dict,
    platform_value: str,
    post_format_value: str,
    continuation: Optional[dict],
    renew,
):
    """Poll a thin status-check step without holding the worker for minutes (Story 29.3).

    Polls for at most the policy's inline slice (claim renewed between polls).
    Still processing after it: records ``meta.publish_continuation`` (next run
    time from the backoff cadence, clamped to the deadline) and raises
    ``PublishContinuationScheduled``; the worker schedules the continuation of
    the same job. A check at or past ``started_at + max_wait_seconds`` that is
    still processing raises ``ProcessingTimeoutError`` and records
    ``meta.publish_timeout``. A watchdog continuation is recorded before the
    first poll, so a worker that dies mid-slice is picked up by the recovery
    sweep once its claim expires.
    """
    policy = vp.processing_wait_policy(platform_value, post_format_value)
    now = vp.wall_now()
    state = (
        continuation
        if continuation is not None
        and continuation.get("step") == name
        and continuation.get("kind") == "processing"
        else None
    )

    async def _save(record: dict) -> None:
        record = {**record, "platform": platform_value, "post_format": post_format_value}
        await set_publish_meta(db, **leg_keys, key=PUBLISH_CONTINUATION_KEY, value=record)

    if state is None:
        # A fresh wait: a timeout marker from an earlier attempt no longer applies.
        await clear_publish_meta(db, **leg_keys, keys=(PUBLISH_TIMEOUT_KEY,))
        started_at, polls, continuations = now, 0, 0
        if policy.initial_delay_seconds > 0:
            run_at = now + policy.initial_delay_seconds
            await _save(_continuation_record(
                kind="processing", step=name, started_at=started_at, next_run_at=run_at,
                deadline_at=started_at + policy.max_wait_seconds, continuations=1,
            ))
            raise PublishContinuationScheduled(step=name, kind="processing", run_at_epoch=run_at)
    else:
        started_at = float(state.get("started_at") or now)
        polls = int(state.get("polls") or 0)
        continuations = int(state.get("continuations") or 0)
        scheduled_for = state.get("next_run_at")
        if (
            continuations > 0
            and isinstance(scheduled_for, (int, float))
            and scheduled_for > now + 1
        ):
            # A run that arrives before the recorded time (a retry, a second
            # trigger) keeps the cadence: no early poll against rate limits.
            raise PublishContinuationScheduled(step=name, kind="processing", run_at_epoch=float(scheduled_for))
    deadline = started_at + policy.max_wait_seconds
    slice_end = vp.monotonic() + policy.inline_slice_seconds
    await _save(_continuation_record(
        kind="processing", step=name, started_at=started_at, polls=polls,
        continuations=continuations, deadline_at=deadline,
        next_run_at=now + policy.inline_slice_seconds,
    ))
    try:
        while True:
            poll_started = vp.monotonic()
            result = await step(**kwargs)
            polls += 1
            if not vp.is_processing_pending(result):
                await clear_publish_meta(db, **leg_keys, keys=(PUBLISH_CONTINUATION_KEY,))
                return result
            now = vp.wall_now()
            if now >= deadline:
                await set_publish_meta(
                    db, **leg_keys, key=PUBLISH_TIMEOUT_KEY,
                    value={"step": name, "at": now, "polls": polls, "waited_seconds": int(now - started_at)},
                )
                raise vp.ProcessingTimeoutError(platform_value)
            vp.record_step(
                platform=platform_value, post_format=post_format_value, step="processing_check",
                outcome="pending", duration_seconds=vp.monotonic() - poll_started,
                campaign_id=leg_keys.get("campaign_id"), polls=polls,
            )
            retry_after = result.extra.get("retry_after_seconds")
            inline_delay = max(float(policy.poll_interval_seconds), float(retry_after or 0))
            if vp.monotonic() + inline_delay <= slice_end:
                await vp.sleep(inline_delay)
                await renew()
                continue
            run_at = min(now + policy.continuation_interval(continuations, retry_after), deadline)
            continuations += 1
            await renew()  # never write state for a leg another run took over
            await _save(_continuation_record(
                kind="processing", step=name, started_at=started_at, polls=polls,
                continuations=continuations, deadline_at=deadline, next_run_at=run_at,
                percent=result.extra.get("percent"),
            ))
            raise PublishContinuationScheduled(step=name, kind="processing", run_at_epoch=run_at)
    except (PublishContinuationScheduled, PublishAlreadyRunningError):
        raise
    except Exception:
        # A definite failure or a timeout: the leg is not in flight any more.
        await _clear_continuation_quietly(db, leg_keys)
        raise


async def _run_chunked_step(
    db: AsyncSession,
    *,
    step,
    kwargs: dict,
    name: str,
    leg_keys: dict,
    platform_value: str,
    post_format_value: str,
    continuation: Optional[dict],
    checkpoint: Optional[dict],
    renew,
):
    """Run a chunked-upload step with a checkpoint, claim renewal, and a time budget (Story 29.3).

    The step calls ``video_publish.push_upload``, which reads the
    ``StepContext`` set here. Its checkpoint is committed after every
    confirmed chunk (the claim is renewed with it). When the budget runs out
    the run records a continuation a few seconds out and stops; the next run
    resumes from the checkpoint. A watchdog continuation is recorded first so
    a crash mid-upload is recovered by the sweep.
    """
    now = vp.wall_now()
    state = (
        continuation
        if continuation is not None and continuation.get("step") == name and continuation.get("kind") == "uploading"
        else None
    )
    started_at = float(state.get("started_at") or now) if state else now
    continuations = int(state.get("continuations") or 0) if state else 0
    step_checkpoint = checkpoint if checkpoint is not None and checkpoint.get("step") == name else None

    async def _save_continuation(next_run_at: float, count: int) -> None:
        await set_publish_meta(
            db, **leg_keys, key=PUBLISH_CONTINUATION_KEY,
            value=_continuation_record(
                kind="uploading", step=name, started_at=started_at, next_run_at=next_run_at,
                continuations=count, percent=vp.upload_percent(ctx.checkpoint),
                platform=leg_keys["platform"], post_format=leg_keys["post_format"],
            ),
        )

    async def _save_checkpoint(data: dict) -> None:
        await renew()
        await set_publish_meta(db, **leg_keys, key=PUBLISH_CHECKPOINT_KEY, value={**data, "step": name})

    ctx = vp.StepContext(
        platform=platform_value,
        post_format=post_format_value,
        step=name,
        checkpoint=step_checkpoint,
        budget_seconds=vp.UPLOAD_STEP_BUDGET_SECONDS,
        _renew=renew,
        _save=_save_checkpoint,
    )
    await _save_continuation(now + vp.UPLOAD_STEP_BUDGET_SECONDS, continuations)
    with vp.step_context(ctx):
        try:
            result = await step(**kwargs)
        except vp.UploadSliceExhausted:
            run_at = vp.wall_now() + vp.UPLOAD_CONTINUATION_DELAY_SECONDS
            await _save_continuation(run_at, continuations + 1)
            raise PublishContinuationScheduled(step=name, kind="uploading", run_at_epoch=run_at)
        except PublishAlreadyRunningError:
            raise
        except Exception:
            # Keep the checkpoint (a retry resumes from the last confirmed
            # chunk); the leg is no longer in flight.
            await _clear_continuation_quietly(db, leg_keys)
            raise
    await clear_publish_meta(db, **leg_keys, keys=(PUBLISH_CONTINUATION_KEY,))
    return result


async def _clear_continuation_quietly(db: AsyncSession, leg_keys: dict) -> None:
    try:
        await clear_publish_meta(db, **leg_keys, keys=(PUBLISH_CONTINUATION_KEY,))
    except Exception:
        logger.warning("could not clear the publish continuation", exc_info=True)


async def _reject_unpublishable_format(db: AsyncSession, campaign, platform: str) -> Optional[str]:
    """Fail a leg whose active format has no publisher yet (Story 28.2).

    ``carousel`` and ``multi_image`` are selectable before their publishers
    exist (Stories 28.3 to 28.5). The HTTP publish and schedule endpoints reject
    them with a 422, but the scheduled-fire worker and the retry path reach the
    dispatcher directly. Without this guard the legacy feed branch would post
    the campaign as a single-image feed post. Marks the leg ``failed`` with a
    plain reason and returns that reason (a non-success result), or returns
    None when the platform's active leg is publishable. Posts nothing.

    The platform's ONE active leg is resolved with ``pick_active_campaign_post``
    (the same rule the media selection route uses), so a stray unpublished
    carousel or multi_image row sitting next to the active feed row never fails
    a feed publish. Only real ``CampaignPost`` rows count; an already published
    active leg is never re-dispatched here.
    """
    if not unpublishable_formats(platform):
        return None
    rows: list[CampaignPost] = []
    for fmt in available_formats(platform):
        leg = await get_campaign_post(db, campaign.id, platform, fmt.value)
        if isinstance(leg, CampaignPost):
            rows.append(leg)
    active = pick_active_campaign_post(rows)
    if active is None:
        return None
    status = active.status.value if hasattr(active.status, "value") else active.status
    if status == CampaignPostStatus.published.value:
        return None
    fmt_value = active.post_format.value if hasattr(active.post_format, "value") else active.post_format
    if is_format_publishable(platform, fmt_value):
        return None
    reason = format_not_publishable_message(platform, fmt_value)
    logger.warning(
        "publish blocked: format not publishable campaign=%s platform=%s format=%s",
        campaign.id, platform, fmt_value,
    )
    await set_publish_failure(
        db,
        campaign_id=campaign.id,
        platform=platform,
        post_format=fmt_value,
        reason=reason,
    )
    return reason


async def _reject_if_invalid(
    db: AsyncSession,
    campaign,
    post_format: str,
    content: dict,
    *,
    platform: str,
    media_refs: Optional[list] = None,
) -> Optional[str]:
    """Phase 1 business-rule gate on the engine publish / retry / resume path.

    The HTTP publish and schedule endpoints gate the first attempt, but the
    scheduled-fire worker and the retry/resume paths reach the publishers
    directly without that gate. Re-validating here (the narrowest point every
    X publish path passes through) keeps an invalid poll or thread from being
    dispatched to the platform only to be rejected mid-publish. Returns a plain failure
    reason (and marks the leg ``failed``) when invalid, else ``None``. The
    content-schema registry still owns shape; this adds only the business rules.

    ``platform`` is required (X for polls and threads); the Instagram carousel
    (Story 28.3) passes ``instagram`` and its ``media_refs`` so the count and
    per-image text rules are re-checked on every path.
    """
    violations = validate_post(platform, post_format, content, media_refs)
    if not violations:
        return None
    reason = " ".join(violations)
    await set_publish_failure(
        db,
        campaign_id=campaign.id,
        platform=platform,
        post_format=post_format,
        reason=reason,
    )
    return reason


async def _publish_x_poll(db: AsyncSession, campaign, creds: dict, poll_leg) -> str:
    """Publish an active X Poll leg through the resumable engine (Story 27.9).

    Builds the single-entry ``step_calls`` plan for the registered ``(x, poll)``
    step from the leg's validated ``PollContent`` (question -> text, options,
    duration_minutes) and a fault-isolated permalink resolver, then runs
    ``run_resumable_publish``. The engine captures the tweet id and permalink on
    ``campaign_posts`` and stamps the leg ``published``.

    Returns ``"success"`` on a published stamp. On an X rejection (or any other
    failure) the engine re-raises leaving the leg ``pending``; we then mark the
    leg ``failed`` via ``set_publish_failure`` (recording the plain reason, no
    token or credential) and return a plain error string so the worker's single
    ``derive_campaign_status`` authority derives the Campaign status. Writes no
    ``PublishedPost`` row (campaign_posts only, by the 27.2 drift-metric design).

    ``creds`` is already decrypted and refreshed by the caller; this function
    never calls ``decrypt_credential`` or ``_refresh_x_token_if_needed`` again.
    """
    access_token = creds["access_token"]
    content = poll_leg.content or {}

    guard = await _reject_if_invalid(
        db, campaign, PostFormat.poll.value, content, platform=Platform.x.value
    )
    if guard is not None:
        return guard

    question = content.get("question", "")
    options = content.get("options", [])
    duration_minutes = content.get("duration_minutes")

    handle = creds.get("handle")

    async def _permalink_resolver(tweet_id: str) -> Optional[str]:
        resolved_handle = handle
        if not resolved_handle:
            resolved_handle = await twitter_integration.get_user_handle(access_token)
        # get_user_handle returns the "unknown" sentinel (never None) when the
        # lookup fails; treat it as no handle so a misleading
        # https://x.com/unknown/status/... permalink is never stamped. Permalink
        # resolution is best-effort, so returning None just leaves it unset.
        if not resolved_handle or resolved_handle == "unknown":
            return None
        return f"https://x.com/{resolved_handle}/status/{tweet_id}"

    try:
        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=Platform.x.value,
            post_format=PostFormat.poll,
            content=content,
            step_calls=[
                {
                    "name": "x_poll",
                    "kwargs": {
                        "access_token": access_token,
                        "text": question,
                        "options": options,
                        "duration_minutes": duration_minutes,
                    },
                    "non_idempotent": True,
                }
            ],
            permalink_resolver=_permalink_resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(
            db, campaign, platform=Platform.x.value, fmt=PostFormat.poll.value, halt=halt
        )
    except PlatformError as pe:
        reason = f"{pe.platform} returned {pe.status_code}: {pe.message}"
        logger.error(
            "X poll publish failed campaign=%s: %s", campaign.id, reason
        )
        await set_publish_failure(
            db,
            campaign_id=campaign.id,
            platform=Platform.x.value,
            post_format=PostFormat.poll.value,
            reason=reason,
        )
        await _note_signed_out(db, campaign.client_id, Platform.x.value, pe)
        return reason
    except Exception as exc:
        reason = failure_result(exc)
        logger.error(
            "X poll publish failed campaign=%s: %s", campaign.id, reason,
            exc_info=True,
        )
        await set_publish_failure(
            db,
            campaign_id=campaign.id,
            platform=Platform.x.value,
            post_format=PostFormat.poll.value,
            reason=reason,
        )
        return reason


async def _publish_x_thread(db: AsyncSession, campaign, creds: dict, thread_leg) -> str:
    """Publish an active X Thread leg through the resumable engine (Story 27.10).

    Builds one ``step_call`` per ``ThreadContent`` post (``name=f"x_thread_{i}"``,
    ``kwargs={access_token, text}``, ``chain_from_prior=True``) so the engine
    posts them in order, each replying to the prior tweet. The ROOT (first) tweet
    is stamped as the canonical ``platform_post_id``/permalink via
    ``primary_ref_index=0``, because X shows the whole thread from the first tweet.

    Returns ``"success"`` on a published stamp. On a mid-thread X rejection (or any
    other failure) the engine re-raises leaving the already-posted tweets recorded
    in ``publish_progress``; we then mark the leg ``failed`` via
    ``set_publish_failure`` (recording the plain reason, no token or credential)
    and return a plain error string so the worker's single ``derive_campaign_status``
    authority derives the Campaign status. A retry resumes from the first unposted
    tweet with no duplicates. Writes no ``PublishedPost`` row (campaign_posts only,
    by the 27.2 drift-metric design).

    ``creds`` is already decrypted and refreshed by the caller; this function
    never calls ``decrypt_credential`` or ``_refresh_x_token_if_needed`` again.
    """
    access_token = creds["access_token"]
    content = thread_leg.content or {}

    guard = await _reject_if_invalid(
        db, campaign, PostFormat.thread.value, content, platform=Platform.x.value
    )
    if guard is not None:
        return guard

    posts = content.get("posts", [])

    handle = creds.get("handle")

    async def _permalink_resolver(tweet_id: str) -> Optional[str]:
        resolved_handle = handle
        if not resolved_handle:
            resolved_handle = await twitter_integration.get_user_handle(access_token)
        # get_user_handle returns the "unknown" sentinel (never None) when the
        # lookup fails; treat it as no handle so a misleading
        # https://x.com/unknown/status/... permalink is never stamped. Permalink
        # resolution is best-effort, so returning None just leaves it unset.
        if not resolved_handle or resolved_handle == "unknown":
            return None
        return f"https://x.com/{resolved_handle}/status/{tweet_id}"

    step_calls = [
        {
            "name": f"x_thread_{i}",
            "kwargs": {
                "access_token": access_token,
                "text": (post or {}).get("text", ""),
            },
            "chain_from_prior": True,
            # Every thread post is a visible post: each is guarded.
            "non_idempotent": True,
        }
        for i, post in enumerate(posts)
    ]

    try:
        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=Platform.x.value,
            post_format=PostFormat.thread,
            content=content,
            step_calls=step_calls,
            permalink_resolver=_permalink_resolver,
            primary_ref_index=0,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(
            db, campaign, platform=Platform.x.value, fmt=PostFormat.thread.value, halt=halt
        )
    except PlatformError as pe:
        reason = f"{pe.platform} returned {pe.status_code}: {pe.message}"
        logger.error(
            "X thread publish failed campaign=%s: %s", campaign.id, reason
        )
        await set_publish_failure(
            db,
            campaign_id=campaign.id,
            platform=Platform.x.value,
            post_format=PostFormat.thread.value,
            reason=reason,
        )
        await _note_signed_out(db, campaign.client_id, Platform.x.value, pe)
        return reason
    except Exception as exc:
        reason = failure_result(exc)
        logger.error(
            "X thread publish failed campaign=%s: %s", campaign.id, reason,
            exc_info=True,
        )
        await set_publish_failure(
            db,
            campaign_id=campaign.id,
            platform=Platform.x.value,
            post_format=PostFormat.thread.value,
            reason=reason,
        )
        return reason


# Instagram containers expire 24 hours after creation (Meta content publishing
# docs, checked 2026-11-30). Unpublished carousel progress older than this window
# is rebuilt on a retry rather than reused, leaving an hour of margin.
_INSTAGRAM_CONTAINER_REUSE_WINDOW = timedelta(hours=23)
_IG_CAROUSEL_STEP_PREFIX = "ig_carousel_"
_IG_CAROUSEL_PUBLISH_PREFIX = "ig_carousel_publish_"

# Plain reasons for a carousel whose images cannot be resolved.
_IG_CAROUSEL_IMAGE_MISSING = "An image in this Instagram Carousel is no longer available."
_IG_CAROUSEL_NOT_IMAGE = "An Instagram Carousel can only include images."
_IG_CAROUSEL_UNEXPECTED = "Instagram Carousel publishing failed unexpectedly. Try publishing again."


def _carousel_fingerprint(
    images: list[tuple[str, str, Optional[str]]], caption: str, instagram_user_id: str
) -> str:
    """Short stable hash of the account, ordered images, alt text, and caption.

    Embedded in every carousel step name, so an edited selection (new order,
    image, alt text, or caption) or a reconnected Instagram account never
    resumes onto containers built for the old one: the old records simply stop
    matching the plan.
    """
    hasher = hashlib.sha256()
    hasher.update(f"{instagram_user_id}\x1d".encode("utf-8"))
    for media_id, url, alt in images:
        hasher.update(f"{media_id}\x1f{url}\x1f{alt or ''}\x1e".encode("utf-8"))
    hasher.update((caption or "").encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_instagram_carousel_step_calls(
    *,
    access_token: str,
    instagram_user_id: str,
    images: list[tuple[str, str, Optional[str]]],
    caption: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for an Instagram Carousel (Story 28.3).

    ``images`` is ``[(media_item_id, image_url, alt_text), ...]`` in
    ``media_refs`` order. One ``item`` step per image, then the parent
    ``container`` (children injected from the item refs in order), the bounded
    ``await_ready`` poll, and ``publish`` (both fed the parent id). Tokens live
    only in kwargs, never in step names or recorded progress.
    """
    fingerprint = _carousel_fingerprint(images, caption, instagram_user_id)
    base = {"access_token": access_token, "instagram_user_id": instagram_user_id}
    item_names: list[str] = []
    step_calls: list[dict] = []
    for index, (_media_id, url, alt) in enumerate(images):
        name = f"{_IG_CAROUSEL_STEP_PREFIX}item_{index}_{fingerprint}"
        item_names.append(name)
        step_calls.append(
            {"name": name, "kwargs": {**base, "action": "item", "image_url": url, "alt_text": alt}}
        )
    container = f"{_IG_CAROUSEL_STEP_PREFIX}container_{fingerprint}"
    step_calls.append(
        {
            "name": container,
            "kwargs": {**base, "action": "container", "caption": caption},
            "refs_from": {"children": item_names},
        }
    )
    step_calls.append(
        {
            "name": f"{_IG_CAROUSEL_STEP_PREFIX}ready_{fingerprint}",
            "kwargs": {**base, "action": "await_ready"},
            "refs_from": {"creation_id": container},
        }
    )
    step_calls.append(
        {
            "name": f"{_IG_CAROUSEL_PUBLISH_PREFIX}{fingerprint}",
            "kwargs": {**base, "action": "publish"},
            "refs_from": {"creation_id": container},
            "non_idempotent": True,
        }
    )
    return step_calls


def _record_time(record: dict) -> Optional[datetime]:
    """Parse a progress record's ``done_at`` as naive UTC, or None if unreadable."""
    try:
        stamp = datetime.fromisoformat(str(record.get("done_at")))
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return stamp


def _prune_media_progress(
    progress: list, plan_names: set[str], now: datetime, *, terminal_prefix: str, reuse_window: timedelta
) -> list:
    """Return the progress records a media publish retry may safely resume from.

    Shared by the Instagram Carousel (28.3) and X Multi-image (28.4)
    publishers. Records outside the current plan (an edited selection) are
    dropped. Until the terminal step (``terminal_prefix``) is recorded, the
    whole plan is rebuilt when any record is older than ``reuse_window`` or has
    no readable time, because the platform expires the intermediate ids
    (containers, uploaded media) and a partly rebuilt plan could mix fresh and
    expired ones. A recorded terminal step is never dropped by age.
    """
    kept = [record for record in progress if record.get("step") in plan_names]
    if any(record["step"].startswith(terminal_prefix) for record in kept):
        return kept
    cutoff = now - reuse_window
    for record in kept:
        stamp = _record_time(record)
        if stamp is None or stamp < cutoff:
            return []
    return kept


def _records_to_resume(meta, plan_names: set[str], prune: Callable[[list, set, datetime], list]) -> list:
    """The records a run resumes from: all of them while a post's result is unknown, else the pruned ones.

    With an open ``publish_attempt`` the recorded container or upload is the
    only proof of what happened to that post, however old it is. It is never
    made again: a new one would look like a post that never went out.
    """
    meta = meta if isinstance(meta, dict) else {}
    progress = list(meta.get("publish_progress") or [])
    if isinstance(meta.get("publish_attempt"), dict):
        return progress
    return prune(progress, plan_names, utcnow())


def prune_instagram_carousel_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a carousel retry may safely resume from.

    Instagram expires containers after 24 hours; see ``_prune_media_progress``.
    """
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_IG_CAROUSEL_PUBLISH_PREFIX,
        reuse_window=_INSTAGRAM_CONTAINER_REUSE_WINDOW,
    )


async def _resolve_media_images(
    db: AsyncSession,
    campaign,
    media_refs: list,
    slides: list,
    *,
    missing_reason: str,
    not_image_reason: str,
) -> tuple[Optional[list[tuple[str, str, Optional[str]]]], Optional[str]]:
    """Resolve ``media_refs`` to ``(id, url, slide_text)`` in order, or a plain reason.

    ``slide_text`` is ``slides[i].caption`` stripped (None when blank); each
    publisher decides what it means (Instagram alt text, ignored on X).
    """
    ids: list[UUID] = []
    for ref in media_refs:
        try:
            ids.append(UUID(str(ref)))
        except (TypeError, ValueError):
            return None, missing_reason
    items = await get_media_items_by_ids(db, campaign.id, ids)
    by_id = {item.id: item for item in items}
    images: list[tuple[str, str, Optional[str]]] = []
    for index, (ref, item_id) in enumerate(zip(media_refs, ids)):
        item = by_id.get(item_id)
        if item is None or not (item.url or "").strip():
            return None, missing_reason
        if (item.media_type or "image") != "image":
            return None, not_image_reason
        slide = slides[index] if index < len(slides) else None
        text = ((slide.caption if slide is not None else None) or "").strip() or None
        images.append((str(ref), item.url, text))
    return images, None


async def _resolve_carousel_images(
    db: AsyncSession, campaign, media_refs: list, slides: list
) -> tuple[Optional[list[tuple[str, str, Optional[str]]]], Optional[str]]:
    """Resolve ``media_refs`` to ``(id, url, alt_text)`` in order, or a plain reason.

    ``slides[i].caption`` becomes image i's alt text: Instagram has no visible
    per-image caption, but carousel images accept ``alt_text``.
    """
    return await _resolve_media_images(
        db,
        campaign,
        media_refs,
        slides,
        missing_reason=_IG_CAROUSEL_IMAGE_MISSING,
        not_image_reason=_IG_CAROUSEL_NOT_IMAGE,
    )


async def _stamp_published_from_earlier_plan(
    db: AsyncSession, campaign, *, platform: str, fmt: str, content: dict, post_id: str, permalink_resolver,
    media_refs: Optional[list] = None,
) -> None:
    """Stamp a leg published with a post an EARLIER plan already created.

    Used when ``publish_progress`` holds a terminal record from a plan that no
    longer matches (the selection was edited after the post went live): the
    leg must never post a second time and must not stay pending or failed.
    Permalink resolution is best effort. ``media_refs``: what the record says that post had.
    """
    permalink = None
    try:
        permalink = await permalink_resolver(post_id)
    except Exception:
        permalink = None
    await upsert_campaign_post(
        db,
        campaign_id=campaign.id,
        client_id=campaign.client_id,
        platform=platform,
        post_format=fmt,
        content=content,
        status=CampaignPostStatus.published.value,
        platform_post_id=post_id,
        permalink=permalink,
        published_at=utcnow(),
    )
    if format_uses_media(fmt):
        # Story 36-9: the selection, and the last attempt, may be about another video by now.
        await note_sent_media(db, campaign_id=campaign.id, platform=platform, post_format=fmt, media_refs=media_refs)
    await clear_publish_failure(db, campaign_id=campaign.id, platform=platform, post_format=fmt)


async def _stamp_if_already_posted(
    db: AsyncSession, campaign, source, *, platform: str, fmt: str, post_prefix: str,
    require_ref: bool, permalink_resolver,
) -> bool:
    """Stamp the leg published when its LOCKED progress already holds a post (FN-10).

    Runs right after the row lock and before any validation, pool lookup or
    author resolution, so a post that is already live is never marked failed
    because of later, fallible work (an edited selection, an expired token).
    Any recorded post step counts, from this plan or an earlier one. Returns
    True when the leg was stamped.
    """
    progress = list((source.meta or {}).get("publish_progress", []))
    posted = [
        record for record in progress
        if str(record.get("step", "")).startswith(post_prefix)
        and (record.get("ref") or not require_ref)
    ]
    if not posted:
        return False
    post_id = posted[-1].get("ref") or ""
    logger.warning(
        "%s %s already posted campaign=%s ref=%s; stamping it published", platform, fmt, campaign.id, post_id,
    )
    await _stamp_published_from_earlier_plan(
        db, campaign, platform=platform, fmt=fmt, content=source.content or {},
        post_id=post_id, permalink_resolver=permalink_resolver, media_refs=posted[-1].get("media"),
    )
    return True


async def _discard_dead_instagram_containers(
    db: AsyncSession, campaign, error, *, fmt: str, step_prefix: str, publish_prefix: str
) -> None:
    """Drop recorded containers Instagram reported as ERROR or EXPIRED (FN-3).

    A dead parent (and its children) can never be published, so a retry with
    an unchanged selection must build new containers instead of polling the
    same dead one until the 23-hour reuse window ends. Every unpublished record
    of this format is dropped; a recorded publish (terminal) is always kept.
    Best effort: a failed write is logged and the failure is still reported.
    """
    if getattr(error, "container_status", "") not in INSTAGRAM_DEAD_CONTAINER_STATUSES:
        return
    try:
        post = await get_campaign_post(db, campaign.id, Platform.instagram.value, fmt)
        meta = (post.meta if isinstance(post, CampaignPost) else None) or {}
        progress = list(meta.get("publish_progress", []))
        kept = [
            record for record in progress
            if not str(record.get("step", "")).startswith(step_prefix)
            or str(record.get("step", "")).startswith(publish_prefix)
        ]
        if kept != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=Platform.instagram.value, post_format=fmt, progress=kept
            )
    except Exception:
        logger.warning("Could not drop dead Instagram containers campaign=%s", campaign.id, exc_info=True)


async def _publish_instagram_carousel(db: AsyncSession, campaign, creds: dict, carousel_leg) -> str:
    """Publish an active Instagram Carousel leg through the resumable engine (Story 28.3).

    Re-validates the leg (count range and per-image text), resolves the ordered
    images from the media pool, prunes stale or out-of-plan progress, then runs
    ``run_resumable_publish`` with the plan from
    ``build_instagram_carousel_step_calls``. The engine records each step,
    stamps the published media id (the terminal publish step) and the permalink
    on ``campaign_posts``, and a retry resumes without recreating recorded
    containers or publishing twice.

    Returns ``"success"``; ``"already_published"`` when the leg is already
    published (never re-validated or re-posted) or a publish was recorded for
    an earlier plan (the leg is then stamped published with that media id); or
    a plain failure reason after marking the leg ``failed``. Writes no
    ``PublishedPost`` row (non-feed format). Tokens are never logged or recorded.
    """
    platform = Platform.instagram.value
    fmt = PostFormat.carousel.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(carousel_leg):
        # A live carousel is never re-validated (its images may have changed
        # since) and never posted again.
        return "already_published"

    # FN-10: lock the row first, then check for a recorded publish, then
    # validate the LOCKED content (mirrors _publish_facebook_story).
    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    source = fresh if isinstance(fresh, CampaignPost) else carousel_leg
    if _is_published(source):
        return "already_published"

    async def _ig_permalink(post_id: str) -> Optional[str]:
        return await meta_integration.fetch_instagram_permalink(post_id, creds.get("page_access_token", ""))

    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_IG_CAROUSEL_PUBLISH_PREFIX,
        require_ref=True, permalink_resolver=_ig_permalink,
    ):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    try:
        access_token = creds["page_access_token"]
        instagram_user_id = creds["instagram_user_id"]
        parsed = content_schemas.parse_content(PostFormat.carousel, content)
        images, missing = await _resolve_carousel_images(
            db, campaign, media_refs, list(parsed.slides or [])
        )
        if missing is not None:
            logger.warning("Instagram carousel blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)

        step_calls = build_instagram_carousel_step_calls(
            access_token=access_token,
            instagram_user_id=instagram_user_id,
            images=images,
            caption=parsed.caption,
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        # Pruning works from the progress read under the row lock above.
        progress = list((source.meta or {}).get("publish_progress", []))
        pruned = _records_to_resume(source.meta, plan_names, prune_instagram_carousel_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        async def _permalink_resolver(media_id: str) -> Optional[str]:
            return await meta_integration.fetch_instagram_permalink(media_id, access_token)

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.carousel,
            content=content,
            step_calls=step_calls,
            permalink_resolver=_permalink_resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except InstagramCarouselError as ce:
        # Container states PersonPress interprets itself: already plain.
        logger.error("Instagram carousel publish failed campaign=%s: %s", campaign.id, ce.message)
        await _discard_dead_instagram_containers(
            db, campaign, ce, fmt=fmt, step_prefix=_IG_CAROUSEL_STEP_PREFIX,
            publish_prefix=_IG_CAROUSEL_PUBLISH_PREFIX,
        )
        return await _fail(ce.message)
    except PlatformError as pe:
        reason = f"{pe.platform} returned {pe.status_code}: {pe.message}"
        logger.error("Instagram carousel publish failed campaign=%s: %s", campaign.id, reason)
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.instagram.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "Instagram carousel publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_IG_CAROUSEL_UNEXPECTED)


async def _active_instagram_carousel_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the Instagram leg when its ONE active format is carousel, else None.

    Uses ``pick_active_campaign_post`` over the platform's rows (the rule the
    media selection route and the 28.2 guard use), so a stray carousel row next
    to an active feed row never hijacks a feed publish. Only real
    ``CampaignPost`` rows count.
    """
    return await _active_leg_with_format(db, campaign_id, Platform.instagram.value, PostFormat.carousel)


async def _active_instagram_story_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the Instagram leg when its ONE active format is story, else None (Story 28.6)."""
    return await _active_leg_with_format(db, campaign_id, Platform.instagram.value, PostFormat.story)


# Instagram image Story (Story 28.6). Same 24-hour container expiry as the
# carousel, so unpublished Story progress older than 23 hours is rebuilt.
_IG_STORY_STEP_PREFIX = "ig_story_"
_IG_STORY_PUBLISH_PREFIX = "ig_story_publish_"

# Story 29.5: a Story holds one image or one video, and a deleted item can no
# longer tell which, so the missing message names both.
_IG_STORY_IMAGE_MISSING = (
    "The image or video in this Instagram Story is no longer available. Choose one again."
)
_IG_STORY_NOT_IMAGE = "An Instagram Story takes one image or one video."
_IG_STORY_COUNT = "An Instagram Story needs exactly one image or one video."
_IG_STORY_UNEXPECTED = "Instagram Story publishing failed unexpectedly. Try publishing again."
_IG_STORY_FORMAT_CHANGED = "This Instagram post is no longer a Story. Review it and publish again."
# The Graph API value that marks a published media object as a Story.
_IG_STORY_PRODUCT_TYPE = "STORY"


def _story_fingerprint(media_id: str, image_url: str, instagram_user_id: str) -> str:
    """Short stable hash of the account and the one image.

    Embedded in every Story step name, so a replaced image or a reconnected
    Instagram account never resumes onto a container built for the old one.
    A Story sends no text, so no text is hashed.
    """
    hasher = hashlib.sha256()
    hasher.update(f"{instagram_user_id}\x1d{media_id}\x1f{image_url}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_instagram_story_step_calls(
    *,
    access_token: str,
    instagram_user_id: str,
    image: tuple[str, str, Optional[str]],
) -> list[dict]:
    """Build the ordered ``step_calls`` for an Instagram image Story (Story 28.6).

    ``image`` is ``(media_item_id, image_url, _)``. One ``container`` step
    (``media_type=STORIES``), the bounded ``await_ready`` poll, and ``publish``
    (both fed the container id through ``refs_from``). Tokens live only in
    kwargs, never in step names or recorded progress.
    """
    media_id, url, _text = image
    fingerprint = _story_fingerprint(media_id, url, instagram_user_id)
    base = {"access_token": access_token, "instagram_user_id": instagram_user_id}
    container = f"{_IG_STORY_STEP_PREFIX}container_{fingerprint}"
    return [
        {"name": container, "kwargs": {**base, "action": "container", "image_url": url}},
        {
            "name": f"{_IG_STORY_STEP_PREFIX}ready_{fingerprint}",
            "kwargs": {**base, "action": "await_ready"},
            "refs_from": {"creation_id": container},
        },
        {
            "name": f"{_IG_STORY_PUBLISH_PREFIX}{fingerprint}",
            "kwargs": {**base, "action": "publish"},
            "refs_from": {"creation_id": container},
            "non_idempotent": True,
        },
    ]


def prune_instagram_story_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a Story retry may safely resume from.

    Instagram expires containers after 24 hours; see ``_prune_media_progress``.
    """
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_IG_STORY_PUBLISH_PREFIX,
        reuse_window=_INSTAGRAM_CONTAINER_REUSE_WINDOW,
    )


def _instagram_story_permalink_resolver(access_token: str, campaign_id):
    """Permalink resolver that also reads ``media_product_type`` (Story 28.6).

    A published Story reads back as IMAGE, so Meta's guide says to request
    ``media_product_type`` to tell it apart. A value other than STORY is
    logged (never fatal: the media id is already live and must be captured).
    """

    async def _resolve(media_id: str) -> Optional[str]:
        details = await meta_integration.fetch_instagram_media_details(media_id, access_token)
        product_type = details.get("media_product_type")
        if product_type and product_type != _IG_STORY_PRODUCT_TYPE:
            logger.warning(
                "Instagram Story read back with media_product_type=%s campaign=%s media_id=%s",
                product_type, campaign_id, media_id,
            )
        return details.get("permalink")

    return _resolve


async def _publish_instagram_story(db: AsyncSession, campaign, creds: dict, story_leg) -> str:
    """Publish an active Instagram Story leg through the resumable engine (Stories 28.6 and 29.5).

    Lock first, then stamp a Story publish already recorded on the leg (this
    plan or an earlier one, image or video, FN-10) instead of posting again.
    Then branch on the ONE selected item's media type: a video hands off to
    ``_publish_instagram_video_story`` (durable PULL recipe, Story 29.5, which
    can also return ``"processing"`` or another engine token); an image takes
    the 28.6 path below.

    Image path: re-validates the leg (exactly one image, no caption or image text),
    resolves the image from the media pool, re-checks ``published`` under the
    row lock, stamps a publish recorded for an earlier plan instead of posting
    again, prunes stale or out-of-plan progress, then runs
    ``run_resumable_publish`` with ``build_instagram_story_step_calls``. The
    engine stamps the Instagram media id, the permalink (read together with
    ``media_product_type``), and ``published`` on ``campaign_posts``.

    Returns ``"success"``, ``"already_published"``, or a plain failure reason
    after marking the leg ``failed``. Writes no ``PublishedPost`` row (non-feed
    format). Tokens are never logged or recorded.
    """
    platform = Platform.instagram.value
    fmt = PostFormat.story.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(story_leg):
        # A live Story is never re-validated or posted again.
        return "already_published"

    # Re-read the leg under a row lock BEFORE validating, so an image swap or
    # a caption added after the dispatcher's snapshot is what gets checked and
    # published, and so the published re-check and pruning see the latest state.
    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        # The Story row disappeared (the format changed since dispatch).
        reason = _IG_STORY_FORMAT_CHANGED
        logger.warning("Instagram Story blocked campaign=%s: row changed", campaign.id)
        return reason
    source = fresh if isinstance(fresh, CampaignPost) else story_leg
    if _is_published(source):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    # Story 29.5: a leg can now switch between an image and a video, so a Story
    # that already went live for either is stamped before any validation.
    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_IG_STORY_PUBLISH_PREFIX,
        require_ref=True,
        permalink_resolver=_instagram_story_permalink_resolver(creds.get("page_access_token", ""), campaign.id),
    ):
        return "already_published"

    try:
        is_video = await _selected_item_is_video(db, campaign, media_refs)
    except Exception as exc:
        logger.error(
            "Instagram Story media lookup failed campaign=%s: %s", campaign.id, str(exc)[:200], exc_info=True,
        )
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=_IG_STORY_UNEXPECTED
        )
        return _IG_STORY_UNEXPECTED
    if is_video:
        # Story 29.5: the same ``story`` key, told apart by the selected item's
        # media type. The video Story runs the durable PULL recipe of 29.3.
        return await _publish_instagram_video_story(db, campaign, creds, source)

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    try:
        access_token = creds["page_access_token"]
        instagram_user_id = creds["instagram_user_id"]
        parsed = content_schemas.parse_content(PostFormat.story, content)
        images, missing = await _resolve_media_images(
            db,
            campaign,
            media_refs,
            list(parsed.slides or []),
            missing_reason=_IG_STORY_IMAGE_MISSING,
            not_image_reason=_IG_STORY_NOT_IMAGE,
        )
        if missing is not None:
            logger.warning("Instagram Story blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)
        if len(images) != 1:
            # Validation guarantees one image; never publish only the first.
            return await _fail(_IG_STORY_COUNT)

        step_calls = build_instagram_story_step_calls(
            access_token=access_token,
            instagram_user_id=instagram_user_id,
            image=images[0],
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        progress = list((source.meta or {}).get("publish_progress", []))
        resolver = _instagram_story_permalink_resolver(access_token, campaign.id)
        published_elsewhere = [
            record for record in progress
            if str(record.get("step", "")).startswith(_IG_STORY_PUBLISH_PREFIX)
            and record.get("step") not in plan_names
            and record.get("ref")
        ]
        if published_elsewhere:
            # A Story already went live for an earlier version of this leg
            # (the image was replaced after a lost publish record or a failed
            # capture): never post a second one.
            media_id = published_elsewhere[-1].get("ref")
            logger.warning(
                "Instagram Story already published for an earlier plan campaign=%s media_id=%s",
                campaign.id, media_id,
            )
            await _stamp_published_from_earlier_plan(
                db, campaign, platform=platform, fmt=fmt, content=content,
                post_id=media_id, permalink_resolver=resolver,
            )
            return "already_published"
        pruned = _records_to_resume(source.meta, plan_names, prune_instagram_story_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.story,
            content=content,
            step_calls=step_calls,
            permalink_resolver=resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except InstagramPublishError as ie:
        # Container states PersonPress interprets itself: already plain.
        logger.error("Instagram Story publish failed campaign=%s: %s", campaign.id, ie.message)
        await _discard_dead_instagram_containers(
            db, campaign, ie, fmt=fmt, step_prefix=_IG_STORY_STEP_PREFIX,
            publish_prefix=_IG_STORY_PUBLISH_PREFIX,
        )
        return await _fail(ie.message)
    except PlatformError as pe:
        reason = f"{pe.platform} returned {pe.status_code}: {pe.message}"
        logger.error("Instagram Story publish failed campaign=%s: %s", campaign.id, reason)
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.instagram.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "Instagram Story publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_IG_STORY_UNEXPECTED)


async def _resolve_selected_video(
    db: AsyncSession,
    campaign,
    media_refs: list,
    *,
    missing_reason: str,
    not_video_reason: str,
    not_ready_reason: str,
    count_reason: str,
) -> tuple[Optional[object], Optional[str]]:
    """Resolve a video leg's ONE selected item to its ready ``media_items`` row (Epic 29).

    Returns ``(item, None)`` or ``(None, plain reason)``: a missing or
    malformed ref, a non-video item, or a video that is not ``ready``. Shared by
    every PULL video publisher (29.4 Reel, 29.5 video Story, 29.6/29.7 Facebook
    ``file_url``, 29.10 Threads). The fit to the platform's video rules is
    checked at approval and in the publish gate, never here at fire time.
    """
    if len(media_refs) != 1:
        return None, count_reason
    try:
        item_id = UUID(str(media_refs[0]))
    except (TypeError, ValueError):
        return None, missing_reason
    items = await get_media_items_by_ids(db, campaign.id, [item_id])
    item = items[0] if items else None
    if is_removed(item):
        return None, VIDEO_REMOVED_MESSAGE
    if item is None or not (item.url or "").strip():
        return None, missing_reason
    if (item.media_type or "image") != "video":
        return None, not_video_reason
    meta = item.meta if isinstance(item.meta, dict) else {}
    if meta.get("status") != "ready":
        return None, not_ready_reason
    return item, None


async def _selected_item_is_video(db: AsyncSession, campaign, media_refs: list) -> bool:
    """True when a Story's ONE selected item is a video (Story 29.5).

    A Story that takes an image or a video branches on this. Anything else (no
    ref, several refs, a malformed or missing ref, an image) stays on the image
    path, which reports those cases with its own plain reasons (Story 28.6).
    """
    if len(media_refs) != 1:
        return False
    try:
        item_id = UUID(str(media_refs[0]))
    except (TypeError, ValueError):
        return False
    items = await get_media_items_by_ids(db, campaign.id, [item_id])
    return bool(items) and (items[0].media_type or "image") == "video"


# Instagram video Story (Story 29.5). It shares the ``ig_story_`` step and
# publish prefixes with the image Story, so a Story recorded as published for
# either media type is stamped, never posted a second time; the fingerprint
# carries a ``video`` marker, so an image plan never resumes onto a video one.
_IG_VIDEO_STORY_MISSING = "The video in this Instagram Story is no longer available. Choose a video again."
_IG_VIDEO_STORY_NOT_VIDEO = "This Instagram Story no longer holds a video. Review it and publish again."
_IG_VIDEO_STORY_NOT_READY = (
    "The video for this Instagram Story is not ready yet. Wait until the upload is checked, then publish."
)
_IG_VIDEO_STORY_UNEXPECTED = "Instagram Story publishing failed unexpectedly. Try publishing again."


def _video_story_fingerprint(media_id: str, video_url: str, instagram_user_id: str) -> str:
    """Short stable hash of the account and the one video (a Story sends no text)."""
    hasher = hashlib.sha256()
    hasher.update(f"video\x1d{instagram_user_id}\x1d{media_id}\x1f{video_url}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_instagram_video_story_step_calls(
    *,
    access_token: str,
    instagram_user_id: str,
    media_id: str,
    video_url: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for an Instagram video Story (Story 29.5, PULL recipe).

    ``container`` (``media_type=STORIES`` with the public ``video_url``, no
    caption), the durable ``status`` wait (``processing_wait``, policy from the
    constraint-map), then ``publish`` (``non_idempotent``). Tokens live only in
    kwargs, never in step names, recorded progress, or logs.
    """
    fingerprint = _video_story_fingerprint(media_id, video_url, instagram_user_id)
    base = {"access_token": access_token, "instagram_user_id": instagram_user_id}
    container = f"{_IG_STORY_STEP_PREFIX}container_{fingerprint}"
    return [
        {"name": container, "kwargs": {**base, "action": "container", "video_url": video_url}},
        {
            "name": f"{_IG_STORY_STEP_PREFIX}ready_{fingerprint}",
            "kwargs": {**base, "action": "status"},
            "refs_from": {"creation_id": container},
            "processing_wait": True,
        },
        {
            "name": f"{_IG_STORY_PUBLISH_PREFIX}{fingerprint}",
            "kwargs": {**base, "action": "publish"},
            "refs_from": {"creation_id": container},
            "non_idempotent": True,
        },
    ]


async def _publish_instagram_video_story(db: AsyncSession, campaign, creds: dict, source) -> str:
    """Publish an Instagram video Story through the durable engine (Story 29.5).

    Called by ``_publish_instagram_story`` with the LOCKED row when its one
    selected item is a video, after it stamped any recorded Story publish (this
    plan or an earlier one, image or video). Follows the Reel publisher shape
    (29.4): re-check the business rules (one item, no
    caption or text), check the connection, resolve the ready video, prune
    stale or out-of-plan progress (containers older than 23 hours are rebuilt),
    and run ``run_resumable_publish``. The video's fit to the Story rules was
    checked at approval and in the publish gate, never here at fire time (AD-9).

    Returns ``"success"``, ``"already_published"``, ``"processing"`` (the job
    continues later), another engine token, or a plain failure reason after
    marking the leg ``failed``. Writes ``campaign_posts`` only.
    """
    platform = Platform.instagram.value
    fmt = PostFormat.story.value
    access_token = creds.get("page_access_token", "")
    resolver = _instagram_media_permalink_resolver(
        access_token, campaign.id, expected_product_type=_IG_STORY_PRODUCT_TYPE, label="Story"
    )
    # The caller already stamped a recorded Story publish (FN-10) under the lock.
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    instagram_user_id = creds.get("instagram_user_id")
    if not instagram_user_id or not access_token:
        logger.warning("Instagram video Story blocked campaign=%s: connection details missing", campaign.id)
        return await _fail(_IG_REEL_NO_CONNECTION)

    try:
        item, missing = await _resolve_selected_video(
            db, campaign, media_refs,
            missing_reason=_IG_VIDEO_STORY_MISSING,
            not_video_reason=_IG_VIDEO_STORY_NOT_VIDEO,
            not_ready_reason=_IG_VIDEO_STORY_NOT_READY,
            count_reason=_IG_STORY_COUNT,
        )
        if missing is not None:
            logger.warning("Instagram video Story blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)

        step_calls = build_instagram_video_story_step_calls(
            access_token=access_token,
            instagram_user_id=instagram_user_id,
            media_id=str(item.id),
            video_url=item.url,
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        progress = list((source.meta or {}).get("publish_progress", []))
        pruned = _records_to_resume(source.meta, plan_names, prune_instagram_story_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.story,
            content=content,
            step_calls=step_calls,
            media_refs=media_refs,
            permalink_resolver=resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except InstagramVideoProcessingError as pe:
        # ERROR, EXPIRED, or PUBLISHED from the status wait: already plain.
        logger.error("Instagram video Story publish failed campaign=%s: %s", campaign.id, pe.message)
        await _discard_dead_instagram_containers(
            db, campaign, pe, fmt=fmt, step_prefix=_IG_STORY_STEP_PREFIX,
            publish_prefix=_IG_STORY_PUBLISH_PREFIX,
        )
        return await _fail(pe.message)
    except (vp.ProcessingTimeoutError, vp.ProcessingFailedError, InstagramMediaRefusedError) as pe:
        # Plain messages PersonPress words itself (a timed-out wait, a
        # refused video with a known Meta subcode).
        logger.error("Instagram video Story publish failed campaign=%s: %s", campaign.id, pe.message)
        return await _fail(pe.message)
    except PlatformError as pe:
        reason = f"{pe.platform} returned {pe.status_code}: {pe.message}"
        logger.error("Instagram video Story publish failed campaign=%s: %s", campaign.id, reason)
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.instagram.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "Instagram video Story publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_IG_VIDEO_STORY_UNEXPECTED)


async def _active_instagram_reel_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the Instagram leg when its ONE active format is reel, else None (Story 29.4)."""
    return await _active_leg_with_format(db, campaign_id, Platform.instagram.value, PostFormat.reel)


# Instagram Reel (Story 29.4). Same 24-hour container expiry as images, so
# unpublished Reel progress older than 23 hours is rebuilt.
_IG_REEL_STEP_PREFIX = "ig_reel_"
_IG_REEL_PUBLISH_PREFIX = "ig_reel_publish_"

_IG_REEL_VIDEO_MISSING = "The video in this Instagram Reel is no longer available. Choose a video again."
_IG_REEL_NOT_VIDEO = "An Instagram Reel needs a video. Choose one of the campaign's videos."
_IG_REEL_NOT_READY = "The video for this Instagram Reel is not ready yet. Wait until the upload is checked, then publish."
_IG_REEL_COUNT = "An Instagram Reel needs exactly one video."
_IG_REEL_NO_CONNECTION = (
    "The Instagram connection is missing details PersonPress needs to publish. "
    "Reconnect Instagram in Connections, then publish again."
)
_IG_REEL_UNEXPECTED = "Instagram Reel publishing failed unexpectedly. Try publishing again."
_IG_REEL_FORMAT_CHANGED = "This Instagram post is no longer a Reel. Review it and publish again."
# The Graph API value that marks a published media object as a Reel.
_IG_REEL_PRODUCT_TYPE = "REELS"


def _reel_fingerprint(
    media_id: str, video_url: str, instagram_user_id: str, caption: str, share_to_feed: bool,
    cover_url: Optional[str] = None, thumb_offset: Optional[int] = None, trial: Optional[str] = None,
) -> str:
    """Short stable hash of the account, the video, and the container options.

    The caption and ``share_to_feed`` are part of the Reel container, so an
    edit to either builds a new container instead of publishing the old one.
    So are the cover and the trial (Story 36-8a), hashed only when one is set:
    a Reel without them keeps the hash it always had.
    """
    hasher = hashlib.sha256()
    hasher.update(
        f"{instagram_user_id}\x1d{media_id}\x1f{video_url}\x1e{caption}\x1c{int(bool(share_to_feed))}".encode("utf-8")
    )
    if cover_url or thumb_offset is not None or trial:
        hasher.update(b"\x1b" + json.dumps([cover_url, thumb_offset, trial]).encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_instagram_reel_step_calls(
    *,
    access_token: str,
    instagram_user_id: str,
    media_id: str,
    video_url: str,
    caption: str,
    share_to_feed: bool,
    cover_url: Optional[str] = None,
    thumb_offset: Optional[int] = None,
    trial: Optional[str] = None,
    leave_cover_out: bool = False,
) -> list[dict]:
    """Build the ordered ``step_calls`` for an Instagram Reel (Story 29.4, PULL recipe).

    ``container`` (Instagram pulls the public ``video_url``), the durable
    ``status`` wait (``processing_wait``: polled by the engine within the
    constraint-map policy, continued by the same job when Instagram needs
    longer), then ``publish`` (``non_idempotent``). Tokens live only in kwargs,
    never in step names, recorded progress, or logs.

    Story 36-8a: a cover image, a cover frame and a trial join the container
    only when set. ``leave_cover_out`` builds the same Reel without its cover,
    under its own step names (``video_cover.NO_COVER_MARK``). The trial always
    stays: a Trial Reel never goes out as a normal one.
    """
    fingerprint = _reel_fingerprint(
        media_id, video_url, instagram_user_id, caption, share_to_feed, cover_url, thumb_offset, trial
    )
    choices: dict = {"trial": trial} if trial else {}
    if leave_cover_out:
        fingerprint = f"{NO_COVER_MARK}{fingerprint}"
    elif cover_url:
        choices["cover_url"] = cover_url
    elif thumb_offset is not None:
        choices["thumb_offset"] = thumb_offset
    base = {"access_token": access_token, "instagram_user_id": instagram_user_id}
    container = f"{_IG_REEL_STEP_PREFIX}container_{fingerprint}"
    return [
        {
            "name": container,
            "kwargs": {
                **base, "action": "container", "video_url": video_url,
                "caption": caption, "share_to_feed": bool(share_to_feed), **choices,
            },
        },
        {
            "name": f"{_IG_REEL_STEP_PREFIX}ready_{fingerprint}",
            "kwargs": {**base, "action": "status"},
            "refs_from": {"creation_id": container},
            "processing_wait": True,
        },
        {
            "name": f"{_IG_REEL_PUBLISH_PREFIX}{fingerprint}",
            "kwargs": {**base, "action": "publish"},
            "refs_from": {"creation_id": container},
            "non_idempotent": True,
        },
    ]


def prune_instagram_reel_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a Reel retry may safely resume from (24-hour container expiry)."""
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_IG_REEL_PUBLISH_PREFIX,
        reuse_window=_INSTAGRAM_CONTAINER_REUSE_WINDOW,
    )


def _instagram_media_permalink_resolver(access_token: str, campaign_id, *, expected_product_type: str, label: str):
    """Permalink resolver that also reads ``media_product_type`` (Stories 28.6 and 29.4).

    A published Reel reads back with ``media_type`` VIDEO, so Meta's guide says
    to request ``media_product_type`` (REELS) to tell it apart. A different
    value is logged, never fatal: the media is live and must be captured.
    """

    async def _resolve(media_id: str) -> Optional[str]:
        details = await meta_integration.fetch_instagram_media_details(media_id, access_token)
        product_type = details.get("media_product_type")
        if product_type and product_type != expected_product_type:
            logger.warning(
                "Instagram %s read back with media_product_type=%s campaign=%s media_id=%s",
                label, product_type, campaign_id, media_id,
            )
        return details.get("permalink")

    return _resolve


# Story 36-8a: a refused Trial Reel. Meta documents no code for these, so they
# are read from its text, and only when the text names trials: the limit first,
# then a number of followers that is asked for. Any other refusal keeps
# Instagram's own message.
IG_TRIAL_NOT_ALLOWED = (
    "Instagram does not allow Trial Reels on this account yet. It needs a public account with enough followers. "
    "Turn off Trial Reel to post it normally."
)
IG_TRIAL_LIMIT_REACHED = (
    "This account reached Instagram's limit for Trial Reels. Try again in a day or two, or turn off Trial Reel."
)
_IG_TRIAL_LIMIT_WORDS = re.compile(r"\blimit\b|\bmaximum\b|\btoo many\b|\bmore than \d+ trial")
_IG_TRIAL_FOLLOWERS_ASKED = re.compile(
    r"\b(?:at least|needs?|minimum|enough|more|requires?)\b[^.!?]{0,60}\bfollowers?\b"
    r"|\bfollowers?\b[^.!?]{0,60}\b(?:at least|needed|minimum|required)\b"
)
_NON_FOLLOWERS = re.compile(r"\bnon[- ]?followers?\b|\b(?:do not|don't) follow\b")


def _instagram_trial_refusal(pe: PlatformError) -> Optional[str]:
    """The plain reason Instagram refused a Trial Reel, or None for any other error."""
    if not 400 <= (pe.status_code or 0) < 500:
        return None
    text = str(getattr(pe, "graph_text", "") or pe.message or "").lower()
    if "trial" not in text:
        return None
    # "Followers" in "people who do not follow you" says what a trial is, not what is missing.
    text = _NON_FOLLOWERS.sub(" ", text)
    if _IG_TRIAL_LIMIT_WORDS.search(text):
        return IG_TRIAL_LIMIT_REACHED
    if _IG_TRIAL_FOLLOWERS_ASKED.search(text):
        return IG_TRIAL_NOT_ALLOWED
    return None


def _plan_to_run(
    meta, with_cover: Optional[list[dict]], without_cover: Optional[list[dict]], prune: Callable[[list, set], list]
) -> tuple[list[dict], list]:
    """The plan of this run and the records it resumes from (Story 36-8a).

    ``without_cover`` is None for a post without a cover, ``with_cover`` when
    its image is gone. The plan without the cover goes on only while one of its
    own records can still be used, or when it is the one whose post step
    started. An open attempt keeps every record: its container is the only
    proof of what happened to that post, so it is never built again.
    """
    meta = meta if isinstance(meta, dict) else {}
    progress = list(meta.get("publish_progress") or [])
    attempt = meta.get("publish_attempt")
    attempted = attempt.get("step") if isinstance(attempt, dict) else None

    def _kept(calls: list[dict]) -> list:
        return progress if attempted else prune(progress, {call["name"] for call in calls})

    if without_cover is not None:
        own = {call["name"] for call in without_cover if NO_COVER_MARK in call["name"]}
        kept = _kept(without_cover)
        started = {attempted} if attempted else {record.get("step") for record in kept}
        if with_cover is None or own & started:
            return without_cover, kept
    return with_cover, _kept(with_cover)


_CHANGED_WHILE_PUBLISHING = (
    "This post was changed while it was being published. Nothing was posted. Review it and publish again."
)


async def _leg_before_second_build(
    db: AsyncSession, campaign, *, platform: str, fmt: str, content: dict, media_refs: list, fail
) -> tuple[Optional[dict], Optional[str]]:
    """Lock and read the leg again before the same post is built without its cover (Story 36-8a).

    The first build gave its claim back, so anything may have happened since.
    Returns the current ``meta``, or the result to stop with. The caller writes
    nothing that ends the transaction before the engine takes its claim.
    """
    leg = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if leg is None:
        return None, await fail(_CHANGED_WHILE_PUBLISHING)
    status = leg.status.value if hasattr(leg.status, "value") else leg.status
    if status == CampaignPostStatus.published.value:
        return None, "already_published"
    if vp.leg_publish_in_flight(leg):
        return None, PUBLISH_IN_PROGRESS_RESULT
    if (leg.content or {}) != content or list(leg.media_refs or []) != media_refs:
        return None, await fail(_CHANGED_WHILE_PUBLISHING)
    return (leg.meta if isinstance(leg.meta, dict) else {}), None


def _recorded_steps(meta: dict) -> dict:
    return {
        record.get("step"): record.get("ref") for record in meta.get("publish_progress") or [] if isinstance(record, dict)
    }


async def _resolve_cover(db: AsyncSession, campaign, cover_media_id: Optional[str]) -> Optional[str]:
    """The stored URL of a post's cover image, or None when the image is gone (Story 36-8a)."""
    try:
        cover_id = UUID(str(cover_media_id))
    except (TypeError, ValueError):
        return None
    items = await get_media_items_by_ids(db, campaign.id, [cover_id])
    item = items[0] if items else None
    if item is None or (item.media_type or "image") != "image":
        return None
    return (item.url or "").strip() or None


def _instagram_cover_refused(exc: PlatformError, *, container_made: bool) -> bool:
    """True when the Reel failed in a way its cover can explain (Story 36-8a).

    Any definite refusal of the container itself, a container that ended in
    ERROR (Instagram fetches the cover while it processes the video), or one of
    Meta's image, fetch or frame subcodes at a later step. Nothing was posted in
    any of them. A refused trial is never one of them.
    """
    if isinstance(exc, InstagramVideoProcessingError):
        return exc.container_status == "ERROR"
    if _instagram_trial_refusal(exc) or not meta_integration.is_definite_media_refusal(exc):
        return False
    return not container_made or getattr(exc, "subcode", None) in meta_integration.INSTAGRAM_COVER_SUBCODES


async def _publish_instagram_reel(db: AsyncSession, campaign, creds: dict, reel_leg) -> str:
    """Publish an active Instagram Reel leg through the durable engine (Story 29.4).

    Lock first (FN-10): re-read the leg under a row lock, stamp a publish that
    is already recorded (this plan or an earlier one) instead of posting again,
    then re-check the business rules on the LOCKED row (one video, caption
    length), resolve the ready video, prune stale or out-of-plan progress, and
    run ``run_resumable_publish`` with ``build_instagram_reel_step_calls``.
    The video's fit to the Reel rules was checked at approval and in the
    publish gate, never here at fire time (AD-9).

    Returns ``"success"``, ``"already_published"``, ``"processing"`` (the job
    continues later), another engine token, or a plain failure reason after
    marking the leg ``failed``. Writes ``campaign_posts`` only (media id,
    permalink, ``published``); never a ``PublishedPost``. Tokens are never
    logged or recorded.
    """
    platform = Platform.instagram.value
    fmt = PostFormat.reel.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(reel_leg):
        return "already_published"

    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("Instagram Reel blocked campaign=%s: row changed", campaign.id)
        return _IG_REEL_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else reel_leg
    if _is_published(source):
        return "already_published"

    access_token = creds.get("page_access_token", "")
    resolver = _instagram_media_permalink_resolver(
        access_token, campaign.id, expected_product_type=_IG_REEL_PRODUCT_TYPE, label="Reel"
    )
    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_IG_REEL_PUBLISH_PREFIX,
        require_ref=True, permalink_resolver=resolver,
    ):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    instagram_user_id = creds.get("instagram_user_id")
    if not instagram_user_id or not access_token:
        logger.warning("Instagram Reel blocked campaign=%s: connection details missing", campaign.id)
        return await _fail(_IG_REEL_NO_CONNECTION)

    trial = None
    try:
        parsed = content_schemas.parse_content(PostFormat.reel, content)
        item, missing = await _resolve_selected_video(
            db, campaign, media_refs,
            missing_reason=_IG_REEL_VIDEO_MISSING,
            not_video_reason=_IG_REEL_NOT_VIDEO,
            not_ready_reason=_IG_REEL_NOT_READY,
            count_reason=_IG_REEL_COUNT,
        )
        if missing is not None:
            logger.warning("Instagram Reel blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)

        reel = {
            "access_token": access_token,
            "instagram_user_id": instagram_user_id,
            "media_id": str(item.id),
            "video_url": item.url,
            "caption": parsed.caption or "",
            "share_to_feed": parsed.share_to_feed,
        }
        trial = parsed.trial
        if trial:
            reel["trial"] = trial
        without_cover, cover_gone = None, False
        if parsed.cover_media_id or parsed.cover_offset_ms is not None:
            # Story 36-8a: the cover never stops the Reel. The same Reel without
            # it is ready for the day Instagram refuses the cover, and a run
            # that already started that one goes on with it.
            if parsed.cover_media_id:
                reel["cover_url"] = await _resolve_cover(db, campaign, parsed.cover_media_id)
            if parsed.cover_offset_ms is not None:
                reel["thumb_offset"] = parsed.cover_offset_ms
            without_cover = build_instagram_reel_step_calls(**reel, leave_cover_out=True)
            cover_gone = bool(parsed.cover_media_id) and not reel["cover_url"]
        step_calls, pruned = _plan_to_run(
            source.meta, None if cover_gone else build_instagram_reel_step_calls(**reel), without_cover,
            lambda records, names: prune_instagram_reel_progress(records, names, utcnow()),
        )
        if pruned != list((source.meta or {}).get("publish_progress", [])):
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        async def _run(calls: list[dict]) -> None:
            await run_resumable_publish(
                db,
                campaign_id=campaign.id,
                client_id=campaign.client_id,
                platform=platform,
                post_format=PostFormat.reel,
                content=content,
                step_calls=calls,
                media_refs=media_refs,
                permalink_resolver=resolver,
            )

        try:
            await _run(step_calls)
        except PlatformError as pe:
            if without_cover is None or step_calls is without_cover:
                raise
            if not _instagram_cover_refused(pe, container_made=False):
                raise
            now, stopped = await _leg_before_second_build(
                db, campaign, platform=platform, fmt=fmt, content=content, media_refs=media_refs, fail=_fail
            )
            if stopped is not None:
                return stopped
            container_made = step_calls[0]["name"] in _recorded_steps(now)
            if now.get("publish_attempt") or not _instagram_cover_refused(pe, container_made=container_made):
                raise
            logger.warning(
                "Instagram refused the Reel cover campaign=%s status=%s code=%s subcode=%s; building it without",
                campaign.id, pe.status_code, getattr(pe, "graph_code", None), getattr(pe, "subcode", None),
            )
            # The records of the refused container stay until the next run: a
            # restart now reads as "interrupted", not as "may be live".
            await _run(without_cover)
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except InstagramVideoProcessingError as pe:
        # ERROR, EXPIRED, or PUBLISHED from the status wait: already plain.
        logger.error("Instagram Reel publish failed campaign=%s: %s", campaign.id, pe.message)
        await _discard_dead_instagram_containers(
            db, campaign, pe, fmt=fmt, step_prefix=_IG_REEL_STEP_PREFIX,
            publish_prefix=_IG_REEL_PUBLISH_PREFIX,
        )
        return await _fail(pe.message)
    except (vp.ProcessingTimeoutError, vp.ProcessingFailedError, InstagramMediaRefusedError) as pe:
        # Plain messages PersonPress words itself (a timed-out wait, a
        # refused video with a known Meta subcode).
        logger.error("Instagram Reel publish failed campaign=%s: %s", campaign.id, pe.message)
        return await _fail(pe.message)
    except PlatformError as pe:
        reason = f"{pe.platform} returned {pe.status_code}: {pe.message}"
        logger.error(
            "Instagram Reel publish failed campaign=%s: status=%s code=%s subcode=%s trial=%s",
            campaign.id, pe.status_code, getattr(pe, "graph_code", None), getattr(pe, "subcode", None), bool(trial),
        )
        failed = await _fail((_instagram_trial_refusal(pe) if trial else None) or reason)
        await _note_signed_out(db, campaign.client_id, Platform.instagram.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "Instagram Reel publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_IG_REEL_UNEXPECTED)


async def _active_threads_media_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """The Threads leg when its ONE active format is video or carousel, else None (Story 29.10).

    One active-leg read for both formats (one-active-format semantics, as
    ``_active_leg_with_format``).
    """
    rows: list[CampaignPost] = []
    for fmt in available_formats(Platform.threads.value):
        leg = await get_campaign_post(db, campaign_id, Platform.threads.value, fmt.value)
        if isinstance(leg, CampaignPost):
            rows.append(leg)
    active = pick_active_campaign_post(rows)
    if active is None:
        return None
    fmt_value = active.post_format.value if hasattr(active.post_format, "value") else active.post_format
    return active if fmt_value in (PostFormat.video.value, PostFormat.carousel.value) else None


async def _publish_threads_media(db: AsyncSession, campaign, creds: dict, leg) -> str:
    """Route an active Threads Video or Carousel leg to its publisher (Story 29.10)."""
    fmt_value = leg.post_format.value if hasattr(leg.post_format, "value") else leg.post_format
    if fmt_value == PostFormat.carousel.value:
        return await _publish_threads_carousel(db, campaign, creds, leg)
    return await _publish_threads_video(db, campaign, creds, leg)


async def _active_threads_video_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the Threads leg when its ONE active format is video, else None (Story 29.10)."""
    return await _active_leg_with_format(db, campaign_id, Platform.threads.value, PostFormat.video)


# Threads video (Story 29.10).
_TH_VIDEO_STEP_PREFIX = "th_video_"
_TH_VIDEO_PUBLISH_PREFIX = "th_video_publish_"
# Containers that can never be published from: dropped so a retry rebuilds.
# PUBLISHED is included: the failure tells the user to check the profile
# first, and a deliberate retry must not resume into the same failure.
_TH_DEAD_CONTAINER_STATUSES = frozenset({"ERROR", "EXPIRED", "PUBLISHED", "GONE"})
# Threads documents no container lifetime beyond the EXPIRED status; the same
# 23 hours as Instagram's documented 24-hour container expiry is used, as a
# Threads constant so an Instagram change never moves it.
_THREADS_CONTAINER_REUSE_WINDOW = timedelta(hours=23)

_TH_VIDEO_MISSING = "The video in this Threads post is no longer available. Choose a video again."
_TH_VIDEO_NOT_VIDEO = "A Threads Video post needs a video. Choose one of the campaign's videos."
_TH_VIDEO_NOT_READY = "The video for this Threads post is not ready yet. Wait until the upload is checked, then publish."
_TH_VIDEO_COUNT = "A Threads Video post needs exactly one video."
_TH_NO_CONNECTION = (
    "The Threads connection is missing details PersonPress needs to publish. "
    "Reconnect Threads in Connections, then publish again."
)
_TH_VIDEO_UNEXPECTED = "Threads video publishing failed unexpectedly. Try publishing again."
_TH_VIDEO_FORMAT_CHANGED = "This Threads post is no longer a Video post. Review it and publish again."
_TH_UNREACHABLE = "PersonPress could not reach Threads. Try publishing again."


def _threads_video_fingerprint(media_id: str, video_url: str, threads_user_id: str, text: str) -> str:
    """Short stable hash of the account, the video and the post text (all part of the container)."""
    hasher = hashlib.sha256()
    hasher.update(f"{threads_user_id}\x1d{media_id}\x1f{video_url}\x1e{text}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_threads_video_step_calls(
    *,
    access_token: str,
    threads_user_id: str,
    media_id: str,
    video_url: str,
    text: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for a Threads video (Story 29.10, PULL recipe).

    ``container`` (Threads pulls the public ``video_url``), the durable
    ``status`` wait (``processing_wait``; first check after 30 s, then the
    constraint-map cadence and maximum), then ``publish`` (``non_idempotent``).
    Tokens live only in kwargs, never in step names, progress, or logs.
    """
    fingerprint = _threads_video_fingerprint(media_id, video_url, threads_user_id, text)
    base = {"access_token": access_token, "threads_user_id": threads_user_id}
    container = f"{_TH_VIDEO_STEP_PREFIX}container_{fingerprint}"
    return [
        {"name": container, "kwargs": {**base, "action": "container", "video_url": video_url, "text": text}},
        {
            "name": f"{_TH_VIDEO_STEP_PREFIX}ready_{fingerprint}",
            "kwargs": {**base, "action": "status"},
            "refs_from": {"creation_id": container},
            "processing_wait": True,
        },
        {
            "name": f"{_TH_VIDEO_PUBLISH_PREFIX}{fingerprint}",
            "kwargs": {**base, "action": "publish"},
            "refs_from": {"creation_id": container},
            "non_idempotent": True,
        },
    ]


def prune_threads_video_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a Threads video retry may safely resume from."""
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_TH_VIDEO_PUBLISH_PREFIX,
        reuse_window=_THREADS_CONTAINER_REUSE_WINDOW,
    )


async def _discard_dead_threads_containers(
    db: AsyncSession, campaign, error, *, fmt: str, step_prefix: str, publish_prefix: str
) -> None:
    """Drop recorded Threads containers that can never publish (ERROR, EXPIRED, PUBLISHED, GONE).

    A recorded publish (terminal step) is always kept.
    """
    if getattr(error, "container_status", "") not in _TH_DEAD_CONTAINER_STATUSES:
        return
    try:
        post = await get_campaign_post(db, campaign.id, Platform.threads.value, fmt)
        meta = (post.meta if isinstance(post, CampaignPost) else None) or {}
        progress = list(meta.get("publish_progress", []))
        kept = [
            record for record in progress
            if not str(record.get("step", "")).startswith(step_prefix)
            or str(record.get("step", "")).startswith(publish_prefix)
        ]
        if kept != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=Platform.threads.value, post_format=fmt, progress=kept
            )
    except Exception:
        logger.warning("Could not drop dead Threads containers campaign=%s", campaign.id, exc_info=True)


def _threads_permalink_resolver(access_token: str):
    """Permalink resolver reading the published Threads media's ``permalink`` (best effort)."""

    async def _resolve(media_id: str) -> Optional[str]:
        return await meta_integration.fetch_threads_permalink(media_id, access_token)

    return _resolve


def _threads_platform_reason(pe: PlatformError) -> str:
    """Plain reason for a Threads ``PlatformError`` (Story 29.10)."""
    if isinstance(pe, meta_integration.ThreadsRefusedError):
        return pe.message
    if pe.status_code == 401:
        return meta_integration.THREADS_EXPIRED_MESSAGE
    if pe.status_code == 403:
        return meta_integration.THREADS_REFUSED_MESSAGE
    if pe.status_code == 429:
        return meta_integration.THREADS_RATE_LIMIT_MESSAGE
    if (pe.status_code or 0) >= 500:
        return "Threads could not take this post right now. Try publishing again."
    return f"Threads returned {pe.status_code}: {pe.message}"


async def _publish_threads_video(db: AsyncSession, campaign, creds: dict, video_leg) -> str:
    """Publish an active Threads Video leg through the durable engine (Story 29.10).

    The 29.4 shape: a published snapshot returns ``already_published``; lock
    first (FN-10); stamp a recorded publish instead of posting again; re-check
    the business rules on the LOCKED row (one video, text within the Threads
    limit); check the connection; resolve the ready video; prune stale or
    out-of-plan progress; run ``run_resumable_publish``. The video's fit was
    checked at approval and in the publish gate, never at fire time (AD-9).
    Writes ``campaign_posts`` only (media id, permalink); tokens never logged.
    """
    platform = Platform.threads.value
    fmt = PostFormat.video.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(video_leg):
        return "already_published"

    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("Threads video blocked campaign=%s: row changed", campaign.id)
        return _TH_VIDEO_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else video_leg
    if _is_published(source):
        return "already_published"

    access_token = creds.get("user_access_token", "")
    resolver = _threads_permalink_resolver(access_token)
    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_TH_VIDEO_PUBLISH_PREFIX,
        require_ref=True, permalink_resolver=resolver,
    ):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    threads_user_id = creds.get("threads_user_id")
    if not threads_user_id or not access_token:
        logger.warning("Threads video blocked campaign=%s: connection details missing", campaign.id)
        return await _fail(_TH_NO_CONNECTION)

    try:
        parsed = content_schemas.parse_content(PostFormat.video, content)
        item, missing = await _resolve_selected_video(
            db, campaign, media_refs,
            missing_reason=_TH_VIDEO_MISSING,
            not_video_reason=_TH_VIDEO_NOT_VIDEO,
            not_ready_reason=_TH_VIDEO_NOT_READY,
            count_reason=_TH_VIDEO_COUNT,
        )
        if missing is not None:
            logger.warning("Threads video blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)

        step_calls = build_threads_video_step_calls(
            access_token=access_token,
            threads_user_id=str(threads_user_id),
            media_id=str(item.id),
            video_url=item.url,
            text=parsed.caption or "",
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        progress = list((source.meta or {}).get("publish_progress", []))
        pruned = _records_to_resume(source.meta, plan_names, prune_threads_video_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.video,
            content=content,
            step_calls=step_calls,
            media_refs=media_refs,
            permalink_resolver=resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except ThreadsContainerError as pe:
        logger.error("Threads video publish failed campaign=%s: %s", campaign.id, pe.message)
        await _discard_dead_threads_containers(
            db, campaign, pe, fmt=fmt, step_prefix=_TH_VIDEO_STEP_PREFIX,
            publish_prefix=_TH_VIDEO_PUBLISH_PREFIX,
        )
        return await _fail(pe.message)
    except (vp.ProcessingTimeoutError, vp.ProcessingFailedError) as pe:
        logger.error("Threads video publish failed campaign=%s: %s", campaign.id, pe.message)
        return await _fail(pe.message)
    except PlatformError as pe:
        reason = _threads_platform_reason(pe)
        logger.error("Threads video publish failed campaign=%s: status=%s", campaign.id, pe.status_code)
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.threads.value, pe)
        return failed
    except httpx.TransportError:
        logger.error("Threads video publish failed campaign=%s: transport error", campaign.id)
        return await _fail(_TH_UNREACHABLE)
    except Exception as exc:
        # Type only, no traceback: an httpx error can carry the request URL (and token).
        logger.error("Threads video publish failed campaign=%s: %s", campaign.id, type(exc).__name__)
        return await _fail(_TH_VIDEO_UNEXPECTED)


async def _active_threads_carousel_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the Threads leg when its ONE active format is carousel, else None (Story 29.10)."""
    return await _active_leg_with_format(db, campaign_id, Platform.threads.value, PostFormat.carousel)


# Threads Carousel (Story 29.10): an ordered mix of the Campaign's images and
# ready videos, 2 to 20 items (``THREADS_CAROUSEL_RANGE``).
_TH_CAROUSEL_STEP_PREFIX = "th_carousel_"
_TH_CAROUSEL_PUBLISH_PREFIX = "th_carousel_publish_"
_TH_CAROUSEL_ITEM_MISSING = (
    "Item {index} of this Threads Carousel is no longer available. Remove it or choose it again."
)
_TH_CAROUSEL_ITEM_NOT_READY = (
    "The video in item {index} of this Threads Carousel is not ready yet. Wait until the upload is checked, then publish."
)
_TH_CAROUSEL_ITEM_TYPE = "Item {index} of this Threads Carousel is not an image or a video. Remove it to publish."
_TH_CAROUSEL_UNEXPECTED = "Threads carousel publishing failed unexpectedly. Try publishing again."
_TH_CAROUSEL_FORMAT_CHANGED = "This Threads post is no longer a Carousel. Review it and publish again."


async def _resolve_threads_carousel_items(
    db: AsyncSession, campaign, media_refs: list
) -> tuple[list[tuple[str, str, str]], Optional[str]]:
    """Resolve the ordered selection to ``[(media_id, "IMAGE" | "VIDEO", url)]`` or a plain reason.

    Every item must exist with a URL; a video must be ``ready``. The fit to
    the Threads rules was checked at approval and in the gate (AD-9).
    """
    ids: list[Optional[UUID]] = []
    for ref in media_refs:
        try:
            ids.append(UUID(str(ref)))
        except (TypeError, ValueError):
            ids.append(None)
    known = [item_id for item_id in ids if item_id is not None]
    found = await get_media_items_by_ids(db, campaign.id, known) if known else []
    by_id = {item.id: item for item in found}
    resolved: list[tuple[str, str, str]] = []
    for index, item_id in enumerate(ids, start=1):
        item = by_id.get(item_id) if item_id is not None else None
        if is_removed(item):
            return [], f"Item {index}: {VIDEO_REMOVED_MESSAGE}"
        if item is None or not (item.url or "").strip():
            return [], _TH_CAROUSEL_ITEM_MISSING.format(index=index)
        media_type = item.media_type or "image"
        if media_type == "video":
            meta = item.meta if isinstance(item.meta, dict) else {}
            if meta.get("status") != "ready":
                return [], _TH_CAROUSEL_ITEM_NOT_READY.format(index=index)
            resolved.append((str(item.id), "VIDEO", item.url))
        elif media_type == "image":
            resolved.append((str(item.id), "IMAGE", item.url))
        else:
            return [], _TH_CAROUSEL_ITEM_TYPE.format(index=index)
    return resolved, None


def _threads_carousel_fingerprint(items: list[tuple[str, str, str]], threads_user_id: str, text: str) -> str:
    """Short stable hash of the account, the ordered items and the post text."""
    hasher = hashlib.sha256()
    hasher.update(f"{threads_user_id}\x1d".encode("utf-8"))
    for media_id, media_type, url in items:
        hasher.update(f"{media_id}\x1f{media_type}\x1f{url}\x1e".encode("utf-8"))
    hasher.update(f"\x1c{text}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_threads_carousel_step_calls(
    *,
    access_token: str,
    threads_user_id: str,
    items: list[tuple[str, str, str]],
    text: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for a Threads Carousel (Story 29.10).

    One ``item`` step per item (``is_carousel_item`` container), ONE
    ``items_status`` wait over every item (``processing_wait``; ready only when
    all are FINISHED), the parent ``container`` (children in order, post text),
    the parent ``status`` wait, then ``publish`` (``non_idempotent``). Tokens
    live only in kwargs, never in step names, progress, or logs.
    """
    fingerprint = _threads_carousel_fingerprint(items, threads_user_id, text)
    base = {"access_token": access_token, "threads_user_id": threads_user_id}
    item_names: list[str] = []
    step_calls: list[dict] = []
    for index, (_media_id, media_type, url) in enumerate(items):
        name = f"{_TH_CAROUSEL_STEP_PREFIX}item_{index}_{fingerprint}"
        item_names.append(name)
        step_calls.append(
            {"name": name, "kwargs": {**base, "action": "item", "media_type": media_type, "media_url": url}}
        )
    container = f"{_TH_CAROUSEL_STEP_PREFIX}container_{fingerprint}"
    step_calls.extend([
        {
            "name": f"{_TH_CAROUSEL_STEP_PREFIX}items_ready_{fingerprint}",
            "kwargs": {**base, "action": "items_status"},
            "refs_from": {"children": item_names},
            "processing_wait": True,
        },
        {
            "name": container,
            "kwargs": {**base, "action": "container", "text": text},
            "refs_from": {"children": item_names},
        },
        {
            "name": f"{_TH_CAROUSEL_STEP_PREFIX}ready_{fingerprint}",
            "kwargs": {**base, "action": "status"},
            "refs_from": {"creation_id": container},
            "processing_wait": True,
        },
        {
            "name": f"{_TH_CAROUSEL_PUBLISH_PREFIX}{fingerprint}",
            "kwargs": {**base, "action": "publish"},
            "refs_from": {"creation_id": container},
            "non_idempotent": True,
        },
    ])
    return step_calls


def prune_threads_carousel_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a Threads Carousel retry may safely resume from."""
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_TH_CAROUSEL_PUBLISH_PREFIX,
        reuse_window=_THREADS_CONTAINER_REUSE_WINDOW,
    )


async def _publish_threads_carousel(db: AsyncSession, campaign, creds: dict, carousel_leg) -> str:
    """Publish an active Threads Carousel leg through the durable engine (Story 29.10).

    The 29.4 shape: published snapshot returns ``already_published``; lock
    first; stamp a recorded publish; re-check the business rules on the LOCKED
    row (2 to 20 items, text within the Threads limit); check the connection;
    resolve the ordered items (each video ready); prune; run the engine.
    The fit of each item was checked at approval and in the gate (AD-9).
    Writes ``campaign_posts`` only; tokens never logged.
    """
    platform = Platform.threads.value
    fmt = PostFormat.carousel.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(carousel_leg):
        return "already_published"

    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("Threads carousel blocked campaign=%s: row changed", campaign.id)
        return _TH_CAROUSEL_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else carousel_leg
    if _is_published(source):
        return "already_published"

    access_token = creds.get("user_access_token", "")
    resolver = _threads_permalink_resolver(access_token)
    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_TH_CAROUSEL_PUBLISH_PREFIX,
        require_ref=True, permalink_resolver=resolver,
    ):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    threads_user_id = creds.get("threads_user_id")
    if not threads_user_id or not access_token:
        logger.warning("Threads carousel blocked campaign=%s: connection details missing", campaign.id)
        return await _fail(_TH_NO_CONNECTION)

    try:
        parsed = content_schemas.parse_content(PostFormat.carousel, content)
        items, missing = await _resolve_threads_carousel_items(db, campaign, media_refs)
        if missing is not None:
            logger.warning("Threads carousel blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)

        step_calls = build_threads_carousel_step_calls(
            access_token=access_token,
            threads_user_id=str(threads_user_id),
            items=items,
            text=parsed.caption or "",
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        progress = list((source.meta or {}).get("publish_progress", []))
        pruned = _records_to_resume(source.meta, plan_names, prune_threads_carousel_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.carousel,
            content=content,
            step_calls=step_calls,
            media_refs=media_refs,
            permalink_resolver=resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except ThreadsContainerError as pe:
        logger.error("Threads carousel publish failed campaign=%s: %s", campaign.id, pe.message)
        await _discard_dead_threads_containers(
            db, campaign, pe, fmt=fmt, step_prefix=_TH_CAROUSEL_STEP_PREFIX,
            publish_prefix=_TH_CAROUSEL_PUBLISH_PREFIX,
        )
        return await _fail(pe.message)
    except (vp.ProcessingTimeoutError, vp.ProcessingFailedError) as pe:
        logger.error("Threads carousel publish failed campaign=%s: %s", campaign.id, pe.message)
        return await _fail(pe.message)
    except PlatformError as pe:
        reason = _threads_platform_reason(pe)
        logger.error("Threads carousel publish failed campaign=%s: status=%s", campaign.id, pe.status_code)
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.threads.value, pe)
        return failed
    except httpx.TransportError:
        logger.error("Threads carousel publish failed campaign=%s: transport error", campaign.id)
        return await _fail(_TH_UNREACHABLE)
    except Exception as exc:
        # Type only, no traceback: an httpx error can carry the request URL (and token).
        logger.error("Threads carousel publish failed campaign=%s: %s", campaign.id, type(exc).__name__)
        return await _fail(_TH_CAROUSEL_UNEXPECTED)


async def _active_facebook_story_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the Facebook Page leg when its ONE active format is story, else None (Story 28.7)."""
    return await _active_leg_with_format(db, campaign_id, Platform.facebook_page.value, PostFormat.story)


# Facebook Page photo Story (Story 28.7). Two steps per Meta's Page Stories API
# guide: an unpublished photo upload, then ``/{page-id}/photo_stories``. Meta
# documents no lifetime for an unpublished photo, so an unposted photo older
# than the same 23-hour window the Instagram containers use is uploaded again
# rather than trusted (the old one stays unpublished on the Page).
_FB_STORY_STEP_PREFIX = "fb_story_"
_FB_STORY_PUBLISH_PREFIX = "fb_story_publish_"
_FB_STORY_PHOTO_REUSE_WINDOW = timedelta(hours=23)

# Story 29.7: a Facebook Story holds one image or one video, so the image
# path's reasons name both (a deleted item can no longer tell which it was).
_FB_STORY_IMAGE_MISSING = (
    "The image or video in this Facebook Story is no longer available. Choose an image or a video again."
)
_FB_STORY_NOT_IMAGE = "A Facebook Story takes one image or one video."
_FB_STORY_COUNT = "A Facebook Story needs exactly one image or one video."
_FB_STORY_UNEXPECTED = "Facebook Story publishing failed unexpectedly. Try publishing again."
_FB_STORY_FORMAT_CHANGED = "This Facebook post is no longer a Story. Review it and publish again."
_FB_STORY_EXPIRED = "Facebook connection expired. Reconnect it in Connections, then publish again."
_FB_STORY_RATE_LIMITED = (
    "Facebook is limiting posts to this Page right now. Wait a few minutes, then publish again."
)
_FB_STORY_REFUSED = (
    "Facebook refused this Story. Check that your account can create content on this "
    "Page and that PersonPress still has permission to post to it, then publish again."
)


def _facebook_page_tag(page_id: str) -> str:
    """Short stable hash of the Page id, embedded in the Story publish step name.

    Lets the publisher tell a Story recorded on THIS Page (never post again)
    from one recorded on a Page that was disconnected since (post to the new
    Page). Never the raw id, so step names stay opaque.
    """
    return hashlib.sha256(f"fb-page\x1d{page_id}".encode("utf-8")).hexdigest()[:8]


def _facebook_story_fingerprint(media_id: str, image_url: str, page_id: str) -> str:
    """Short stable hash of the Page and the one image (a Story sends no text).

    Embedded in every Facebook Story step name, so a replaced image or a
    different Page never resumes onto a photo uploaded for the old one.
    """
    hasher = hashlib.sha256()
    hasher.update(f"{page_id}\x1d{media_id}\x1f{image_url}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_facebook_story_step_calls(
    *,
    access_token: str,
    page_id: str,
    image: tuple[str, str, Optional[str]],
) -> list[dict]:
    """Build the ordered ``step_calls`` for a Facebook Page photo Story (Story 28.7).

    ``image`` is ``(media_item_id, image_url, _)``. One ``photo`` step (the
    unpublished upload) then ``publish`` (fed the photo id through
    ``refs_from``), named ``fb_story_publish_{page_tag}_{fingerprint}``.
    Tokens live only in kwargs, never in step names or recorded progress.
    """
    media_id, url, _text = image
    fingerprint = _facebook_story_fingerprint(media_id, url, page_id)
    base = {"access_token": access_token, "page_id": page_id}
    photo = f"{_FB_STORY_STEP_PREFIX}photo_{fingerprint}"
    return [
        {"name": photo, "kwargs": {**base, "action": "photo", "image_url": url}},
        {
            "name": f"{_FB_STORY_PUBLISH_PREFIX}{_facebook_page_tag(page_id)}_{fingerprint}",
            "kwargs": {**base, "action": "publish"},
            "refs_from": {"photo_id": photo},
            "non_idempotent": True,
        },
    ]


def prune_facebook_story_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a Facebook Story retry may safely resume from.

    See ``_prune_media_progress``: out-of-plan records are dropped and an
    unposted photo older than 23 hours is uploaded again; a recorded Story
    post is never dropped.
    """
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_FB_STORY_PUBLISH_PREFIX,
        reuse_window=_FB_STORY_PHOTO_REUSE_WINDOW,
    )


def _facebook_story_permalink_resolver(page_id: str, access_token: str, *, match_media_id: bool = False):
    """Permalink resolver reading the Story's ``url`` from ``/{page-id}/stories`` (Story 28.7).

    ``match_media_id`` (Story 29.7): a video Story recorded by its video id
    also matches the entry's ``media_id``.
    """

    async def _resolve(post_id: str) -> Optional[str]:
        if not page_id:
            return None
        if match_media_id:
            return await meta_integration.fetch_facebook_story_url(
                page_id, access_token, post_id, match_media_id=True
            )
        return await meta_integration.fetch_facebook_story_url(page_id, access_token, post_id)

    return _resolve


def _facebook_story_platform_reason(pe: PlatformError) -> str:
    """Plain reason for a Meta error on a Facebook Story call."""
    if pe.status_code == 401:
        return _FB_STORY_EXPIRED
    if pe.status_code == 403:
        return _FB_STORY_REFUSED
    if pe.status_code == 429:
        return _FB_STORY_RATE_LIMITED
    return f"Facebook returned {pe.status_code}: {pe.message}"


async def _publish_facebook_story(db: AsyncSession, campaign, creds: dict, story_leg) -> str:
    """Publish an active Facebook Page photo Story leg through the resumable engine (Story 28.7).

    Same lock-first shape as the Instagram Story (28.6): returns
    ``already_published`` for a published snapshot, takes the row lock and
    validates and publishes the LOCKED row (exactly one image, no caption or
    image text, a file type Meta accepts), resolves the image from the media
    pool, stamps a Story post recorded for an earlier plan instead of posting
    again, prunes stale or out-of-plan progress, then runs
    ``run_resumable_publish`` with ``build_facebook_story_step_calls``. The
    engine stamps the Story post id, the Story link from the read-back, and
    ``published`` on ``campaign_posts``.

    Returns ``"success"``, ``"already_published"``, or a plain failure reason
    after marking the leg ``failed``. Writes no ``PublishedPost`` row (non-feed
    format). Tokens are never logged or recorded.
    """
    platform = Platform.facebook_page.value
    fmt = PostFormat.story.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(story_leg):
        # A live Story is never re-validated or posted again.
        return "already_published"

    # Lock the row BEFORE validating, so an image swap or text added after the
    # dispatcher's snapshot is what gets checked and published.
    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("Facebook Story blocked campaign=%s: row changed", campaign.id)
        return _FB_STORY_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else story_leg
    if _is_published(source):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    # Story 29.7: a leg can now switch between an image and a video, so a Story
    # already recorded on THIS Page (image or video, any plan) is stamped before
    # any validation (FN-10). Without a Page id nothing is stamped: a Story on
    # another Page must never mark this leg published, and the connection
    # check below reports the missing Page instead.
    stamp_page_id = creds.get("page_id")
    if stamp_page_id and await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt,
        post_prefix=f"{_FB_STORY_PUBLISH_PREFIX}{_facebook_page_tag(stamp_page_id)}_", require_ref=True,
        permalink_resolver=_facebook_story_permalink_resolver(
            stamp_page_id, creds.get("page_access_token", ""), match_media_id=True
        ),
    ):
        return "already_published"

    try:
        is_video = await _selected_item_is_video(db, campaign, media_refs)
    except Exception as exc:
        logger.error(
            "Facebook Story media lookup failed campaign=%s: %s", campaign.id, str(exc)[:200], exc_info=True,
        )
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=_FB_STORY_UNEXPECTED
        )
        return _FB_STORY_UNEXPECTED
    if is_video:
        # Story 29.7: the same ``story`` key, told apart by the selected item's
        # media type. The video Story runs the upload-session flow of 29.6.
        return await _publish_facebook_video_story(db, campaign, creds, source)

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    try:
        access_token = creds["page_access_token"]
        page_id = creds["page_id"]
        parsed = content_schemas.parse_content(PostFormat.story, content)
        images, missing = await _resolve_media_images(
            db,
            campaign,
            media_refs,
            list(parsed.slides or []),
            missing_reason=_FB_STORY_IMAGE_MISSING,
            not_image_reason=_FB_STORY_NOT_IMAGE,
        )
        if missing is not None:
            logger.warning("Facebook Story blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)
        if len(images) != 1:
            # Validation guarantees one image; never publish only the first.
            return await _fail(_FB_STORY_COUNT)
        file_violations = facebook_story_image_format_violations([images[0][1]])
        if file_violations:
            logger.warning("Facebook Story blocked campaign=%s: unsupported file", campaign.id)
            return await _fail(file_violations[0])

        step_calls = build_facebook_story_step_calls(
            access_token=access_token, page_id=page_id, image=images[0]
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        progress = list((source.meta or {}).get("publish_progress", []))
        resolver = _facebook_story_permalink_resolver(page_id, access_token)
        # Only a Story recorded on THIS Page counts: after a Page reconnect,
        # a Story on the old Page must not stop the post to the new one.
        this_page_prefix = f"{_FB_STORY_PUBLISH_PREFIX}{_facebook_page_tag(page_id)}_"
        published_elsewhere = [
            record for record in progress
            if str(record.get("step", "")).startswith(this_page_prefix)
            and record.get("step") not in plan_names
            and record.get("ref")
        ]
        if published_elsewhere:
            # A Story already went live on this Page for an earlier version of
            # this leg: never post a second one.
            post_id = published_elsewhere[-1].get("ref")
            logger.warning(
                "Facebook Story already published for an earlier plan campaign=%s post_id=%s",
                campaign.id, post_id,
            )
            await _stamp_published_from_earlier_plan(
                db, campaign, platform=platform, fmt=fmt, content=content,
                post_id=post_id, permalink_resolver=resolver,
            )
            return "already_published"
        pruned = _records_to_resume(source.meta, plan_names, prune_facebook_story_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.story,
            content=content,
            step_calls=step_calls,
            permalink_resolver=resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except PlatformError as pe:
        reason = _facebook_story_platform_reason(pe)
        logger.error(
            "Facebook Story publish failed campaign=%s: status=%s %s",
            campaign.id, pe.status_code, str(pe.message)[:200],
        )
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.facebook_page.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "Facebook Story publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_FB_STORY_UNEXPECTED)


# Facebook Page video Story (Story 29.7). The upload-session flow of the Page
# Stories guide (start, hosted ``file_url`` upload, status wait, finish), the
# 29.6 Reel shape. The video steps share the ``fb_story_`` prefix and the
# publish step shares ``fb_story_publish_{page_tag}_``, so a Story recorded for
# either media type is stamped, never posted twice; the fingerprint carries a
# ``video`` marker, so an image plan never resumes onto a video one.
_FB_STORY_VIDEO_STEP_PREFIX = "fb_story_video_"
_FB_VIDEO_STORY_MISSING = "The video in this Facebook Story is no longer available. Choose a video again."
_FB_VIDEO_STORY_NOT_VIDEO = "This Facebook Story no longer holds a video. Review it and publish again."
_FB_VIDEO_STORY_NOT_READY = (
    "The video for this Facebook Story is not ready yet. Wait until the upload is checked, then publish."
)
_FB_VIDEO_STORY_NO_CONNECTION = (
    "The Facebook connection is missing details PersonPress needs to publish. "
    "Reconnect Facebook in Connections, then publish again."
)
_FB_VIDEO_STORY_UNREACHABLE = "PersonPress could not reach Facebook to publish this Story. Try publishing again."


def _facebook_video_story_fingerprint(media_id: str, video_url: str, page_id: str) -> str:
    """Short stable hash of the Page and the one video (a Story sends no text)."""
    hasher = hashlib.sha256()
    hasher.update(f"video\x1d{page_id}\x1d{media_id}\x1f{video_url}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_facebook_video_story_step_calls(
    *,
    access_token: str,
    page_id: str,
    media_id: str,
    video_url: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for a Facebook Page video Story (Story 29.7).

    ``video_start`` (session, ref ``video_id``), ``video_upload`` (hosted
    ``file_url``, fed the ``video_id``), the durable ``video_status`` wait
    (``processing_wait``), then ``video_publish`` (``finish``, the only
    ``non_idempotent`` step and the last one: it makes the Story visible). The
    wait sits before finish, as for Reels: the guide treats the status read as
    optional, but finish publishes at once and a video Facebook cannot process
    (too low a resolution, for one) is reported by the status read, so waiting
    first reports it before anything is posted. Tokens live only in kwargs.
    """
    fingerprint = _facebook_video_story_fingerprint(media_id, video_url, page_id)
    tag = _facebook_page_tag(page_id)
    base = {"access_token": access_token, "page_id": page_id}
    start = f"{_FB_STORY_VIDEO_STEP_PREFIX}start_{tag}_{fingerprint}"
    return [
        {"name": start, "kwargs": {**base, "action": "video_start"}},
        {
            "name": f"{_FB_STORY_VIDEO_STEP_PREFIX}upload_{tag}_{fingerprint}",
            "kwargs": {**base, "action": "video_upload", "video_url": video_url},
            "refs_from": {"video_id": start},
        },
        {
            "name": f"{_FB_STORY_VIDEO_STEP_PREFIX}ready_{tag}_{fingerprint}",
            "kwargs": {**base, "action": "video_status"},
            "refs_from": {"video_id": start},
            "processing_wait": True,
        },
        {
            "name": f"{_FB_STORY_PUBLISH_PREFIX}{tag}_{fingerprint}",
            "kwargs": {**base, "action": "video_publish"},
            "refs_from": {"video_id": start},
            "non_idempotent": True,
        },
    ]


async def _discard_dead_facebook_video_story_session(db: AsyncSession, campaign) -> None:
    """Drop a recorded video Story upload session Facebook reported dead (Story 29.7).

    A retry with an unchanged selection then opens a new session. A recorded
    publish is always kept. Best effort.
    """
    platform = Platform.facebook_page.value
    fmt = PostFormat.story.value
    try:
        post = await get_campaign_post(db, campaign.id, platform, fmt)
        meta = (post.meta if isinstance(post, CampaignPost) else None) or {}
        progress = list(meta.get("publish_progress", []))
        kept = [
            record for record in progress
            if not str(record.get("step", "")).startswith(_FB_STORY_VIDEO_STEP_PREFIX)
        ]
        if kept != progress:
            await set_publish_progress(db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=kept)
    except Exception:
        logger.warning("Could not drop a dead Facebook video Story session campaign=%s", campaign.id, exc_info=True)


async def _publish_facebook_video_story(db: AsyncSession, campaign, creds: dict, source) -> str:
    """Publish a Facebook Page video Story through the durable engine (Story 29.7).

    Called by ``_publish_facebook_story`` with the LOCKED row when its one
    selected item is a video, after it stamped any recorded Story publish on
    this Page. The 29.6 Reel shape: re-check the business rules (one item, no
    caption or text), check the connection, resolve the ready video, prune
    stale or out-of-plan progress (sessions older than 23 hours are rebuilt),
    and run ``run_resumable_publish``. The video's fit to the Story rules was
    checked at approval and in the publish gate, never here at fire time (AD-9).

    Returns ``"success"``, ``"processing"`` (the job continues later), another
    engine token, or a plain failure reason after marking the leg ``failed``.
    Writes ``campaign_posts`` only (the Story post id, its link, ``published``).
    """
    platform = Platform.facebook_page.value
    fmt = PostFormat.story.value
    access_token = creds.get("page_access_token", "")
    page_id = creds.get("page_id")
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    if not page_id or not access_token:
        logger.warning("Facebook video Story blocked campaign=%s: connection details missing", campaign.id)
        return await _fail(_FB_VIDEO_STORY_NO_CONNECTION)

    try:
        item, missing = await _resolve_selected_video(
            db, campaign, media_refs,
            missing_reason=_FB_VIDEO_STORY_MISSING,
            not_video_reason=_FB_VIDEO_STORY_NOT_VIDEO,
            not_ready_reason=_FB_VIDEO_STORY_NOT_READY,
            count_reason=_FB_STORY_COUNT,
        )
        if missing is not None:
            logger.warning("Facebook video Story blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)

        step_calls = build_facebook_video_story_step_calls(
            access_token=access_token, page_id=page_id, media_id=str(item.id), video_url=item.url,
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        progress = list((source.meta or {}).get("publish_progress", []))
        pruned = _records_to_resume(source.meta, plan_names, prune_facebook_story_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.story,
            content=content,
            step_calls=step_calls,
            media_refs=media_refs,
            permalink_resolver=_facebook_story_permalink_resolver(page_id, access_token, match_media_id=True),
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except FacebookVideoProcessingError as pe:
        logger.error("Facebook video Story publish failed campaign=%s: %s", campaign.id, pe.message)
        if pe.session_dead:
            await _discard_dead_facebook_video_story_session(db, campaign)
        return await _fail(pe.message)
    except FacebookVideoRefusedError as pe:
        logger.error(
            "Facebook video Story refused campaign=%s graph_code=%s: %s", campaign.id, pe.graph_code, pe.message
        )
        return await _fail(pe.message)
    except (vp.ProcessingTimeoutError, vp.ProcessingFailedError) as pe:
        logger.error("Facebook video Story publish failed campaign=%s: %s", campaign.id, pe.message)
        return await _fail(pe.message)
    except PlatformError as pe:
        reason = _facebook_story_platform_reason(pe)
        logger.error(
            "Facebook video Story publish failed campaign=%s: status=%s %s",
            campaign.id, pe.status_code, str(pe.message)[:200],
        )
        if pe.status_code in (400, 404, 410):
            # A definite refusal of the upload or finish (an invalid or vanished
            # session, for one): a retry opens a new session instead of reusing it.
            await _discard_dead_facebook_video_story_session(db, campaign)
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.facebook_page.value, pe)
        return failed
    except httpx.TransportError as exc:
        logger.error(
            "Facebook video Story publish could not reach Meta campaign=%s: %s", campaign.id, type(exc).__name__
        )
        return await _fail(_FB_VIDEO_STORY_UNREACHABLE)
    except Exception as exc:
        logger.error(
            "Facebook video Story publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_FB_STORY_UNEXPECTED)


async def _active_facebook_reel_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the Facebook Page leg when its ONE active format is reel, else None (Story 29.6)."""
    return await _active_leg_with_format(db, campaign_id, Platform.facebook_page.value, PostFormat.reel)


# Facebook Page Reel (Story 29.6). Upload-session flow per Meta's Reels
# Publishing guide: start, hosted-file upload, status wait, finish. Every step
# name carries the Page tag and a fingerprint, so a Page reconnect or a changed
# video or description never resumes onto the old session. Meta documents no
# session lifetime (only an ``expired`` status), so an unposted session older
# than 23 hours is rebuilt, and one Meta reports dead is dropped at once.
_FB_REEL_STEP_PREFIX = "fb_reel_"
_FB_REEL_PUBLISH_PREFIX = "fb_reel_publish_"
_FB_REEL_SESSION_REUSE_WINDOW = timedelta(hours=23)

_FB_REEL_VIDEO_MISSING = "The video in this Facebook Reel is no longer available. Choose a video again."
_FB_REEL_NOT_VIDEO = "A Facebook Reel needs a video. Choose one of the campaign's videos."
_FB_REEL_NOT_READY = "The video for this Facebook Reel is not ready yet. Wait until the upload is checked, then publish."
_FB_REEL_COUNT = "A Facebook Reel needs exactly one video."
_FB_REEL_NO_CONNECTION = (
    "The Facebook connection is missing details PersonPress needs to publish. "
    "Reconnect Facebook in Connections, then publish again."
)
_FB_REEL_UNEXPECTED = "Facebook Reel publishing failed unexpectedly. Try publishing again."
_FB_REEL_EXPIRED = "Facebook connection expired. Reconnect it in Connections, then publish again."
_FB_REEL_UNREACHABLE = "PersonPress could not reach Facebook to publish this Reel. Try publishing again."
_FB_REEL_FORMAT_CHANGED = "This Facebook post is no longer a Reel. Review it and publish again."
_FB_REEL_REFUSED = (
    "Facebook refused this Reel. Check that your account can create content on this "
    "Page and that PersonPress still has permission to post to it, then publish again."
)
_FB_REEL_RATE_LIMITED = (
    "Facebook is limiting Reels for this Page right now (at most 30 a day through the API). "
    "Wait a while, then publish again."
)
# Public Reel link used when the ``permalink_url`` read-back gives nothing.
_FB_REEL_URL_TEMPLATE = "https://www.facebook.com/reel/{video_id}"


def _facebook_reel_fingerprint(media_id: str, video_url: str, page_id: str, description: str) -> str:
    """Short stable hash of the Page, the one video, and the description.

    The description is sent with ``finish``; it is in the fingerprint so an
    edit never publishes the old text from a recorded plan.
    """
    hasher = hashlib.sha256()
    hasher.update(f"reel\x1d{page_id}\x1d{media_id}\x1f{video_url}\x1e{description}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_facebook_reel_step_calls(
    *,
    access_token: str,
    page_id: str,
    media_id: str,
    video_url: str,
    description: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for a Facebook Page Reel (Story 29.6).

    Order follows the Reels guide: ``start`` (session, ref ``video_id``),
    ``upload`` (hosted ``file_url``, fed the ``video_id``), the durable
    ``status`` wait (``processing_wait``; ``finish`` is only sent once Facebook
    has the whole file and is not mid-processing, so a processing error is
    reported before anything is posted), then ``publish`` (``finish`` with
    ``video_state=PUBLISHED``, the only ``non_idempotent`` step: it is the call
    that makes the Reel visible, so it is terminal and a wait never follows
    it). Names are ``fb_reel_{action}_{page_tag}_{fp}``. Tokens live only in
    kwargs, never in step names, recorded progress, or logs.
    """
    fingerprint = _facebook_reel_fingerprint(media_id, video_url, page_id, description)
    tag = _facebook_page_tag(page_id)
    base = {"access_token": access_token, "page_id": page_id}
    start = f"{_FB_REEL_STEP_PREFIX}start_{tag}_{fingerprint}"
    upload = f"{_FB_REEL_STEP_PREFIX}upload_{tag}_{fingerprint}"
    return [
        {"name": start, "kwargs": {**base, "action": "start"}},
        {
            "name": upload,
            "kwargs": {**base, "action": "upload", "video_url": video_url},
            "refs_from": {"video_id": start},
        },
        {
            "name": f"{_FB_REEL_STEP_PREFIX}ready_{tag}_{fingerprint}",
            "kwargs": {**base, "action": "status"},
            "refs_from": {"video_id": start},
            "processing_wait": True,
        },
        {
            "name": f"{_FB_REEL_PUBLISH_PREFIX}{tag}_{fingerprint}",
            "kwargs": {**base, "action": "publish", "description": description},
            "refs_from": {"video_id": start},
            "non_idempotent": True,
        },
    ]


def prune_facebook_reel_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a Facebook Reel retry may safely resume from.

    See ``_prune_media_progress``: out-of-plan records are dropped and an
    unposted session older than 23 hours is opened again; a recorded Reel
    publish is never dropped.
    """
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_FB_REEL_PUBLISH_PREFIX,
        reuse_window=_FB_REEL_SESSION_REUSE_WINDOW,
    )


def _facebook_reel_permalink_resolver(access_token: str, campaign_id):
    """Permalink resolver for a Reel: ``permalink_url`` of the video, else the public Reel link.

    Reuses the existing thin read ``fetch_facebook_permalink`` (``GET
    /{id}?fields=permalink_url``, best effort). The Reels guide documents no
    permalink, so when the read gives nothing the leg keeps the public
    ``facebook.com/reel/{video_id}`` link (listed for live verification).
    """

    async def _resolve(video_id: str) -> Optional[str]:
        permalink = None
        try:
            permalink = await meta_integration.fetch_facebook_permalink(video_id, access_token)
        except Exception:
            logger.warning("Facebook Reel permalink read failed campaign=%s", campaign_id, exc_info=True)
        if permalink and permalink.startswith("/"):
            permalink = f"https://www.facebook.com{permalink}"
        return permalink or (_FB_REEL_URL_TEMPLATE.format(video_id=video_id) if video_id else None)

    return _resolve


def _facebook_reel_platform_reason(pe: PlatformError) -> str:
    """Plain reason for a Meta error on a Facebook Reel call."""
    if pe.status_code == 401:
        return _FB_REEL_EXPIRED
    if pe.status_code == 403:
        return _FB_REEL_REFUSED
    if pe.status_code == 429:
        return _FB_REEL_RATE_LIMITED
    return f"Facebook returned {pe.status_code}: {pe.message}"


async def _discard_dead_facebook_reel_session(db: AsyncSession, campaign) -> None:
    """Drop the recorded upload session Facebook reported dead (expired, failed, error).

    A retry with an unchanged selection then opens a new session instead of
    polling the dead ``video_id`` until the 23-hour window ends. A recorded
    publish is always kept. Best effort.
    """
    platform = Platform.facebook_page.value
    fmt = PostFormat.reel.value
    try:
        post = await get_campaign_post(db, campaign.id, platform, fmt)
        meta = (post.meta if isinstance(post, CampaignPost) else None) or {}
        progress = list(meta.get("publish_progress", []))
        kept = [
            record for record in progress
            if not str(record.get("step", "")).startswith(_FB_REEL_STEP_PREFIX)
            or str(record.get("step", "")).startswith(_FB_REEL_PUBLISH_PREFIX)
        ]
        if kept != progress:
            await set_publish_progress(db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=kept)
    except Exception:
        logger.warning("Could not drop a dead Facebook Reel session campaign=%s", campaign.id, exc_info=True)


async def _publish_facebook_reel(db: AsyncSession, campaign, creds: dict, reel_leg) -> str:
    """Publish an active Facebook Page Reel leg through the durable engine (Story 29.6).

    The 29.4 Reel shape: a published snapshot returns ``already_published``;
    lock first (FN-10) and stamp a Reel publish already recorded on THIS Page
    (any plan) instead of posting again; re-check the business rules on the
    LOCKED row (one video, description length); check the connection;
    resolve the ready video; prune stale or out-of-plan progress; run
    ``run_resumable_publish`` with ``build_facebook_reel_step_calls``. The
    video's fit to the Facebook Reel rules was checked at approval and in the
    publish gate, never here at fire time (AD-9).

    Returns ``"success"``, ``"already_published"``, ``"processing"`` (the job
    continues later), another engine token, or a plain failure reason after
    marking the leg ``failed``. Writes ``campaign_posts`` only (the Reel's
    video id, permalink, ``published``); never a ``PublishedPost``.
    """
    platform = Platform.facebook_page.value
    fmt = PostFormat.reel.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(reel_leg):
        return "already_published"

    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("Facebook Reel blocked campaign=%s: row changed", campaign.id)
        return _FB_REEL_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else reel_leg
    if _is_published(source):
        return "already_published"

    access_token = creds.get("page_access_token", "")
    page_id = creds.get("page_id")
    resolver = _facebook_reel_permalink_resolver(access_token, campaign.id)
    # Only a Reel recorded on THIS Page counts (a Page reconnect must not
    # block the post to the new Page); without a Page id, any recorded Reel.
    post_prefix = (
        f"{_FB_REEL_PUBLISH_PREFIX}{_facebook_page_tag(page_id)}_" if page_id else _FB_REEL_PUBLISH_PREFIX
    )
    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=post_prefix,
        require_ref=True, permalink_resolver=resolver,
    ):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(
        db, campaign, fmt, content, platform=platform, media_refs=media_refs
    )
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(
            db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason
        )
        return reason

    if not page_id or not access_token:
        logger.warning("Facebook Reel blocked campaign=%s: connection details missing", campaign.id)
        return await _fail(_FB_REEL_NO_CONNECTION)

    try:
        parsed = content_schemas.parse_content(PostFormat.reel, content)
        item, missing = await _resolve_selected_video(
            db, campaign, media_refs,
            missing_reason=_FB_REEL_VIDEO_MISSING,
            not_video_reason=_FB_REEL_NOT_VIDEO,
            not_ready_reason=_FB_REEL_NOT_READY,
            count_reason=_FB_REEL_COUNT,
        )
        if missing is not None:
            logger.warning("Facebook Reel blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)

        step_calls = build_facebook_reel_step_calls(
            access_token=access_token,
            page_id=page_id,
            media_id=str(item.id),
            video_url=item.url,
            description=parsed.caption or "",
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        progress = list((source.meta or {}).get("publish_progress", []))
        pruned = _records_to_resume(source.meta, plan_names, prune_facebook_reel_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.reel,
            content=content,
            step_calls=step_calls,
            media_refs=media_refs,
            permalink_resolver=resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except FacebookVideoProcessingError as pe:
        # Expired, failed, or errored session from the status wait: already plain.
        logger.error("Facebook Reel publish failed campaign=%s: %s", campaign.id, pe.message)
        if pe.session_dead:
            await _discard_dead_facebook_reel_session(db, campaign)
        return await _fail(pe.message)
    except FacebookVideoRefusedError as pe:
        # A refused video with a known Meta code: plain message, code logged for support.
        logger.error(
            "Facebook Reel refused campaign=%s graph_code=%s: %s", campaign.id, pe.graph_code, pe.message
        )
        return await _fail(pe.message)
    except (vp.ProcessingTimeoutError, vp.ProcessingFailedError) as pe:
        # Plain messages PersonPress words itself (a timed-out wait).
        logger.error("Facebook Reel publish failed campaign=%s: %s", campaign.id, pe.message)
        return await _fail(pe.message)
    except PlatformError as pe:
        reason = _facebook_reel_platform_reason(pe)
        logger.error(
            "Facebook Reel publish failed campaign=%s: status=%s %s",
            campaign.id, pe.status_code, str(pe.message)[:200],
        )
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.facebook_page.value, pe)
        return failed
    except httpx.TransportError as exc:
        # A start, upload or status call that never completed (a definite
        # failure for those steps; an unknown finish is handled by the engine).
        logger.error("Facebook Reel publish could not reach Meta campaign=%s: %s", campaign.id, type(exc).__name__)
        return await _fail(_FB_REEL_UNREACHABLE)
    except Exception as exc:
        logger.error(
            "Facebook Reel publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_FB_REEL_UNEXPECTED)


async def _active_leg_with_format(
    db: AsyncSession, campaign_id: UUID, platform: str, post_format: PostFormat
) -> Optional[CampaignPost]:
    """Return the platform's ONE active leg when its format is ``post_format``, else None.

    Stray-safe: ``pick_active_campaign_post`` (published row first, else the
    oldest) over the platform's real ``CampaignPost`` rows, so a stray media
    row next to an active feed, poll, or thread row never hijacks that publish.
    """
    rows: list[CampaignPost] = []
    for fmt in available_formats(platform):
        leg = await get_campaign_post(db, campaign_id, platform, fmt.value)
        if isinstance(leg, CampaignPost):
            rows.append(leg)
    active = pick_active_campaign_post(rows)
    if active is None:
        return None
    fmt_value = active.post_format.value if hasattr(active.post_format, "value") else active.post_format
    return active if fmt_value == post_format.value else None


async def _active_x_multi_image_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the X leg when its ONE active format is multi_image, else None (Story 28.4)."""
    return await _active_leg_with_format(db, campaign_id, Platform.x.value, PostFormat.multi_image)


# X Multi-image (Story 28.4). Uploaded media ids expire (the initialize and
# finalize responses carry ``expires_after_secs``); like Instagram containers,
# unposted uploads older than 23 hours are rebuilt rather than reused.
_X_MEDIA_REUSE_WINDOW = timedelta(hours=23)
_X_MULTI_IMAGE_STEP_PREFIX = "x_multi_image_"
_X_MULTI_IMAGE_POST_PREFIX = "x_multi_image_post_"

_X_MULTI_IMAGE_IMAGE_MISSING = "An image in this X Multi-image post is no longer available."
_X_MULTI_IMAGE_NOT_IMAGE = "An X Multi-image post can only include images."
_X_MULTI_IMAGE_UNEXPECTED = "X Multi-image publishing failed unexpectedly. Try publishing again."


def _x_multi_image_fingerprint(images: list[tuple[str, str, Optional[str]]], caption: str, account: str) -> str:
    """Short stable hash of the X account, ordered images, and caption.

    Per-image text is not part of it: X never receives it, so editing it must
    not discard recorded uploads.
    """
    hasher = hashlib.sha256()
    hasher.update(f"{account}\x1d".encode("utf-8"))
    for media_id, url, _text in images:
        hasher.update(f"{media_id}\x1f{url}\x1e".encode("utf-8"))
    hasher.update((caption or "").encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_x_multi_image_step_calls(
    *,
    access_token: str,
    account: str,
    images: list[tuple[str, str, Optional[str]]],
    caption: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for an X Multi-image post (Story 28.4).

    ``images`` is ``[(media_item_id, image_url, _), ...]`` in ``media_refs``
    order. One ``upload`` step per image, then ONE ``post`` step whose
    ``media_ids`` the engine injects from the upload refs in that order.
    ``account`` (the X handle) only feeds the fingerprint. Tokens live only in
    kwargs, never in step names or recorded progress.
    """
    fingerprint = _x_multi_image_fingerprint(images, caption, account)
    upload_names: list[str] = []
    step_calls: list[dict] = []
    for index, (_media_id, url, _text) in enumerate(images):
        name = f"{_X_MULTI_IMAGE_STEP_PREFIX}upload_{index}_{fingerprint}"
        upload_names.append(name)
        step_calls.append(
            {"name": name, "kwargs": {"action": "upload", "access_token": access_token, "image_url": url}}
        )
    step_calls.append(
        {
            "name": f"{_X_MULTI_IMAGE_POST_PREFIX}{fingerprint}",
            "kwargs": {"action": "post", "access_token": access_token, "text": caption},
            "refs_from": {"media_ids": upload_names},
            "non_idempotent": True,
        }
    )
    return step_calls


def prune_x_multi_image_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records an X Multi-image retry may safely resume from."""
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_X_MULTI_IMAGE_POST_PREFIX,
        reuse_window=_X_MEDIA_REUSE_WINDOW,
    )


async def _publish_x_multi_image(db: AsyncSession, campaign, creds: dict, multi_leg) -> str:
    """Publish an active X Multi-image leg through the resumable engine (Story 28.4).

    Re-validates the leg (1 to 4 images from ``X_MULTI_IMAGE_RANGE``, caption
    limit), resolves the ordered images from the media pool, prunes stale or
    out-of-plan progress, then runs ``run_resumable_publish`` with the plan
    from ``build_x_multi_image_step_calls``: N chunked uploads, then ONE post
    with the ordered ``media_ids``. The engine stamps the tweet id, permalink,
    and ``published`` on ``campaign_posts``; a retry never re-uploads a
    recorded image or posts twice. Per-image text is never sent to X.

    Returns ``"success"``; ``"already_published"`` for a published leg or a
    post recorded under an earlier plan (the leg is then stamped with that
    tweet); or a plain failure reason after marking the leg ``failed``. Writes
    no ``PublishedPost`` row. ``creds`` is already decrypted and refreshed.
    """
    platform = Platform.x.value
    fmt = PostFormat.multi_image.value
    content = multi_leg.content or {}
    media_refs = list(multi_leg.media_refs or [])

    leg_status = multi_leg.status.value if hasattr(multi_leg.status, "value") else multi_leg.status
    if leg_status == CampaignPostStatus.published.value:
        return "already_published"

    guard = await _reject_if_invalid(db, campaign, fmt, content, platform=platform, media_refs=media_refs)
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason)
        return reason

    try:
        access_token = creds["access_token"]
        handle = creds.get("handle")

        async def _permalink_resolver(tweet_id: str) -> Optional[str]:
            resolved_handle = handle
            if not resolved_handle:
                resolved_handle = await twitter_integration.get_user_handle(access_token)
            # "unknown" is get_user_handle's failure sentinel; never stamp it.
            if not resolved_handle or resolved_handle == "unknown":
                return None
            return f"https://x.com/{resolved_handle}/status/{tweet_id}"

        parsed = content_schemas.parse_content(PostFormat.multi_image, content)
        images, missing = await _resolve_media_images(
            db,
            campaign,
            media_refs,
            list(parsed.slides or []),
            missing_reason=_X_MULTI_IMAGE_IMAGE_MISSING,
            not_image_reason=_X_MULTI_IMAGE_NOT_IMAGE,
        )
        if missing is not None:
            logger.warning("X multi-image blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)

        # The account feeds the plan fingerprint, so a reconnected X account
        # never reuses media ids another account uploaded. Creds normally carry
        # the handle; otherwise look it up once ("unknown" is the failure value).
        account = handle
        if not account:
            looked_up = await twitter_integration.get_user_handle(access_token)
            account = looked_up if looked_up and looked_up != "unknown" else ""
            handle = account or None
        step_calls = build_x_multi_image_step_calls(
            access_token=access_token,
            account=account,
            images=images,
            caption=parsed.caption,
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        # Re-read the leg under a row lock so pruning works from the latest
        # recorded progress, not the snapshot the dispatcher loaded.
        fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
        source = fresh if isinstance(fresh, CampaignPost) else multi_leg
        fresh_status = source.status.value if hasattr(source.status, "value") else source.status
        if fresh_status == CampaignPostStatus.published.value:
            # Another run published it after the dispatcher's snapshot.
            return "already_published"
        progress = list((source.meta or {}).get("publish_progress", []))
        posted_elsewhere = [
            record for record in progress
            if str(record.get("step", "")).startswith(_X_MULTI_IMAGE_POST_PREFIX)
            and record.get("step") not in plan_names
            and record.get("ref")
        ]
        if posted_elsewhere:
            tweet_id = posted_elsewhere[-1].get("ref")
            logger.warning(
                "X multi-image already posted for an earlier plan campaign=%s tweet_id=%s",
                campaign.id, tweet_id,
            )
            await _stamp_published_from_earlier_plan(
                db, campaign, platform=platform, fmt=fmt, content=content,
                post_id=tweet_id, permalink_resolver=_permalink_resolver,
            )
            return "already_published"
        pruned = _records_to_resume(source.meta, plan_names, prune_x_multi_image_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.multi_image,
            content=content,
            step_calls=step_calls,
            permalink_resolver=_permalink_resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except XMultiImageError as xe:
        logger.error("X multi-image publish failed campaign=%s: %s", campaign.id, xe.message)
        return await _fail(xe.message)
    except PlatformError as pe:
        reason = f"{pe.platform} returned {pe.status_code}: {pe.message}"
        logger.error("X multi-image publish failed campaign=%s: %s", campaign.id, reason)
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.x.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "X multi-image publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_X_MULTI_IMAGE_UNEXPECTED)


async def _active_x_video_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the X leg when its ONE active format is video, else None (Story 29.8)."""
    return await _active_leg_with_format(db, campaign_id, Platform.x.value, PostFormat.video)


# X Video (Story 29.8), the first format on the PUSH recipe (Story 29.3):
# init, chunked upload, finalize, durable processing wait, post. X media ids
# expire (``expires_after_secs`` 86400 in the initialize and finalize answers),
# so an unposted upload older than 23 hours is rebuilt (the shared
# ``_X_MEDIA_REUSE_WINDOW``); a new media id restarts the chunk checkpoint from
# zero because push_upload keys it on the media id.
_X_VIDEO_STEP_PREFIX = "x_video_"
_X_VIDEO_POST_PREFIX = "x_video_post_"

_X_VIDEO_MISSING = "The video in this X Video post is no longer available. Choose a video again."
_X_VIDEO_NOT_VIDEO = "An X Video post needs a video. Choose one of the campaign's videos."
_X_VIDEO_NOT_READY = (
    "The video for this X Video post is not ready yet. Wait until the upload is checked, then publish."
)
_X_VIDEO_COUNT = "An X Video post needs exactly one video."
_X_VIDEO_NOT_STORED = (
    "The video for this X Video post is missing its stored file details. Upload it again, then publish."
)
_X_VIDEO_FORMAT_CHANGED = "This X post is no longer a Video post. Review it and publish again."
_X_VIDEO_NO_TOKEN = "The X connection is missing its access token. Reconnect X in Connections, then publish again."
_X_VIDEO_EXPIRED = "X connection expired. Reconnect X in Connections, then publish again."
_X_VIDEO_TOO_LONG = (
    "X did not allow a video this long on this account. Choose a video of at most "
    "20 minutes, then publish again."
)
_X_VIDEO_CONTAINER = "X Video posts take an MP4 or MOV file. Choose another video, then publish again."
_X_VIDEO_REFUSED = "X refused this video post. Check that your X account can post videos, then publish again."
_X_VIDEO_RATE_LIMITED = (
    "X is limiting uploads or posts for this account right now. Wait a while, then publish again."
)
_X_VIDEO_UNREACHABLE = "PersonPress could not reach X to publish this video. Try publishing again."
_X_VIDEO_UNEXPECTED = "X Video publishing failed unexpectedly. Try publishing again."


def _x_video_fingerprint(account: str, media_item_id: str, storage_path: str, byte_size: int) -> str:
    """Short stable hash of the X account and the one stored video (the upload steps).

    The post text is NOT part of it: editing the text after a failed post must
    not upload and process the whole video again. The post step adds the text
    to its own name (``_x_video_post_fingerprint``), so an edit never posts the
    old text from a recorded plan.
    """
    hasher = hashlib.sha256()
    hasher.update(f"video\x1d{account}\x1d{media_item_id}\x1f{storage_path}\x1f{byte_size}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def _x_video_post_fingerprint(upload_fingerprint: str, text: str, cover_media_id: Optional[str] = None) -> str:
    """The post step's own hash: the upload fingerprint plus the post text.

    The cover joins it only when set (Story 36-8a), so another cover never
    uploads the video again and a post without one keeps its hash.
    """
    hasher = hashlib.sha256()
    hasher.update(f"{upload_fingerprint}\x1e{text}".encode("utf-8"))
    if cover_media_id:
        hasher.update(f"\x1b{cover_media_id}".encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_x_video_step_calls(
    *,
    access_token: str,
    account: str,
    media_item_id: str,
    bucket: str,
    path: str,
    total_bytes: int,
    media_type: str,
    text: str,
    cover_media_id: Optional[str] = None,
    cover_url: Optional[str] = None,
    leave_cover_out: bool = False,
) -> list[dict]:
    """Build the ordered ``step_calls`` for an X Video post (Story 29.8, PUSH recipe).

    ``x_video_init_{fp}`` (ref = X media id), ``x_video_upload_{fp}``
    (``chunked_upload``, segments of ``X_VIDEO_SEGMENT_BYTES``),
    ``x_video_finalize_{fp}``, ``x_video_ready_{fp}`` (``processing_wait``;
    no call unless finalize returned ``processing_info``), then
    ``x_video_post_{fp}`` (``non_idempotent``, terminal). Tokens live only in
    kwargs, never in step names, recorded progress, checkpoints or logs.

    Story 36-8a: with a ``cover_media_id``, ``x_video_cover_{fp}`` uploads the
    image between ready and post and the post names it. ``leave_cover_out``
    builds the same post without it, under its own step name, on the same
    uploaded video.
    """
    from app.services.video_constraints import X_VIDEO_SEGMENT_BYTES

    fingerprint = _x_video_fingerprint(account, media_item_id, path, total_bytes)
    post_name = _x_video_post_fingerprint(fingerprint, text, cover_media_id)
    base = {"access_token": access_token}
    cover_steps, cover_refs = [], {}
    if cover_media_id and leave_cover_out:
        post_name = f"{NO_COVER_MARK}{post_name}"
    elif cover_media_id:
        cover = f"{X_VIDEO_COVER_PREFIX}{post_name}"
        cover_steps = [{"name": cover, "kwargs": {**base, "action": "cover", "cover_url": cover_url}}]
        cover_refs = {"preview_media_id": cover}
    init = f"{_X_VIDEO_STEP_PREFIX}init_{fingerprint}"
    finalize = f"{_X_VIDEO_STEP_PREFIX}finalize_{fingerprint}"
    return [
        {"name": init, "kwargs": {**base, "action": "init", "total_bytes": total_bytes, "media_type": media_type}},
        {
            "name": f"{_X_VIDEO_STEP_PREFIX}upload_{fingerprint}",
            "kwargs": {
                **base, "action": "upload", "bucket": bucket, "path": path,
                "total_bytes": total_bytes, "chunk_size": X_VIDEO_SEGMENT_BYTES,
            },
            "refs_from": {"media_id": init},
            "chunked_upload": True,
        },
        {"name": finalize, "kwargs": {**base, "action": "finalize"}, "refs_from": {"media_id": init}},
        {
            "name": f"{_X_VIDEO_STEP_PREFIX}ready_{fingerprint}",
            "kwargs": {**base, "action": "status"},
            "refs_from": {"media_id": init, "finalized": finalize},
            "processing_wait": True,
        },
        *cover_steps,
        {
            "name": f"{_X_VIDEO_POST_PREFIX}{post_name}",
            "kwargs": {**base, "action": "post", "text": text},
            "refs_from": {"media_id": init, **cover_refs},
            "non_idempotent": True,
        },
    ]


def prune_x_video_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records an X Video retry may safely resume from.

    See ``_prune_media_progress``: out-of-plan records are dropped and an
    unposted upload older than 23 hours is started again (X media ids expire
    after 24 hours); a recorded post is never dropped.
    """
    return _prune_media_progress(
        progress, plan_names, now, terminal_prefix=_X_VIDEO_POST_PREFIX, reuse_window=_X_MEDIA_REUSE_WINDOW,
    )


async def _discard_x_video_upload(db: AsyncSession, campaign) -> None:
    """Drop the recorded X upload (init to ready) so a retry uploads again.

    Used when X reports the media failed processing or no longer exists. A
    recorded post is always kept. Best effort.
    """
    platform = Platform.x.value
    fmt = PostFormat.video.value
    try:
        post = await get_campaign_post(db, campaign.id, platform, fmt)
        meta = (post.meta if isinstance(post, CampaignPost) else None) or {}
        progress = list(meta.get("publish_progress", []))
        kept = [
            record for record in progress
            if not str(record.get("step", "")).startswith(_X_VIDEO_STEP_PREFIX)
            or str(record.get("step", "")).startswith(_X_VIDEO_POST_PREFIX)
        ]
        if kept != progress:
            await set_publish_progress(db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=kept)
    except Exception:
        logger.warning("Could not drop a dead X video upload campaign=%s", campaign.id, exc_info=True)


def _x_media_gone(pe: PlatformError) -> bool:
    """True when X answered that the uploaded media no longer exists.

    A 404 from a media call, or a 400 whose text says the media expired. Any
    other refusal ("invalid media type" and the like) keeps the upload.
    """
    text = str(pe.message or "").lower()
    if pe.status_code == 404:
        return True
    return pe.status_code == 400 and "media" in text and "expired" in text


def _x_video_platform_reason(pe: PlatformError) -> str:
    """Plain reason for an X error on an X Video call."""
    text = str(pe.message or "").lower()
    if pe.status_code == 401:
        return _X_VIDEO_EXPIRED
    if pe.status_code == 403:
        if "longer than" in text or "too long" in text:
            return _X_VIDEO_TOO_LONG
        if "scope" in text or "permission" in text:
            return twitter_integration.X_MEDIA_SCOPE_MESSAGE
        return _X_VIDEO_REFUSED
    if pe.status_code == 429:
        return _X_VIDEO_RATE_LIMITED
    if _x_media_gone(pe):
        return X_VIDEO_MEDIA_EXPIRED
    return f"X returned {pe.status_code}: {pe.message}"


async def _publish_x_video(db: AsyncSession, campaign, creds: dict, video_leg) -> str:
    """Publish an active X Video leg through the durable engine (Story 29.8).

    The 29.4 shape: a published snapshot returns ``already_published``; lock
    first (FN-10) and stamp a post already recorded under any plan instead of
    posting again; re-check the business rules on the LOCKED row (one video,
    post text within ``HARD_LIMITS["x"]``); resolve the ready video and its
    stored file; prune stale or out-of-plan progress; run
    ``run_resumable_publish`` with ``build_x_video_step_calls``. The video's
    fit to the X rules was checked at approval and in the publish gate, never
    here at fire time (AD-9). Token refresh happens in the dispatcher.

    Returns ``"success"``, ``"already_published"``, ``"processing"`` (the
    upload or the processing wait continues later), another engine token, or
    a plain failure reason after marking the leg ``failed``. Writes
    ``campaign_posts`` only (tweet id, permalink, ``published``).
    """
    from app.services.video_constraints import X_VIDEO_MEDIA_TYPES

    platform = Platform.x.value
    fmt = PostFormat.video.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(video_leg):
        return "already_published"

    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("X video blocked campaign=%s: row changed", campaign.id)
        return _X_VIDEO_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else video_leg
    if _is_published(source):
        return "already_published"

    access_token = creds.get("access_token") or ""
    handle = creds.get("handle")
    if handle == "unknown":
        handle = None

    async def _permalink_resolver(tweet_id: str) -> Optional[str]:
        resolved = handle
        if not resolved and access_token:
            try:
                resolved = await twitter_integration.get_user_handle(access_token)
            except (PlatformError, httpx.HTTPError):
                resolved = None
        if not resolved or resolved == "unknown":
            return None
        return f"https://x.com/{resolved}/status/{tweet_id}"

    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_X_VIDEO_POST_PREFIX,
        require_ref=True, permalink_resolver=_permalink_resolver,
    ):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(db, campaign, fmt, content, platform=platform, media_refs=media_refs)
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason)
        return reason

    if not access_token:
        return await _fail(_X_VIDEO_NO_TOKEN)

    try:
        parsed = content_schemas.parse_content(PostFormat.video, content)
        item, missing = await _resolve_selected_video(
            db, campaign, media_refs,
            missing_reason=_X_VIDEO_MISSING,
            not_video_reason=_X_VIDEO_NOT_VIDEO,
            not_ready_reason=_X_VIDEO_NOT_READY,
            count_reason=_X_VIDEO_COUNT,
        )
        if missing is not None:
            logger.warning("X video blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)
        meta = item.meta if isinstance(item.meta, dict) else {}
        bucket = meta.get("storage_bucket")
        path = meta.get("storage_path")
        byte_size = meta.get("byte_size")
        media_type = X_VIDEO_MEDIA_TYPES.get(str(meta.get("container") or "").lower())
        if not bucket or not path or not isinstance(byte_size, int) or byte_size <= 0:
            logger.warning("X video blocked campaign=%s: stored file details missing", campaign.id)
            return await _fail(_X_VIDEO_NOT_STORED)
        if media_type is None:
            logger.warning("X video blocked campaign=%s: container not accepted", campaign.id)
            return await _fail(_X_VIDEO_CONTAINER)

        # The account feeds the fingerprint, so a reconnected X account never
        # reuses a media id another account uploaded.
        account = handle
        if not account:
            # Best effort: the handle only feeds the fingerprint and permalink.
            try:
                looked_up = await twitter_integration.get_user_handle(access_token)
            except (PlatformError, httpx.HTTPError):
                looked_up = ""
            account = looked_up if looked_up and looked_up != "unknown" else ""
            handle = account or None
        video = {
            "access_token": access_token,
            "account": account,
            "media_item_id": str(item.id),
            "bucket": bucket,
            "path": path,
            "total_bytes": byte_size,
            "media_type": media_type,
            "text": parsed.caption or "",
        }
        without_cover = None
        if parsed.cover_media_id:
            # Story 36-8a: a missing cover image is an empty URL, which the
            # cover step answers with "no cover".
            video["cover_media_id"] = parsed.cover_media_id
            video["cover_url"] = await _resolve_cover(db, campaign, parsed.cover_media_id)
            without_cover = build_x_video_step_calls(**video, leave_cover_out=True)
        step_calls, pruned = _plan_to_run(
            source.meta, build_x_video_step_calls(**video), without_cover,
            lambda records, names: without_failed_cover(prune_x_video_progress(records, names, utcnow())),
        )
        if pruned != list((source.meta or {}).get("publish_progress", [])):
            await set_publish_progress(db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned)

        async def _run(calls: list[dict]) -> None:
            await run_resumable_publish(
                db,
                campaign_id=campaign.id,
                client_id=campaign.client_id,
                platform=platform,
                post_format=PostFormat.video,
                content=content,
                step_calls=calls,
                media_refs=media_refs,
                permalink_resolver=_permalink_resolver,
            )

        try:
            await _run(step_calls)
        except twitter_integration.XPreviewRefusedError as pe:
            # A definite refusal of the cover: nothing was posted. The same
            # post goes out once more without it, on the same uploaded video.
            logger.warning("X refused the video cover campaign=%s: status=%s", campaign.id, pe.status_code)
            now, stopped = await _leg_before_second_build(
                db, campaign, platform=platform, fmt=fmt, content=content, media_refs=media_refs, fail=_fail
            )
            if stopped is not None:
                return stopped
            if now.get("publish_attempt"):
                raise
            # A later run uploads the cover again instead of using the refused one.
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, commit=False,
                progress=[
                    record for record in now.get("publish_progress") or []
                    if not str(record.get("step", "")).startswith(X_VIDEO_COVER_PREFIX)
                ],
            )
            await _run(without_cover)
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except twitter_integration.XMediaScopeError as pe:
        # 403 on a media upload call: the connection lacks media.write.
        logger.error("X video upload refused (scope) campaign=%s: status=%s", campaign.id, pe.status_code)
        return await _fail(pe.message)
    except XVideoProcessingError as pe:
        logger.error("X video publish failed campaign=%s: %s", campaign.id, pe.message)
        if pe.media_dead:
            await _discard_x_video_upload(db, campaign)
        return await _fail(pe.message)
    except (vp.ProcessingTimeoutError, vp.ProcessingFailedError, vp.VideoUploadError) as pe:
        logger.error("X video publish failed campaign=%s: %s", campaign.id, pe.message)
        return await _fail(pe.message)
    except PlatformError as pe:
        reason = _x_video_platform_reason(pe)
        logger.error(
            "X video publish failed campaign=%s: status=%s %s", campaign.id, pe.status_code, type(pe).__name__,
        )
        if _x_media_gone(pe):
            await _discard_x_video_upload(db, campaign)
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.x.value, pe)
        return failed
    except httpx.TransportError as exc:
        # An init, append, finalize or status call that never completed: the
        # chunk checkpoint is kept, so a retry resumes from the last confirmed
        # segment (an unknown post outcome is handled by the engine).
        logger.error("X video publish could not reach X campaign=%s: %s", campaign.id, type(exc).__name__)
        return await _fail(_X_VIDEO_UNREACHABLE)
    except Exception as exc:
        logger.error("X video publish failed campaign=%s: %s", campaign.id, str(exc)[:200], exc_info=True)
        return await _fail(_X_VIDEO_UNEXPECTED)


# LinkedIn Multi-image (Story 28.5). Uploaded images that no post uses yet are
# rebuilt after 23 hours rather than reused, like X media ids and Instagram
# containers (LinkedIn's retention for unused uploads is not documented).
_LINKEDIN_IMAGE_REUSE_WINDOW = timedelta(hours=23)
_LI_MULTI_IMAGE_STEP_PREFIX = "li_multi_image_"
_LI_MULTI_IMAGE_POST_PREFIX = "li_multi_image_post_"

_LI_MULTI_IMAGE_IMAGE_MISSING = "An image in this LinkedIn Multi-image post is no longer available."
_LI_MULTI_IMAGE_NOT_IMAGE = "A LinkedIn Multi-image post can only include images."
_LI_MULTI_IMAGE_UNEXPECTED = "LinkedIn Multi-image publishing failed unexpectedly. Try publishing again."
# Shared LinkedIn author and error handling (lifted from Story 28.5 into shared
# helpers by Story 28.8; reused by Multi-image, Poll, and later Document).
# LinkedIn refuses an organization post (403) when the app or the member lacks
# the right to post for that page, for example without Community Management
# approval. The fallback is the personal profile, chosen in Connections.
LINKEDIN_ORG_FORBIDDEN = (
    "LinkedIn did not allow posting to this organization page. The page may need "
    "LinkedIn Community Management approval, or your account may not be a page admin. "
    "To publish on your personal profile instead, choose your profile as the LinkedIn "
    "destination in Connections, then publish again."
)
LINKEDIN_ORG_MISSING = (
    "This LinkedIn connection is set to post to an organization page, but no page is "
    "selected. Choose a page or your personal profile as the LinkedIn destination in "
    "Connections, then publish again."
)
LINKEDIN_EXPIRED = (
    "Your LinkedIn connection has expired. Reconnect your LinkedIn account in "
    "Connections, then publish again."
)
# Story 28.5 names, kept so existing callers and tests read the same copy.
_LI_MULTI_IMAGE_ORG_FORBIDDEN = LINKEDIN_ORG_FORBIDDEN
_LI_MULTI_IMAGE_ORG_MISSING = LINKEDIN_ORG_MISSING
_LI_MULTI_IMAGE_EXPIRED = LINKEDIN_EXPIRED


@dataclass(frozen=True)
class LinkedInAuthor:
    """The resolved author of a LinkedIn post (Story 28.8 shared helper).

    ``urn`` is the full author URN; ``person_id`` is the member id ("" for an
    organization); ``org_id`` is the organization id (None for a member).
    """

    urn: str
    person_id: str
    org_id: Optional[str]

    @property
    def is_org(self) -> bool:
        return self.org_id is not None


def linkedin_publish_target(creds: dict) -> tuple[bool, Optional[str]]:
    """Return ``(is_org, org_id)`` from LinkedIn credentials without any call.

    ``is_org`` is True when the connection targets an organization page;
    ``org_id`` is then that page id, or None when none is selected (callers
    fail plainly with ``LINKEDIN_ORG_MISSING``, never posting to the profile).
    """
    is_org = creds.get("target", "personal") == "organization"
    org_id = creds.get("org_id") if is_org else None
    return is_org, (str(org_id) if org_id else None)


async def resolve_linkedin_author(access_token: str, creds: dict) -> LinkedInAuthor:
    """Resolve the post author from LinkedIn credentials (Story 28.8 shared helper).

    An organization target posts as ``urn:li:organization:{org_id}`` with no
    member lookup. An organization target without ``org_id`` raises
    ``LinkedInPublishError(LINKEDIN_ORG_MISSING)`` and never falls back to the
    profile. Otherwise the member id comes from one ``/v2/me`` lookup and the
    author is ``urn:li:person:{id}``.
    """
    is_org, org_id = linkedin_publish_target(creds)
    if is_org:
        if not org_id:
            raise LinkedInPublishError(LINKEDIN_ORG_MISSING)
        return LinkedInAuthor(f"urn:li:organization:{org_id}", "", org_id)
    async with httpx.AsyncClient(timeout=15.0) as li_client:
        person_id = await linkedin_integration._get_linkedin_author_urn(access_token, li_client)
    return LinkedInAuthor(f"urn:li:person:{person_id}", person_id, None)


def linkedin_failure_reason(pe: PlatformError, *, is_org: bool) -> str:
    """Plain failure reason for a LinkedIn ``PlatformError`` (Story 28.8 shared helper).

    A ``LinkedInPublishError`` shows its message as is; a 403 on an
    organization post shows the Community Management or page admin message
    with the profile fallback; a 401 shows the reconnect message; anything else
    reads "LinkedIn returned N: ...".
    """
    if isinstance(pe, LinkedInPublishError):
        return pe.message
    if pe.status_code == 403 and is_org:
        return LINKEDIN_ORG_FORBIDDEN
    if pe.status_code == 401:
        return LINKEDIN_EXPIRED
    return f"{pe.platform} returned {pe.status_code}: {pe.message}"


def linkedin_permalink(urn: str) -> Optional[str]:
    """The LinkedIn feed URL for a post URN (share or ugcPost), or None when empty."""
    if not urn:
        return None
    return f"https://www.linkedin.com/feed/update/{urn}"


def _linkedin_upload_fingerprint(images: list[tuple[str, str, Optional[str]]], author: str) -> str:
    """Hash of the author and the ordered images (ids and URLs), not their alt text.

    Uploads depend only on the author (the image owner) and the image files,
    so editing alt text or the caption never discards recorded uploads.
    """
    hasher = hashlib.sha256()
    hasher.update(f"{author}\x1d".encode("utf-8"))
    for media_id, url, _alt in images:
        hasher.update(f"{media_id}\x1f{url}\x1e".encode("utf-8"))
    return hasher.hexdigest()[:12]


def _linkedin_post_fingerprint(images: list[tuple[str, str, Optional[str]]], caption: str, author: str) -> str:
    """Hash of the author, ordered images, their alt text, and the caption."""
    hasher = hashlib.sha256()
    hasher.update(f"{author}\x1d".encode("utf-8"))
    for media_id, url, alt in images:
        hasher.update(f"{media_id}\x1f{url}\x1f{alt or ''}\x1e".encode("utf-8"))
    hasher.update((caption or "").encode("utf-8"))
    return hasher.hexdigest()[:12]


def build_linkedin_multi_image_step_calls(
    *,
    access_token: str,
    author: str,
    person_id: str,
    org_id: Optional[str],
    images: list[tuple[str, str, Optional[str]]],
    caption: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for a LinkedIn Multi-image post (Story 28.5).

    ``images`` is ``[(media_item_id, image_url, alt_text), ...]`` in
    ``media_refs`` order. One ``upload`` step per image, then ONE ``post``
    step whose ``image_urns`` the engine injects from the upload refs in that
    order; ``alt_texts`` travels with the post in the same order. ``author``
    is the full author URN and feeds both fingerprints, so a reconnected
    account or a switch between profile and page never reuses old uploads.
    Tokens live only in kwargs, never in step names or recorded progress.
    """
    upload_fp = _linkedin_upload_fingerprint(images, author)
    post_fp = _linkedin_post_fingerprint(images, caption, author)
    base = {"access_token": access_token, "person_id": person_id, "org_id": org_id}
    upload_names: list[str] = []
    step_calls: list[dict] = []
    for index, (_media_id, url, _alt) in enumerate(images):
        name = f"{_LI_MULTI_IMAGE_STEP_PREFIX}upload_{index}_{upload_fp}"
        upload_names.append(name)
        step_calls.append(
            {
                "name": name,
                "kwargs": {**base, "action": "upload", "image_url": url, "image_number": index + 1},
            }
        )
    step_calls.append(
        {
            "name": f"{_LI_MULTI_IMAGE_POST_PREFIX}{post_fp}",
            "kwargs": {
                **base,
                "action": "post",
                "author": author,
                "text": caption,
                "alt_texts": [alt for _id, _url, alt in images],
            },
            "refs_from": {"image_urns": upload_names},
            "non_idempotent": True,
        }
    )
    return step_calls


def prune_linkedin_multi_image_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a LinkedIn Multi-image retry may safely resume from."""
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_LI_MULTI_IMAGE_POST_PREFIX,
        reuse_window=_LINKEDIN_IMAGE_REUSE_WINDOW,
    )


async def _active_linkedin_multi_image_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the LinkedIn leg when its ONE active format is multi_image, else None (Story 28.5)."""
    return await _active_leg_with_format(db, campaign_id, Platform.linkedin.value, PostFormat.multi_image)


async def _publish_linkedin_multi_image(db: AsyncSession, campaign, creds: dict, multi_leg) -> str:
    """Publish an active LinkedIn Multi-image leg through the resumable engine (Story 28.5).

    Re-validates the leg (2 to 20 images from ``LINKEDIN_MULTI_IMAGE_RANGE``,
    caption and alt text limits), resolves the ordered images from the media
    pool, refuses a WEBP or other unsupported file by URL before any LinkedIn
    call, resolves the author (the organization page when the connection
    targets one, else the member), prunes stale or out-of-plan progress, then
    runs ``run_resumable_publish`` with the plan from
    ``build_linkedin_multi_image_step_calls``: N image uploads, then ONE
    MultiImage post. The engine stamps the post URN, permalink, and
    ``published`` on ``campaign_posts``; a retry never re-uploads a recorded
    image or posts twice. ``content.slides[i].caption`` is image i's altText.

    Returns ``"success"``; ``"already_published"`` for a published leg or a
    post recorded under an earlier plan; or a plain failure reason after
    marking the leg ``failed``. Writes no ``PublishedPost`` row. Tokens are
    never logged or recorded.
    """
    platform = Platform.linkedin.value
    fmt = PostFormat.multi_image.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(multi_leg):
        return "already_published"

    async def _permalink_resolver(urn: str) -> Optional[str]:
        return linkedin_permalink(urn)

    # FN-10: lock first, stamp a recorded post (LinkedIn answered 201, even
    # with an empty URN), then validate the LOCKED row and resolve the author.
    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    source = fresh if isinstance(fresh, CampaignPost) else multi_leg
    if _is_published(source):
        return "already_published"
    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_LI_MULTI_IMAGE_POST_PREFIX,
        require_ref=False, permalink_resolver=_permalink_resolver,
    ):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(db, campaign, fmt, content, platform=platform, media_refs=media_refs)
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason)
        return reason

    is_org, org_id = linkedin_publish_target(creds)
    if is_org and not org_id:
        # Never fall back to the member profile silently: the user chose a page.
        logger.warning("LinkedIn multi-image blocked campaign=%s: organization target without org_id", campaign.id)
        return await _fail(LINKEDIN_ORG_MISSING)

    try:
        access_token = creds["access_token"]
        parsed = content_schemas.parse_content(PostFormat.multi_image, content)
        images, missing = await _resolve_media_images(
            db,
            campaign,
            media_refs,
            list(parsed.slides or []),
            missing_reason=_LI_MULTI_IMAGE_IMAGE_MISSING,
            not_image_reason=_LI_MULTI_IMAGE_NOT_IMAGE,
        )
        if missing is not None:
            logger.warning("LinkedIn multi-image blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)
        unsupported = linkedin_image_format_violations([url for _id, url, _alt in images])
        if unsupported:
            logger.warning("LinkedIn multi-image blocked campaign=%s: unsupported image format", campaign.id)
            return await _fail(" ".join(unsupported))

        progress = list((source.meta or {}).get("publish_progress", []))

        resolved = await resolve_linkedin_author(access_token, creds)
        author = resolved.urn

        step_calls = build_linkedin_multi_image_step_calls(
            access_token=access_token,
            author=author,
            person_id=resolved.person_id,
            org_id=resolved.org_id,
            images=images,
            caption=parsed.caption,
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        pruned = _records_to_resume(source.meta, plan_names, prune_linkedin_multi_image_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.multi_image,
            content=content,
            step_calls=step_calls,
            permalink_resolver=_permalink_resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except PlatformError as pe:
        # LinkedInMultiImageError messages are already plain; a 403 on a page,
        # a 401, and other statuses map through the shared helper.
        reason = linkedin_failure_reason(pe, is_org=is_org)
        logger.error(
            "LinkedIn multi-image publish failed campaign=%s: status=%s %s",
            campaign.id, pe.status_code, str(pe.message)[:200],
        )
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.linkedin.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "LinkedIn multi-image publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_LI_MULTI_IMAGE_UNEXPECTED)


_LI_POLL_POST_PREFIX = "li_poll_post_"
_LI_POLL_UNEXPECTED = "LinkedIn Poll publishing failed unexpectedly. Try publishing again."
_LI_POLL_FORMAT_CHANGED = "This LinkedIn post is no longer a Poll. Review it and publish again."
# Built from the limits so the wording never drifts from the accepted set. A
# user redrafts a poll by switching the LinkedIn format to Post and back to Poll.
_LI_POLL_DURATION_UNSUPPORTED = (
    "A LinkedIn poll must run for "
    + ", ".join(LINKEDIN_POLL_DURATION_LABELS[m] for m in sorted(LINKEDIN_POLL_DURATION_LABELS)[:-1])
    + f", or {LINKEDIN_POLL_DURATION_LABELS[max(LINKEDIN_POLL_DURATION_LABELS)]}. "
    "Switch the LinkedIn format to Post and back to Poll to draft it again."
)


async def _active_linkedin_poll_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the LinkedIn leg when its ONE active format is poll, else None (Story 28.8)."""
    return await _active_leg_with_format(db, campaign_id, Platform.linkedin.value, PostFormat.poll)


def _linkedin_poll_fingerprint(author: str, question: str, options: list[str], duration: str) -> str:
    """Hash of the author and the whole poll, so an edited poll or new author is a new plan."""
    payload = json.dumps([author, question, duration, list(options)], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def build_linkedin_poll_step_calls(
    *, access_token: str, author: str, question: str, options: list[str], duration: str
) -> list[dict]:
    """Build the ONE-step plan for a LinkedIn Poll (Story 28.8).

    The step name carries a fingerprint of the author and the poll, so a
    reconnect, a switch between profile and page, or an edited poll never
    resumes onto an earlier post record. The question doubles as the post
    commentary (PollContent has no separate intro text). Tokens live only in
    kwargs, never in step names or recorded progress.
    """
    fp = _linkedin_poll_fingerprint(author, question, options, duration)
    return [
        {
            "name": f"{_LI_POLL_POST_PREFIX}{fp}",
            "kwargs": {
                "access_token": access_token,
                "author": author,
                "question": question,
                "options": list(options),
                "duration": duration,
                "commentary": question,
            },
            "non_idempotent": True,
        }
    ]


async def _publish_linkedin_poll(db: AsyncSession, campaign, creds: dict, poll_leg) -> str:
    """Publish an active LinkedIn Poll leg through the resumable engine (Story 28.8).

    Lock-first shape (28.6/28.7): returns ``already_published`` for a published
    snapshot, takes the row lock, then validates and publishes the LOCKED row
    against LinkedIn's poll rules (``LINKEDIN_POLL_LIMITS``). The author comes
    from ``resolve_linkedin_author`` (organization page or member; an
    organization target without a page fails plainly). A post recorded for an
    earlier plan is stamped, never posted again. The engine stamps the post
    URN, the feed permalink, and ``published`` on ``campaign_posts``.

    Returns ``"success"``, ``"already_published"``, or a plain failure reason
    after marking the leg ``failed``. Writes no ``PublishedPost`` row. Tokens
    are never logged or recorded.
    """
    platform = Platform.linkedin.value
    fmt = PostFormat.poll.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(poll_leg):
        return "already_published"

    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("LinkedIn poll blocked campaign=%s: row changed", campaign.id)
        return _LI_POLL_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else poll_leg
    if _is_published(source):
        return "already_published"

    async def _permalink_resolver(urn: str) -> Optional[str]:
        return linkedin_permalink(urn)

    # FN-10: a recorded post step means LinkedIn answered 201 (even with an
    # empty URN). A poll is posted once per leg: checked BEFORE validation and
    # any LinkedIn call (the author lookup included), so a later edit or an
    # expired token after a recorded 201 still stamps the leg published.
    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_LI_POLL_POST_PREFIX,
        require_ref=False, permalink_resolver=_permalink_resolver,
    ):
        return "already_published"
    content = source.content or {}

    guard = await _reject_if_invalid(db, campaign, fmt, content, platform=platform)
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason)
        return reason

    is_org, org_id = linkedin_publish_target(creds)
    if is_org and not org_id:
        logger.warning("LinkedIn poll blocked campaign=%s: organization target without org_id", campaign.id)
        return await _fail(LINKEDIN_ORG_MISSING)

    try:
        try:
            parsed = content_schemas.parse_content(PostFormat.poll, content)
        except Exception:
            # FN-9: an undrafted or unreadable poll is a plain reason, not "unexpected".
            logger.warning("LinkedIn poll blocked campaign=%s: poll not drafted", campaign.id)
            return await _fail(not_drafted_message(platform, fmt))
        duration = linkedin_poll_duration_enum(parsed.duration_minutes)
        if duration is None:
            # Validation already blocks this; never send a duration LinkedIn refuses.
            return await _fail(_LI_POLL_DURATION_UNSUPPORTED)
        access_token = creds["access_token"]
        author = await resolve_linkedin_author(access_token, creds)
        step_calls = build_linkedin_poll_step_calls(
            access_token=access_token,
            author=author.urn,
            question=parsed.question,
            options=list(parsed.options),
            duration=duration,
        )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.poll,
            content=content,
            step_calls=step_calls,
            permalink_resolver=_permalink_resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except PlatformError as pe:
        reason = linkedin_failure_reason(pe, is_org=is_org)
        logger.error(
            "LinkedIn poll publish failed campaign=%s: status=%s %s",
            campaign.id, pe.status_code, str(pe.message)[:200],
        )
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.linkedin.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "LinkedIn poll publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_LI_POLL_UNEXPECTED)


# LinkedIn Document (Story 28.10). An uploaded document that no post uses yet is
# rebuilt after 23 hours, like Multi-image uploads (LinkedIn documents no
# retention for unused uploads).
_LI_DOCUMENT_STEP_PREFIX = "li_document_"
_LI_DOCUMENT_UPLOAD_PREFIX = "li_document_upload_"
_LI_DOCUMENT_READY_PREFIX = "li_document_ready_"
_LI_DOCUMENT_POST_PREFIX = DOCUMENT_POST_STEP_PREFIX  # "li_document_post_", shared with the gate
_LI_DOCUMENT_UNEXPECTED = "LinkedIn Document publishing failed unexpectedly. Try publishing again."
_LI_DOCUMENT_FORMAT_CHANGED = "This LinkedIn post is no longer a Document. Review it and publish again."


async def _active_linkedin_document_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the LinkedIn leg when its ONE active format is document, else None (Story 28.10)."""
    return await _active_leg_with_format(db, campaign_id, Platform.linkedin.value, PostFormat.document)


def _linkedin_document_upload_fingerprint(author: str, sha256: str) -> str:
    """Hash of the owner and the PDF bytes' sha256: an upload depends on nothing else."""
    payload = json.dumps([author, sha256], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _linkedin_document_post_fingerprint(author: str, sha256: str, title: str, text: str) -> str:
    """Hash of the author, the PDF sha256, the document title, and the commentary."""
    payload = json.dumps([author, sha256, title, text], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def build_linkedin_document_step_calls(
    *,
    access_token: str,
    author: str,
    storage_path: Optional[str],
    pdf_url: Optional[str],
    sha256: str,
    title: str,
    commentary: str,
) -> list[dict]:
    """Build the ordered ``step_calls`` for a LinkedIn Document post (Story 28.10).

    ``li_document_upload_{fp}`` (read the PDF, initializeUpload plus PUT, owned
    by ``author``), ``li_document_ready_{fp}`` (bounded wait until AVAILABLE),
    then ``li_document_post_{post_fp}`` (``content.media {title, id}``). The
    readiness and post steps take the document URN from the upload with
    ``refs_from``. The upload fingerprint hashes the author and the PDF sha256;
    the post fingerprint adds the title and commentary, so a re-rendered PDF,
    an edited text, a reconnect, or a switch between profile and page is a new
    plan. Tokens live only in kwargs, never in step names or recorded progress.
    """
    upload_fp = _linkedin_document_upload_fingerprint(author, sha256)
    post_fp = _linkedin_document_post_fingerprint(author, sha256, title, commentary)
    upload_name = f"{_LI_DOCUMENT_UPLOAD_PREFIX}{upload_fp}"
    return [
        {
            "name": upload_name,
            "kwargs": {
                "action": "upload",
                "access_token": access_token,
                "owner": author,
                "storage_path": storage_path,
                "pdf_url": pdf_url,
                "sha256": sha256,
            },
        },
        {
            "name": f"{_LI_DOCUMENT_READY_PREFIX}{upload_fp}",
            "kwargs": {"action": "await_ready", "access_token": access_token},
            "refs_from": {"document_urn": upload_name},
        },
        {
            "name": f"{_LI_DOCUMENT_POST_PREFIX}{post_fp}",
            "kwargs": {
                "action": "post",
                "access_token": access_token,
                "author": author,
                "title": title,
                "commentary": commentary,
            },
            "refs_from": {"document_urn": upload_name},
            "non_idempotent": True,
        },
    ]


def prune_linkedin_document_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a LinkedIn Document retry may safely resume from."""
    return _prune_media_progress(
        progress,
        plan_names,
        now,
        terminal_prefix=_LI_DOCUMENT_POST_PREFIX,
        reuse_window=_LINKEDIN_IMAGE_REUSE_WINDOW,
    )


async def _discard_linkedin_document_upload(db: AsyncSession, campaign_id: UUID) -> None:
    """Drop recorded upload and readiness steps so a retry uploads the PDF again.

    Used when LinkedIn failed to process the document or the stored PDF no
    longer matches the plan: that upload can never be posted. A recorded post
    is never dropped. Best effort: a failure here only costs a re-check.
    """
    try:
        leg = await get_campaign_post(db, campaign_id, Platform.linkedin.value, PostFormat.document.value)
        if not isinstance(leg, CampaignPost):
            return
        progress = list((leg.meta or {}).get("publish_progress", []))
        kept = [
            record for record in progress
            if not str(record.get("step", "")).startswith((_LI_DOCUMENT_UPLOAD_PREFIX, _LI_DOCUMENT_READY_PREFIX))
        ]
        if kept != progress:
            dropped = [record.get("ref") for record in progress if record not in kept]
            logger.warning(
                "LinkedIn document: discarding unusable upload campaign=%s refs=%s", campaign_id, dropped
            )
            await set_publish_progress(
                db, campaign_id=campaign_id, platform=Platform.linkedin.value,
                post_format=PostFormat.document.value, progress=kept,
            )
    except Exception:
        logger.warning("LinkedIn document: could not discard the recorded upload campaign=%s", campaign_id, exc_info=True)


async def _resolve_linkedin_document_pdf(db: AsyncSession, campaign, leg) -> Optional[dict]:
    """Return ``{storage_path, url, sha256}`` for the leg's rendered PDF, or None.

    The PDF is the ``media_items`` row (``media_type="document"``) named by
    ``media_refs[0]`` (``document_publish_blocker`` has already checked it is
    the rendered one). Its ``meta.sha256`` (else the render state's) pins the
    exact bytes the upload must send.
    """
    try:
        item_id = UUID(str((leg.media_refs or [None])[0]))
    except (TypeError, ValueError):
        return None
    items = await get_media_items_by_ids(db, campaign.id, [item_id])
    item = items[0] if items else None
    if item is None or (item.media_type or "") != DOCUMENT_MEDIA_TYPE:
        return None
    item_meta = item.meta if isinstance(item.meta, dict) else {}
    state = render_state(leg)
    sha256 = item_meta.get("sha256") or state.get("sha256")
    storage_path = item_meta.get("storage_path")
    url = (item.url or "").strip() or None
    if not sha256 or not (storage_path or url):
        return None
    return {"storage_path": storage_path, "url": url, "sha256": str(sha256)}


async def _publish_linkedin_document(db: AsyncSession, campaign, creds: dict, document_leg) -> str:
    """Publish an active LinkedIn Document leg through the resumable engine (Story 28.10).

    Lock-first shape (28.6 to 28.8): a published snapshot returns
    ``already_published``; the row is locked and the LOCKED row is checked and
    published. A post recorded under any plan stamps the leg published before
    any LinkedIn call (the author lookup included), so a 201 is never posted
    twice. Then the leg is validated, the PDF must be ready, referenced, and
    current (``document_publish_blocker``: else a plain "create the PDF again"
    failure), an organization target without a page fails plainly, the author
    is resolved (page or member), stale or out-of-plan progress is pruned, and
    the engine runs upload, bounded readiness wait, and post. The engine stamps
    the raw post URN, the feed permalink, and ``published`` on
    ``campaign_posts``. When LinkedIn fails to process the document, the
    recorded upload is dropped so a retry uploads again; a processing timeout
    keeps it so a retry checks it again.

    Returns ``"success"``, ``"already_published"``, or a plain failure reason
    after marking the leg ``failed``. Writes no ``PublishedPost`` row. Tokens
    are never logged or recorded.
    """
    platform = Platform.linkedin.value
    fmt = PostFormat.document.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(document_leg):
        return "already_published"

    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("LinkedIn document blocked campaign=%s: row changed", campaign.id)
        return _LI_DOCUMENT_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else document_leg
    if _is_published(source):
        return "already_published"
    content = source.content or {}

    async def _fail(reason: str) -> str:
        await set_publish_failure(db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason)
        return reason

    async def _permalink_resolver(urn: str) -> Optional[str]:
        return linkedin_permalink(urn)

    # A recorded post step means LinkedIn answered 201 (even with an empty URN):
    # stamp it before validation or any LinkedIn call, never post again.
    progress = list((source.meta or {}).get("publish_progress", []))
    posted = [
        record for record in progress
        if str(record.get("step", "")).startswith(_LI_DOCUMENT_POST_PREFIX)
    ]
    if posted:
        post_urn = posted[-1].get("ref") or ""
        logger.warning("LinkedIn document already posted campaign=%s urn=%s", campaign.id, post_urn)
        await _stamp_published_from_earlier_plan(
            db, campaign, platform=platform, fmt=fmt, content=content,
            post_id=post_urn, permalink_resolver=_permalink_resolver,
        )
        return "already_published"

    guard = await _reject_if_invalid(db, campaign, fmt, content, platform=platform)
    if guard is not None:
        return guard

    blocker = document_publish_blocker(source)
    if blocker is not None:
        logger.warning("LinkedIn document blocked campaign=%s: PDF not publishable", campaign.id)
        return await _fail(blocker)

    is_org, org_id = linkedin_publish_target(creds)
    if is_org and not org_id:
        logger.warning("LinkedIn document blocked campaign=%s: organization target without org_id", campaign.id)
        return await _fail(LINKEDIN_ORG_MISSING)

    try:
        pdf = await _resolve_linkedin_document_pdf(db, campaign, source)
        if pdf is None:
            logger.warning("LinkedIn document blocked campaign=%s: PDF media item missing", campaign.id)
            return await _fail(DOCUMENT_PDF_MISSING_MESSAGE)
        parsed = content_schemas.parse_content(PostFormat.document, content)

        access_token = creds["access_token"]
        author = await resolve_linkedin_author(access_token, creds)
        step_calls = build_linkedin_document_step_calls(
            access_token=access_token,
            author=author.urn,
            storage_path=pdf["storage_path"],
            pdf_url=pdf["url"],
            sha256=pdf["sha256"],
            title=parsed.title,
            commentary=parsed.text,
        )
        plan_names = {step_call["name"] for step_call in step_calls}
        pruned = _records_to_resume(source.meta, plan_names, prune_linkedin_document_progress)
        if pruned != progress:
            await set_publish_progress(
                db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned
            )

        await run_resumable_publish(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=PostFormat.document,
            content=content,
            step_calls=step_calls,
            permalink_resolver=_permalink_resolver,
        )
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except PlatformError as pe:
        if isinstance(pe, LinkedInDocumentError) and pe.discard_upload:
            await _discard_linkedin_document_upload(db, campaign.id)
        reason = linkedin_failure_reason(pe, is_org=is_org)
        logger.error(
            "LinkedIn document publish failed campaign=%s: status=%s %s",
            campaign.id, pe.status_code, str(pe.message)[:200],
        )
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.linkedin.value, pe)
        return failed
    except Exception as exc:
        logger.error(
            "LinkedIn document publish failed campaign=%s: %s", campaign.id, str(exc)[:200],
            exc_info=True,
        )
        return await _fail(_LI_DOCUMENT_UNEXPECTED)


# LinkedIn native video (Story 29.9), the second format on the PUSH recipe
# (Story 29.3): init (sealed upload session), chunked part upload with ETags,
# finalize, durable processing wait on /rest/videos, post. An unposted upload
# older than 23 hours is rebuilt (the shared LinkedIn reuse window); an upload
# whose URLs expired, or whose session cannot be read back, is rebuilt at once.
_LI_VIDEO_STEP_PREFIX = "li_video_"
_LI_VIDEO_INIT_PREFIX = "li_video_init_"
_LI_VIDEO_POST_PREFIX = "li_video_post_"

_LI_VIDEO_MISSING = "The video in this LinkedIn Video post is no longer available. Choose a video again."
_LI_VIDEO_NOT_VIDEO = "A LinkedIn Video post needs a video. Choose one of the campaign's videos."
_LI_VIDEO_NOT_READY = (
    "The video for this LinkedIn Video post is not ready yet. Wait until the upload is checked, then publish."
)
_LI_VIDEO_COUNT = "A LinkedIn Video post needs exactly one video."
_LI_VIDEO_NOT_STORED = (
    "The video for this LinkedIn Video post is missing its stored file details. Upload it again, then publish."
)
_LI_VIDEO_CONTAINER = "LinkedIn Video posts take an MP4 file. Choose another video, then publish again."
_LI_VIDEO_FORMAT_CHANGED = "This LinkedIn post is no longer a Video post. Review it and publish again."
_LI_VIDEO_REFUSED = (
    "LinkedIn refused this video post. Check that your LinkedIn account can post videos, then publish again."
)
_LI_VIDEO_RATE_LIMITED = "LinkedIn is limiting posts for this account right now. Wait a while, then publish again."
_LI_VIDEO_UNREACHABLE = "PersonPress could not reach LinkedIn to publish this video. Try publishing again."
_LI_VIDEO_UNEXPECTED = "LinkedIn Video publishing failed unexpectedly. Try publishing again."
_LI_VIDEO_SERVER = "LinkedIn could not take this video right now. Try publishing again in a few minutes."
# An unposted LinkedIn video upload is reused for at most this long. LinkedIn
# documents upload URLs that "typically" expire 30 days after initializeUpload
# and no retention for an unposted video, so the shared 23 hour LinkedIn rule
# (Multi-image, Document) applies; the recorded URL expiry is checked as well.
_LINKEDIN_VIDEO_REUSE_WINDOW = timedelta(hours=23)
# The media title LinkedIn stores with the video (``content.media.title``).
LINKEDIN_MEDIA_TITLE_MAX = 200


async def _active_linkedin_video_leg(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignPost]:
    """Return the LinkedIn leg when its ONE active format is video, else None (Story 29.9)."""
    return await _active_leg_with_format(db, campaign_id, Platform.linkedin.value, PostFormat.video)


def _linkedin_video_fingerprint(
    author: str, media_item_id: str, storage_path: str, byte_size: int, cover_media_id: Optional[str] = None
) -> str:
    """Hash of the author (the video owner) and the one stored video: the upload steps.

    The post text and title are NOT part of it, so editing them after a failed
    post never uploads the whole video again; the post step adds them to its
    own name (``_linkedin_video_post_fingerprint``). The cover is part of it
    when set (Story 36-8a): LinkedIn takes it only inside one upload.
    """
    parts = ["video", author, media_item_id, storage_path, byte_size]
    if cover_media_id:
        parts.append(cover_media_id)
    payload = json.dumps(parts, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _linkedin_video_post_fingerprint(upload_fingerprint: str, title: str, text: str) -> str:
    payload = json.dumps([upload_fingerprint, title, text], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def linkedin_video_title(campaign, item) -> str:
    """The media title sent with the video: the Campaign title, else the file name without extension."""
    title = str(getattr(campaign, "title", "") or "").strip()
    if not title:
        meta = item.meta if isinstance(getattr(item, "meta", None), dict) else {}
        filename = str(meta.get("filename") or "").strip()
        title = filename.rsplit(".", 1)[0].strip() if "." in filename else filename
    return " ".join(title.split())[:LINKEDIN_MEDIA_TITLE_MAX]


def build_linkedin_video_step_calls(
    *,
    access_token: str,
    author: str,
    media_item_id: str,
    bucket: str,
    path: str,
    total_bytes: int,
    title: str,
    text: str,
    cover_media_id: Optional[str] = None,
    cover_url: Optional[str] = None,
    leave_cover_out: bool = False,
) -> list[dict]:
    """Build the ordered ``step_calls`` for a LinkedIn native video post (Story 29.9, PUSH recipe).

    ``li_video_init_{fp}`` (ref = ``{video URN}|{sealed upload session}``),
    ``li_video_upload_{fp}`` (``chunked_upload``, parts of
    ``LINKEDIN_VIDEO_PART_BYTES``; ref = the part ETags as JSON),
    ``li_video_finalize_{fp}`` (ref = the video URN), ``li_video_ready_{fp}``
    (``processing_wait``), then ``li_video_post_{pfp}`` (``non_idempotent``,
    terminal). ``author`` is the full author URN and the video owner, so a
    reconnect or a switch between profile and page never reuses an upload.
    Tokens live only in kwargs; upload URLs never leave the sealed session.

    Story 36-8a: with a ``cover_media_id``, ``init`` asks for a thumbnail URL
    and ``li_video_cover_{fp}`` sends the image there between upload and
    finalize, the order LinkedIn documents. ``leave_cover_out`` builds the same
    post without it: a new upload, under its own step names.
    """
    from app.services.video_constraints import LINKEDIN_VIDEO_PART_BYTES

    fingerprint = _linkedin_video_fingerprint(author, media_item_id, path, total_bytes, cover_media_id)
    post_name = _linkedin_video_post_fingerprint(fingerprint, title, text)
    sends_cover = bool(cover_media_id) and not leave_cover_out
    if leave_cover_out:
        fingerprint, post_name = f"{NO_COVER_MARK}{fingerprint}", f"{NO_COVER_MARK}{post_name}"
    base = {"access_token": access_token}
    cover = {"cover_url": cover_url} if cover_url and sends_cover else {}
    init = f"{_LI_VIDEO_INIT_PREFIX}{fingerprint}"
    upload = f"{_LI_VIDEO_STEP_PREFIX}upload_{fingerprint}"
    finalize = f"{_LI_VIDEO_STEP_PREFIX}finalize_{fingerprint}"
    return [
        {
            "name": init,
            "kwargs": {
                **base, "action": "init", "owner": author, "total_bytes": total_bytes,
                "part_bytes": LINKEDIN_VIDEO_PART_BYTES, **cover,
            },
        },
        {
            "name": upload,
            "kwargs": {
                **base, "action": "upload", "bucket": bucket, "path": path,
                "total_bytes": total_bytes, "part_bytes": LINKEDIN_VIDEO_PART_BYTES,
            },
            "refs_from": {"session": init},
            "chunked_upload": True,
        },
        *(
            [
                {
                    "name": f"{LINKEDIN_VIDEO_COVER_PREFIX}{fingerprint}",
                    "kwargs": {**base, "action": "cover", **cover},
                    "refs_from": {"session": init},
                }
            ]
            if sends_cover
            else []
        ),
        {
            "name": finalize,
            "kwargs": {**base, "action": "finalize"},
            "refs_from": {"session": init, "etags": upload},
        },
        {
            "name": f"{_LI_VIDEO_STEP_PREFIX}ready_{fingerprint}",
            "kwargs": {**base, "action": "status"},
            "refs_from": {"video": finalize},
            "processing_wait": True,
        },
        {
            "name": f"{_LI_VIDEO_POST_PREFIX}{post_name}",
            "kwargs": {**base, "action": "post", "author": author, "title": title, "text": text},
            "refs_from": {"video": finalize},
            "non_idempotent": True,
        },
    ]


def _linkedin_video_upload_records(progress: list) -> list:
    return [
        record for record in progress
        if str(record.get("step", "")).startswith(_LI_VIDEO_STEP_PREFIX)
        and not str(record.get("step", "")).startswith(_LI_VIDEO_POST_PREFIX)
    ]


def prune_linkedin_video_progress(progress: list, plan_names: set[str], now: datetime) -> list:
    """Return the progress records a LinkedIn video retry may safely resume from.

    ``_prune_media_progress`` drops out-of-plan records and rebuilds an unposted
    upload older than 23 hours. On top of that, the REBUILD RULE: when the
    recorded init session can no longer be read or its upload URLs expire
    within 15 minutes, every unposted upload record is dropped so the retry
    initializes a new upload (a new video URN, so the chunk checkpoint
    restarts from zero). A recorded post is never dropped.
    """
    kept = _prune_media_progress(
        progress, plan_names, now, terminal_prefix=_LI_VIDEO_POST_PREFIX, reuse_window=_LINKEDIN_VIDEO_REUSE_WINDOW,
    )
    if any(str(record.get("step", "")).startswith(_LI_VIDEO_POST_PREFIX) for record in kept):
        return kept
    # ``utcnow()`` is naive UTC: pin it to UTC so the expiry check never shifts
    # by the server's local offset.
    now_seconds = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).timestamp()
    finalized = any(
        str(record.get("step", "")).startswith(f"{_LI_VIDEO_STEP_PREFIX}finalize_") for record in kept
    )
    for record in kept:
        if not str(record.get("step", "")).startswith(_LI_VIDEO_INIT_PREFIX):
            continue
        session = open_linkedin_video_session(record.get("ref"))
        # After finalize the URLs are no longer needed; only an unreadable or
        # expired session before finalize forces a rebuild.
        if not finalized and (session is None or session.expired(now_seconds)):
            return [r for r in kept if r not in _linkedin_video_upload_records(kept)]
    return kept


async def _discard_linkedin_video_upload(db: AsyncSession, campaign_id: UUID) -> None:
    """Drop the recorded upload (init to ready) and its part checkpoint so a retry uploads again.

    Reads the row locked, keeps a recorded post, and never logs refs (the
    init ref carries the sealed upload session). Best effort: a failure here
    only costs one more failed retry, which the expiry rebuild rule then
    catches.
    """
    platform = Platform.linkedin.value
    fmt = PostFormat.video.value
    try:
        leg = await get_campaign_post(db, campaign_id, platform, fmt, for_update=True)
        meta = (leg.meta if isinstance(leg, CampaignPost) else None) or {}
        progress = list(meta.get("publish_progress", []))
        dropped = _linkedin_video_upload_records(progress)
        if dropped:
            kept = [record for record in progress if record not in dropped]
            await set_publish_progress(db, campaign_id=campaign_id, platform=platform, post_format=fmt, progress=kept)
        if meta.get(PUBLISH_CHECKPOINT_KEY):
            await clear_publish_meta(
                db, campaign_id=campaign_id, platform=platform, post_format=fmt, keys=(PUBLISH_CHECKPOINT_KEY,),
            )
    except Exception:
        logger.warning("Could not drop a dead LinkedIn video upload campaign=%s", campaign_id, exc_info=True)


def _linkedin_cover_refused(exc: PlatformError, step_calls: list[dict], meta: dict) -> bool:
    """True when the video of a post with a cover failed in a way the cover can explain (Story 36-8a).

    LinkedIn refused to start an upload with a cover, refused to finalize one,
    or never made the video available. Nothing was posted in any of them. An
    upload that asked for no cover (its image could not be read) is no reason.
    """
    if isinstance(exc, LinkedInCoverRefusedError):
        return True
    done = _recorded_steps(meta)
    names = {call["kwargs"]["action"]: call["name"] for call in step_calls}
    session = open_linkedin_video_session(done.get(names["init"]))
    if session is None or session.thumbnail_url is None:
        return False
    if isinstance(exc, (LinkedInVideoProcessingError, vp.ProcessingTimeoutError)):
        return names["finalize"] in done and names["status"] not in done
    return names["upload"] in done and names["finalize"] not in done and is_definite_linkedin_refusal(exc)


def _linkedin_video_platform_reason(pe: PlatformError, *, is_org: bool) -> str:
    """Plain reason for a LinkedIn error on a video call.

    An organization 403 (any) is the Community Management message with the
    personal-profile fallback; a member 403 that names a permission is the
    reconnect message; any other 403 is a plain refusal.
    """
    if isinstance(pe, LinkedInPublishError):
        return pe.message
    if pe.status_code == 403:
        if is_org:
            return LINKEDIN_ORG_FORBIDDEN
        if isinstance(pe, linkedin_integration.LinkedInVideoScopeError):
            return pe.message
        return _LI_VIDEO_REFUSED
    if pe.status_code == 401:
        return LINKEDIN_EXPIRED
    if pe.status_code == 429:
        return _LI_VIDEO_RATE_LIMITED
    if (pe.status_code or 0) >= 500:
        return _LI_VIDEO_SERVER
    return f"LinkedIn returned {pe.status_code}: {pe.message}"


async def _publish_linkedin_video(db: AsyncSession, campaign, creds: dict, video_leg) -> str:
    """Publish an active LinkedIn Video leg through the durable engine (Story 29.9).

    The 29.4 and 29.8 shape: a published snapshot returns ``already_published``;
    lock first (FN-10) and stamp a post already recorded under any plan before
    any LinkedIn call; re-check the business rules on the LOCKED row (one
    video, post text within ``HARD_LIMITS["linkedin"]``); an organization
    target without a page fails plainly; resolve the ready MP4 and its stored
    file; resolve the author (member or page) through the shared helper;
    prune stale, expired or out-of-plan progress; run ``run_resumable_publish``
    with ``build_linkedin_video_step_calls``. The fit to the LinkedIn rules was
    checked at approval and in the publish gate, never here (AD-9).

    Returns ``"success"``, ``"already_published"``, ``"processing"`` (the
    upload or the wait continues later), another engine token, or a plain
    failure reason after marking the leg ``failed``. Writes ``campaign_posts``
    only (raw post URN, feed permalink, ``published``).
    """
    platform = Platform.linkedin.value
    fmt = PostFormat.video.value

    def _is_published(leg) -> bool:
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        return status == CampaignPostStatus.published.value

    if _is_published(video_leg):
        return "already_published"

    fresh = await get_campaign_post(db, campaign.id, platform, fmt, for_update=True)
    if fresh is None:
        logger.warning("LinkedIn video blocked campaign=%s: row changed", campaign.id)
        return _LI_VIDEO_FORMAT_CHANGED
    source = fresh if isinstance(fresh, CampaignPost) else video_leg
    if _is_published(source):
        return "already_published"

    async def _permalink_resolver(urn: str) -> Optional[str]:
        return linkedin_permalink(urn)

    # A recorded post step means LinkedIn answered 201 (even with an empty
    # URN): stamp it before validation or any LinkedIn call, never post again.
    if await _stamp_if_already_posted(
        db, campaign, source, platform=platform, fmt=fmt, post_prefix=_LI_VIDEO_POST_PREFIX,
        require_ref=False, permalink_resolver=_permalink_resolver,
    ):
        return "already_published"
    content = source.content or {}
    media_refs = list(source.media_refs or [])

    guard = await _reject_if_invalid(db, campaign, fmt, content, platform=platform, media_refs=media_refs)
    if guard is not None:
        return guard

    async def _fail(reason: str) -> str:
        await set_publish_failure(db, campaign_id=campaign.id, platform=platform, post_format=fmt, reason=reason)
        return reason

    is_org, org_id = linkedin_publish_target(creds)
    if is_org and not org_id:
        logger.warning("LinkedIn video blocked campaign=%s: organization target without org_id", campaign.id)
        return await _fail(LINKEDIN_ORG_MISSING)

    try:
        parsed = content_schemas.parse_content(PostFormat.video, content)
        item, missing = await _resolve_selected_video(
            db, campaign, media_refs,
            missing_reason=_LI_VIDEO_MISSING,
            not_video_reason=_LI_VIDEO_NOT_VIDEO,
            not_ready_reason=_LI_VIDEO_NOT_READY,
            count_reason=_LI_VIDEO_COUNT,
        )
        if missing is not None:
            logger.warning("LinkedIn video blocked campaign=%s: %s", campaign.id, missing)
            return await _fail(missing)
        meta = item.meta if isinstance(item.meta, dict) else {}
        bucket = meta.get("storage_bucket")
        path = meta.get("storage_path")
        byte_size = meta.get("byte_size")
        if not bucket or not path or not isinstance(byte_size, int) or isinstance(byte_size, bool) or byte_size <= 0:
            logger.warning("LinkedIn video blocked campaign=%s: stored file details missing", campaign.id)
            return await _fail(_LI_VIDEO_NOT_STORED)
        if str(meta.get("container") or "").lower() != "mp4":
            logger.warning("LinkedIn video blocked campaign=%s: container not accepted", campaign.id)
            return await _fail(_LI_VIDEO_CONTAINER)

        access_token = creds["access_token"]
        author = await resolve_linkedin_author(access_token, creds)
        video = {
            "access_token": access_token,
            "author": author.urn,
            "media_item_id": str(item.id),
            "bucket": bucket,
            "path": path,
            "total_bytes": byte_size,
            "title": linkedin_video_title(campaign, item),
            "text": parsed.caption or "",
        }
        without_cover, cover_gone = None, False
        if parsed.cover_media_id:
            # Story 36-8a: the cover never stops the video.
            video["cover_media_id"] = parsed.cover_media_id
            video["cover_url"] = await _resolve_cover(db, campaign, parsed.cover_media_id)
            without_cover = build_linkedin_video_step_calls(**video, leave_cover_out=True)
            cover_gone = not video["cover_url"]

        def _prune(records: list, names: set[str]) -> list:
            kept = prune_linkedin_video_progress(records, names, utcnow())
            # LinkedIn takes a cover only before finalize.
            finalized = any(str(r.get("step", "")).startswith(f"{_LI_VIDEO_STEP_PREFIX}finalize_") for r in kept)
            return kept if finalized else without_failed_cover(kept)

        step_calls, pruned = _plan_to_run(
            source.meta, None if cover_gone else build_linkedin_video_step_calls(**video), without_cover, _prune
        )
        if pruned != list((source.meta or {}).get("publish_progress", [])):
            await set_publish_progress(db, campaign_id=campaign.id, platform=platform, post_format=fmt, progress=pruned)

        async def _run(calls: list[dict]) -> None:
            await run_resumable_publish(
                db,
                campaign_id=campaign.id,
                client_id=campaign.client_id,
                platform=platform,
                post_format=PostFormat.video,
                content=content,
                step_calls=calls,
                media_refs=media_refs,
                permalink_resolver=_permalink_resolver,
            )

        try:
            await _run(step_calls)
        except PlatformError as pe:
            if without_cover is None or step_calls is without_cover or not is_definite_linkedin_refusal(pe):
                raise
            now, stopped = await _leg_before_second_build(
                db, campaign, platform=platform, fmt=fmt, content=content, media_refs=media_refs, fail=_fail
            )
            if stopped is not None:
                return stopped
            if now.get("publish_attempt") or not _linkedin_cover_refused(pe, step_calls, now):
                raise
            logger.warning(
                "LinkedIn did not take the video with its cover campaign=%s: %s status=%s; sending it without",
                campaign.id, type(pe).__name__, pe.status_code,
            )
            await _run(without_cover)
        return "success"
    except PublishHalted as halt:
        return await _publish_halted(db, campaign, platform=platform, fmt=fmt, halt=halt)
    except LinkedInVideoProcessingError as pe:
        logger.error("LinkedIn video publish failed campaign=%s: %s", campaign.id, pe.message)
        if pe.discard_upload:
            await _discard_linkedin_video_upload(db, campaign.id)
        return await _fail(pe.message)
    except vp.ProcessingTimeoutError as pe:
        # 30 minutes without AVAILABLE (often a video stuck in WAITING_UPLOAD
        # after finalize): drop the upload so a retry sends it again instead
        # of waiting another 30 minutes on the same video.
        logger.error("LinkedIn video publish timed out campaign=%s", campaign.id)
        await _discard_linkedin_video_upload(db, campaign.id)
        return await _fail(pe.message)
    except (vp.ProcessingFailedError, vp.VideoUploadError) as pe:
        logger.error("LinkedIn video publish failed campaign=%s: %s", campaign.id, pe.message)
        return await _fail(pe.message)
    except PlatformError as pe:
        if isinstance(pe, LinkedInVideoError) and pe.discard_upload:
            await _discard_linkedin_video_upload(db, campaign.id)
        reason = _linkedin_video_platform_reason(pe, is_org=is_org)
        logger.error(
            "LinkedIn video publish failed campaign=%s: status=%s %s", campaign.id, pe.status_code, str(pe.message)[:200],
        )
        failed = await _fail(reason)
        await _note_signed_out(db, campaign.client_id, Platform.linkedin.value, pe)
        return failed
    except httpx.TransportError as exc:
        # A call that never completed: the part checkpoint is kept, so a retry
        # resumes from the last confirmed part (an unknown post outcome is the
        # engine's to handle).
        logger.error("LinkedIn video publish could not reach LinkedIn campaign=%s: %s", campaign.id, type(exc).__name__)
        return await _fail(_LI_VIDEO_UNREACHABLE)
    except Exception as exc:
        logger.error("LinkedIn video publish failed campaign=%s: %s", campaign.id, str(exc)[:200], exc_info=True)
        return await _fail(_LI_VIDEO_UNEXPECTED)


async def _capture_meta_post(
    db: AsyncSession,
    campaign,
    platform: str,
    platform_post_id: str,
    access_token: str,
) -> None:
    """Best-effort persistence of a published Meta post id and permalink. Never raises.

    Permalink fetch and DB write are both fault-isolated per AD-A10: a failure here
    must never roll back or change the result of the publish that preceded it.
    """
    try:
        permalink: Optional[str] = None
        if platform == "instagram":
            permalink = await meta_integration.fetch_instagram_permalink(platform_post_id, access_token)
        elif platform == "facebook_page":
            permalink = await meta_integration.fetch_facebook_permalink(platform_post_id, access_token)
        elif platform == "threads":
            permalink = await meta_integration.fetch_threads_permalink(platform_post_id, access_token)
        else:
            logger.warning("_capture_meta_post called with unrecognised platform=%s campaign=%s", platform, campaign.id)
        published_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await _atomic_dual_write(
            db,
            campaign=campaign,
            platform=platform,
            post_format="feed",
            content={"text": _resolve_platform_content(campaign, platform)},
            platform_post_id=platform_post_id,
            permalink=permalink,
            published_at=published_at,
        )
    except Exception:
        logger.error(
            "_capture_meta_post failed platform=%s campaign=%s",
            platform, campaign.id,
            exc_info=True,
        )


async def _capture_linkedin_post(
    db: AsyncSession,
    campaign,
    urn: str,
) -> None:
    """Best-effort persistence of a published LinkedIn post URN and permalink. Never raises.

    URN decision (AC #2):
      - create_post_with_image uses /rest/posts and returns a share URN (urn:li:share:{id})
        via the x-restli-id response header. organizationalEntityShareStatistics accepts
        share URNs reliably via the `shares` param.
      - create_ugc_post uses /v2/ugcPosts and returns a ugcPost URN (urn:li:ugcPost:{id}).
        organizationalEntityShareStatistics also accepts ugcPost URNs in theory, but the
        `ugcPosts` param is documented as buggy. For ugcPost URNs we fall back to org-
        aggregate stats in linkedin_metrics.py (_fetch_org_stats without a `shares` param).
    Store whichever URN was returned; the integration layer handles the per-post vs
    aggregate routing transparently.

    permalink is the standard LinkedIn feed update URL:
      https://www.linkedin.com/feed/update/{urn}
    This URL is valid for both share and ugcPost URNs (LinkedIn's own UI redirects it).
    """
    if not urn:
        logger.warning("_capture_linkedin_post: empty URN for campaign=%s â€” skipping persistence", campaign.id)
        return
    try:
        permalink: Optional[str] = f"https://www.linkedin.com/feed/update/{urn}"
        published_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await _atomic_dual_write(
            db,
            campaign=campaign,
            platform="linkedin",
            post_format="feed",
            content={"text": _resolve_platform_content(campaign, "linkedin")},
            platform_post_id=urn,
            permalink=permalink,
            published_at=published_at,
        )
    except Exception:
        logger.error(
            "_capture_linkedin_post failed campaign=%s urn=%s",
            campaign.id, urn,
            exc_info=True,
        )


# A plain Post (feed). One run is under five minutes: Threads takes the longest,
# up to 15 looks at its container, 5 seconds apart, with 10 seconds for an answer.
_FEED_CLAIM_TTL_SECONDS = 300
_FEED = PostFormat.feed.value
_FEED_STEP = "feed_post"
# A refusal of the post request that says nothing about its image.
_NOT_ABOUT_THE_IMAGE = frozenset({401, 402, 408, 429})
# The last two are LinkedIn's codes for an id it cannot use: in the request of an image post that is the image.
_NAMES_THE_IMAGE = re.compile(
    r"\b(?:image|images|media|media_ids?|picture|photo|asset|INVALID_URN_ID|INVALID_URN_TYPE)\b", re.IGNORECASE
)


def _image_refused(exc: Exception) -> bool:
    """True when the platform clearly refused the image, so the post may go out without it.

    Only when its own words name the image. A duplicate means that the post is
    there already: without the image it would be a second one.
    """
    return (
        isinstance(exc, PlatformError)
        and 400 <= (exc.status_code or 0) < 500
        and exc.status_code not in _NOT_ABOUT_THE_IMAGE
        and not is_duplicate_refusal(exc)
        and bool(_NAMES_THE_IMAGE.search(exc.words or exc.message))
    )


def _image_not_sent(platform: str) -> PublishStoppedError:
    name = platform_display_name(platform)
    return PublishStoppedError(
        f"{name} did not take the image, so nothing was posted this time. "
        f"Change or remove the image, then retry {name}."
    )


async def _rollback_quietly(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except Exception:
        logger.warning("rollback after a failed publish did not work", exc_info=True)


async def _reload_if_expired(db: AsyncSession, row) -> None:
    """Read a Campaign or a connection again when a rollback emptied it: the next platform still needs it."""
    state = inspect(row, raiseerr=False)
    if state is None or not state.expired_attributes:
        return
    try:
        await db.refresh(row)
    except Exception:
        logger.warning("could not read a %s again after a rollback", type(row).__name__, exc_info=True)


async def _publish_feed(
    db: AsyncSession, campaign, platform: str, send: Callable, capture: Optional[Callable] = None
) -> str:
    """Send a plain Post, never a second time while the result of the first is unknown.

    The engine's rules for a post with one request (see ``run_resumable_publish``):
    one run at a time, and ``meta.publish_attempt`` committed before the request
    that makes the post public. ``send`` gets ``about_to_post`` and awaits it right
    before that request; it returns the result and the platform's id of the post,
    which ``capture`` stores. An ordinary failure is raised to the dispatcher, and
    can be retried. Nothing that goes wrong once the post is out is a failure.

    ``send`` also gets ``sent_before``: the customer chose "Post again anyway" over
    an unknown result. Such a post never goes out in another form (without its
    image), and a refusal as a duplicate means that the first one is live.
    """
    # Kept apart from the Campaign, which a rollback empties.
    campaign_id = campaign.id
    leg = {"campaign_id": campaign_id, "platform": platform, "post_format": _FEED}
    claim = {**leg, "token": uuid4().hex, "ttl_seconds": _FEED_CLAIM_TTL_SECONDS}
    held = attempted = published = sent_before = False

    async def about_to_post() -> None:
        nonlocal attempted
        with nothing_public_yet():
            if not await acquire_publish_claim(db, **claim):
                raise PublishAlreadyRunningError()
            await set_publish_attempt(db, **leg, step=_FEED_STEP)
        attempted = True

    async def quietly(what: str, call) -> None:
        try:
            await call
        except Exception:
            logger.warning("feed post: could not %s campaign=%s platform=%s", what, campaign_id, platform, exc_info=True)

    try:
        await open_feed_publish(db, campaign_id=campaign_id, client_id=campaign.client_id, platform=platform)
        if not await acquire_publish_claim(db, **claim):
            raise PublishAlreadyRunningError()
        held = True
        # Read after the claim: the run before this one may have just stopped.
        row = await get_campaign_post(db, campaign_id, platform, _FEED, for_update=True)
        await db.commit()  # An image upload can take a while: do not keep the row locked.
        if isinstance(row, CampaignPost):
            published = row.status == CampaignPostStatus.published.value
            meta = row.meta or {}
            if meta.get("publish_attempt"):
                raise PublishOutcomeUnknownError(platform, _FEED_STEP)
            sent_before = bool(meta.get(PUBLISH_SENT_BEFORE_KEY))
        try:
            result, ref = await send(about_to_post, sent_before)
        except Exception as exc:
            if attempted and is_outcome_unknown(exc):
                raise PublishOutcomeUnknownError(platform, _FEED_STEP) from exc
            if sent_before and is_duplicate_refusal(exc):
                raise PublishOutcomeUnknownError(platform, _FEED_STEP, already_there=True) from exc
            raise
        if capture is not None:
            await quietly("store the post", capture(ref))
        await quietly("close the publish", close_feed_publish(db, campaign_id=campaign_id, platform=platform))
        return result
    except PublishHalted as halt:
        if published:
            # The Post that went out before stays published.
            return halt.result
        return await _publish_halted(db, campaign, platform=platform, fmt=_FEED, halt=halt)
    except Exception as exc:
        # The error may have left the transaction broken.
        await quietly("roll back", db.rollback())
        if not held:
            await quietly("drop the empty row", abandon_feed_publish(db, campaign_id=campaign_id, platform=platform))
        elif sent_before and not published:
            # The row stays: the next run must know too that the post may be live.
            reason = publish_result_message(platform, failure_result(exc))
            await quietly("store the failure", set_publish_failure(db, **leg, reason=reason))
            await quietly("drop the attempt", clear_publish_attempt(db, **leg))
        else:
            await quietly("close the publish", close_feed_publish(db, campaign_id=campaign_id, platform=platform))
        raise
    finally:
        await _release_claim_quietly(db, **leg, token=claim["token"])
        await _reload_if_expired(db, campaign)


async def _publish_x_feed(db: AsyncSession, campaign, creds: dict) -> str:
    # X posts are not stored: PersonPress has no numbers for them.
    async def send(about_to_post, sent_before: bool) -> tuple[str, str]:
        if not campaign.image_url:
            await about_to_post()
            return "success", await twitter_integration.create_tweet(creds["access_token"], campaign.x_post)
        posting = False
        try:
            img_resp = await fetch_media(campaign.image_url, max_bytes=MEDIA_FETCH_MAX_IMAGE_BYTES)
            media_id = await twitter_integration.upload_media(creds["access_token"], img_resp.data)
            posting = True
            await about_to_post()
            return "success", await twitter_integration.create_tweet_with_media(
                creds["access_token"], campaign.x_post, media_id
            )
        except Exception as exc:
            if posting and not _image_refused(exc):
                raise
            if sent_before:
                raise _image_not_sent(Platform.x.value) from exc
            logger.warning(
                "social image upload failed for campaign %s on X: %s -- falling back to text-only post",
                campaign.id, exc,
                exc_info=True,
            )
        await about_to_post()
        return "success_text_only", await twitter_integration.create_tweet(creds["access_token"], campaign.x_post)

    return await _publish_feed(db, campaign, Platform.x.value, send)


async def _publish_linkedin_feed(db: AsyncSession, campaign, creds: dict) -> str:
    token = creds["access_token"]
    org_id = creds.get("org_id") if creds.get("target", "personal") == "organization" else None

    async def with_image(about_to_post, sent_before: bool) -> Optional[str]:
        """The URN of the post, or None when LinkedIn did not take the image."""
        posting = False
        try:
            img_resp = await fetch_media(campaign.image_url, max_bytes=MEDIA_FETCH_MAX_IMAGE_BYTES)
            author_urn = ""
            if org_id is None:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    author_urn = await linkedin_integration._get_linkedin_author_urn(token, client)
            image_urn = await linkedin_integration.upload_image(token, author_urn, img_resp.data, org_id=org_id)
            posting = True
            await about_to_post()
            # create_post_with_image uses /rest/posts and returns a share URN
            # (urn:li:share:{id}) via x-restli-id, preferred for per-post stats.
            return await linkedin_integration.create_post_with_image(
                token, author_urn, campaign.linkedin_post, image_urn, org_id=org_id
            )
        except Exception as exc:
            if posting and not _image_refused(exc):
                raise
            if sent_before:
                raise _image_not_sent(Platform.linkedin.value) from exc
            logger.warning(
                "social image upload failed for campaign %s on linkedin: %s -- falling back to text-only post",
                campaign.id, exc,
            )
            return None

    async def send(about_to_post, sent_before: bool) -> tuple[str, str]:
        urn = await with_image(about_to_post, sent_before) if campaign.image_url else None
        if urn is None:
            await about_to_post()
            # create_ugc_post uses /v2/ugcPosts and returns a ugcPost URN;
            # linkedin_metrics falls back to org-aggregate stats for these.
            urn = await linkedin_integration.create_ugc_post(
                token, campaign.blog_html or "", campaign.linkedin_post, org_id=org_id
            )
        return "success", urn

    return await _publish_feed(
        db, campaign, Platform.linkedin.value, send, lambda urn: _capture_linkedin_post(db, campaign, urn)
    )


async def _publish_meta_feed(db: AsyncSession, campaign, platform: str, access_token: str, post: Callable) -> str:
    """``post`` makes every request of the Post; the errors from before the public one say so themselves."""
    async def send(about_to_post, _sent_before: bool) -> tuple[str, str]:
        await about_to_post()
        return "success", await post()

    return await _publish_feed(
        db, campaign, platform, send, lambda ref: _capture_meta_post(db, campaign, platform, ref, access_token)
    )


async def _publish_instagram_feed(db: AsyncSession, campaign, creds: dict, caption: str) -> str:
    return await _publish_meta_feed(
        db, campaign, Platform.instagram.value, creds["page_access_token"],
        lambda: meta_integration.publish_instagram_feed_post(
            creds["instagram_user_id"], creds["page_access_token"], campaign.image_url, caption
        ),
    )


async def _publish_facebook_feed(db: AsyncSession, campaign, creds: dict, message: str) -> str:
    return await _publish_meta_feed(
        db, campaign, Platform.facebook_page.value, creds["page_access_token"],
        lambda: meta_integration.publish_facebook_page_post(
            creds["page_id"], creds["page_access_token"], message, campaign.image_url or None
        ),
    )


async def _publish_threads_feed(db: AsyncSession, campaign, creds: dict, text: str) -> str:
    return await _publish_meta_feed(
        db, campaign, Platform.threads.value, creds["user_access_token"],
        lambda: meta_integration.publish_threads_post(
            creds["threads_user_id"], creds["user_access_token"], text, image_url=campaign.image_url or None
        ),
    )


async def evaluate_publish_drift(session: AsyncSession) -> dict:
    """Evaluate campaign_posts-vs-PublishedPost dual-write drift (Story 27.2).

    Computes the drift count and the diverging keys with the server-side SQL
    helpers (a FULL OUTER JOIN on ``(campaign_id, platform)``), emits ONE
    structured ``publish_drift`` log line carrying the count only, and returns
    ``{"count": int, "diverging": [{campaign_id, platform, reason}, ...]}``.

    The log line carries no tokens or credentials -- only the integer count.
    In steady state with no injected fault the count reads zero.
    """
    count = await count_publish_drift(session)
    diverging = await list_publish_drift(session)
    logger.info("publish_drift count=%d", count)
    return {"count": count, "diverging": diverging}


async def _refresh_token_if_needed(cred: dict, db: AsyncSession, client_id: UUID) -> dict:
    """Refresh the GitHub installation token if within 5 minutes of expiry."""
    expires_at = cred.get("expires_at", "")
    needs_refresh = True
    if expires_at:
        try:
            expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            needs_refresh = datetime.now(timezone.utc) >= expiry - timedelta(minutes=5)
        except ValueError:
            pass
    if needs_refresh:
        installation_id = cred.get("installation_id")
        if not installation_id:
            raise PlatformError("github", 0, "GitHub connection missing installation_id")
        token_data = await github_integration.get_installation_token(installation_id)
        fresh = {"installation_token": token_data["token"], "expires_at": token_data["expires_at"]}
        cred.update(fresh)
        # Only the token is stored: the connection may have been changed while GitHub answered.
        await change_github_credential(db, client_id, installation_id, fresh)
    return cred


async def generate_github_post_file(
    campaign,
    cred: dict,
    db: AsyncSession,
    author: str | None = None,
    categories: list[str] | None = None,
) -> tuple[str | None, str | None, str, str]:
    """Generate post file content for any supported GitHub Pages framework.

    Returns (file_path, file_content, commit_message, title).
    Returns (None, None, "", title) for the Next.js low-confidence early-exit case.
    Raises PlatformError for unsupported or misconfigured frameworks.
    """
    installation_token: str = cred["installation_token"]
    repo_full_name: str = cred.get("repo_full_name", "")
    detected_framework: str = cred.get("detected_framework", "")
    publish_path: str = cred.get("publish_path", "")

    blog_html: str = campaign.blog_html or ""

    soup = BeautifulSoup(blog_html, "html.parser")
    h1_tag = soup.find("h1")
    title: str = h1_tag.get_text(strip=True) if h1_tag else "Untitled"
    slug: str = github_integration.slug_from_title(title)
    now_utc = datetime.now(timezone.utc)
    today: str = now_utc.strftime("%Y-%m-%d")
    publish_datetime: str = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    if detected_framework == "jekyll":
        jekyll_date: str = now_utc.strftime("%Y-%m-%d %H:%M:%S +0000")
        body_md = github_integration.html_to_markdown(blog_html)
        description = _extract_meta_description(blog_html)
        title_yaml = title.replace("\\", "\\\\").replace('"', '\\"')
        description_yaml = description.replace("\\", "\\\\").replace('"', '\\"')

        fm_lines = [
            "---",
            "layout: post",
            f'title: "{title_yaml}"',
            f"date: {jekyll_date}",
            f'description: "{description_yaml}"',
        ]
        # User-provided categories (separate from voice tags)
        if categories:
            cats = [
                c.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
                for c in categories if c.strip()
            ]
            if cats:
                fm_lines.append(f"categories: [{', '.join(cats)}]")
        # Voice score tags â†’ tags: field (not categories:)
        if campaign.voice_score and campaign.voice_score.get("tags"):
            voice_tags = campaign.voice_score["tags"]
            if isinstance(voice_tags, list) and voice_tags:
                tags_yaml = ", ".join(
                    f'"{t.replace(chr(92), chr(92)+chr(92)).replace(chr(34), chr(92)+chr(34))}"'
                    for t in voice_tags
                )
                fm_lines.append(f"tags: [{tags_yaml}]")
        # Optional author
        if author and author.strip():
            author_yaml = author.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
            fm_lines.append(f'author: "{author_yaml}"')
        fm_lines.append("---")
        front_matter = "\n".join(fm_lines) + "\n\n"
        file_content = front_matter + body_md
        file_path = f"_posts/{today}-{slug}.md"
        commit_message = f"Add blog post: {title}"

    elif detected_framework == "plain_static":
        style_link = ""
        index_html = await github_integration.get_file_contents(installation_token, repo_full_name, "index.html")
        if index_html:
            idx_soup = BeautifulSoup(index_html, "html.parser")
            link_tag = idx_soup.find("link", rel=lambda r: r and "stylesheet" in r)
            if link_tag and link_tag.get("href"):
                href = link_tag["href"]
                style_link = f'  <link rel="stylesheet" href="{href}">\n'

        safe_body = str(soup)
        html5_shell = (
            "<!DOCTYPE html>\n"
            "<html lang=\"en\">\n"
            "<head>\n"
            "  <meta charset=\"UTF-8\">\n"
            "  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">\n"
            f"  <title>{title}</title>\n"
            f"{style_link}"
            "</head>\n"
            "<body>\n"
            f"{safe_body}\n"
            "</body>\n"
            "</html>\n"
        )

        if not publish_path:
            root_items = await github_integration.get_repo_root_contents(installation_token, repo_full_name)
            root_names = {item["name"] for item in root_items}
            publish_path = "docs/" if "docs" in root_names else ""

        base = publish_path.rstrip("/")
        file_path = f"{base}/{slug}.html" if base else f"{slug}.html"
        commit_message = f"Add blog post: {title}"

        nojekyll = await github_integration.get_file_contents(installation_token, repo_full_name, ".nojekyll")
        if nojekyll is None:
            await github_integration.create_file_commit(
                installation_token, repo_full_name, ".nojekyll", "", "Add .nojekyll"
            )

        file_content = html5_shell

    elif detected_framework == "astro":
        body_md = github_integration.html_to_markdown(blog_html)

        mdx_files = await github_integration.list_files_in_directory(
            installation_token, repo_full_name, "src/content/blog", ".mdx"
        )
        ext = ".mdx" if mdx_files else ".md"

        config_content = await github_integration.get_file_contents(
            installation_token, repo_full_name, "content.config.ts"
        ) or await github_integration.get_file_contents(
            installation_token, repo_full_name, "content.config.js"
        )

        description = _extract_meta_description(blog_html)
        image_url = campaign.image_url if hasattr(campaign, "image_url") and campaign.image_url else ""

        extra_required_fields: list[str] = []
        if config_content:
            required_pattern = re.compile(r'(\w+)\s*:\s*z\.[a-zA-Z]+\(\)[^,\n]*(?<!\.optional\(\))')
            optional_pattern = re.compile(r'(\w+)\s*:\s*z\.[a-zA-Z]+\(\).*?\.optional\(\)', re.DOTALL)
            optional_fields = {m.group(1) for m in optional_pattern.finditer(config_content)}
            known = {"title", "description", "pubDate", "heroImage"}
            for m in required_pattern.finditer(config_content):
                field = m.group(1)
                if field not in known and field not in optional_fields:
                    if not re.search(rf'\b{re.escape(field)}\b.*?\.optional\(\)', config_content, re.DOTALL):
                        extra_required_fields.append(field)

        title_escaped = title.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
        desc_escaped = description.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")

        fm_lines = [
            "---",
            f'title: "{title_escaped}"',
            f'description: "{desc_escaped}"',
            f'pubDate: "{publish_datetime}"',
            f'heroImage: "{image_url}"',
        ]
        for field in extra_required_fields:
            fm_lines.append(f'{field}: ""  # TODO: fill in')
        if campaign.voice_score and campaign.voice_score.get("tags"):
            tags_list = campaign.voice_score["tags"]
            if isinstance(tags_list, list) and tags_list:
                tags_yaml = ", ".join(f'"{t.replace(chr(92), chr(92)+chr(92)).replace(chr(34), chr(92)+chr(34))}"' for t in tags_list)
                fm_lines.append(f"tags: [{tags_yaml}]")
        fm_lines.append("---")

        front_matter = "\n".join(fm_lines) + "\n\n"
        file_content = front_matter + body_md
        file_path = f"src/content/blog/{slug}{ext}"
        commit_message = f"Add blog post: {title}"

    elif detected_framework == "nextjs":
        body_md = github_integration.html_to_markdown(blog_html)

        description = _extract_meta_description(blog_html)

        if publish_path:
            file_path = f"{publish_path.rstrip('/')}/{slug}.md"
        else:
            md_files = await github_integration.list_files_in_directory(
                installation_token, repo_full_name, "posts", ".md"
            )
            if md_files:
                target_dir = "posts"
                file_ext = ".md"
            else:
                mdx_files = await github_integration.list_files_in_directory(
                    installation_token, repo_full_name, "content", ".mdx"
                )
                if mdx_files:
                    target_dir = "content"
                    file_ext = ".mdx"
                else:
                    cred["confidence"] = "low"
                    await change_github_credential(
                        db, campaign.client_id, cred.get("installation_id"), {"confidence": "low"}
                    )
                    return None, None, "", title
            file_path = f"{target_dir}/{slug}{file_ext}"

        title_escaped = title.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
        desc_escaped = description.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")

        fm_lines = [
            "---",
            f'title: "{title_escaped}"',
            f"date: {publish_datetime}",
            f'description: "{desc_escaped}"',
        ]
        if campaign.voice_score and campaign.voice_score.get("tags"):
            tags_list = campaign.voice_score["tags"]
            if isinstance(tags_list, list) and tags_list:
                tags_yaml = ", ".join(f'"{t.replace(chr(92), chr(92)+chr(92)).replace(chr(34), chr(92)+chr(34))}"' for t in tags_list)
                fm_lines.append(f"tags: [{tags_yaml}]")
        fm_lines.append("---")

        front_matter = "\n".join(fm_lines) + "\n\n"
        file_content = front_matter + body_md
        commit_message = f"Add blog post: {title}"

    elif detected_framework == "hugo":
        body_md = github_integration.html_to_markdown(blog_html)

        description = _extract_meta_description(blog_html)
        image_url = campaign.image_url if hasattr(campaign, "image_url") and campaign.image_url else ""

        existing_posts = await github_integration.get_first_post_files(
            installation_token, repo_full_name, "content/posts", max=1
        )
        fm_format = github_integration.detect_front_matter_format(existing_posts[0]) if existing_posts else "yaml"

        dir_items = await github_integration.get_directory_contents(
            installation_token, repo_full_name, "content/posts"
        )
        uses_date_prefix = any(
            item.get("name", "").startswith(today) or re.match(r"^\d{4}-\d{2}-\d{2}-", item.get("name", ""))
            for item in dir_items
            if item.get("type") == "file"
        )
        file_name = f"{today}-{slug}.md" if uses_date_prefix else f"{slug}.md"
        file_path = f"content/posts/{file_name}"

        tags_list = []
        if campaign.voice_score and campaign.voice_score.get("tags"):
            raw = campaign.voice_score["tags"]
            if isinstance(raw, list):
                tags_list = raw

        title_escaped = title.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
        desc_escaped = description.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
        image_url_escaped = image_url.replace("\\", "\\\\").replace('"', '\\"')

        if fm_format == "toml":
            tags_toml = ", ".join(f'"{t.replace(chr(92), chr(92)+chr(92)).replace(chr(34), chr(92)+chr(34))}"' for t in tags_list) if tags_list else ""
            fm_lines = [
                "+++",
                f'title = "{title_escaped}"',
                f'date = "{publish_datetime}"',
                f'description = "{desc_escaped}"',
                "draft = false",
            ]
            if tags_list:
                fm_lines.append(f"tags = [{tags_toml}]")
            if categories:
                cats = [
                    c.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
                    for c in categories if c.strip()
                ]
                if cats:
                    cats_toml = ", ".join('"' + c + '"' for c in cats)
                    fm_lines.append(f"categories = [{cats_toml}]")
            if author and author.strip():
                author_toml = author.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
                fm_lines.append(f'author = "{author_toml}"')
            if image_url_escaped:
                fm_lines.append(f'[cover]\n  image = "{image_url_escaped}"')
            fm_lines.append("+++")
            front_matter = "\n".join(fm_lines) + "\n\n"
        else:
            fm_lines = [
                "---",
                f'title: "{title_escaped}"',
                f"date: {publish_datetime}",
                f'description: "{desc_escaped}"',
                "draft: false",
            ]
            if tags_list:
                tags_yaml = ", ".join(f'"{t.replace(chr(92), chr(92)+chr(92)).replace(chr(34), chr(92)+chr(34))}"' for t in tags_list)
                fm_lines.append(f"tags: [{tags_yaml}]")
            if categories:
                cats = [
                    c.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
                    for c in categories if c.strip()
                ]
                if cats:
                    fm_lines.append(f"categories: [{', '.join(cats)}]")
            if author and author.strip():
                author_yaml = author.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
                fm_lines.append(f'author: "{author_yaml}"')
            if image_url_escaped:
                fm_lines.append(f"cover:\n  image: \"{image_url_escaped}\"")
            fm_lines.append("---")
            front_matter = "\n".join(fm_lines) + "\n\n"

        file_content = front_matter + body_md
        commit_message = f"Add blog post: {title}"

    elif detected_framework == "eleventy":
        body_md = github_integration.html_to_markdown(blog_html)

        description = _extract_meta_description(blog_html)

        eleventy_config = await github_integration.get_file_contents(
            installation_token, repo_full_name, ".eleventy.js"
        ) or await github_integration.get_file_contents(
            installation_token, repo_full_name, ".eleventy.cjs"
        )
        input_dir = "src"
        if eleventy_config:
            match = re.search(r"input[\"']?\s*:\s*[\"']([^\"']+)[\"']", eleventy_config)
            if match:
                input_dir = match.group(1)

        posts_items = await github_integration.get_directory_contents(
            installation_token, repo_full_name, f"{input_dir}/posts"
        )
        if posts_items:
            target_path = f"{input_dir}/posts/{slug}.md"
            infer_dir = f"{input_dir}/posts"
        else:
            target_path = f"{input_dir}/{slug}.md"
            infer_dir = input_dir

        existing = await github_integration.get_first_post_files(
            installation_token, repo_full_name, infer_dir, max=1
        )
        inferred_layout: str | None = None
        template_keys_e: set[str] = set()
        if existing:
            fm_match = re.search(r"^---\s*\n(.*?)\n---", existing[0], re.DOTALL)
            if fm_match:
                fm_body = fm_match.group(1)
                template_keys_e = {line.split(":")[0].strip() for line in fm_body.splitlines() if ":" in line}
                layout_m = re.search(r"^layout\s*:\s*(.+)$", fm_body, re.MULTILINE)
                if layout_m:
                    inferred_layout = layout_m.group(1).strip().strip('"').strip("'")

        title_escaped = title.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
        desc_escaped = description.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")

        fm_lines = [
            "---",
            f'title: "{title_escaped}"',
            f"date: {publish_datetime}",
            f'description: "{desc_escaped}"',
        ]
        if campaign.voice_score and campaign.voice_score.get("tags"):
            tags_list = campaign.voice_score["tags"]
            if isinstance(tags_list, list) and tags_list:
                tags_yaml = ", ".join(f'"{t.replace(chr(92), chr(92)+chr(92)).replace(chr(34), chr(92)+chr(34))}"' for t in tags_list)
                fm_lines.append(f"tags: [{tags_yaml}]")
        if inferred_layout:
            fm_lines.append(f"layout: {inferred_layout}")
        fm_lines.append("---")

        front_matter = "\n".join(fm_lines) + "\n\n"
        file_content = front_matter + body_md
        file_path = target_path
        commit_message = f"Add blog post: {title}"

    else:
        raise PlatformError("github", 0, f"Unsupported framework for GitHub publish: {detected_framework}")

    return file_path, file_content, commit_message, title


async def _publish_github(campaign, cred: dict, db: AsyncSession) -> dict:
    """Publish campaign blog post directly to the default branch."""
    cred = await _refresh_token_if_needed(cred, db, campaign.client_id)
    installation_token: str = cred["installation_token"]

    repo_full_name: str = cred.get("repo_full_name", "")
    if not repo_full_name:
        raise PlatformError("github", 0, "No repository selected")

    file_path, file_content, commit_message, _ = await generate_github_post_file(campaign, cred, db)
    if file_path is None:
        return {"status": "low_confidence", "message": "Content folder not detected"}

    commit_sha = await github_integration.create_file_commit(
        installation_token, repo_full_name, file_path, file_content, commit_message
    )

    campaign.github_pr_url = None
    db.add(campaign)

    return {"status": "success", "commit_sha": commit_sha}


#: Blog platforms whose live post URL is kept on the publish job (Story 34-25).
#: Webflow returns an item id, not a URL, so it has no link to keep.
BLOG_LINK_PLATFORMS = ("wordpress", "wordpress-com")

#: The key under ``jobs.result`` that holds ``{platform: live URL}``.
BLOG_LINKS_RESULT_KEY = "permalinks"


async def _remember_blog_link(db: AsyncSession, platform: str, link) -> None:
    """Keep a blog post's live URL on the running publish job. Never raises.

    WordPress and WordPress.com return the post URL. The Blog list reads the
    newest link of the article's Campaign as ``live_url``. The job is the one
    the worker registered with ``publish_job_context``; outside a run nothing
    is stored. The post is already live, so the link is committed at once: a
    later rollback in the same run (another platform failing) cannot lose it.
    """
    if platform not in BLOG_LINK_PLATFORMS or not isinstance(link, str):
        return
    if not link.startswith(("https://", "http://")):
        return
    job_id = vp.current_publish_job_id()
    if not job_id:
        return
    try:
        from app.db.repositories.jobs import get_job
        from app.db.repositories.models import Job

        job = await get_job(db, UUID(str(job_id)))
        if not isinstance(job, Job):
            return
        result = dict(job.result or {})
        links = result.get(BLOG_LINKS_RESULT_KEY)
        links = dict(links) if isinstance(links, dict) else {}
        links[platform] = link
        result[BLOG_LINKS_RESULT_KEY] = links
        job.result = result
        db.add(job)
        await db.commit()
    except Exception:
        logger.warning("could not keep the blog link platform=%s job=%s", platform, job_id, exc_info=True)
        try:
            await db.rollback()
        except Exception:  # pragma: no cover - best effort
            logger.warning("rollback after the blog link failed job=%s", job_id, exc_info=True)


async def _send_blog(db: AsyncSession, platform: str, creds: dict, campaign) -> str:
    """Publish the article to WordPress, WordPress.com or Webflow. Raises when it surely is not live.

    A lost answer to the request that makes it public leaves it unknown: a plain retry could
    make a second article. Webflow returns an id and no address.
    """
    publish = {
        "wordpress": wordpress_integration.publish_post,
        "wordpress-com": wordpress_com_integration.publish_post,
        "webflow": webflow_integration.publish_post,
    }[platform]
    try:
        link = await publish(creds, campaign)
    except Exception as exc:
        if not is_outcome_unknown(exc):
            raise
        logger.error("no clear answer from %s campaign=%s: %s", platform, campaign.id, type(exc).__name__, exc_info=True)
        return PUBLISH_OUTCOME_UNKNOWN_RESULT
    await _remember_blog_link(db, platform, link)
    return "success"


async def _clear_marks_quietly(results: Mapping[str, str]) -> None:
    """``_clear_marks_after_success`` for the running publish. Never raises: the posts are out."""
    state = _loaded_connections.get()
    if state is None or state.client_id is None:
        return
    try:
        await _clear_marks_after_success(state.client_id, results)
    except Exception:
        logger.warning("could not clear the reconnect marks client=%s", state.client_id, exc_info=True)


async def dispatch_publish_for_platform(
    db: AsyncSession,
    campaign_id: UUID,
    platform: str,
) -> dict:
    """Retry publishing for a single platform (see ``_dispatch_publish_for_platform``).

    Tracks the connection it loads so a sign-out marks only those credentials,
    and a success clears a ``refresh_failed`` or ``signed_out`` mark (Story 34-33).
    """
    token = _loaded_connections.set(_PublishConnections())
    try:
        result = await _dispatch_publish_for_platform(db, campaign_id, platform)
        await _clear_marks_quietly(result)
        return result
    finally:
        _loaded_connections.reset(token)


async def _dispatch_publish_for_platform(
    db: AsyncSession,
    campaign_id: UUID,
    platform: str,
) -> dict:
    """
    Retry publishing for a single platform.
    Returns per-platform result dict with "success" or a formatted error string.
    ONLY this function (and dispatch_publish) may call decrypt_credential().
    """
    campaign = await get_campaign(db, campaign_id)
    if campaign is None:
        return {platform: f"campaign {campaign_id} not found"}
    if not is_platform_included(campaign, platform):
        # Story 34-20: a platform removed from the Campaign is never a destination.
        logger.info("dispatch_publish_for_platform: %s is not in campaign=%s, skipping", platform, campaign_id)
        return {platform: "skipped"}
    client_id = campaign.client_id  # A rollback empties the Campaign.
    connection = await get_connection_for_platform(db, client_id, platform)
    if not connection:
        if platform == Platform.youtube.value and await youtube_publish.settle(db, campaign_id):
            return {platform: "already_published"}
        return {platform: not_connected_message(platform)}
    _remember_loaded_connection(client_id, platform, connection)
    try:
        if platform in await get_published_platforms_for_campaign(db, campaign_id):
            return {platform: "already_published"}
        # A selectable format with no publisher yet is failed here, never
        # published as a feed post (Story 28.2).
        blocked = await _reject_unpublishable_format(db, campaign, platform)
        if blocked is not None:
            return {platform: blocked}
        if platform == Platform.youtube.value:
            return {platform: await youtube_publish.publish_short(db, campaign, connection)}
        creds_json = decrypt_credential(connection.encrypted_credentials)
        creds = json.loads(creds_json)
        if platform in ("wordpress", "wordpress-com", "webflow"):
            return {platform: await _send_blog(db, platform, creds, campaign)}
        elif platform == "x":
            # An active Video leg (Story 29.8) routes first: one active format
            # per platform (``_active_leg_with_format``), so at most one of
            # the video, multi-image, poll and thread branches applies.
            video_leg = await _active_x_video_leg(db, campaign_id)
            if video_leg is not None:
                creds = await _refresh_x_token_if_needed(creds, db, client_id)
                return {platform: await _publish_x_video(db, campaign, creds, video_leg)}
            # An active Multi-image leg (Story 28.4) routes through the
            # resumable engine first. The lookup is stray-safe, so a stray
            # multi_image row never hijacks an active feed, poll, or thread.
            multi_leg = await _active_x_multi_image_leg(db, campaign_id)
            if multi_leg is not None:
                creds = await _refresh_x_token_if_needed(creds, db, client_id)
                return {platform: await _publish_x_multi_image(db, campaign, creds, multi_leg)}
            # Poll detection runs at the TOP of the x branch, before the legacy
            # feed logic. A non-None (c, x, poll) leg is proof poll is the active
            # X format (one-active-row, Story 27.6), so route it through the
            # resumable engine and return, so a poll never also posts a feed tweet.
            poll_leg = await get_campaign_post(db, campaign_id, "x", PostFormat.poll.value)
            if poll_leg is not None:
                creds = await _refresh_x_token_if_needed(creds, db, client_id)
                return {platform: await _publish_x_poll(db, campaign, creds, poll_leg)}
            # Thread detection runs directly after the poll check, so a thread
            # never also posts a feed tweet. A non-None (c, x, thread) leg is proof
            # thread is the active X format (one-active-row, Story 27.6).
            thread_leg = await get_campaign_post(db, campaign_id, "x", PostFormat.thread.value)
            if thread_leg is not None:
                creds = await _refresh_x_token_if_needed(creds, db, client_id)
                return {platform: await _publish_x_thread(db, campaign, creds, thread_leg)}
            if not campaign.x_post:
                logger.debug("dispatch_publish_for_platform: skipping x (null x_post) campaign=%s", campaign_id)
                return {platform: "skipped"}
            x_overage = over_limit("x", campaign.x_post)
            if x_overage > 0:
                logger.warning("dispatch_publish_for_platform: x_post is %d chars over limit campaign=%s", x_overage, campaign_id)
                return {platform: "over_limit"}
            creds = await _refresh_x_token_if_needed(creds, db, client_id)
            return {platform: await _publish_x_feed(db, campaign, creds)}
        elif platform == "linkedin":
            # An active Video leg (Story 29.9) routes first: one active format
            # per platform, the video and its post text live on the leg.
            li_video_leg = await _active_linkedin_video_leg(db, campaign_id)
            if li_video_leg is not None:
                return {platform: await _publish_linkedin_video(db, campaign, creds, li_video_leg)}
            # An active Multi-image leg (Story 28.5) routes through the
            # resumable engine before the legacy feed logic (its caption lives
            # on the leg, not linkedin_post). The lookup is stray-safe.
            multi_leg = await _active_linkedin_multi_image_leg(db, campaign_id)
            if multi_leg is not None:
                return {platform: await _publish_linkedin_multi_image(db, campaign, creds, multi_leg)}
            # An active Poll leg (Story 28.8) also routes through the engine;
            # the poll lives on the leg, not linkedin_post.
            poll_leg = await _active_linkedin_poll_leg(db, campaign_id)
            if poll_leg is not None:
                return {platform: await _publish_linkedin_poll(db, campaign, creds, poll_leg)}
            # An active Document leg (Story 28.10): the PDF and commentary live
            # on the leg, not linkedin_post.
            document_leg = await _active_linkedin_document_leg(db, campaign_id)
            if document_leg is not None:
                return {platform: await _publish_linkedin_document(db, campaign, creds, document_leg)}
            if not campaign.linkedin_post:
                logger.debug("dispatch_publish_for_platform: skipping linkedin (null linkedin_post) campaign=%s", campaign_id)
                return {platform: "skipped"}
            li_overage = over_limit("linkedin", campaign.linkedin_post)
            if li_overage > 0:
                logger.warning("dispatch_publish_for_platform: linkedin_post is %d chars over limit campaign=%s", li_overage, campaign_id)
                return {platform: "over_limit"}
            return {platform: await _publish_linkedin_feed(db, campaign, creds)}
        elif platform == "instagram":
            # An active Reel leg (Story 29.4) is checked first: it routes through
            # the durable video engine and never falls through to a feed post.
            reel_leg = await _active_instagram_reel_leg(db, campaign_id)
            if reel_leg is not None:
                return {platform: await _publish_instagram_reel(db, campaign, creds, reel_leg)}
            # An active carousel leg (Story 28.3) routes through the resumable
            # engine before the legacy feed logic, so it never also posts a feed
            # image.
            carousel_leg = await _active_instagram_carousel_leg(db, campaign_id)
            if carousel_leg is not None:
                return {platform: await _publish_instagram_carousel(db, campaign, creds, carousel_leg)}
            # An active image Story leg (Story 28.6) likewise never falls
            # through to the feed post.
            story_leg = await _active_instagram_story_leg(db, campaign_id)
            if story_leg is not None:
                return {platform: await _publish_instagram_story(db, campaign, creds, story_leg)}
            if not campaign.image_url:
                logger.debug("dispatch_publish_for_platform: skipping instagram (no image_url) campaign=%s", campaign_id)
                return {platform: "skipped"}
            resolved_caption = campaign.instagram_caption or campaign.linkedin_post
            if not (resolved_caption or "").strip():
                logger.debug("dispatch_publish_for_platform: skipping instagram (no caption) campaign=%s", campaign_id)
                return {platform: "skipped"}
            ig_overage = over_limit("instagram", resolved_caption)
            if ig_overage > 0:
                logger.warning("dispatch_publish_for_platform: instagram caption is %d chars over limit campaign=%s", ig_overage, campaign_id)
                return {platform: "over_limit"}
            return {platform: await _publish_instagram_feed(db, campaign, creds, resolved_caption)}
        elif platform == "facebook_page":
            # An active photo Story leg (Story 28.7) routes through the
            # resumable engine before the legacy feed logic, so it never also
            # posts to the Page feed.
            # An active Reel leg (Story 29.6) routes the same way. The Page has
            # ONE active format (``_active_leg_with_format``), so at most one of
            # these branches applies.
            fb_reel_leg = await _active_facebook_reel_leg(db, campaign_id)
            if fb_reel_leg is not None:
                return {platform: await _publish_facebook_reel(db, campaign, creds, fb_reel_leg)}
            fb_story_leg = await _active_facebook_story_leg(db, campaign_id)
            if fb_story_leg is not None:
                return {platform: await _publish_facebook_story(db, campaign, creds, fb_story_leg)}
            resolved_message = campaign.facebook_post or campaign.linkedin_post
            if not (resolved_message or "").strip():
                logger.debug("dispatch_publish_for_platform: skipping facebook_page (no message) campaign=%s", campaign_id)
                return {platform: "skipped"}
            fb_overage = over_limit("facebook_page", resolved_message)
            if fb_overage > 0:
                logger.warning("dispatch_publish_for_platform: facebook_post is %d chars over limit campaign=%s", fb_overage, campaign_id)
                return {platform: "over_limit"}
            return {platform: await _publish_facebook_feed(db, campaign, creds, resolved_message)}
        elif platform == "threads":
            creds = await _refresh_threads_token_if_needed(creds, db, client_id)
            # An active Threads Video or Carousel leg (Story 29.10; one active
            # format per platform) routes through the durable engine first and
            # never falls through to a text post. The continuation of a
            # processing publish comes back through this same branch.
            th_media_leg = await _active_threads_media_leg(db, campaign_id)
            if th_media_leg is not None:
                return {platform: await _publish_threads_media(db, campaign, creds, th_media_leg)}
            resolved_text = campaign.threads_post or campaign.x_post
            if not (resolved_text or "").strip():
                logger.debug("dispatch_publish_for_platform: skipping threads (no text) campaign=%s", campaign_id)
                return {platform: "skipped"}
            th_overage = over_limit("threads", resolved_text)
            if th_overage > 0:
                logger.warning("dispatch_publish_for_platform: threads_post is %d chars over limit campaign=%s", th_overage, campaign_id)
                return {platform: "over_limit"}
            return {platform: await _publish_threads_feed(db, campaign, creds, resolved_text)}
        elif platform == "github_pages":
            await _publish_github(campaign, creds, db)
        return {platform: "success"}
    except Exception as exc:
        logger.error(
            "Retry publish failed platform=%s campaign=%s: %s",
            platform,
            campaign_id,
            exc,
            exc_info=not isinstance(exc, PlatformError),
        )
        if isinstance(exc, SQLAlchemyError):
            await _rollback_quietly(db)
        await _note_signed_out(db, client_id, platform, exc)
        return {platform: failure_result(exc)}


def connected_publish_targets(
    names: list[str], platforms: list[str] | None = None, excluded=None,
) -> list[str]:
    """The connected platforms a publish posts to, from the connection names.

    Requested platforms, or with none requested every connection except GitHub
    Pages (it has its own worker); WordPress preferred over WordPress.com.
    ``excluded`` (Story 34-20, the Campaign's removed platforms) always drops
    out, even when a requested list names it.
    """
    platforms = as_connected(platforms or [], names)
    names = [n for n in names if n in platforms] if platforms else [n for n in names if n != "github_pages"]
    if excluded:
        names = [n for n in names if n not in excluded]
    if "wordpress" in names and "wordpress-com" in names:
        names = [n for n in names if n != "wordpress-com"]
    return names


def _connection_names(connections) -> list[str]:
    return [getattr(c.platform, "value", c.platform) for c in connections]


async def not_taking_part(db: AsyncSession, campaign, names: list[str], platforms: list[str] | None) -> frozenset[str]:
    """The platforms the user removed, and a connected YouTube that has no Short in this Campaign (Story 32-5).

    YouTube has no Post, so "every connected platform" does not mean it before somebody adds a Short. Named, it
    stays: the readiness gate then says what is missing.
    """
    removed = excluded_platforms(campaign)
    youtube = Platform.youtube.value
    if youtube not in names or youtube in removed or youtube in (platforms or []):
        return removed
    has_short = await get_campaign_post(db, campaign.id, youtube, PostFormat.short.value) is not None
    return removed if has_short else removed | {youtube}


async def connections_taking_part(db: AsyncSession, campaign, connections, platforms: list[str] | None) -> list:
    """The connections without a YouTube that has no Short here: it counts as not connected, never as removed."""
    names = _connection_names(connections)
    idle = await not_taking_part(db, campaign, names, platforms) - excluded_platforms(campaign)
    return [connection for name, connection in zip(names, connections) if name not in idle]


def named_without_connection(names: list[str], platforms: list[str] | None, excluded=()) -> list[str]:
    """The platforms a publish names that are neither connected nor removed from the Campaign."""
    return [p for p in as_connected(platforms or [], names) if p not in names and p not in excluded]


async def results_without_connection(db: AsyncSession, campaign, platforms: list[str] | None) -> dict[str, str]:
    """A result for each platform this publish names that nothing can be sent to. One whose post is out has it already."""
    names = _connection_names(await get_connections_for_client(db, campaign.client_id))
    missing = named_without_connection(names, platforms, excluded_platforms(campaign))
    out = await get_published_platforms_for_campaign(db, campaign.id) if missing else ()
    return {p: not_connected_message(p) for p in missing if p not in out}


async def resolve_publish_targets(db: AsyncSession, campaign, platforms: list[str] | None) -> list[str]:
    """The platforms ``dispatch_publish`` will post to for this request, by the same rules.

    Requested platforms (or every connection except GitHub Pages), WordPress
    preferred over WordPress.com, and without the platforms already reached. Kept on the job so crash recovery knows what the run was for.
    """
    connected = _connection_names(await get_connections_for_client(db, campaign.client_id))
    names = connected_publish_targets(
        connected, platforms, await not_taking_part(db, campaign, connected, platforms),
    )
    return sorted(set(names) - await get_published_platforms_for_campaign(db, campaign.id))


async def nothing_left_to_publish(db: AsyncSession, campaign, platforms: list[str] | None) -> bool:
    """True when the user's removals leave this publish with no destination (Story 34-20).

    Only removals count: a request that reaches nothing for another reason
    (no connection, say) keeps its own message. Publish now, schedule and
    reschedule refuse such a request with ``NOTHING_INCLUDED_MESSAGE``.
    """
    excluded = excluded_platforms(campaign)
    if not excluded:
        return False
    names = _connection_names(
        await connections_taking_part(db, campaign, await get_connections_for_client(db, campaign.client_id), platforms)
    )
    return bool(connected_publish_targets(names, platforms)) and not connected_publish_targets(
        names, platforms, excluded
    )


async def dispatch_publish(
    db: AsyncSession, campaign_id: UUID, job_id: UUID, platforms: list[str] | None = None,
    *, fire_time_gate: bool = False,
) -> dict:
    """Publish to connected platforms (see ``_dispatch_publish``).

    Tracks the connections it loads so a sign-out marks only those credentials,
    and each success clears a ``refresh_failed`` or ``signed_out`` mark (Story 34-33).
    """
    token = _loaded_connections.set(_PublishConnections())
    results: dict[str, str] = {}
    waiting: set[str] = set()
    started: list[str] = []
    try:
        try:
            results = await _dispatch_publish(
                db, campaign_id, job_id, platforms, fire_time_gate=fire_time_gate, results=results, waiting=waiting,
                started=started,
            )
        except Exception:
            if not results and not started:
                raise  # Nothing was sent.
            # What went out stays known. The post it stopped at may be live. Nothing was sent to the ones after it.
            logger.error("dispatch_publish: stopped part way campaign=%s", campaign_id, exc_info=True)
            for platform in waiting - set(results):
                results[platform] = PUBLISH_OUTCOME_UNKNOWN_RESULT if platform in started else INTERRUPTED_RESULT
        await _clear_marks_quietly(results)
        return results
    finally:
        _loaded_connections.reset(token)


async def _dispatch_publish(
    db: AsyncSession, campaign_id: UUID, job_id: UUID, platforms: list[str] | None = None,
    *, fire_time_gate: bool = False, results: dict[str, str], waiting: set[str], started: list[str],
) -> dict:
    """
    Publish to connected platforms. Returns per-platform results dict.
    If platforms is non-empty, only those platforms are targeted.
    ``results``, ``waiting`` (the platforms to send to) and ``started`` (those it got to)
    are filled for the caller, who still has them when this raises.
    ONLY this function may call decrypt_credential().
    Decrypted credentials never leave this function's scope and are never logged.
    """
    campaign = await get_campaign(db, campaign_id)
    if campaign is None:
        logger.error("dispatch_publish: campaign %s not found", campaign_id)
        return {"error": f"campaign {campaign_id} not found"}
    if platforms is None:
        platforms = []
    client_id = campaign.client_id  # A rollback empties the Campaign and the connections.
    connections = await get_connections_for_client(db, client_id)
    # One rule for every publish path (connected_publish_targets): requested
    # platforms or every connection but GitHub Pages (it has its own worker),
    # WordPress preferred over WordPress.com, and never a platform the user
    # removed from this Campaign (Story 34-20), even when requested.
    named = list(zip(_connection_names(connections), connections))
    removed = excluded_platforms(campaign)
    connected = [name for name, _ in named]
    targets = set(connected_publish_targets(
        connected, platforms, await not_taking_part(db, campaign, connected, platforms)
    ))
    # Never again to a platform where the post is out. A re-publish (Campaign already published) leaves
    # it out of the results; a first publish names it, because the Campaign status counts every platform.
    campaign_status = campaign.status if isinstance(campaign.status, str) else campaign.status.value
    published = await get_published_platforms_for_campaign(db, campaign_id)
    skip_platforms = published & targets
    if campaign_status != "published":
        results.update(dict.fromkeys(skip_platforms, "already_published"))
    # Nor where it may be out. The routes refuse this, but a schedule can be older than the
    # moment its platform came back into the Campaign. Only a person's retry sends it again.
    last = await get_last_publish_results(db, campaign_id)
    # Under both names of WordPress: the client may have switched, and the question stays with the old one.
    unknown = set()
    for p in targets - skip_platforms:
        if names := [n for n in same_destination(p) if last.get(n) == PUBLISH_OUTCOME_UNKNOWN_RESULT]:
            unknown.add(p)
            results.update(dict.fromkeys(names, PUBLISH_OUTCOME_UNKNOWN_RESULT))
    waiting.update(targets - skip_platforms - unknown)
    # Named, and disconnected since: its post says so instead of going missing.
    missing = named_without_connection([name for name, _ in named], platforms, removed)
    results.update({p: not_connected_message(p) for p in missing if p not in published})
    if Platform.youtube.value in set(missing) - published and await youtube_publish.settle(db, campaign_id):
        results[Platform.youtube.value] = "already_published"
    last_x_publish_time = 0.0
    last_linkedin_publish_time = 0.0
    # Epic 29 retro FN-6: the worker re-runs the pre-publish gate at fire time
    # (content and selection rules; the video fit check is skipped by design).
    # A leg that no longer passes is failed with its plain message and never
    # posts; the other legs publish as usual.
    gate_blocked: dict[str, tuple[str, str]] = {}
    if fire_time_gate:
        from app.services.pre_publish_validation import validate_campaign_for_publish

        for violation in await validate_campaign_for_publish(
            db, campaign_id, platforms=as_connected(platforms, targets) or None, fire_time=True,
            excluded=removed,
        ):
            gate_blocked[violation["platform"]] = (
                violation["post_format"], " ".join(violation["messages"]),
            )

    for platform, conn in named:
        if platform not in targets:
            continue
        if platform in skip_platforms:
            logger.info("dispatch_publish: skipping %s (already published) campaign=%s", platform, campaign_id)
            continue
        if platform in unknown:
            logger.warning("dispatch_publish: %s waits for a person, its last result is unknown campaign=%s", platform, campaign_id)
            continue
        if platform == Platform.youtube.value and platform in gate_blocked and await youtube_publish.settle(db, campaign_id):
            results[platform] = "already_published"  # nothing that is wrong now changes that YouTube has the video
            continue
        if platform in gate_blocked:
            blocked_format, message = gate_blocked[platform]
            logger.warning("dispatch_publish: %s failed the fire-time gate campaign=%s", platform, campaign_id)
            try:
                await set_publish_failure(
                    db, campaign_id=campaign_id, platform=platform, post_format=blocked_format, reason=message,
                )
            except Exception:
                logger.warning("could not record the fire-time gate failure platform=%s", platform, exc_info=True)
            results[platform] = message
            continue
        started.append(platform)
        try:
            # A rollback for the platform before this one empties both.
            await _reload_if_expired(db, campaign)
            await _reload_if_expired(db, conn)
            _remember_loaded_connection(client_id, platform, conn)
            # A selectable format with no publisher yet is failed here, never
            # published as a feed post (Story 28.2).
            blocked = await _reject_unpublishable_format(db, campaign, platform)
            if blocked is not None:
                results[platform] = blocked
                continue

            if platform == Platform.youtube.value:
                results[platform] = await youtube_publish.publish_short(db, campaign, conn)
                continue

            creds_json = decrypt_credential(conn.encrypted_credentials)
            creds = json.loads(creds_json)

            if platform in ("wordpress", "wordpress-com", "webflow"):
                results[platform] = await _send_blog(db, platform, creds, campaign)
                continue

            elif platform == "x":
                # An active Video leg (Story 29.8) routes first (one active
                # format per platform, stray-safe), before multi-image, poll
                # and thread.
                video_leg = await _active_x_video_leg(db, campaign_id)
                if video_leg is not None:
                    creds = await _refresh_x_token_if_needed(creds, db, client_id)
                    results[platform] = await _publish_x_video(db, campaign, creds, video_leg)
                    continue
                # An active Multi-image leg (Story 28.4) routes through the
                # resumable engine first; the lookup is stray-safe.
                multi_leg = await _active_x_multi_image_leg(db, campaign_id)
                if multi_leg is not None:
                    creds = await _refresh_x_token_if_needed(creds, db, client_id)
                    results[platform] = await _publish_x_multi_image(db, campaign, creds, multi_leg)
                    continue
                # Poll detection runs at the TOP of the x branch, before the
                # legacy feed logic. A non-None (c, x, poll) leg is proof poll is
                # the active X format (one-active-row, Story 27.6), so route it
                # through the resumable engine and continue, so a poll never also
                # posts a feed tweet.
                poll_leg = await get_campaign_post(db, campaign_id, "x", PostFormat.poll.value)
                if poll_leg is not None:
                    creds = await _refresh_x_token_if_needed(creds, db, client_id)
                    results[platform] = await _publish_x_poll(db, campaign, creds, poll_leg)
                    continue
                # Thread detection runs directly after the poll check, so a thread
                # never also posts a feed tweet. A non-None (c, x, thread) leg is
                # proof thread is the active X format (one-active-row, Story 27.6).
                thread_leg = await get_campaign_post(db, campaign_id, "x", PostFormat.thread.value)
                if thread_leg is not None:
                    creds = await _refresh_x_token_if_needed(creds, db, client_id)
                    results[platform] = await _publish_x_thread(db, campaign, creds, thread_leg)
                    continue
                if not campaign.x_post:
                    logger.debug("dispatch_publish: skipping x (null x_post) campaign=%s", campaign_id)
                    results[platform] = "skipped"
                    continue
                x_overage = over_limit("x", campaign.x_post)
                if x_overage > 0:
                    logger.warning("dispatch_publish: x_post is %d chars over limit campaign=%s", x_overage, campaign_id)
                    results[platform] = "over_limit"
                    continue
                creds = await _refresh_x_token_if_needed(creds, db, client_id)
                now = asyncio.get_running_loop().time()
                if last_x_publish_time and now - last_x_publish_time < 2.0:
                    await asyncio.sleep(2.0 - (now - last_x_publish_time))
                results[platform] = await _publish_x_feed(db, campaign, creds)
                last_x_publish_time = asyncio.get_running_loop().time()
                continue

            elif platform == "linkedin":
                # An active Video leg (Story 29.9) routes first (one active
                # format per platform), with the same 5 second LinkedIn stagger.
                li_video_leg = await _active_linkedin_video_leg(db, campaign_id)
                if li_video_leg is not None:
                    now = asyncio.get_running_loop().time()
                    if last_linkedin_publish_time and now - last_linkedin_publish_time < 5.0:
                        await asyncio.sleep(5.0 - (now - last_linkedin_publish_time))
                    results[platform] = await _publish_linkedin_video(db, campaign, creds, li_video_leg)
                    last_linkedin_publish_time = asyncio.get_running_loop().time()
                    continue
                # An active Multi-image leg (Story 28.5) routes through the
                # resumable engine before the legacy feed logic, with the same
                # 5 second LinkedIn stagger. The lookup is stray-safe.
                multi_leg = await _active_linkedin_multi_image_leg(db, campaign_id)
                if multi_leg is not None:
                    now = asyncio.get_running_loop().time()
                    if last_linkedin_publish_time and now - last_linkedin_publish_time < 5.0:
                        await asyncio.sleep(5.0 - (now - last_linkedin_publish_time))
                    results[platform] = await _publish_linkedin_multi_image(db, campaign, creds, multi_leg)
                    last_linkedin_publish_time = asyncio.get_running_loop().time()
                    continue
                # An active Poll leg (Story 28.8): same engine route and stagger.
                poll_leg = await _active_linkedin_poll_leg(db, campaign_id)
                if poll_leg is not None:
                    now = asyncio.get_running_loop().time()
                    if last_linkedin_publish_time and now - last_linkedin_publish_time < 5.0:
                        await asyncio.sleep(5.0 - (now - last_linkedin_publish_time))
                    results[platform] = await _publish_linkedin_poll(db, campaign, creds, poll_leg)
                    last_linkedin_publish_time = asyncio.get_running_loop().time()
                    continue
                # An active Document leg (Story 28.10): same engine route and stagger.
                document_leg = await _active_linkedin_document_leg(db, campaign_id)
                if document_leg is not None:
                    now = asyncio.get_running_loop().time()
                    if last_linkedin_publish_time and now - last_linkedin_publish_time < 5.0:
                        await asyncio.sleep(5.0 - (now - last_linkedin_publish_time))
                    results[platform] = await _publish_linkedin_document(db, campaign, creds, document_leg)
                    last_linkedin_publish_time = asyncio.get_running_loop().time()
                    continue
                if not campaign.linkedin_post:
                    logger.debug("dispatch_publish: skipping linkedin (null linkedin_post) campaign=%s", campaign_id)
                    results[platform] = "skipped"
                    continue
                li_overage = over_limit("linkedin", campaign.linkedin_post)
                if li_overage > 0:
                    logger.warning("dispatch_publish: linkedin_post is %d chars over limit campaign=%s", li_overage, campaign_id)
                    results[platform] = "over_limit"
                    continue
                now = asyncio.get_running_loop().time()
                if last_linkedin_publish_time and now - last_linkedin_publish_time < 5.0:
                    await asyncio.sleep(5.0 - (now - last_linkedin_publish_time))
                results[platform] = await _publish_linkedin_feed(db, campaign, creds)
                last_linkedin_publish_time = asyncio.get_running_loop().time()
                continue

            elif platform == "instagram":
                # An active Reel leg (Story 29.4) is checked first: it routes
                # through the durable video engine and never falls through to
                # a feed post.
                reel_leg = await _active_instagram_reel_leg(db, campaign_id)
                if reel_leg is not None:
                    results[platform] = await _publish_instagram_reel(db, campaign, creds, reel_leg)
                    continue
                # An active carousel leg (Story 28.3) routes through the
                # resumable engine before the legacy feed logic, so it never
                # also posts a feed image.
                carousel_leg = await _active_instagram_carousel_leg(db, campaign_id)
                if carousel_leg is not None:
                    results[platform] = await _publish_instagram_carousel(db, campaign, creds, carousel_leg)
                    continue
                # An active image Story leg (Story 28.6) likewise never falls
                # through to the feed post.
                story_leg = await _active_instagram_story_leg(db, campaign_id)
                if story_leg is not None:
                    results[platform] = await _publish_instagram_story(db, campaign, creds, story_leg)
                    continue
                if not campaign.image_url:
                    logger.debug("dispatch_publish: skipping instagram (no image_url) campaign=%s", campaign_id)
                    results[platform] = "skipped"
                    continue
                resolved_caption = campaign.instagram_caption or campaign.linkedin_post
                if not (resolved_caption or "").strip():
                    logger.debug("dispatch_publish: skipping instagram (no caption) campaign=%s", campaign_id)
                    results[platform] = "skipped"
                    continue
                ig_overage = over_limit("instagram", resolved_caption)
                if ig_overage > 0:
                    logger.warning("dispatch_publish: instagram caption is %d chars over limit campaign=%s", ig_overage, campaign_id)
                    results[platform] = "over_limit"
                    continue
                results[platform] = await _publish_instagram_feed(db, campaign, creds, resolved_caption)
                continue

            elif platform == "facebook_page":
                # An active photo Story leg (Story 28.7) routes through the
                # resumable engine before the legacy feed logic, so it never
                # also posts to the Page feed.
                # An active Reel leg (Story 29.6) routes the same way; the Page
                # has ONE active format, so at most one branch applies.
                fb_reel_leg = await _active_facebook_reel_leg(db, campaign_id)
                if fb_reel_leg is not None:
                    results[platform] = await _publish_facebook_reel(db, campaign, creds, fb_reel_leg)
                    continue
                fb_story_leg = await _active_facebook_story_leg(db, campaign_id)
                if fb_story_leg is not None:
                    results[platform] = await _publish_facebook_story(db, campaign, creds, fb_story_leg)
                    continue
                resolved_message = campaign.facebook_post or campaign.linkedin_post
                if not (resolved_message or "").strip():
                    logger.debug("dispatch_publish: skipping facebook_page (no message) campaign=%s", campaign_id)
                    results[platform] = "skipped"
                    continue
                fb_overage = over_limit("facebook_page", resolved_message)
                if fb_overage > 0:
                    logger.warning("dispatch_publish: facebook_post is %d chars over limit campaign=%s", fb_overage, campaign_id)
                    results[platform] = "over_limit"
                    continue
                results[platform] = await _publish_facebook_feed(db, campaign, creds, resolved_message)
                continue

            elif platform == "threads":
                creds = await _refresh_threads_token_if_needed(creds, db, client_id)
                # Story 29.10: an active Threads Video or Carousel leg goes to
                # the durable engine first, never to the text post below.
                th_media_leg = await _active_threads_media_leg(db, campaign_id)
                if th_media_leg is not None:
                    results[platform] = await _publish_threads_media(db, campaign, creds, th_media_leg)
                    continue
                resolved_text = campaign.threads_post or campaign.x_post
                if not (resolved_text or "").strip():
                    logger.debug("dispatch_publish: skipping threads (no text) campaign=%s", campaign_id)
                    results[platform] = "skipped"
                    continue
                th_overage = over_limit("threads", resolved_text)
                if th_overage > 0:
                    logger.warning("dispatch_publish: threads_post is %d chars over limit campaign=%s", th_overage, campaign_id)
                    results[platform] = "over_limit"
                    continue
                results[platform] = await _publish_threads_feed(db, campaign, creds, resolved_text)
                continue

            elif platform == "github_pages":
                github_result = await _publish_github(campaign, creds, db)
                if isinstance(github_result, dict) and github_result.get("status") == "low_confidence":
                    logger.warning(
                        "GitHub publish skipped â€” low confidence path for campaign=%s: %s",
                        campaign_id,
                        github_result.get("message", ""),
                    )
                    results[platform] = "low_confidence"
                    continue

            results[platform] = "success"

        except Exception as exc:
            logger.error(
                "Publish failed for platform=%s campaign=%s: %s",
                platform,
                campaign_id,
                exc,
                exc_info=True,
            )
            results[platform] = failure_result(exc)
            if isinstance(exc, SQLAlchemyError):
                await _rollback_quietly(db)  # So that the next platform still goes out.
            await _note_signed_out(db, client_id, platform, exc)

    # If all platforms were already published (nothing dispatched), treat as success.
    if not results and skip_platforms:
        return {p: "already_published" for p in skip_platforms}
    return results
