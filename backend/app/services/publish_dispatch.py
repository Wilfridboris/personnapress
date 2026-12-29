"""Typed publish-dispatch contract and step registry (Story 27.3).

Defines the typed step-result contract (``PublishStepResult``) and a
``(platform, post_format)`` step registry keyed by canonical enum values only.
Registers one reference step ``(x, feed)`` proving the contract end to end.

This is the foundation only. It does NOT rewire the live ``dispatch_publish``
if/elif chain (that migration is Story 27.5), and it adds no new X publish
behavior (poll/thread steps are Stories 27.9/27.10). Integration steps hit one
external API, hold no orchestration/retry/state, and never write
``campaign_posts`` (the orchestrator owns capture).
"""
import asyncio
import base64
import hashlib
import json
import logging
import math
import re
import zlib
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

import httpx
from sqlalchemy.exc import SQLAlchemyError

from app.core.exceptions import PlatformError
from app.core.safe_fetch import (
    BLOCKED_ADDRESS,
    MEDIA_FETCH_MAX_IMAGE_BYTES,
    NOT_ALLOWED,
    TOO_LARGE,
    MediaFetchError,
    fetch_media,
)
from app.db.repositories.models import PostFormat, Platform
from app.integrations import linkedin as linkedin_integration
from app.integrations import meta as meta_integration
from app.integrations.meta import FacebookVideoKind
from app.integrations.public_request import was_nothing_public
from app.integrations import supabase_storage
from app.integrations import twitter as twitter_integration
from app.services import video_publish
from app.services.post_formats import platform_display_name
from app.services.publish_results import OUTCOME_UNKNOWN_RESULT, publish_result_message, says_duplicate
from app.services.video_cover import CoverFileError, load_cover
from app.services.document_render import DOCUMENT_BUCKET as DOCUMENT_STORAGE_BUCKET
from app.services.platform_limits import (
    LINKEDIN_DOCUMENT_MAX_BYTES,
    LINKEDIN_DOCUMENT_MAX_PAGES,
    LINKEDIN_MULTI_IMAGE_FORMATS,
    LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES,
    LINKEDIN_MULTI_IMAGE_MAX_PIXELS,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublishStepResult:
    """The typed result every integration step returns.

    ``ref`` is the external reference (e.g. a tweet id). ``extra`` carries any
    step-specific detail the orchestrator may want, defaulting to an empty dict.
    Never a bare string/list/dict.
    """

    ref: str
    extra: dict = field(default_factory=dict)


# A publish step is an async callable yielding a typed PublishStepResult.
PublishStep = Callable[..., Awaitable[PublishStepResult]]


class StepNotRegisteredError(Exception):
    """Raised when no publish step is registered for a (platform, post_format)."""

    def __init__(self, platform: str, post_format: PostFormat):
        self.platform = platform
        self.post_format = post_format
        super().__init__(
            f"No publish step registered for platform {platform} and post format {post_format.value}"
        )


# The registry: (canonical platform value string, PostFormat) -> step callable.
STEP_REGISTRY: dict[tuple[str, PostFormat], PublishStep] = {}


def _canonical_platform(platform: "str | Platform") -> str:
    """Normalize a platform key to its canonical value string.

    Accepts either a ``Platform`` enum member or its value string so callers
    cannot silently miss the registry by passing the enum instead of ``.value``.
    """
    return platform.value if isinstance(platform, Platform) else platform


def register_step(platform: "str | Platform", post_format: PostFormat) -> Callable[[PublishStep], PublishStep]:
    """Decorator registering a publish step under a canonical (platform, format) key.

    Keys are canonical values only: a ``Platform`` value string plus a
    ``PostFormat`` member, never arbitrary raw strings. Registering a second step
    for the same key raises, keeping the registry a single source of truth.
    """
    key = (_canonical_platform(platform), post_format)
    if key in STEP_REGISTRY:
        raise ValueError(f"A publish step is already registered for {key}")

    def decorator(step: PublishStep) -> PublishStep:
        STEP_REGISTRY[key] = step
        return step

    return decorator


def resolve_step(platform: "str | Platform", post_format: PostFormat) -> PublishStep:
    """Return the step registered for ``(platform, post_format)``.

    Accepts a ``Platform`` enum member or its value string. Raises
    ``StepNotRegisteredError`` when no step is registered for the pair.
    """
    canonical = _canonical_platform(platform)
    step = STEP_REGISTRY.get((canonical, post_format))
    if step is None:
        raise StepNotRegisteredError(canonical, post_format)
    return step


# ---------------------------------------------------------------------------
# Engine guarantees (engine hardening, before Epic 29)
# ---------------------------------------------------------------------------

# Result tokens the format publishers return to the dispatcher. Like
# "over_limit", they are machine tokens the frontend maps to plain copy.
PUBLISH_IN_PROGRESS_RESULT = "already_publishing"
PUBLISH_OUTCOME_UNKNOWN_RESULT = OUTCOME_UNKNOWN_RESULT
# Story 29.3: the leg is uploading or the platform is still processing it; a
# continuation of the same durable job is scheduled. Neutral and in flight.
PUBLISH_PROCESSING_RESULT = "processing"

PUBLISH_IN_PROGRESS_MESSAGE = (
    "This post is already being published. Wait a few minutes, then check the result."
)


def publish_outcome_unknown_message(platform: str) -> str:
    """Plain reason recorded on a leg whose final post step has an unknown outcome."""
    return publish_result_message(platform, OUTCOME_UNKNOWN_RESULT, began=True)


def publish_already_there_message(platform: str) -> str:
    """The reason when the post was sent before with an unknown result, and now refused as a duplicate."""
    name = platform_display_name(platform)
    return (
        f"{name} says it already has this post, so it is most likely live. Check your {name} account. "
        "If the post is there, choose It is live. If it is not, change the text, then choose Post again anyway."
    )


class PublishHalted(Exception):
    """Base for engine stops that are NOT a platform failure of the step itself.

    Publishers catch it before their generic handlers and return its
    ``result`` token instead of their usual failure reason.
    """

    result: str = ""


class PublishAlreadyRunningError(PublishHalted):
    """Another run holds the run-level claim on this leg. Nothing was posted."""

    result = PUBLISH_IN_PROGRESS_RESULT

    def __init__(self, message: str = PUBLISH_IN_PROGRESS_MESSAGE):
        super().__init__(message)
        self.message = message


class PublishContinuationScheduled(PublishHalted):
    """The run stopped on purpose to continue later (Story 29.3).

    Raised by the engine when a processing wait is still running after its
    inline slice, or a chunked upload used up its time budget. Progress, the
    chunk checkpoint, and ``meta.publish_continuation`` (when to run again)
    are already persisted and the claim is released, so the worker is free.
    Publishers return ``"processing"``: a neutral, in-flight result that never
    fails the leg; the worker keeps the same ``jobs`` record ``in_progress``
    and schedules its continuation through APScheduler.
    """

    result = PUBLISH_PROCESSING_RESULT

    def __init__(self, *, step: str, kind: str, run_at_epoch: float):
        self.step = step
        self.kind = kind
        self.run_at_epoch = run_at_epoch
        self.message = "processing"
        super().__init__(self.message)


class PublishOutcomeUnknownError(PublishHalted):
    """A non-idempotent step was started and its outcome is unknown.

    The post may be live. The engine keeps the attempt marker; only an
    explicit "post again anyway" confirmation (which clears the marker), the
    customer's word that it is live, or a reconcile that settles the outcome
    ends it. ``already_there``: the platform refused a post that was sent
    before as a duplicate.
    """

    result = PUBLISH_OUTCOME_UNKNOWN_RESULT

    def __init__(self, platform: str, step: str, *, already_there: bool = False):
        self.platform = platform
        self.step = step
        self.message = (publish_already_there_message if already_there else publish_outcome_unknown_message)(platform)
        super().__init__(self.message)


class PublishStoppedError(Exception):
    """PersonPress did not send the post, or knows it was refused. ``message`` is plain language."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class ReconcileResult:
    """What a reconcile callable learned about a step whose outcome was unknown.

    ``posted`` with a ``ref``: the post exists; the engine records the ref and
    stamps the leg published. ``not_posted``: the platform confirms nothing
    was created, so the engine may run the step again without confirmation.
    A reconcile that cannot tell returns None.
    """

    posted: bool
    ref: Optional[str] = None

    @classmethod
    def found(cls, ref: str) -> "ReconcileResult":
        return cls(posted=True, ref=ref)

    @classmethod
    def not_created(cls) -> "ReconcileResult":
        return cls(posted=False)


PublishReconcile = Callable[..., Awaitable[Optional[ReconcileResult]]]
RECONCILE_REGISTRY: dict[tuple[str, PostFormat], PublishReconcile] = {}


def register_reconcile(platform: "str | Platform", post_format: PostFormat) -> Callable[[PublishReconcile], PublishReconcile]:
    """Register the optional reconcile callable for a ``(platform, format)`` step.

    It receives exactly the kwargs the non-idempotent step was (or would be)
    called with, after ref injection, and returns a ``ReconcileResult`` or None.
    It must only READ from the platform and never raise for "cannot tell".
    """
    key = (_canonical_platform(platform), post_format)
    if key in RECONCILE_REGISTRY:
        raise ValueError(f"A reconcile callable is already registered for {key}")

    def decorator(fn: PublishReconcile) -> PublishReconcile:
        RECONCILE_REGISTRY[key] = fn
        return fn

    return decorator


def resolve_reconcile(platform: "str | Platform", post_format: PostFormat) -> Optional[PublishReconcile]:
    """Return the registered reconcile callable for the pair, or None."""
    return RECONCILE_REGISTRY.get((_canonical_platform(platform), post_format))


# Transport errors where the request provably never reached the platform.
_NOT_SENT_TRANSPORT_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.UnsupportedProtocol,
    httpx.ProxyError,
)


# Errors of PersonPress itself: it stopped before it sent anything, or its own database did not answer.
_OWN_ERRORS = (StepNotRegisteredError, PublishStoppedError, MediaFetchError, CoverFileError, SQLAlchemyError)
# Graph codes "unknown error" and "service temporarily unavailable". Meta sends them with a 4xx too.
_GRAPH_UNCLEAR_CODES = frozenset({-1, 1, 2})
# Clear refusals that Graph marks ``is_transient`` because a later try can work: rate limits.
_GRAPH_RATE_LIMIT_CODES = frozenset({4, 17, 32, 613})


def is_outcome_unknown(exc: BaseException) -> bool:
    """True when a failed post call may still have created the post.

    Everything that goes wrong once the request is on its way is unknown,
    except what surely left no post (a normal retry is safe): a 4xx with a
    clear refusal, rate limits included; a request that never left (connect
    errors); every error from before the request that makes the post public
    (``nothing_public_yet``); and the errors of PersonPress itself. A 408, and
    a Graph error that says it is unclear or temporary, are no clear refusal.
    """
    if was_nothing_public(exc) or isinstance(exc, _NOT_SENT_TRANSPORT_ERRORS + _OWN_ERRORS):
        return False
    if not isinstance(exc, PlatformError):
        return True
    status = exc.status_code or 0
    if status == 0:
        return False  # Raised by PersonPress without a request.
    if not 400 <= status < 500 or status == 408:
        return True
    code = getattr(exc, "graph_code", None)
    if code in _GRAPH_UNCLEAR_CODES:
        return True
    return getattr(exc, "is_transient", False) is True and status != 429 and code not in _GRAPH_RATE_LIMIT_CODES


_FACEBOOK_DUPLICATE_CODE = 506


def is_duplicate_refusal(exc: BaseException) -> bool:
    """True when the platform refused the post because it already has the same one."""
    if not isinstance(exc, PlatformError) or not 400 <= (exc.status_code or 0) < 500:
        return False
    return getattr(exc, "graph_code", None) == _FACEBOOK_DUPLICATE_CODE or says_duplicate(
        f"{exc.words or exc.message} {getattr(exc, 'graph_text', '')}"
    )


@register_step(Platform.x.value, PostFormat.feed)
async def x_feed_step(access_token: str, text: str) -> PublishStepResult:
    """Reference step: publish a feed post to X.

    Wraps ``twitter_integration.create_tweet`` (one external API call) and lifts
    the bare tweet id into the typed ``PublishStepResult``. Holds no
    orchestration/retry/state and writes nothing to ``campaign_posts``.
    """
    tweet_id = await twitter_integration.create_tweet(access_token, text)
    return PublishStepResult(ref=tweet_id)


@register_step(Platform.x.value, PostFormat.poll)
async def x_poll_step(
    access_token: str,
    text: str,
    options: list[str],
    duration_minutes: int,
) -> PublishStepResult:
    """Publish a poll to X (Story 27.9).

    Thin step: wraps ``twitter_integration.create_poll_tweet`` (one external API
    call posting the question, options, and duration) and lifts the bare tweet id
    into the typed ``PublishStepResult``. Holds no orchestration/retry/state and
    writes nothing to ``campaign_posts`` (the engine owns capture).
    """
    tweet_id = await twitter_integration.create_poll_tweet(
        access_token, text, options, duration_minutes
    )
    return PublishStepResult(ref=tweet_id)


@register_step(Platform.x.value, PostFormat.thread)
async def x_thread_step(
    access_token: str,
    text: str,
    in_reply_to_tweet_id: str | None = None,
) -> PublishStepResult:
    """Publish one post of an X thread (Story 27.10).

    Thin step: wraps ``twitter_integration.create_tweet`` (one external API call)
    and lifts the bare tweet id into the typed ``PublishStepResult``. Reply
    chaining is the engine's job: ``run_resumable_publish`` injects the prior
    completed step's ref as ``in_reply_to_tweet_id`` (None for the root post).
    Holds no orchestration/retry/state and writes nothing to ``campaign_posts``.
    """
    tweet_id = await twitter_integration.create_tweet(
        access_token, text, in_reply_to_tweet_id=in_reply_to_tweet_id
    )
    return PublishStepResult(ref=tweet_id)


# Instagram Carousel container readiness (Story 28.3). Meta recommends checking a
# container's status once per minute for no more than 5 minutes. Image
# carousels usually finish within seconds, so the first check is immediate and
# each later check waits one minute: at most 5 checks over 4 minutes.
INSTAGRAM_CONTAINER_POLL_INTERVAL_SECONDS = 60
INSTAGRAM_CONTAINER_POLL_MAX_CHECKS = 5


class InstagramPublishError(PlatformError):
    """An Instagram media failure whose ``message`` is already plain language.

    Raised for container states PersonPress interprets itself (ERROR,
    EXPIRED, PUBLISHED, timeout), so the publisher shows the message alone
    instead of an internal status code. Shared by the Carousel (28.3) and the
    image Story (28.6); ``InstagramCarouselError`` is the original name.
    """

    def __init__(self, message: str, *, container_status: str = ""):
        super().__init__("instagram", 422, message)
        # The Graph ``status_code`` that ended the wait (ERROR, EXPIRED,
        # PUBLISHED), or "" for a timeout. ERROR and EXPIRED mean the recorded
        # containers can never be published, so the publisher drops them.
        self.container_status = container_status


# Container states after which the recorded containers are dead (FN-3).
INSTAGRAM_DEAD_CONTAINER_STATUSES = frozenset({"ERROR", "EXPIRED"})


# The 28.3 name, kept so existing imports and handlers keep working.
InstagramCarouselError = InstagramPublishError

_INSTAGRAM_CONTAINER_READY = frozenset({"FINISHED"})
# Plain messages per Graph container ``status_code``, per kind of Instagram media.
_INSTAGRAM_CONTAINER_FAILED_BY_KIND: dict[str, dict[str, str]] = {
    "carousel": {
        "ERROR": "Instagram could not process the carousel images.",
        "EXPIRED": "The Instagram carousel expired before it was published.",
        # A parent container that is already PUBLISHED cannot be published again.
        "PUBLISHED": (
            "This Instagram carousel was already published. Check your Instagram "
            "profile before publishing again."
        ),
    },
    "story": {
        "ERROR": "Instagram could not process the Story image.",
        "EXPIRED": "The Instagram Story expired before it was published.",
        "PUBLISHED": (
            "This Instagram Story was already published. Check your Instagram "
            "profile before publishing again."
        ),
    },
}
# Plain message when the bounded wait runs out, per kind.
_INSTAGRAM_CONTAINER_TIMEOUT_BY_KIND: dict[str, str] = {
    "carousel": "The Instagram carousel did not finish processing in time. Try publishing again.",
    "story": "The Instagram Story did not finish processing in time. Try publishing again.",
}
# The 28.3 carousel map, kept for existing references.
_INSTAGRAM_CONTAINER_FAILED = _INSTAGRAM_CONTAINER_FAILED_BY_KIND["carousel"]


async def _await_instagram_container_ready(
    container_id: str, access_token: str, kind: str = "carousel"
) -> str:
    """Poll a container's status until FINISHED, within a fixed bound.

    Each check is ONE call to the thin ``get_instagram_container_status``; this
    loop is the only polling in the carousel and Story flows. Raises
    ``InstagramPublishError`` with a plain message (worded for ``kind``:
    ``carousel`` or ``story``) on ERROR, EXPIRED, PUBLISHED, or when the bound
    runs out. An unknown ``kind`` is a programming error (ValueError, before
    any call). No row lock or open transaction is held while it waits: the
    engine commits its claim renewal immediately before every step, a resumed
    wait included (FN-5).
    """
    if kind not in _INSTAGRAM_CONTAINER_FAILED_BY_KIND:
        raise ValueError(f"unknown instagram container kind: {kind}")
    failed = _INSTAGRAM_CONTAINER_FAILED_BY_KIND[kind]
    last_status = ""
    for attempt in range(INSTAGRAM_CONTAINER_POLL_MAX_CHECKS):
        if attempt > 0:
            await asyncio.sleep(INSTAGRAM_CONTAINER_POLL_INTERVAL_SECONDS)
        last_status = await meta_integration.get_instagram_container_status(container_id, access_token)
        if last_status in _INSTAGRAM_CONTAINER_READY:
            return last_status
        if last_status in failed:
            raise InstagramPublishError(failed[last_status], container_status=last_status)
    raise InstagramPublishError(_INSTAGRAM_CONTAINER_TIMEOUT_BY_KIND[kind])


@register_step(Platform.instagram.value, PostFormat.carousel)
async def instagram_carousel_step(
    action: str,
    access_token: str,
    instagram_user_id: str,
    image_url: Optional[str] = None,
    alt_text: Optional[str] = None,
    children: Optional[list[str]] = None,
    caption: str = "",
    creation_id: Optional[str] = None,
) -> PublishStepResult:
    """Run one step of an Instagram Carousel publish (Story 28.3).

    The engine resolves one step per ``(platform, format)``, so this step
    dispatches on ``action`` to exactly one thin integration call:

    - ``item``: create one child container (``image_url``, optional ``alt_text``).
    - ``container``: create the parent CAROUSEL container from ordered ``children``.
    - ``await_ready``: bounded status poll of ``creation_id`` until FINISHED.
    - ``publish``: publish ``creation_id``; the ref is the Instagram media id.

    Holds no orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "item":
        if not image_url:
            raise ValueError("instagram carousel item step needs an image_url")
        ref = await meta_integration.create_instagram_carousel_item(
            instagram_user_id, access_token, image_url, alt_text
        )
        return PublishStepResult(ref=ref)
    if action == "container":
        if not children:
            raise ValueError("instagram carousel container step needs children")
        ref = await meta_integration.create_instagram_carousel_container(
            instagram_user_id, access_token, list(children), caption
        )
        return PublishStepResult(ref=ref, extra={"children": list(children)})
    if action == "await_ready":
        if not creation_id:
            raise ValueError("instagram carousel await_ready step needs a creation_id")
        status = await _await_instagram_container_ready(creation_id, access_token)
        return PublishStepResult(ref=creation_id, extra={"status_code": status})
    if action == "publish":
        if not creation_id:
            raise ValueError("instagram carousel publish step needs a creation_id")
        ref = await meta_integration.publish_instagram_container(
            instagram_user_id, access_token, creation_id
        )
        return PublishStepResult(ref=ref)
    raise ValueError(f"unknown instagram carousel step action: {action}")


@register_step(Platform.instagram.value, PostFormat.story)
async def instagram_story_step(
    action: str,
    access_token: str,
    instagram_user_id: str,
    image_url: Optional[str] = None,
    creation_id: Optional[str] = None,
    video_url: Optional[str] = None,
) -> PublishStepResult:
    """Run one step of an Instagram Story publish (image Story 28.6, video Story 29.5).

    One registered step per ``(instagram, story)`` dispatching on ``action``,
    each action ONE thin integration call:

    - ``container``: create the ``media_type=STORIES`` container from
      ``image_url`` (image Story) or ``video_url`` (video Story); exactly one.
    - ``await_ready``: bounded status poll of ``creation_id`` until FINISHED
      (image Story only).
    - ``status``: ONE status read of a video container for the durable wait
      (video Story, a ``processing_wait`` step, 29.3 PULL recipe).
    - ``publish``: publish ``creation_id``; the ref is the Instagram media id.

    No caption and no alt text are sent (Stories take neither). Holds no
    orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "container":
        if video_url and image_url:
            raise ValueError("instagram story container step takes an image_url or a video_url, not both")
        if video_url:
            ref = await meta_integration.create_instagram_video_story_container(
                instagram_user_id, access_token, video_url
            )
            return PublishStepResult(ref=ref)
        if not image_url:
            raise ValueError("instagram story container step needs an image_url or a video_url")
        ref = await meta_integration.create_instagram_story_container(
            instagram_user_id, access_token, image_url
        )
        return PublishStepResult(ref=ref)
    if action == "status":
        if not creation_id:
            raise ValueError("instagram story status step needs a creation_id")
        return await instagram_video_container_status(creation_id, access_token, kind="story")
    if action == "await_ready":
        if not creation_id:
            raise ValueError("instagram story await_ready step needs a creation_id")
        status = await _await_instagram_container_ready(creation_id, access_token, kind="story")
        return PublishStepResult(ref=creation_id, extra={"status_code": status})
    if action == "publish":
        if not creation_id:
            raise ValueError("instagram story publish step needs a creation_id")
        ref = await meta_integration.publish_instagram_container(
            instagram_user_id, access_token, creation_id
        )
        return PublishStepResult(ref=ref)
    raise ValueError(f"unknown instagram story step action: {action}")


# Instagram video containers (Story 29.4 Reel; reused by 29.5 video Story).
# Meta's status codes while a video is processed: IN_PROGRESS (keep waiting),
# FINISHED (ready to publish), ERROR, EXPIRED, PUBLISHED. The durable engine
# (Story 29.3) polls the ``status`` action; the wait policy (60 s cadence, 300 s
# maximum) comes from the constraint-map, never from here.
_INSTAGRAM_VIDEO_PENDING = frozenset({"IN_PROGRESS", ""})
_INSTAGRAM_VIDEO_FAILED_BY_KIND: dict[str, dict[str, str]] = {
    "reel": {
        "ERROR": (
            "Instagram could not process the Reel video, so it was not posted. "
            "Check that the video fits the Reel rules and publish again."
        ),
        "EXPIRED": "The Instagram Reel expired before it was published. Publish it again.",
        "PUBLISHED": (
            "This Instagram Reel was already published. Check your Instagram "
            "profile before publishing again."
        ),
    },
    "story": {
        "ERROR": (
            "Instagram could not process the Story video, so it was not posted. "
            "Check that the video fits the Story rules and publish again."
        ),
        "EXPIRED": "The Instagram Story expired before it was published. Publish it again.",
        "PUBLISHED": (
            "This Instagram Story was already published. Check your Instagram "
            "profile before publishing again."
        ),
    },
}


class InstagramVideoProcessingError(video_publish.ProcessingFailedError):
    """Instagram reported a video container it will never publish (Story 29.4).

    A ``ProcessingFailedError`` (a definite failure, so the engine clears the
    continuation) carrying the Graph ``container_status``, so the publisher
    drops dead containers on ERROR or EXPIRED (FN-3) exactly as for images.
    """

    def __init__(self, message: str, *, container_status: str):
        super().__init__("instagram", message)
        self.container_status = container_status


async def instagram_video_container_status(
    creation_id: str, access_token: str, *, kind: str
) -> PublishStepResult:
    """ONE status read of an Instagram video container for the durable wait.

    Returns ``processing_pending`` while Instagram is still processing,
    ``processing_ready`` on FINISHED, and raises ``InstagramVideoProcessingError``
    with a plain message on ERROR, EXPIRED, or PUBLISHED.
    """
    failed = _INSTAGRAM_VIDEO_FAILED_BY_KIND[kind]
    try:
        status = await meta_integration.get_instagram_container_status(creation_id, access_token)
    except PlatformError as exc:
        # A temporary read failure (5xx, 429) is not a processing result: keep
        # waiting; the policy's maximum wait still bounds it. A clear 4xx
        # (an expired token, a deleted container) fails the publish.
        if (exc.status_code or 0) >= 500 or exc.status_code == 429:
            logger.warning("Instagram video container status read failed with %s; still waiting", exc.status_code)
            return video_publish.processing_pending(creation_id)
        raise
    except httpx.TransportError:
        logger.warning("Instagram video container status read did not complete; still waiting")
        return video_publish.processing_pending(creation_id)
    if status in _INSTAGRAM_CONTAINER_READY:
        return video_publish.processing_ready(creation_id, status_code=status)
    if status in failed:
        raise InstagramVideoProcessingError(failed[status], container_status=status)
    if status in _INSTAGRAM_VIDEO_PENDING:
        return video_publish.processing_pending(creation_id)
    # An unknown status is not a failure Meta documents: keep waiting, the
    # policy's maximum wait still bounds it.
    logger.warning("Instagram video container status unknown: %s", status)
    return video_publish.processing_pending(creation_id)


@register_step(Platform.instagram.value, PostFormat.reel)
async def instagram_reel_step(
    action: str,
    access_token: str,
    instagram_user_id: str,
    video_url: Optional[str] = None,
    caption: str = "",
    share_to_feed: bool = True,
    creation_id: Optional[str] = None,
    **choices,
) -> PublishStepResult:
    """Run one step of an Instagram Reel publish (Story 29.4, PULL recipe of 29.3).

    One registered step for ``(instagram, reel)`` dispatching on ``action``,
    each action ONE thin integration call:

    - ``container``: create the ``media_type=REELS`` container from the public
      ``video_url`` with the caption and ``share_to_feed``. ``choices`` are the
      cover and trial options of Story 36-8a (``cover_url``, ``thumb_offset``,
      ``trial``), present only when the post has them.
    - ``status``: one container status read (``processing_wait`` step).
    - ``publish``: publish ``creation_id``; the ref is the Instagram media id.

    Holds no orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "container":
        if not video_url:
            raise ValueError("instagram reel container step needs a video_url")
        ref = await meta_integration.create_instagram_reel_container(
            instagram_user_id, access_token, video_url, caption, share_to_feed, **choices
        )
        return PublishStepResult(ref=ref)
    if action == "status":
        if not creation_id:
            raise ValueError("instagram reel status step needs a creation_id")
        return await instagram_video_container_status(creation_id, access_token, kind="reel")
    if action == "publish":
        if not creation_id:
            raise ValueError("instagram reel publish step needs a creation_id")
        ref = await meta_integration.publish_instagram_container(
            instagram_user_id, access_token, creation_id
        )
        return PublishStepResult(ref=ref)
    raise ValueError(f"unknown instagram reel step action: {action}")


async def _reconcile_instagram_container_publish(
    action: str = "", access_token: str = "", creation_id: Optional[str] = None, **_ignored
) -> Optional[ReconcileResult]:
    """Settle a lost ``media_publish`` answer from the container status (engine hardening).

    Uses only the existing status read (``get_instagram_container_status``):
    ``FINISHED`` means the container was never published, so publishing it
    again is safe. ``PUBLISHED`` means it is live, but the status read does
    not return the media id, so the outcome stays unknown and the user must
    check (Instagram refuses a second publish of the same container anyway).
    Any other answer or a read failure also stays unknown.
    """
    if action != "publish" or not creation_id:
        return None
    try:
        status = await meta_integration.get_instagram_container_status(creation_id, access_token)
    except Exception:
        logger.warning("Instagram reconcile: container status read failed", exc_info=True)
        return None
    if status == "FINISHED":
        return ReconcileResult.not_created()
    return None


register_reconcile(Platform.instagram.value, PostFormat.carousel)(_reconcile_instagram_container_publish)
register_reconcile(Platform.instagram.value, PostFormat.story)(_reconcile_instagram_container_publish)
register_reconcile(Platform.instagram.value, PostFormat.reel)(_reconcile_instagram_container_publish)


# Threads video (Story 29.10). Container states from the Threads troubleshooting
# guide: IN_PROGRESS, FINISHED, PUBLISHED, ERROR, EXPIRED, with ``error_message``.
_THREADS_FAILED_STATUS_MESSAGES: dict[str, str] = {
    "ERROR": (
        "Threads could not process the video, so it was not posted. "
        "Check that the video fits the Threads rules and publish again."
    ),
    "EXPIRED": "The Threads post expired before it was published. Publish it again.",
    "PUBLISHED": "This Threads post was already published. Check your Threads profile before publishing again.",
}


class ThreadsContainerError(video_publish.ProcessingFailedError):
    """Threads reported a container (video, carousel item or carousel) it will never publish (Story 29.10).

    Carries ``container_status`` so the publisher drops the recorded containers
    (ERROR, EXPIRED, PUBLISHED, or GONE when the container can no longer be
    read) and a deliberate retry builds new ones.
    """

    def __init__(self, message: str, *, container_status: str):
        super().__init__("threads", message)
        self.container_status = container_status


# A container read that answers 400, 404 or 410 means the container is gone.
_THREADS_GONE_STATUS = "GONE"
_THREADS_GONE_MESSAGE = "Threads no longer has this post ready to publish. Publish it again."
_THREADS_DETAIL_MAX_CHARS = 160


def _threads_detail_suffix(status: str, error_message: str) -> str:
    """`` Threads said: <reason>.`` for an ERROR with a short, clean reason, else "".

    One helper for the video, the carousel items and the carousel: no URL, no
    em-dash or double-dash, at most 160 characters.
    """
    detail = " ".join((error_message or "").split())
    if status != "ERROR" or not detail or len(detail) > _THREADS_DETAIL_MAX_CHARS or "http" in detail.lower():
        return ""
    detail = detail.replace("\u2014", ",").replace("--", ",").rstrip(".")
    return f" Threads said: {detail}."


def _threads_failure_message(status: str, error_message: str) -> str:
    """Plain failure line; Threads' own reason is appended when it is short and clean."""
    return _THREADS_FAILED_STATUS_MESSAGES[status] + _threads_detail_suffix(status, error_message)


def _threads_gone(exc: PlatformError) -> bool:
    """True for a container read refused as missing (400, 404, 410), not for auth or throttling."""
    return exc.status_code in (400, 404, 410) and not isinstance(exc, meta_integration.ThreadsRefusedError)


async def threads_container_status(creation_id: str, access_token: str) -> PublishStepResult:
    """ONE status read of a Threads container for the durable wait (Story 29.10).

    FINISHED is ready; IN_PROGRESS, empty or unknown is pending; a 5xx, 429 or
    transport failure of the read keeps waiting (bounded by the policy's
    maximum wait); ERROR, EXPIRED, PUBLISHED raise ``ThreadsContainerError``.
    """
    try:
        status, error_message = await meta_integration.get_threads_container_status(creation_id, access_token)
    except PlatformError as exc:
        if (exc.status_code or 0) >= 500 or exc.status_code == 429:
            logger.warning("Threads container status read failed with %s; still waiting", exc.status_code)
            return video_publish.processing_pending(creation_id)
        if _threads_gone(exc):
            raise ThreadsContainerError(_THREADS_GONE_MESSAGE, container_status=_THREADS_GONE_STATUS) from exc
        raise
    except httpx.TransportError:
        logger.warning("Threads container status read did not complete; still waiting")
        return video_publish.processing_pending(creation_id)
    if status == "FINISHED":
        return video_publish.processing_ready(creation_id, status_code=status)
    if status in _THREADS_FAILED_STATUS_MESSAGES:
        raise ThreadsContainerError(
            _threads_failure_message(status, error_message), container_status=status
        )
    if status and status != "IN_PROGRESS":
        logger.warning("Threads container status unknown: %s", status)
    return video_publish.processing_pending(creation_id)


@register_step(Platform.threads.value, PostFormat.video)
async def threads_video_step(
    action: str,
    access_token: str,
    threads_user_id: str,
    video_url: Optional[str] = None,
    text: str = "",
    creation_id: Optional[str] = None,
) -> PublishStepResult:
    """Run one step of a Threads video publish (Story 29.10, PULL recipe of 29.3).

    - ``container``: create the ``media_type=VIDEO`` container from the public
      ``video_url`` with the post text.
    - ``status``: one container status read (``processing_wait`` step).
    - ``publish``: ``threads_publish`` with ``creation_id``; the ref is the
      Threads media id.

    Holds no orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "container":
        if not video_url:
            raise ValueError("threads video container step needs a video_url")
        ref = await meta_integration.create_threads_video_container(
            threads_user_id, access_token, video_url, text
        )
        return PublishStepResult(ref=ref)
    if action == "status":
        if not creation_id:
            raise ValueError("threads video status step needs a creation_id")
        return await threads_container_status(creation_id, access_token)
    if action == "publish":
        if not creation_id:
            raise ValueError("threads video publish step needs a creation_id")
        ref = await meta_integration.publish_threads_container(threads_user_id, access_token, creation_id)
        return PublishStepResult(ref=ref)
    raise ValueError(f"unknown threads video step action: {action}")


async def _reconcile_threads_container_publish(
    action: str = "", access_token: str = "", creation_id: Optional[str] = None, **_ignored
) -> Optional[ReconcileResult]:
    """Settle a lost ``threads_publish`` answer: FINISHED means it was never published."""
    if action != "publish" or not creation_id:
        return None
    try:
        status, _ = await meta_integration.get_threads_container_status(creation_id, access_token)
    except Exception as exc:
        # Type only: an httpx error can carry the request URL (and its token).
        logger.warning("Threads reconcile: container status read failed (%s)", type(exc).__name__)
        return None
    if status == "FINISHED":
        return ReconcileResult.not_created()
    # PUBLISHED: the post is live, but the container read does not return the
    # media id, so the outcome stays unknown and the user is asked to check.
    return None


register_reconcile(Platform.threads.value, PostFormat.video)(_reconcile_threads_container_publish)


# Threads Carousel (Story 29.10). Item failures name the item, in order.
_THREADS_CAROUSEL_ITEM_FAILED = (
    "Threads could not process item {index} of the carousel, so it was not posted. "
    "Check that it fits the Threads rules and publish again."
)
_THREADS_CAROUSEL_PARENT_FAILED: dict[str, str] = {
    "ERROR": (
        "Threads could not process the carousel, so it was not posted. "
        "Check that every item fits the Threads rules and publish again."
    ),
    "EXPIRED": "The Threads carousel expired before it was published. Publish it again.",
    "PUBLISHED": _THREADS_FAILED_STATUS_MESSAGES["PUBLISHED"],
    _THREADS_GONE_STATUS: _THREADS_GONE_MESSAGE,
}
# At most this many carousel item reads run at once (20 items, one burst of 5).
_THREADS_ITEM_READ_CONCURRENCY = 5


async def threads_carousel_items_status(children: list[str], access_token: str) -> PublishStepResult:
    """ONE readiness check over every carousel item container (Story 29.10).

    Decision: a single ``processing_wait`` step checks all items (their status
    reads run concurrently, at most 5 at once, so one check stays within
    seconds even at 20 items)
    and reports the slowest: pending while any item is IN_PROGRESS or unread,
    ready only when every item is FINISHED, and a plain failure naming the
    first item Threads reported ERROR, EXPIRED or PUBLISHED. The parent is
    created only after this step, as Threads requires finished children.
    """
    if not children:
        raise ValueError("threads carousel readiness step needs the item containers")

    gate = asyncio.Semaphore(_THREADS_ITEM_READ_CONCURRENCY)

    async def _read(container_id: str):
        async with gate:
            try:
                return await meta_integration.get_threads_container_status(container_id, access_token)
            except PlatformError as exc:
                if (exc.status_code or 0) >= 500 or exc.status_code == 429:
                    return ("", "")
                if _threads_gone(exc):
                    return (_THREADS_GONE_STATUS, "")
                raise
            except httpx.TransportError:
                return ("", "")

    results = await asyncio.gather(*(_read(child) for child in children))
    pending = 0
    for index, (status, error_message) in enumerate(results, start=1):
        if status in _THREADS_FAILED_STATUS_MESSAGES or status == _THREADS_GONE_STATUS:
            message = _THREADS_CAROUSEL_ITEM_FAILED.format(index=index) + _threads_detail_suffix(status, error_message)
            raise ThreadsContainerError(message, container_status=status)
        if status != "FINISHED":
            pending += 1
    ref = ",".join(children)
    if pending:
        return video_publish.processing_pending(ref)
    return video_publish.processing_ready(ref, status_code="FINISHED")


@register_step(Platform.threads.value, PostFormat.carousel)
async def threads_carousel_step(
    action: str,
    access_token: str,
    threads_user_id: str,
    media_type: Optional[str] = None,
    media_url: Optional[str] = None,
    text: str = "",
    children: Optional[list] = None,
    creation_id: Optional[str] = None,
) -> PublishStepResult:
    """Run one step of a Threads Carousel publish (Story 29.10).

    - ``item``: one ``is_carousel_item`` container (IMAGE or VIDEO) from a public URL.
    - ``items_status``: the readiness check over every item (``processing_wait``).
    - ``container``: the ``media_type=CAROUSEL`` parent with the ordered children and the post text.
    - ``status``: the parent's status read (``processing_wait``).
    - ``publish``: ``threads_publish``; the ref is the Threads media id.
    """
    if action == "item":
        if media_type not in ("IMAGE", "VIDEO") or not media_url:
            raise ValueError("threads carousel item step needs a media_type and a media_url")
        ref = await meta_integration.create_threads_carousel_item(
            threads_user_id, access_token, media_type=media_type, media_url=media_url
        )
        return PublishStepResult(ref=ref)
    if action == "items_status":
        return await threads_carousel_items_status([str(c) for c in (children or [])], access_token)
    if action == "container":
        if not children:
            raise ValueError("threads carousel container step needs the item containers")
        ref = await meta_integration.create_threads_carousel_container(
            threads_user_id, access_token, [str(c) for c in children], text
        )
        return PublishStepResult(ref=ref)
    if action == "status":
        if not creation_id:
            raise ValueError("threads carousel status step needs a creation_id")
        try:
            return await threads_container_status(creation_id, access_token)
        except ThreadsContainerError as exc:
            # The carousel wording, keeping Threads' own reason when it gave one.
            base = _THREADS_CAROUSEL_PARENT_FAILED[exc.container_status]
            detail = exc.message[len(_THREADS_FAILED_STATUS_MESSAGES.get(exc.container_status, "")):]
            if not detail.startswith(" Threads said: "):
                detail = ""
            raise ThreadsContainerError(base + detail, container_status=exc.container_status) from exc
    if action == "publish":
        if not creation_id:
            raise ValueError("threads carousel publish step needs a creation_id")
        ref = await meta_integration.publish_threads_container(threads_user_id, access_token, creation_id)
        return PublishStepResult(ref=ref)
    raise ValueError(f"unknown threads carousel step action: {action}")


register_reconcile(Platform.threads.value, PostFormat.carousel)(_reconcile_threads_container_publish)


@register_step(Platform.facebook_page.value, PostFormat.story)
async def facebook_story_step(
    action: str,
    access_token: str,
    page_id: str,
    image_url: Optional[str] = None,
    photo_id: Optional[str] = None,
    video_url: Optional[str] = None,
    video_id: Optional[str] = None,
) -> PublishStepResult:
    """Run one step of a Facebook Page photo or video Story publish (Stories 28.7 and 29.7).

    One registered step per ``(facebook_page, story)`` dispatching on
    ``action``, each action ONE thin integration call:

    - ``photo``: upload ``image_url`` to the Page unpublished; the ref is the photo id.
    - ``publish``: post ``photo_id`` to ``/{page-id}/photo_stories``; the ref
      is the Story post id.
    - ``video_start``: open a ``/video_stories`` upload session; the ref is the ``video_id``.
    - ``video_upload``: hand Facebook the public ``video_url`` as ``file_url``
      (Meta fetches it, the API host relays no bytes); the ref stays the ``video_id``.
    - ``video_status``: one status read (``processing_wait`` step).
    - ``video_publish``: ``finish`` (``non_idempotent``: it makes the Story
      visible); the ref is Meta's ``post_id`` (the ``video_id`` when the answer
      carries none), and the ``video_id`` rides in ``extra``.

    No caption is sent (Page Stories take none). Holds no orchestration or
    state and writes nothing to ``campaign_posts``.
    """
    if action.startswith("video_"):
        if action == "video_start":
            ref = await meta_integration.start_facebook_video_story_upload(page_id, access_token)
            return PublishStepResult(ref=ref)
        if not video_id:
            raise ValueError(f"facebook story {action} step needs a video_id")
        if action == "video_upload":
            if not video_url:
                raise ValueError("facebook story video_upload step needs a video_url")
            await meta_integration.upload_facebook_reel_hosted_file(video_id, access_token, video_url, kind="story")
            return PublishStepResult(ref=video_id)
        if action == "video_status":
            return await facebook_reel_video_status(video_id, access_token, kind="story")
        if action == "video_publish":
            body = await meta_integration.finish_facebook_video_story(page_id, access_token, video_id)
            post_id = str(body.get("post_id") or "")
            return PublishStepResult(ref=post_id or video_id, extra={"video_id": video_id})
        raise ValueError(f"unknown facebook story step action: {action}")
    if action == "photo":
        if not image_url:
            raise ValueError("facebook story photo step needs an image_url")
        ref = await meta_integration.upload_facebook_unpublished_photo(page_id, access_token, image_url)
        return PublishStepResult(ref=ref)
    if action == "publish":
        if not photo_id:
            raise ValueError("facebook story publish step needs a photo_id")
        ref = await meta_integration.publish_facebook_photo_story(page_id, access_token, photo_id)
        return PublishStepResult(ref=ref, extra={"photo_id": photo_id})
    raise ValueError(f"unknown facebook story step action: {action}")


# Facebook video status values (Story 29.6, Reels Publishing guide). The guide's
# phase table says "completed" while its examples say "complete": accept both.
_FACEBOOK_PHASE_DONE = frozenset({"complete", "completed"})
_FACEBOOK_VIDEO_DEAD = frozenset({"error", "expired", "upload_failed"})
_FACEBOOK_REEL_FAILED_MESSAGES: dict[str, str] = {
    "expired": "The Facebook upload of this Reel expired before it was published. Publish it again.",
    "upload_failed": (
        "Facebook could not fetch the video for this Reel. Try publishing again; if it keeps "
        "failing, upload the video again."
    ),
    "error": (
        "Facebook could not process the video for this Reel, so it was not posted. "
        "Check the video against the Facebook Reel rules and publish again."
    ),
}
# The same outcomes worded for a Page video Story (Story 29.7).
_FACEBOOK_VIDEO_STORY_FAILED_MESSAGES: dict[str, str] = {
    "expired": "The Facebook upload of this Story video expired before it was published. Publish it again.",
    "upload_failed": (
        "Facebook could not fetch the video for this Story. Try publishing again; if it keeps "
        "failing, upload the video again."
    ),
    "error": (
        "Facebook could not process the video for this Story, so it was not posted. "
        "Check the video against the Facebook Story rules and publish again."
    ),
}


def _facebook_video_failed_messages(kind: str) -> dict[str, str]:
    return _FACEBOOK_VIDEO_STORY_FAILED_MESSAGES if kind == "story" else _FACEBOOK_REEL_FAILED_MESSAGES


class FacebookVideoProcessingError(video_publish.ProcessingFailedError):
    """Facebook reported an upload session it will never publish (Story 29.6).

    A ``ProcessingFailedError`` (definite: the engine clears the continuation)
    carrying ``session_dead``, so the publisher drops the recorded session and
    a retry starts a new one instead of polling the dead video id.
    """

    def __init__(self, message: str, *, video_status: str, session_dead: bool = True):
        super().__init__("facebook_page", message)
        self.video_status = video_status
        self.session_dead = session_dead


def _phase_status(status: dict, phase: str) -> str:
    value = status.get(phase)
    if not isinstance(value, dict):
        return ""
    return str(value.get("status", "") or "").lower()


def _phase_error_message(status: dict, phase_name: str) -> Optional[str]:
    """Meta's own error text, when the named phase carries one (``error`` or ``errors``)."""
    phase = status.get(phase_name)
    if not isinstance(phase, dict):
        return None
    errors = phase.get("errors")
    error = phase.get("error") or (errors[0] if isinstance(errors, list) and errors else None)
    message = error.get("message") if isinstance(error, dict) else None
    return str(message).strip() if message else None


