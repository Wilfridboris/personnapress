"""Pre-publish format validation framework (Story 27.8).

The single authority for Phase 1 format BUSINESS rules. The content-schema
registry (Story 27.3) owns SHAPE and type integrity; this layer adds only the
human-facing rules a format must satisfy before it can reach a platform:

  THREAD -- each post must be within X's per-post character limit.
  POLL   -- between 2 and 4 options, and a present, positive duration.

``validate_post`` returns plain-language violation messages for one leg.
``validate_campaign_for_publish`` aggregates over every leg of a campaign.

The review endpoint reads these violations (surface, non-destructive); the
publish and schedule endpoints enforce them (hard 422 gate, dispatch nothing).

Messages are plain language that name the constraint: no em-dashes, no
double-dashes, no emoji, no raw API error codes, no field paths.
"""
from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.campaign_posts import list_campaign_posts_for_campaign
from app.db.repositories.models import PostFormat
from app.schemas.content_schemas import (
    PollContent,
    ThreadContent,
    parse_content,
)
from app.services.platform_limits import HARD_LIMITS, over_limit

# Minimum and maximum poll options enforced as a Phase 1 business rule. The
# registry (27.3) only checks that options is a non-empty list of strings.
_POLL_MIN_OPTIONS = 2
_POLL_MAX_OPTIONS = 4

# X poll duration bounds in minutes (X API accepts 5 minutes to 7 days). The
# registry only checks that duration_minutes is an int; this is the business
# rule that keeps a hand-edited or hallucinated duration from reaching X only to
# be rejected mid-publish.
_POLL_MIN_DURATION_MINUTES = 5
_POLL_MAX_DURATION_MINUTES = 10080

# Maximum posts in a single thread, enforced so a pathologically long thread is
# blocked before any tweet is posted rather than firing an unbounded number of
# sequential X writes and failing mid-sequence. Comfortably above a normal
# thread; the generator drafts 3 to 7 posts.
_THREAD_MAX_POSTS = 25

# The X per-post character limit, read from the single source of truth so the
# number is never hardcoded here.
_X_LIMIT = HARD_LIMITS["x"]


def _as_post_format(post_format) -> PostFormat | None:
    """Coerce a string or PostFormat into a PostFormat, or None if unknown."""
    if isinstance(post_format, PostFormat):
        return post_format
    try:
        return PostFormat(post_format)
    except ValueError:
        return None


def validate_post(platform: str, post_format, content: dict | None) -> list[str]:
    """Return plain-language Phase 1 violations for a single post leg.

    Returns an empty list when the leg is valid, not draftable yet (empty or
    unregistered shape), or is a format with no Phase 1 business rules (feed).
    Shape and type integrity are the registry's job; this layer never raises
    for a malformed or in-flight draft, it simply reports no business violation.
    """
    fmt = _as_post_format(post_format)
    if fmt is None:
        return []

    # Not-yet-draftable legs (empty content, or a job still in flight) carry no
    # Phase 1 violation. The content-schema registry owns shape; a bad shape
    # here means the draft is not ready, not that a business rule is broken.
    if not content:
        return []

    try:
        parsed = parse_content(fmt, content)
    except Exception:
        # Unregistered format (UnsupportedFormatError) or a shape the registry
        # rejects (ValidationError): the registry is the authority for those, so
        # this layer stays silent and never raises here.
        return []

    if fmt is PostFormat.thread and isinstance(parsed, ThreadContent):
        return _validate_thread(parsed, platform)
    if fmt is PostFormat.poll and isinstance(parsed, PollContent):
        return _validate_poll(parsed)

    # feed and any other format carry no Phase 1 business rule.
    return []


def _validate_thread(thread: ThreadContent, platform: str) -> list[str]:
    # The limit and overage are read from the single source of truth for the
    # actual platform, never hardcoded. Thread is an X-only format in Phase 1,
    # so the message names X; keying off the platform keeps the limit correct if
    # a thread format is ever offered on another platform.
    limit = HARD_LIMITS.get(platform, _X_LIMIT)
    messages: list[str] = []
    if len(thread.posts) > _THREAD_MAX_POSTS:
        messages.append(
            f"A thread can have at most {_THREAD_MAX_POSTS} posts."
        )
    for index, post in enumerate(thread.posts, start=1):
        if over_limit(platform, post.text) > 0:
            messages.append(
                f"Thread post {index} is over the {limit} character limit for X."
            )
    return messages


def _validate_poll(poll: PollContent) -> list[str]:
    messages: list[str] = []
    option_count = len(poll.options)
    if option_count < _POLL_MIN_OPTIONS or option_count > _POLL_MAX_OPTIONS:
        messages.append(
            f"A poll needs between {_POLL_MIN_OPTIONS} and {_POLL_MAX_OPTIONS} options."
        )
    if poll.duration_minutes is None or poll.duration_minutes <= 0:
        messages.append("A poll needs a duration.")
    elif (
        poll.duration_minutes < _POLL_MIN_DURATION_MINUTES
        or poll.duration_minutes > _POLL_MAX_DURATION_MINUTES
    ):
        messages.append(
            f"A poll duration must be between {_POLL_MIN_DURATION_MINUTES} minutes "
            f"and {_POLL_MAX_DURATION_MINUTES} minutes."
        )
    return messages


async def validate_campaign_for_publish(
    db: AsyncSession,
    campaign_id: uuid.UUID,
    platforms: list[str] | None = None,
) -> list[dict]:
    """Aggregate Phase 1 violations across the legs of a campaign.

    Returns one entry ``{platform, post_format, messages}`` per leg that has at
    least one violation. An empty list means the campaign is clear to publish.

    ``platforms`` scopes validation to the platforms actually being published.
    When it is falsy (``None`` or empty), every leg is validated (publish-all).
    When a subset is given, legs for other platforms are skipped so a valid
    partial publish is never blocked by an unrelated, unselected leg.
    """
    posts = await list_campaign_posts_for_campaign(db, campaign_id)
    violations: list[dict] = []
    for post in posts:
        if platforms and post.platform not in platforms:
            continue
        messages = validate_post(post.platform, post.post_format, post.content)
        if messages:
            post_format = (
                post.post_format.value
                if hasattr(post.post_format, "value")
                else post.post_format
            )
            violations.append(
                {
                    "platform": post.platform,
                    "post_format": post_format,
                    "messages": messages,
                }
            )
    return violations
