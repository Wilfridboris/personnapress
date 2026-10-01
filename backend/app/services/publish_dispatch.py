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
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from app.db.repositories.models import PostFormat, Platform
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