def classify_facebook_reel_status(video_id: str, status: dict, *, kind: FacebookVideoKind = "reel") -> PublishStepResult:
    """Turn one ``GET /{video-id}?fields=status`` answer into a wait result (Story 29.6).

    The wait runs BEFORE ``finish``. Ready when ``video_status`` is ``ready``, or
    when the upload phase is complete and processing is not running (not
    started or complete): the guide says processing happens "during or after
    upload" and that ``ready`` means ready to publish, and does not say whether
    processing waits for ``finish``, so a finished upload with processing not
    started is publishable rather than waited on forever. Failed when
    ``video_status`` is error, expired or upload_failed, or any phase reports
    ``error``; otherwise still pending (the policy's maximum wait bounds it).
    The Page video Story (Story 29.7, ``kind="story"``) reads the same Video
    node, so it shares this classification with Story wording.
    """
    video_status = str(status.get("video_status", "") or "").lower()
    uploading = _phase_status(status, "uploading_phase")
    processing = _phase_status(status, "processing_phase")
    publishing = _phase_status(status, "publishing_phase")
    if video_status in _FACEBOOK_VIDEO_DEAD or "error" in (uploading, processing, publishing):
        key = video_status if video_status in _FACEBOOK_VIDEO_DEAD else "error"
        if uploading == "error":
            key = "upload_failed"
        message = _facebook_video_failed_messages(kind)[key]
        detail = (
            _phase_error_message(status, "uploading_phase")
            if key == "upload_failed"
            else _phase_error_message(status, "processing_phase")
        )
        if detail and key != "expired":
            # Meta's own words name the problem ("Resolution too low...").
            message = f"{message} Facebook said: {detail}"
        raise FacebookVideoProcessingError(message, video_status=video_status or key)
    if video_status == "ready":
        return video_publish.processing_ready(video_id, video_status=video_status)
    if processing == "in_progress" or (video_status == "processing" and not processing):
        # Facebook is processing (the phase says so, or the overall status does
        # and no processing phase is reported): never finish mid-processing.
        return video_publish.processing_pending(video_id)
    upload_done = uploading in _FACEBOOK_PHASE_DONE or (not uploading and video_status == "upload_complete")
    if upload_done and processing in (_FACEBOOK_PHASE_DONE | {"not_started", ""}):
        return video_publish.processing_ready(video_id, video_status=video_status or "upload_complete")
    return video_publish.processing_pending(video_id)


