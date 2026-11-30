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
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

import httpx

from app.core.exceptions import PlatformError
from app.db.repositories.models import PostFormat, Platform
from app.integrations import meta as meta_integration
from app.integrations import twitter as twitter_integration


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


class InstagramCarouselError(PlatformError):
    """A carousel failure whose ``message`` is already plain language.

    Raised for container states PersonnaPress interprets itself (ERROR,
    EXPIRED, PUBLISHED, timeout), so the publisher shows the message alone
    instead of an internal status code.
    """

    def __init__(self, message: str):
        super().__init__("instagram", 422, message)

_INSTAGRAM_CONTAINER_READY = frozenset({"FINISHED"})
_INSTAGRAM_CONTAINER_FAILED = {
    "ERROR": "Instagram could not process the carousel images.",
    "EXPIRED": "The Instagram carousel expired before it was published.",
    # A parent container that is already PUBLISHED cannot be published again.
    "PUBLISHED": (
        "This Instagram carousel was already published. Check your Instagram "
        "profile before publishing again."
    ),
}


async def _await_instagram_container_ready(container_id: str, access_token: str) -> str:
    """Poll a container's status until FINISHED, within a fixed bound.

    Each check is ONE call to the thin ``get_instagram_container_status``; this
    loop is the only polling in the carousel flow. Raises
    ``InstagramCarouselError`` with a plain message on ERROR, EXPIRED,
    PUBLISHED, or when the bound runs out. No database lock is held while it
    waits: the engine commits after every recorded step.
    """
    last_status = ""
    for attempt in range(INSTAGRAM_CONTAINER_POLL_MAX_CHECKS):
        if attempt > 0:
            await asyncio.sleep(INSTAGRAM_CONTAINER_POLL_INTERVAL_SECONDS)
        last_status = await meta_integration.get_instagram_container_status(container_id, access_token)
        if last_status in _INSTAGRAM_CONTAINER_READY:
            return last_status
        if last_status in _INSTAGRAM_CONTAINER_FAILED:
            raise InstagramCarouselError(_INSTAGRAM_CONTAINER_FAILED[last_status])
    raise InstagramCarouselError(
        "The Instagram carousel did not finish processing in time. Try publishing again."
    )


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


class XMultiImageError(PlatformError):
    """An X Multi-image failure whose ``message`` is already plain language.

    Raised for problems PersonnaPress detects itself (an image that cannot be
    loaded from storage), so the publisher shows the message alone instead of
    an internal status code.
    """

    def __init__(self, message: str):
        super().__init__("X", 422, message)


X_MULTI_IMAGE_LOAD_FAILED = "An image in this X Multi-image post could not be loaded. Try publishing again."
X_MULTI_IMAGE_UNSUPPORTED = "Each image in an X Multi-image post must be a PNG, JPG, or WEBP file under 5 MB."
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
    """Read one image from PersonnaPress storage for an X upload.

    A storage read, not an X call. Any failure becomes ``XMultiImageError``
    with a plain message; the URL and the underlying error go to the logs only
    through the publisher.
    """
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(image_url)
        resp.raise_for_status()
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise XMultiImageError(X_MULTI_IMAGE_LOAD_FAILED) from exc
    if not resp.content:
        raise XMultiImageError(X_MULTI_IMAGE_LOAD_FAILED)
    declared = (resp.headers.get("content-type", "") or "").split(";")[0].strip().lower()
    # A declared type must be an image X accepts here (an HTML error page or a
    # GIF is refused before any upload); a missing or generic type falls back
    # to the URL extension.
    if declared and declared != "application/octet-stream" and declared not in _X_IMAGE_MIMES:
        raise XMultiImageError(X_MULTI_IMAGE_UNSUPPORTED)
    if len(resp.content) > X_IMAGE_MAX_BYTES:
        raise XMultiImageError(X_MULTI_IMAGE_UNSUPPORTED)
    return resp.content, _x_image_mime(declared, image_url)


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