async def facebook_reel_video_status(video_id: str, access_token: str, *, kind: FacebookVideoKind = "reel") -> PublishStepResult:
    """ONE status read of a Facebook Reel or video Story upload for the durable wait (29.6, 29.7).

    A temporary read failure (5xx, 429, transport) keeps waiting within the
    policy's maximum wait; a clear 4xx (expired token, deleted video) fails.
    """
    label = "Story" if kind == "story" else "Reel"
    try:
        if kind == "reel":
            status = await meta_integration.get_facebook_video_status(video_id, access_token)
        else:
            status = await meta_integration.get_facebook_video_status(video_id, access_token, kind=kind)
    except PlatformError as exc:
        if (exc.status_code or 0) >= 500 or exc.status_code == 429:
            logger.warning("Facebook %s status read failed with %s; still waiting", label, exc.status_code)
            return video_publish.processing_pending(video_id)
        if exc.status_code == 404:
            # The video id no longer exists: the session is dead, start again.
            raise FacebookVideoProcessingError(
                _facebook_video_failed_messages(kind)["expired"], video_status="missing"
            ) from exc
        raise
    except httpx.TransportError:
        logger.warning("Facebook %s status read did not complete; still waiting", label)
        return video_publish.processing_pending(video_id)
    return classify_facebook_reel_status(video_id, status, kind=kind)


@register_step(Platform.facebook_page.value, PostFormat.reel)
async def facebook_reel_step(
    action: str,
    access_token: str,
    page_id: str,
    video_url: Optional[str] = None,
    description: str = "",
    video_id: Optional[str] = None,
) -> PublishStepResult:
    """Run one step of a Facebook Page Reel publish (Story 29.6, upload-session flow).

    One registered step for ``(facebook_page, reel)`` dispatching on ``action``,
    each action ONE thin integration call, in the order the Reels guide gives:

    - ``start``: open the upload session; the ref is the ``video_id``.
    - ``upload``: hand Facebook the public ``video_url`` as ``file_url`` (Meta
      fetches it, the API host relays no bytes); the ref stays the ``video_id``.
    - ``status``: one status read (``processing_wait`` step) until the upload
      is complete and processing is not running.
    - ``publish``: ``finish`` with ``video_state=PUBLISHED`` and the
      description (``non_idempotent``: it makes the Reel visible); the ref is
      the ``video_id`` (the Reel's id), and Meta's ``post_id`` rides in ``extra``.

    Holds no orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "start":
        ref = await meta_integration.start_facebook_reel_upload(page_id, access_token)
        return PublishStepResult(ref=ref)
    if not video_id:
        raise ValueError(f"facebook reel {action} step needs a video_id")
    if action == "upload":
        if not video_url:
            raise ValueError("facebook reel upload step needs a video_url")
        await meta_integration.upload_facebook_reel_hosted_file(video_id, access_token, video_url)
        return PublishStepResult(ref=video_id)
    if action == "status":
        return await facebook_reel_video_status(video_id, access_token)
    if action == "publish":
        body = await meta_integration.finish_facebook_reel(page_id, access_token, video_id, description)
        post_id = body.get("post_id")
        return PublishStepResult(ref=video_id, extra={"post_id": str(post_id)} if post_id else {})
    raise ValueError(f"unknown facebook reel step action: {action}")


async def _reconcile_facebook_reel_finish(
    action: str = "", access_token: str = "", video_id: Optional[str] = None, **_ignored
) -> Optional[ReconcileResult]:
    """Settle a lost ``finish`` answer from the existing status read (Story 29.6).

    Only a positive answer settles it: a publishing phase that reads complete,
    or ``publish_status`` published, means the Reel is live, so it is recorded
    (ref = ``video_id``). Anything else (including not started, which may only
    lag behind an accepted finish) stays unknown, so the user confirms before a
    second post. A read failure also stays unknown.
    """
    if action != "publish" or not video_id:
        return None
    try:
        status = await meta_integration.get_facebook_video_status(video_id, access_token)
    except Exception:
        logger.warning("Facebook Reel reconcile: status read failed", exc_info=True)
        return None
    phase = status.get("publishing_phase") if isinstance(status.get("publishing_phase"), dict) else {}
    publish_status = str(phase.get("publish_status", "") or "").lower()
    if _phase_status(status, "publishing_phase") in _FACEBOOK_PHASE_DONE or publish_status == "published":
        return ReconcileResult.found(video_id)
    return None


register_reconcile(Platform.facebook_page.value, PostFormat.reel)(_reconcile_facebook_reel_finish)


async def _reconcile_facebook_story_finish(
    action: str = "", access_token: str = "", video_id: Optional[str] = None, **_ignored
) -> Optional[ReconcileResult]:
    """Settle a lost video Story ``finish`` answer (Story 29.7).

    Only the video path is reconciled (the 28.7 photo publish keeps its
    behaviour: an unknown outcome asks the user). Same rule as the Reel: only
    a publishing phase that reads complete, or ``publish_status`` published,
    records the Story, by its ``video_id`` (the link read-back matches the
    Story's ``media_id``). Anything else, or a read failure, stays unknown.
    """
    if action != "video_publish" or not video_id:
        return None
    return await _reconcile_facebook_reel_finish(action="publish", access_token=access_token, video_id=video_id)


register_reconcile(Platform.facebook_page.value, PostFormat.story)(_reconcile_facebook_story_finish)


class XMultiImageError(PlatformError):
    """An X Multi-image failure whose ``message`` is already plain language.

    Raised for problems PersonPress detects itself (an image that cannot be
    loaded from storage), so the publisher shows the message alone instead of
    an internal status code.
    """

    def __init__(self, message: str):
        super().__init__("X", 422, message)


X_MULTI_IMAGE_LOAD_FAILED = "An image in this X Multi-image post could not be loaded. Try publishing again."
X_MULTI_IMAGE_UNSUPPORTED = "Each image in an X Multi-image post must be a PNG, JPG, or WEBP file under 5 MB."
X_MULTI_IMAGE_NOT_STORED = (
    "An image in this X Multi-image post is not stored in PersonPress. "
    "Upload it again in Media Items, then publish."
)
# X photo limit for ``tweet_image`` (docs.x.com media upload guide, 2026-11-30).
X_IMAGE_MAX_BYTES = 5 * 1024 * 1024
# Image types the media pool accepts (PNG, JPG, WEBP); X takes all three for
# ``tweet_image``. Anything else falls back to JPEG, the existing feed default.
_X_IMAGE_MIME_BY_EXTENSION = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}
_X_IMAGE_MIMES = frozenset(_X_IMAGE_MIME_BY_EXTENSION.values())


def _x_image_mime(content_type: str, url: str) -> str:
    """Pick the upload ``media_type`` from the storage response, then the URL."""
    declared = (content_type or "").split(";")[0].strip().lower()
    if declared in _X_IMAGE_MIMES:
        return declared
    path = url.split("?", 1)[0].split("#", 1)[0]
    extension = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    return _X_IMAGE_MIME_BY_EXTENSION.get(extension, "image/jpeg")


async def _load_x_image(image_url: str) -> tuple[bytes, str]:
    """Read one image from PersonPress storage for an X upload.

    A storage read, not an X call. Any failure becomes ``XMultiImageError``
    with a plain message; the URL and the underlying error go to the logs only
    through the publisher.
    """
    try:
        fetched = await fetch_media(image_url, max_bytes=X_IMAGE_MAX_BYTES)
    except MediaFetchError as exc:
        if exc.kind == TOO_LARGE:
            raise XMultiImageError(X_MULTI_IMAGE_UNSUPPORTED) from exc
        if exc.kind in (NOT_ALLOWED, BLOCKED_ADDRESS):
            raise XMultiImageError(X_MULTI_IMAGE_NOT_STORED) from exc
        raise XMultiImageError(X_MULTI_IMAGE_LOAD_FAILED) from exc
    if not fetched.data:
        raise XMultiImageError(X_MULTI_IMAGE_LOAD_FAILED)
    declared = (fetched.content_type or "").split(";")[0].strip().lower()
    # A declared type must be an image X accepts here (an HTML error page or a
    # GIF is refused before any upload); a missing or generic type falls back
    # to the URL extension.
    if declared and declared != "application/octet-stream" and declared not in _X_IMAGE_MIMES:
        raise XMultiImageError(X_MULTI_IMAGE_UNSUPPORTED)
    return fetched.data, _x_image_mime(declared, image_url)


@register_step(Platform.x.value, PostFormat.multi_image)
async def x_multi_image_step(
    action: str,
    access_token: str,
    image_url: Optional[str] = None,
    text: str = "",
    media_ids: Optional[list[str]] = None,
) -> PublishStepResult:
    """Run one step of an X Multi-image publish (Story 28.4).

    The engine resolves one step per ``(platform, format)``, so this step
    dispatches on ``action``:

    - ``upload``: read ``image_url`` from storage, then upload it to X through
      the existing chunked v2 flow (``upload_media``: initialize, append,
      finalize). The ref is the X media id.
    - ``post``: create ONE post with ``text`` and the ordered ``media_ids``.
      The ref is the tweet id.

    Holds no orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "upload":
        if not image_url:
            raise ValueError("x multi_image upload step needs an image_url")
        image_bytes, mime_type = await _load_x_image(image_url)
        media_id = await twitter_integration.upload_media(access_token, image_bytes, mime_type)
        return PublishStepResult(ref=media_id, extra={"media_type": mime_type})
    if action == "post":
        if not media_ids:
            raise ValueError("x multi_image post step needs media_ids")
        tweet_id = await twitter_integration.create_tweet_with_media_ids(
            access_token, text, list(media_ids)
        )
        return PublishStepResult(ref=tweet_id, extra={"media_ids": list(media_ids)})
    raise ValueError(f"unknown x multi_image step action: {action}")


# ---------------------------------------------------------------------------
# X Video (Story 29.8): the first format on the PUSH recipe of Story 29.3.
# ---------------------------------------------------------------------------

# The finalize step's ref: the media id, plus this marker when X answered with
# ``processing_info`` that is not yet ``succeeded`` (the ready step then polls
# STATUS; without the marker it returns ready without any call).
X_VIDEO_PROCESSING_MARK = ":processing"

_X_VIDEO_PENDING_STATES = frozenset({"pending", "in_progress"})
X_VIDEO_PROCESSING_FAILED = (
    "X could not process this video, so it was not posted. Check that it is an MP4 or MOV "
    "with H.264 video and AAC sound, then publish again."
)
X_VIDEO_MEDIA_EXPIRED = (
    "X no longer has the uploaded video (uploads expire after a day). Publish again to "
    "upload it again."
)


class XVideoProcessingError(video_publish.ProcessingFailedError):
    """X reported the video failed processing, or the upload is gone (plain message).

    ``media_dead`` is True when the uploaded media can never be posted (failed
    or expired); the publisher then drops the recorded upload so a retry
    uploads again instead of polling a dead media id.
    """

    def __init__(self, message: str, *, media_dead: bool = True):
        super().__init__("x", message)
        self.media_dead = media_dead


def _x_failure_message(info: dict) -> str:
    """X's plain failure text when it gives one (v1.1 shape ``error.message``), else ours."""
    error = info.get("error") if isinstance(info, dict) else None
    detail = error.get("message") if isinstance(error, dict) else None
    if isinstance(detail, str) and detail.strip():
        return f"{X_VIDEO_PROCESSING_FAILED} X said: {detail.strip()[:200]}"
    return X_VIDEO_PROCESSING_FAILED


def _mentions_expired_media(message) -> bool:
    """True when X's error text says the media is gone (expired or not found)."""
    text = str(message or "").lower()
    return "expired" in text or "not found" in text


def classify_x_video_processing(media_id: str, info: Optional[dict]) -> PublishStepResult:
    """Map X ``processing_info`` to the durable-wait contract (one status answer).

    ``succeeded`` or no ``processing_info`` (X needs no processing): ready.
    ``pending`` or ``in_progress``: pending, with ``check_after_secs`` as the
    retry hint (it wins over the 10 s cadence) and ``progress_percent``.
    ``failed``: ``XVideoProcessingError`` with X's reason when it gives one.
    An unknown state keeps waiting (bounded by the 30 minute maximum).
    """
    if not info:
        return video_publish.processing_ready(media_id)
    state = str(info.get("state") or "").lower()
    if state == "succeeded":
        return video_publish.processing_ready(media_id)
    if state == "failed":
        raise XVideoProcessingError(_x_failure_message(info))
    if state not in _X_VIDEO_PENDING_STATES:
        logger.warning("X video processing state unknown: %s", state[:40])
    return video_publish.processing_pending(
        media_id,
        retry_after_seconds=_bounded_number(info.get("check_after_secs"), 1, X_STATUS_CHECK_AFTER_CAP),
        percent=_bounded_int(info.get("progress_percent"), 0, 100),
    )


# A ``check_after_secs`` larger than this is capped (the engine also never
# schedules past the 30 minute maximum wait).
X_STATUS_CHECK_AFTER_CAP = 300


def _bounded_number(value, low: float, high: float) -> Optional[float]:
    """A finite positive number clamped to [low, high]; None for a missing, boolean or non-finite value."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        return None
    return float(min(max(value, low), high))


def _bounded_int(value, low: int, high: int) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return int(min(max(value, low), high))


async def x_video_status(media_id: str, access_token: str) -> PublishStepResult:
    """ONE STATUS read for the durable wait (Story 29.8).

    A 5xx, 429 or transport failure of the read is not a processing result:
    keep waiting (the policy's maximum wait bounds it). A 404, or a 400 that
    says the media expired or was not found, means X no longer has the media:
    a definite, plain failure that drops the recorded upload. Any other 4xx
    propagates (401 and 403 read as reconnect or refusal messages).
    """
    try:
        info = await twitter_integration.get_video_upload_status(access_token, media_id)
    except twitter_integration.XMediaScopeError:
        raise
    except PlatformError as exc:
        status = exc.status_code or 0
        if status >= 500 or status == 429:
            logger.warning("X video status read failed with %s; still waiting", status)
            return video_publish.processing_pending(media_id)
        if status == 404 or (status == 400 and _mentions_expired_media(exc.message)):
            raise XVideoProcessingError(X_VIDEO_MEDIA_EXPIRED) from exc
        raise
    except httpx.TransportError:
        logger.warning("X video status read did not complete; still waiting")
        return video_publish.processing_pending(media_id)
    return classify_x_video_processing(media_id, info)


@register_step(Platform.x.value, PostFormat.video)
async def x_video_step(
    action: str,
    access_token: str,
    media_id: Optional[str] = None,
    finalized: Optional[str] = None,
    media_type: str = "video/mp4",
    bucket: str = "",
    path: str = "",
    total_bytes: int = 0,
    chunk_size: int = 0,
    text: str = "",
    cover_url: Optional[str] = None,
    preview_media_id: Optional[str] = None,
) -> PublishStepResult:
    """Run one step of an X Video publish (Story 29.8, PUSH recipe of 29.3).

    One registered step for ``(x, video)`` dispatching on ``action``; every
    action except ``upload`` is ONE thin call:

    - ``init``: initialize a ``tweet_video`` upload; the ref is the media id.
    - ``upload`` (``chunked_upload``): ``video_publish.push_upload`` reads the
      stored file one ``chunk_size`` segment at a time and APPENDs it with its
      ``segment_index`` (index protocol). X documents no way to ask which
      segments it holds, so the engine's checkpoint is the only record; a
      resumed run starts at the first unconfirmed index, and re-sending an
      index replaces that segment. The ref is the media id.
    - ``finalize``: the ref is the media id, plus ``X_VIDEO_PROCESSING_MARK``
      when X returned ``processing_info`` that is not yet ``succeeded``. A
      ``failed`` state raises at once.
    - ``status`` (``processing_wait``): no call unless ``finalized`` carries
      the mark; then one STATUS read (``x_video_status``).
    - ``cover`` (Story 36-8a, only for a post with a cover): upload the image
      as a ``tweet_image``; the ref is its media id, or "" when it could not
      be used. It never raises: the post goes out without the cover.
    - ``post`` (``non_idempotent``): one post with ``text`` and the one media
      id, and the cover when it was uploaded; the ref is the tweet id.

    Holds no orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "cover":

        async def send_to_x(data: bytes) -> str:
            return await twitter_integration.upload_media(access_token, data, "image/jpeg")

        return PublishStepResult(ref=await _cover_or_nothing("X", cover_url, send_to_x))
    if action == "init":
        if total_bytes <= 0:
            raise ValueError("x video init step needs total_bytes")
        started = await twitter_integration.initialize_video_upload(access_token, total_bytes, media_type)
        return PublishStepResult(
            ref=started["media_id"], extra={"expires_after_secs": started.get("expires_after_secs")}
        )
    if not media_id:
        raise ValueError(f"x video {action} step needs a media_id")
    if action == "upload":
        if not bucket or not path or total_bytes <= 0 or chunk_size <= 0:
            raise ValueError("x video upload step needs the stored file and a chunk size")

        async def send_chunk(*, index: int, offset: int, data: bytes, is_last: bool, state: dict):
            await twitter_integration.append_video_segment(access_token, media_id, index, data)
            return None

        outcome = await video_publish.push_upload(
            platform=Platform.x.value,
            bucket=bucket,
            path=path,
            total_bytes=total_bytes,
            chunk_size=chunk_size,
            send_chunk=send_chunk,
            protocol=video_publish.ChunkProtocol.INDEX,
            upload_ref=media_id,
        )
        return PublishStepResult(ref=media_id, extra={"segments": outcome["chunks"]})
    if action == "finalize":
        done = await twitter_integration.finalize_video_upload(access_token, media_id)
        info = done.get("processing_info")
        result = classify_x_video_processing(media_id, info)
        if video_publish.is_processing_pending(result):
            return PublishStepResult(ref=f"{media_id}{X_VIDEO_PROCESSING_MARK}", extra=dict(result.extra))
        return PublishStepResult(ref=media_id)
    if action == "status":
        if not (finalized or "").endswith(X_VIDEO_PROCESSING_MARK):
            # Finalize returned no processing_info (or succeeded): ready now.
            return video_publish.processing_ready(media_id)
        return await x_video_status(media_id, access_token)
    if action == "post":
        preview = {"preview_media_id": preview_media_id} if preview_media_id else {}
        tweet_id = await twitter_integration.create_tweet_with_media_ids(access_token, text, [media_id], **preview)
        return PublishStepResult(ref=tweet_id, extra={"media_ids": [media_id]})
    raise ValueError(f"unknown x video step action: {action}")


def _log_unused_cover(platform_name: str, exc: Exception) -> None:
    # The type only: an HTTP error text can carry a signed upload URL.
    logger.warning(
        "%s video cover not used: %s %s", platform_name, type(exc).__name__,
        getattr(exc, "code", None) or getattr(exc, "status_code", ""),
    )


async def _cover_or_nothing(platform_name: str, cover_url: Optional[str], send: Callable[[bytes], Awaitable[str]]) -> str:
    """Read a video's cover and ``send`` it (Story 36-8a). Returns its ref, or "" when anything went wrong.

    The recorded "" is what later says "Posted without your cover."
    """
    try:
        return await send(await load_cover(cover_url)) if cover_url else ""
    except Exception as exc:
        _log_unused_cover(platform_name, exc)
        return ""


class LinkedInPublishError(PlatformError):
    """A LinkedIn publish failure whose ``message`` is already plain language (Story 28.8).

    Shared by every LinkedIn rich-format publisher (Multi-image, Poll, and
    later Document): the publisher shows the message alone instead of an
    internal status code.
    """

    def __init__(self, message: str):
        super().__init__("LinkedIn", 422, message)


class LinkedInMultiImageError(LinkedInPublishError):
    """A LinkedIn Multi-image failure whose ``message`` is already plain language.

    Raised for problems PersonPress detects itself (an image that cannot be
    loaded, a format or size LinkedIn refuses) and for an organization page
    LinkedIn will not let this connection post to, so the publisher shows the
    message alone instead of an internal status code.
    """


# Plain refusals for one image. ``{image}`` is "Image N" when the position is
# known (the upload step passes it), else "An image".
_LI_IMAGE_MESSAGES = {
    "load": (
        "{image} in this LinkedIn Multi-image post could not be loaded. If it was removed, "
        "replace it, then publish again."
    ),
    "unsupported": (
        "{image} in this LinkedIn Multi-image post is not a JPG, PNG, or GIF file. "
        "Replace it to publish on LinkedIn."
    ),
    "too_large": (
        "{image} in this LinkedIn Multi-image post is too large. LinkedIn accepts images "
        f"with fewer than {LINKEDIN_MULTI_IMAGE_MAX_PIXELS:,} pixels."
    ),
    "too_many_frames": (
        "{image} in this LinkedIn Multi-image post has more than "
        f"{LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES} animation frames, the LinkedIn limit for a GIF."
    ),
    "too_many_bytes": (
        "{image} in this LinkedIn Multi-image post is larger than "
        f"{MEDIA_FETCH_MAX_IMAGE_BYTES // (1024 * 1024)} MB. Replace it to publish on LinkedIn."
    ),
    "not_stored": (
        "{image} in this LinkedIn Multi-image post is not stored in PersonPress. "
        "Upload it again in Media Items, then publish."
    ),
}


def linkedin_image_message(kind: str, image_number: Optional[int] = None) -> str:
    """Return the plain refusal for one image, naming its position when known."""
    image = f"Image {image_number}" if image_number else "An image"
    return _LI_IMAGE_MESSAGES[kind].format(image=image)


LINKEDIN_MULTI_IMAGE_LOAD_FAILED = linkedin_image_message("load")
LINKEDIN_MULTI_IMAGE_UNSUPPORTED = linkedin_image_message("unsupported")
LINKEDIN_MULTI_IMAGE_TOO_LARGE = linkedin_image_message("too_large")
LINKEDIN_MULTI_IMAGE_TOO_MANY_FRAMES = linkedin_image_message("too_many_frames")

# Magic-byte format detection, so a WEBP (or an HTML error page) is refused
# before any LinkedIn call. Values are lowercase extensions as used by
# LINKEDIN_MULTI_IMAGE_FORMATS.
_LINKEDIN_MIME_BY_FORMAT = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif"}


def _sniff_image_format(data: bytes) -> str:
    """Return ``png``, ``jpg``, ``gif``, ``webp``, or "" from an image's first bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read width and height from the first JPEG start-of-frame marker, or None."""
    index = 2
    length = len(data)
    while index + 9 < length:
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker == 0xFF:
            index += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            index += 2
            continue
        segment = int.from_bytes(data[index + 2:index + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height = int.from_bytes(data[index + 5:index + 7], "big")
            width = int.from_bytes(data[index + 7:index + 9], "big")
            return width, height
        if segment < 2:
            return None
        index += 2 + segment
    return None


def _gif_frame_count(data: bytes) -> Optional[int]:
    """Count the image frames in a GIF by walking its blocks, or None when malformed."""
    if len(data) < 13:
        return None
    index = 13
    flags = data[10]
    if flags & 0x80:
        index += 3 * (2 ** ((flags & 0x07) + 1))
    frames = 0
    length = len(data)

    def _skip_sub_blocks(position: int) -> Optional[int]:
        while position < length:
            size = data[position]
            position += 1
            if size == 0:
                return position
            position += size
        return None

    while index < length:
        block = data[index]
        if block == 0x3B:  # trailer
            return frames
        if block == 0x21:  # extension: label, then sub-blocks
            next_index = _skip_sub_blocks(index + 2)
        elif block == 0x2C:  # image descriptor
            frames += 1
            if index + 10 > length:
                return None
            local = data[index + 9]
            position = index + 10
            if local & 0x80:
                position += 3 * (2 ** ((local & 0x07) + 1))
            next_index = _skip_sub_blocks(position + 1)  # skip the LZW minimum code size byte
        else:
            return None
        if next_index is None:
            return None
        index = next_index
    return frames


def _image_dimensions(data: bytes, image_format: str) -> tuple[int, int] | None:
    """Return ``(width, height)`` from the image header, or None when unreadable."""
    if image_format == "png" and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if image_format == "gif" and len(data) >= 10:
        return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
    if image_format == "jpg":
        return _jpeg_dimensions(data)
    return None


async def _load_linkedin_image(image_url: str, image_number: Optional[int] = None) -> tuple[bytes, str]:
    """Read one image from PersonPress storage for a LinkedIn upload (Story 28.5).

    A storage read, not a LinkedIn call. The format comes from the bytes, not
    the URL or header: only JPG, PNG, and GIF pass (``LINKEDIN_MULTI_IMAGE_FORMATS``),
    an image whose header shows ``LINKEDIN_MULTI_IMAGE_MAX_PIXELS`` or more
    pixels is refused (strict bound), and so is a GIF with more than
    ``LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES`` frames. Every failure is a plain
    ``LinkedInMultiImageError`` naming ``image_number`` when given. An image
    whose header cannot be read is passed on (LinkedIn has the final say)
    and logged. Returns ``(bytes, mime_type)``.
    """
    try:
        fetched = await fetch_media(image_url, max_bytes=MEDIA_FETCH_MAX_IMAGE_BYTES)
    except MediaFetchError as exc:
        kind = {TOO_LARGE: "too_many_bytes", NOT_ALLOWED: "not_stored", BLOCKED_ADDRESS: "not_stored"}.get(
            exc.kind, "load"
        )
        raise LinkedInMultiImageError(linkedin_image_message(kind, image_number)) from exc
    data = fetched.data
    if not data:
        raise LinkedInMultiImageError(linkedin_image_message("load", image_number))
    image_format = _sniff_image_format(data)
    if image_format not in LINKEDIN_MULTI_IMAGE_FORMATS:
        raise LinkedInMultiImageError(linkedin_image_message("unsupported", image_number))
    dimensions = _image_dimensions(data, image_format)
    if dimensions is None:
        logger.warning("LinkedIn multi-image: could not read %s dimensions; size not checked", image_format)
    elif dimensions[0] * dimensions[1] >= LINKEDIN_MULTI_IMAGE_MAX_PIXELS:
        raise LinkedInMultiImageError(linkedin_image_message("too_large", image_number))
    if image_format == "gif":
        frames = _gif_frame_count(data)
        if frames is not None and frames > LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES:
            raise LinkedInMultiImageError(linkedin_image_message("too_many_frames", image_number))
    return data, _LINKEDIN_MIME_BY_FORMAT[image_format]


@register_step(Platform.linkedin.value, PostFormat.multi_image)
async def linkedin_multi_image_step(
    action: str,
    access_token: str,
    person_id: str = "",
    org_id: Optional[str] = None,
    image_url: Optional[str] = None,
    image_number: Optional[int] = None,
    author: Optional[str] = None,
    text: str = "",
    alt_texts: Optional[list[Optional[str]]] = None,
    image_urns: Optional[list[str]] = None,
) -> PublishStepResult:
    """Run one step of a LinkedIn Multi-image publish (Story 28.5).

    The engine resolves one step per ``(platform, format)``, so this step
    dispatches on ``action``:

    - ``upload``: read ``image_url`` from storage (format and pixel checks),
      then upload it to LinkedIn with the existing ``upload_image``
      (initializeUpload, then the binary PUT), owned by the organization when
      ``org_id`` is set, else by the member ``person_id``. The ref is the
      ``urn:li:image`` URN.
    - ``post``: create ONE MultiImage post as ``author`` with ``text`` and the
      ordered ``image_urns``, each paired with ``alt_texts[i]``. The ref is the
      post URN.

    Holds no orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "upload":
        if not image_url:
            raise ValueError("linkedin multi_image upload step needs an image_url")
        image_bytes, mime_type = await _load_linkedin_image(image_url, image_number)
        image_urn = await linkedin_integration.upload_image(
            access_token, person_id, image_bytes, org_id=org_id, content_type=mime_type
        )
        return PublishStepResult(ref=image_urn, extra={"media_type": mime_type})
    if action == "post":
        if not image_urns or not author:
            raise ValueError("linkedin multi_image post step needs an author and image_urns")
        texts = list(alt_texts or [])
        if len(texts) != len(image_urns):
            raise ValueError("linkedin multi_image post step needs one alt text entry per image")
        post_urn = await linkedin_integration.create_multi_image_post(
            access_token, author, text, list(zip(image_urns, texts))
        )
        return PublishStepResult(ref=post_urn, extra={"image_urns": list(image_urns)})
    raise ValueError(f"unknown linkedin multi_image step action: {action}")


class LinkedInDocumentError(LinkedInPublishError):
    """A LinkedIn Document failure whose ``message`` is already plain (Story 28.10).

    ``discard_upload`` is True when a recorded upload can never be posted
    (LinkedIn failed to process it, no longer finds it, or never received its
    bytes), so the publisher drops the recorded upload and a retry uploads again.
    """

    def __init__(self, message: str, *, discard_upload: bool = False):
        super().__init__(message)
        self.discard_upload = discard_upload


# Document processing wait (Story 28.10). LinkedIn documents no processing time;
# a PDF of at most 20 pages usually finishes within seconds. The first check is
# immediate, then one check every interval until the maximum wait has passed.
LINKEDIN_DOCUMENT_POLL_INTERVAL_SECONDS = 5
LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS = 300
LINKEDIN_DOCUMENT_READY = "AVAILABLE"
LINKEDIN_DOCUMENT_PROCESSING_FAILED = "PROCESSING_FAILED"
LINKEDIN_DOCUMENT_WAITING_UPLOAD = "WAITING_UPLOAD"
# Status-check failures worth checking again inside the bounded wait.
_LINKEDIN_DOCUMENT_TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
# Page counting inflates compressed object streams; each is capped so a large
# image stream can never balloon memory.
_PDF_MAX_INFLATED_STREAM_BYTES = 5_000_000

LINKEDIN_DOCUMENT_LOAD_FAILED = (
    "The LinkedIn Document PDF could not be loaded. Create the PDF again, then publish."
)
LINKEDIN_DOCUMENT_CHANGED = (
    "The LinkedIn Document PDF no longer matches the slides it was made from. "
    "Create the PDF again, then publish."
)
LINKEDIN_DOCUMENT_TOO_LARGE = (
    "The LinkedIn Document PDF is larger than the LinkedIn limit of "
    f"{LINKEDIN_DOCUMENT_MAX_BYTES // 1_000_000} MB. Shorten or remove slides, "
    "then create the PDF again."
)
LINKEDIN_DOCUMENT_TOO_MANY_PAGES = (
    f"The LinkedIn Document PDF has more than {LINKEDIN_DOCUMENT_MAX_PAGES} pages, the LinkedIn limit. "
    "Shorten or remove slides, then create the PDF again."
)
LINKEDIN_DOCUMENT_PROCESSING_FAILED_MESSAGE = (
    "LinkedIn could not process the Document PDF. Create the PDF again, then publish."
)
LINKEDIN_DOCUMENT_TIMEOUT = (
    "LinkedIn did not finish processing the Document PDF in time. Try publishing again."
)

_PDF_PAGE_OBJECT = re.compile(rb"/Type\s*/Page\b")
_PDF_STREAM = re.compile(rb"stream\r?\n(.*?)\s*endstream", re.DOTALL)


def pdf_page_count(data: bytes) -> int:
    """Count ``/Type /Page`` objects in a PDF (``/Pages`` does not match); 0 when none.

    Page objects may sit in plain text or inside compressed object streams
    (pydyf, which renders our PDFs, writes them into a Flate ``/ObjStm``), so
    every stream that inflates is searched too. A stream that does not
    inflate (an image, a font) is skipped.
    """
    count = len(_PDF_PAGE_OBJECT.findall(data))
    for match in _PDF_STREAM.finditer(data):
        try:
            inflated = zlib.decompressobj().decompress(match.group(1), _PDF_MAX_INFLATED_STREAM_BYTES)
        except zlib.error:
            continue
        if b"/Type" in inflated:
            count += len(_PDF_PAGE_OBJECT.findall(inflated))
    return count


async def _load_linkedin_document(
    storage_path: Optional[str], url: Optional[str], expected_sha256: str
) -> bytes:
    """Read the rendered PDF from PersonPress storage (Story 28.10). Not a LinkedIn call.

    Reads ``campaign-documents/{storage_path}`` when the path is known, else
    the public ``url``. Refuses, with a plain ``LinkedInDocumentError``, a
    body that cannot be read, is not a PDF, does not match the recorded
    ``sha256`` (the stored file changed after the plan was made), is over
    ``LINKEDIN_DOCUMENT_MAX_BYTES``, or has more than
    ``LINKEDIN_DOCUMENT_MAX_PAGES`` pages.
    """
    data = b""
    if storage_path:
        try:
            data = await supabase_storage.download_file(DOCUMENT_STORAGE_BUCKET, storage_path)
        except Exception:
            # Storage errors of any kind fall back to the public URL when known.
            logger.warning("LinkedIn document: storage read failed; trying the public URL", exc_info=True)
            data = b""
    if not data and url:
        try:
            fetched = await fetch_media(url, max_bytes=LINKEDIN_DOCUMENT_MAX_BYTES, timeout=60.0)
        except MediaFetchError as exc:
            if exc.kind == TOO_LARGE:
                raise LinkedInDocumentError(LINKEDIN_DOCUMENT_TOO_LARGE) from exc
            raise LinkedInDocumentError(LINKEDIN_DOCUMENT_LOAD_FAILED) from exc
        data = fetched.data
    if not data:
        raise LinkedInDocumentError(LINKEDIN_DOCUMENT_LOAD_FAILED)
    # Nothing is uploaded yet at this point; these checks refuse before any
    # LinkedIn call. A sha256 match proves these are the rendered bytes.
    if not data.startswith(b"%PDF-") or hashlib.sha256(data).hexdigest() != expected_sha256:
        raise LinkedInDocumentError(LINKEDIN_DOCUMENT_CHANGED)
    if len(data) > LINKEDIN_DOCUMENT_MAX_BYTES:
        raise LinkedInDocumentError(LINKEDIN_DOCUMENT_TOO_LARGE)
    # Inflating streams is CPU work: keep it off the event loop.
    if await asyncio.to_thread(pdf_page_count, data) > LINKEDIN_DOCUMENT_MAX_PAGES:
        raise LinkedInDocumentError(LINKEDIN_DOCUMENT_TOO_MANY_PAGES)
    return data


async def _await_linkedin_document_ready(access_token: str, document_urn: str) -> str:
    """Poll a document's status until AVAILABLE, within a total deadline (Story 28.10, FN-4).

    Each check is ONE call to the thin ``get_document_status``; this loop is the
    only polling in the Document flow. The whole wait, HTTP time included, is
    bounded by ``LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS``: each check gets at
    most the time left. PROCESSING_FAILED (or a 404) raises a plain
    ``LinkedInDocumentError`` that discards the upload. Running out of time
    raises the distinct timeout message; the upload is discarded only when
    LinkedIn read back WAITING_UPLOAD (the bytes never arrived). When no
    status was ever read (every check failed transiently), the upload is kept
    so a retry checks it again. No row lock or open transaction is held while
    it runs: the engine commits its claim renewal immediately before every
    step, a resumed wait included (FN-5).
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS
    # The check count is bounded too, so the wait ends even if the clock stalls.
    max_checks = 1 + int(LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS // LINKEDIN_DOCUMENT_POLL_INTERVAL_SECONDS)
    last_status: Optional[str] = None
    first = True
    for _check in range(max_checks):
        if not first:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(LINKEDIN_DOCUMENT_POLL_INTERVAL_SECONDS, remaining))
        first = False
        remaining = deadline - loop.time()
        if remaining <= 0:
            break
        try:
            status = await asyncio.wait_for(
                linkedin_integration.get_document_status(access_token, document_urn), timeout=remaining
            )
        except asyncio.TimeoutError:
            break
        except PlatformError as exc:
            if exc.status_code == 404:
                # The document is gone (expired or never created): upload again.
                logger.warning("LinkedIn document %s not found while waiting; discarding the upload", document_urn)
                raise LinkedInDocumentError(LINKEDIN_DOCUMENT_PROCESSING_FAILED_MESSAGE, discard_upload=True) from exc
            if exc.status_code in _LINKEDIN_DOCUMENT_TRANSIENT_STATUSES:
                # A rate limit or a server hiccup on one check: check again later.
                logger.warning("LinkedIn document status check returned %s; checking again", exc.status_code)
                continue
            raise
        last_status = status
        if status == LINKEDIN_DOCUMENT_READY:
            return status
        if status == LINKEDIN_DOCUMENT_PROCESSING_FAILED:
            raise LinkedInDocumentError(LINKEDIN_DOCUMENT_PROCESSING_FAILED_MESSAGE, discard_upload=True)
    # WAITING_UPLOAD read back after the whole wait means the bytes never
    # arrived: that upload can never be posted, so a retry uploads again. Still
    # PROCESSING, or no status ever read (an outage), keeps the upload.
    discard = last_status == LINKEDIN_DOCUMENT_WAITING_UPLOAD
    raise LinkedInDocumentError(LINKEDIN_DOCUMENT_TIMEOUT, discard_upload=discard)


@register_step(Platform.linkedin.value, PostFormat.document)
async def linkedin_document_step(
    action: str,
    access_token: str,
    owner: Optional[str] = None,
    storage_path: Optional[str] = None,
    pdf_url: Optional[str] = None,
    sha256: Optional[str] = None,
    document_urn: Optional[str] = None,
    author: Optional[str] = None,
    title: str = "",
    commentary: str = "",
) -> PublishStepResult:
    """Run one step of a LinkedIn Document publish (Story 28.10).

    One registered step per ``(linkedin, document)`` dispatching on ``action``:

    - ``upload``: read the rendered PDF from storage (checked against its
      recorded ``sha256`` and LinkedIn's size and page limits), then upload it
      with ``upload_document`` (initializeUpload plus the PUT) owned by
      ``owner``. The ref is the ``urn:li:document`` URN.
    - ``await_ready``: bounded status poll of ``document_urn`` until AVAILABLE.
      The ref is the document URN.
    - ``post``: create ONE Document post as ``author`` with ``title`` and the
      little-text ``commentary``. The ref is the post URN.

    Holds no orchestration or state and writes nothing to ``campaign_posts``.
    """
    if action == "upload":
        if not owner or not sha256:
            raise ValueError("linkedin document upload step needs an owner and a sha256")
        data = await _load_linkedin_document(storage_path, pdf_url, sha256)
        urn = await linkedin_integration.upload_document(access_token, owner, data)
        return PublishStepResult(ref=urn, extra={"byte_size": len(data)})
    if action == "await_ready":
        if not document_urn:
            raise ValueError("linkedin document await_ready step needs a document_urn")
        status = await _await_linkedin_document_ready(access_token, document_urn)
        return PublishStepResult(ref=document_urn, extra={"status": status})
    if action == "post":
        if not author or not document_urn or not title:
            raise ValueError("linkedin document post step needs an author, a document_urn, and a title")
        post_urn = await linkedin_integration.create_document_post(
            access_token, author, title, document_urn, commentary
        )
        return PublishStepResult(ref=post_urn, extra={"document_urn": document_urn})
    raise ValueError(f"unknown linkedin document step action: {action}")


@register_step(Platform.linkedin.value, PostFormat.poll)
async def linkedin_poll_step(
    access_token: str,
    author: str,
    question: str,
    options: list[str],
    duration: str,
    commentary: str = "",
) -> PublishStepResult:
    """Publish ONE non-sponsored LinkedIn Poll (Story 28.8).

    Thin step: wraps ``linkedin_integration.create_poll_post`` (one
    ``/rest/posts`` call) and lifts the post URN into ``PublishStepResult``.
    ``duration`` is already LinkedIn's PollDuration value. Holds no
    orchestration or state and writes nothing to ``campaign_posts``.
    """
    if not author or not question or not options or not duration:
        raise ValueError("linkedin poll step needs an author, question, options, and duration")
    post_urn = await linkedin_integration.create_poll_post(
        access_token, author, question, list(options), duration, commentary
    )
    return PublishStepResult(ref=post_urn, extra={"duration": duration})


# ---------------------------------------------------------------------------
# LinkedIn native video (Story 29.9): the second format on the PUSH recipe.
# ---------------------------------------------------------------------------

# The init step's ref is ``{video URN}|{sealed session}``. Only refs pass
# between steps, and the upload step needs LinkedIn's upload URLs (one per
# 4 MB part) and the upload token for finalize. Those are capabilities, so they
# never sit in meta in the clear: the session (``{t: uploadToken, e:
# uploadUrlsExpireAt, u: [urls]}``) is zlib-compressed and sealed with the
# credential key (AES-256-GCM, the same protection as stored platform tokens).
# The video URN stays readable so a record shows which upload it belongs to.
# Part ranges are NOT stored: the Videos API documents a fixed 4194304-byte
# layout and the init step refuses any other layout before a byte is sent.
LINKEDIN_VIDEO_SESSION_SEPARATOR = "|"
# A session this close to its upload URL expiry is rebuilt instead of used.
LINKEDIN_UPLOAD_URL_EXPIRY_MARGIN_SECONDS = 15 * 60

LINKEDIN_VIDEO_PROCESSING_FAILED = (
    "LinkedIn could not process this video, so it was not posted. Check that it is an MP4 "
    "with H.264 video and AAC sound, then publish again."
)
LINKEDIN_VIDEO_GONE = "LinkedIn no longer has the uploaded video. Publish again to upload it again."
LINKEDIN_VIDEO_UPLOAD_EXPIRED = (
    "The LinkedIn upload links for this video expired before it was sent. Publish again to "
    "start a new upload."
)
LINKEDIN_VIDEO_UPLOAD_INCOMPLETE = (
    "The LinkedIn video upload did not finish cleanly, so nothing was posted. Publish again to "
    "send the video again."
)
LINKEDIN_VIDEO_LAYOUT_CHANGED = (
    "LinkedIn asked for this video in parts PersonPress does not expect, so nothing was sent. "
    "Try publishing again later."
)


class LinkedInVideoError(LinkedInPublishError):
    """A LinkedIn video failure whose ``message`` is already plain (Story 29.9).

    ``discard_upload`` is True when the recorded upload can never be posted
    (expired upload URLs, a session that cannot be read back), so the
    publisher drops the recorded upload steps and a retry starts again.
    """

    def __init__(self, message: str, *, discard_upload: bool = False):
        super().__init__(message)
        self.discard_upload = discard_upload


class LinkedInVideoProcessingError(video_publish.ProcessingFailedError):
    """LinkedIn reported PROCESSING_FAILED, or no longer finds the video (plain message)."""

    def __init__(self, message: str, *, discard_upload: bool = True):
        super().__init__(Platform.linkedin.value, message)
        self.discard_upload = discard_upload


class LinkedInCoverRefusedError(PlatformError):
    """LinkedIn clearly refused to start an upload that asked for a cover (Story 36-8a). Nothing was uploaded."""


@dataclass(frozen=True)
class LinkedInVideoSession:
    video: str
    upload_token: str
    expires_at_ms: Optional[int]
    urls: tuple
    # Where the cover image goes (Story 36-8a): None when the upload asked for
    # no cover, "" when it did and LinkedIn gave no place for it.
    thumbnail_url: Optional[str] = None

    def expired(self, now_seconds: float) -> bool:
        if self.expires_at_ms is None:
            return False
        return now_seconds >= self.expires_at_ms / 1000.0 - LINKEDIN_UPLOAD_URL_EXPIRY_MARGIN_SECONDS


def seal_linkedin_video_session(
    video: str, upload_token: str, expires_at_ms: Optional[int], urls: list, thumbnail_url: Optional[str] = None
) -> str:
    """The init step's ref: the readable video URN plus the sealed session."""
    from app.core.security import encrypt_credential

    session = {"t": upload_token or "", "e": expires_at_ms, "u": list(urls)}
    if thumbnail_url is not None:
        session["c"] = thumbnail_url
    payload = json.dumps(session, separators=(",", ":"))
    packed = base64.b64encode(zlib.compress(payload.encode("utf-8"), 9)).decode("ascii")
    return f"{video}{LINKEDIN_VIDEO_SESSION_SEPARATOR}{encrypt_credential(packed)}"


def open_linkedin_video_session(ref: Optional[str]) -> Optional[LinkedInVideoSession]:
    """Read an init ref back, or None when it cannot be read (a rotated key, a damaged record)."""
    from cryptography.exceptions import InvalidTag

    from app.core.security import decrypt_credential

    if not ref or LINKEDIN_VIDEO_SESSION_SEPARATOR not in ref:
        return None
    video, _, sealed = ref.partition(LINKEDIN_VIDEO_SESSION_SEPARATOR)
    try:
        payload = json.loads(zlib.decompress(base64.b64decode(decrypt_credential(sealed))).decode("utf-8"))
    except (ValueError, TypeError, zlib.error, InvalidTag):
        return None
    urls = payload.get("u") if isinstance(payload, dict) else None
    if not video or not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
        return None
    expires = payload.get("e")
    return LinkedInVideoSession(
        video=video,
        upload_token=str(payload.get("t") or ""),
        expires_at_ms=(
            int(expires)
            if isinstance(expires, (int, float)) and not isinstance(expires, bool) and math.isfinite(expires)
            else None
        ),
        urls=tuple(urls),
        thumbnail_url=payload["c"] if isinstance(payload.get("c"), str) else None,
    )


def linkedin_video_part_layout(total_bytes: int, part_bytes: int) -> list:
    """The documented part ranges (inclusive) for a file of ``total_bytes``."""
    return [(start, min(start + part_bytes, total_bytes) - 1) for start in range(0, total_bytes, part_bytes)]


def _plain_platform_detail(text: Optional[str], limit: int = 200) -> str:
    """A platform's own reason, made safe for user copy: one line, no em-dash or double-dash, bounded."""
    if not text:
        return ""
    cleaned = " ".join(str(text).split())
    cleaned = re.sub(r"\s*(?:\u2014|\u2013|-{2,})\s*", ", ", cleaned).strip(" ,")
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "."
    return cleaned


def classify_linkedin_video_status(video: str, status: str, failure_reason: str = "") -> PublishStepResult:
    """Map ``/rest/videos`` status to the durable-wait contract (one status answer).

    AVAILABLE: ready. PROCESSING_FAILED: ``LinkedInVideoProcessingError`` with
    LinkedIn's reason appended when given. PROCESSING, WAITING_UPLOAD (finalize
    accepted, LinkedIn still assembling the parts), empty or unknown: pending,
    bounded by the policy's 30 minute maximum.
    """
    value = (status or "").upper()
    if value == "AVAILABLE":
        return video_publish.processing_ready(video)
    if value == "PROCESSING_FAILED":
        message = LINKEDIN_VIDEO_PROCESSING_FAILED
        detail = _plain_platform_detail(failure_reason)
        if detail:
            message = f"{message} LinkedIn said: {detail}"
        raise LinkedInVideoProcessingError(message)
    if value == "WAITING_UPLOAD":
        logger.info("LinkedIn video still waiting for its upload to be assembled")
    elif value not in ("PROCESSING", ""):
        logger.warning("LinkedIn video status unknown: %s", value[:40])
    return video_publish.processing_pending(video)


async def linkedin_video_status(video: str, access_token: str) -> PublishStepResult:
    """ONE ``/rest/videos/{urn}`` read for the durable wait.

    A 5xx, 429 or transport failure keeps waiting. A 404 means LinkedIn no
    longer has the video (dropped, rebuilt on retry). Other errors propagate.
    """
    try:
        status, reason = await linkedin_integration.get_video_status(access_token, video)
    except linkedin_integration.LinkedInVideoScopeError:
        raise
    except PlatformError as exc:
        code = exc.status_code or 0
        if code >= 500 or code == 429:
            logger.warning("LinkedIn video status read failed with %s; still waiting", code)
            return video_publish.processing_pending(video)
        if code == 404:
            raise LinkedInVideoProcessingError(LINKEDIN_VIDEO_GONE) from exc
        raise
    except httpx.TransportError:
        logger.warning("LinkedIn video status read did not complete; still waiting")
        return video_publish.processing_pending(video)
    return classify_linkedin_video_status(video, status, reason)


def _linkedin_video_session_or_fail(session: Optional[str], *, check_expiry: bool = True) -> LinkedInVideoSession:
    """The recorded upload session, or a discard error when it cannot be read or (for parts) is about to expire.

    Finalize passes ``check_expiry=False``: it is one call that may still
    succeed inside the margin, and LinkedIn's own EXPIRED_UPLOAD_URL answer
    decides there.
    """
    opened = open_linkedin_video_session(session)
    if opened is None:
        logger.warning("LinkedIn video upload session could not be read; the upload is rebuilt")
        raise LinkedInVideoError(LINKEDIN_VIDEO_UPLOAD_INCOMPLETE, discard_upload=True)
    if check_expiry and opened.expired(video_publish.wall_now()):
        raise LinkedInVideoError(LINKEDIN_VIDEO_UPLOAD_EXPIRED, discard_upload=True)
    return opened


def is_definite_linkedin_refusal(exc: PlatformError) -> bool:
    """True for a clear 4xx about the request itself: not sign-in, permission, a rate limit or a 408 (Story 36-8a)."""
    return (
        400 <= (exc.status_code or 0) < 500
        and exc.status_code not in (401, 408, 429)
        and not isinstance(exc, (LinkedInPublishError, linkedin_integration.LinkedInVideoScopeError))
    )


# After a finalize whose answer was lost, a status past WAITING_UPLOAD proves
# LinkedIn already accepted it.
_LINKEDIN_VIDEO_FINALIZED_STATUSES = frozenset({"PROCESSING", "AVAILABLE", "PROCESSING_FAILED"})


@register_step(Platform.linkedin.value, PostFormat.video)
async def linkedin_video_step(
    action: str,
    access_token: str,
    owner: str = "",
    author: str = "",
    session: Optional[str] = None,
    etags: Optional[str] = None,
    video: Optional[str] = None,
    bucket: str = "",
    path: str = "",
    total_bytes: int = 0,
    part_bytes: int = 0,
    title: str = "",
    text: str = "",
    cover_url: Optional[str] = None,
) -> PublishStepResult:
    """Run one step of a LinkedIn native video publish (Story 29.9, PUSH recipe of 29.3).

    - ``init``: ``initializeUpload`` for ``owner`` and ``total_bytes`` (with a
      place for the cover only when the cover image was just read); the
      instructions must match the documented 4194304-byte layout
      (``part_bytes``) or nothing is sent. Ref: ``{video}|{sealed session}``.
    - ``upload`` (``chunked_upload``): ``push_upload`` (index protocol, one
      part in memory at a time) PUTs part N to upload URL N and keeps the
      ETags in the checkpoint state. Ref: the ETags as a compact JSON list,
      so finalize can read them after the checkpoint is cleared.
    - ``cover`` (Story 36-8a, only for a post with a cover): PUT the image to
      the thumbnail URL of the session. Ref: "sent", or "" when LinkedIn gave
      no URL or the image could not be used. It never raises: the video is
      finalized and posted without the cover.
    - ``finalize``: ``finalizeUpload`` with the ETags in part order. Ref: the
      video URN.
    - ``status`` (``processing_wait``): one ``/rest/videos/{urn}`` read.
    - ``post`` (``non_idempotent``): ``/rest/posts`` with ``content.media``.

    Expired upload URLs (by the recorded expiry, or LinkedIn's 401 on a part)
    raise ``LinkedInVideoError(discard_upload=True)``. Holds no state and
    writes nothing to ``campaign_posts``; tokens and URLs never reach a log.
    """
    if action == "init":
        if not owner or total_bytes <= 0 or part_bytes <= 0:
            raise ValueError("linkedin video init step needs an owner, the file size and the part size")
        asks_for_cover = False
        if cover_url:
            # LinkedIn waits for a cover it was told about, so the image is
            # read and checked first.
            try:
                asks_for_cover = bool(await load_cover(cover_url))
            except Exception as exc:
                _log_unused_cover("LinkedIn", exc)
        thumbnail = {"thumbnail": True} if asks_for_cover else {}
        try:
            started = await linkedin_integration.initialize_video_upload(access_token, owner, total_bytes, **thumbnail)
        except PlatformError as exc:
            if asks_for_cover and is_definite_linkedin_refusal(exc):
                raise LinkedInCoverRefusedError(exc.platform, exc.status_code, exc.message) from exc
            raise
        expected = linkedin_video_part_layout(total_bytes, part_bytes)
        got = [(first, last) for first, last, _url in started["parts"]]
        if got != expected:
            logger.warning("LinkedIn video part layout differs: %d parts expected, %d given", len(expected), len(got))
            raise LinkedInVideoError(LINKEDIN_VIDEO_LAYOUT_CHANGED)
        ref = seal_linkedin_video_session(
            started["video"], started["upload_token"], started["expires_at_ms"],
            [url for _first, _last, url in started["parts"]],
            (started.get("thumbnail_url") or "") if asks_for_cover else None,
        )
        return PublishStepResult(ref=ref, extra={"parts": len(got)})
    if action == "upload":
        if not bucket or not path or total_bytes <= 0 or part_bytes <= 0:
            raise ValueError("linkedin video upload step needs the stored file and the part size")
        opened = _linkedin_video_session_or_fail(session)
        urls = opened.urls

        async def send_chunk(*, index: int, offset: int, data: bytes, is_last: bool, state: dict):
            kept = list(state.get("etags") or [])
            if index >= len(urls) or len(kept) != index:
                logger.warning(
                    "LinkedIn video checkpoint out of step: part %d of %d with %d ETags", index, len(urls), len(kept)
                )
                raise LinkedInVideoError(LINKEDIN_VIDEO_UPLOAD_INCOMPLETE, discard_upload=True)
            try:
                etag = await linkedin_integration.upload_video_part(urls[index], data)
            except linkedin_integration.LinkedInUploadUrlExpiredError as exc:
                raise LinkedInVideoError(LINKEDIN_VIDEO_UPLOAD_EXPIRED, discard_upload=True) from exc
            kept.append(etag)
            return {"etags": kept}

        outcome = await video_publish.push_upload(
            platform=Platform.linkedin.value,
            bucket=bucket,
            path=path,
            total_bytes=total_bytes,
            chunk_size=part_bytes,
            send_chunk=send_chunk,
            protocol=video_publish.ChunkProtocol.INDEX,
            upload_ref=opened.video,
        )
        collected = list((outcome.get("state") or {}).get("etags") or [])
        if len(collected) != len(urls):
            logger.warning("LinkedIn video upload ended with %d ETags for %d parts", len(collected), len(urls))
            raise LinkedInVideoError(LINKEDIN_VIDEO_UPLOAD_INCOMPLETE, discard_upload=True)
        return PublishStepResult(ref=json.dumps(collected, separators=(",", ":")), extra={"parts": len(collected)})
    if action == "cover":
        held = open_linkedin_video_session(session)
        thumbnail_url = held.thumbnail_url if held else None

        async def send_to_linkedin(data: bytes) -> str:
            await linkedin_integration.upload_video_thumbnail(thumbnail_url, data)
            return "sent"

        if cover_url and thumbnail_url == "":
            logger.warning("LinkedIn gave no place for the video cover")
        return PublishStepResult(
            ref=await _cover_or_nothing("LinkedIn", cover_url if thumbnail_url else None, send_to_linkedin)
        )
    if action == "finalize":
        opened = _linkedin_video_session_or_fail(session, check_expiry=False)
        try:
            part_ids = json.loads(etags or "[]")
        except ValueError:
            part_ids = None
        if not isinstance(part_ids, list) or len(part_ids) != len(opened.urls):
            logger.warning("LinkedIn video finalize found no usable ETag list; the upload is rebuilt")
            raise LinkedInVideoError(LINKEDIN_VIDEO_UPLOAD_INCOMPLETE, discard_upload=True)
        try:
            await linkedin_integration.finalize_video_upload(
                access_token, opened.video, opened.upload_token, [str(p) for p in part_ids]
            )
        except linkedin_integration.LinkedInUploadUrlExpiredError as exc:
            raise LinkedInVideoError(LINKEDIN_VIDEO_UPLOAD_EXPIRED, discard_upload=True) from exc
        except PlatformError as exc:
            # A retry after a finalize whose answer was lost may be refused
            # because LinkedIn already finalized it: one status read settles it.
            if exc.status_code in (401, 403):
                raise
            try:
                status, _reason = await linkedin_integration.get_video_status(access_token, opened.video)
            except (PlatformError, httpx.HTTPError):
                raise exc
            if status.upper() not in _LINKEDIN_VIDEO_FINALIZED_STATUSES:
                raise
            logger.warning("LinkedIn video finalize refused but the video is already %s; continuing", status[:20])
        return PublishStepResult(ref=opened.video)
    if not video:
        raise ValueError(f"linkedin video {action} step needs the video URN")
    if action == "status":
        return await linkedin_video_status(video, access_token)
    if action == "post":
        if not author:
            raise ValueError("linkedin video post step needs an author")
        post_urn = await linkedin_integration.create_video_post(access_token, author, title, video, text)
        return PublishStepResult(ref=post_urn, extra={"video": video})
    raise ValueError(f"unknown linkedin video step action: {action}")
