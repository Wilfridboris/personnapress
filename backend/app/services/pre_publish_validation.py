"""Pre-publish format validation framework (Story 27.8).

The single authority for Phase 1 format BUSINESS rules. The content-schema
registry (Story 27.3) owns SHAPE and type integrity; this layer adds only the
human-facing rules a format must satisfy before it can reach a platform:

  THREAD -- each post must be within X's per-post character limit.
  POLL   -- between 2 and 4 options, and a present, positive duration.
  CAROUSEL / MULTI_IMAGE (Story 28.2) -- the ordered media selection
           (``media_refs``) is within the platform range from
           ``platform_limits.media_count_range``, the caption is within the
           platform character limit, and each per-slide caption is within
           ``platform_limits.slide_caption_limit`` (Instagram Carousel alt
           text is capped at 1,000 characters, Story 28.3).

The publish gate additionally rejects a selectable format that has no
publisher yet (``post_formats.is_format_publishable``), so it is never
silently published as a feed post.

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
    CarouselContent,
    PollContent,
    ThreadContent,
    parse_content,
)
from app.db.repositories.media_items import get_media_items_by_ids
from app.services.platform_limits import (
    HARD_LIMITS,
    count_chars,
    image_url_extension,
    linkedin_multi_image_url_supported,
    media_count_range,
    over_limit,
    slide_caption_limit,
)
from app.services.post_formats import (
    format_not_publishable_message,
    is_format_publishable,
    is_media_selection_format,
    media_post_subject,
)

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


def validate_post(
    platform: str,
    post_format,
    content: dict | None,
    media_refs: list | None = None,
) -> list[str]:
    """Return plain-language violations for a single post leg.

    Returns an empty list when the leg is valid, not draftable yet (empty or
    unregistered shape), or is a format with no business rules (feed).
    Shape and type integrity are the registry's job; this layer never raises
    for a malformed or in-flight draft, it simply reports no business violation.

    ``media_refs`` is the leg's ordered media selection. It is read only for
    media formats (carousel, multi_image), whose count rule applies even before
    any caption is written.
    """
    fmt = _as_post_format(post_format)
    if fmt is None:
        return []

    if is_media_selection_format(fmt):
        return _validate_media_post(platform, fmt, content, media_refs)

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


def _media_count(media_refs) -> int:
    if isinstance(media_refs, (list, tuple)):
        return len(media_refs)
    return 0


def _validate_media_post(
    platform: str, fmt: PostFormat, content: dict | None, media_refs
) -> list[str]:
    messages: list[str] = []
    count = _media_count(media_refs)
    count_range = media_count_range(platform, fmt)
    if count_range is not None and not count_range.contains(count):
        subject = media_post_subject(platform, fmt)
        if count > count_range.max_items:
            messages.append(
                f"{subject} can have at most {count_range.max_items} images."
            )
        else:
            messages.append(
                f"{subject} needs between {count_range.min_items} and "
                f"{count_range.max_items} images."
            )

    parsed = None
    if content:
        try:
            parsed = parse_content(fmt, content)
        except Exception:
            # The registry owns shape; a malformed caption is not a business rule.
            parsed = None
    limit = HARD_LIMITS.get(platform)
    if isinstance(parsed, CarouselContent) and limit is not None:
        if over_limit(platform, parsed.caption or "") > 0:
            messages.append(f"The caption is over the {limit} character limit.")
    # Per-image text has its own cap where the platform publishes it elsewhere
    # (Instagram Carousel alt text, Story 28.3); otherwise the platform limit.
    slide_limit = slide_caption_limit(platform, fmt)
    if isinstance(parsed, CarouselContent) and slide_limit is not None:
        for index, slide in enumerate(parsed.slides or [], start=1):
            if slide.caption and count_chars(platform, slide.caption) > slide_limit:
                messages.append(
                    f"The caption for image {index} is over the {slide_limit} character limit."
                )
    return messages


def linkedin_image_format_violations(image_urls: list[str]) -> list[str]:
    """Plain messages for images LinkedIn Multi-image refuses, by position (Story 28.5).

    LinkedIn takes JPG, PNG, and GIF only, while the media pool also accepts
    WEBP. PersonnaPress does not convert images, so an unsupported image blocks
    the LinkedIn publish with a message naming the image and the fix.
    """
    messages: list[str] = []
    for index, url in enumerate(image_urls, start=1):
        if linkedin_multi_image_url_supported(url):
            continue
        extension = image_url_extension(url)
        kind = "a WEBP file" if extension == "webp" else "not a JPG, PNG, or GIF file"
        messages.append(
            f"Image {index} is {kind}. LinkedIn Multi-image posts accept JPG, PNG, "
            "or GIF images, so replace it to publish on LinkedIn."
        )
    return messages


async def _linkedin_media_file_violations(db: AsyncSession, campaign_id, media_refs) -> list[str]:
    """Look up a LinkedIn Multi-image selection and report unsupported image files.

    Positions follow ``media_refs``. A malformed ref, a missing item, or a
    non-image item is skipped here (the publisher reports those with its own
    plain reason); only known image files are checked.
    """
    ids: list[uuid.UUID | None] = []
    for ref in media_refs or []:
        try:
            ids.append(uuid.UUID(str(ref)))
        except (TypeError, ValueError):
            ids.append(None)
    known = [item_id for item_id in ids if item_id is not None]
    if not known:
        return []
    items = await get_media_items_by_ids(db, campaign_id, known)
    by_id = {item.id: item for item in items}
    urls: list[str] = []
    for item_id in ids:
        item = by_id.get(item_id) if item_id is not None else None
        if item is None or (item.media_type or "image") != "image":
            urls.append("")
        else:
            urls.append(item.url or "")
    return linkedin_image_format_violations(urls)


async def media_file_violations(
    db: AsyncSession, campaign_id, platform: str, post_format, media_refs, status=None
) -> list[str]:
    """File-type violations for a leg's media selection (Story 28.5).

    Only LinkedIn Multi-image has a file rule today (JPG, PNG, or GIF). Used by
    the publish gate and by the composer's post-format state so an unsupported
    image shows inline before publish. A published leg is never checked.
    """
    status_value = status.value if hasattr(status, "value") else status
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    if status_value == "published" or platform != "linkedin" or fmt != PostFormat.multi_image.value:
        return []
    return await _linkedin_media_file_violations(db, campaign_id, media_refs)


def media_count_violation(platform: str, post_format, count: int) -> str | None:
    """Return the over-maximum message for a selection write, else None.

    Writes reject only an over-maximum selection; an under-minimum selection is
    saved and surfaced by ``validate_post`` so a user can build it up gradually.
    """
    count_range = media_count_range(platform, post_format)
    if count_range is None or count <= count_range.max_items:
        return None
    subject = media_post_subject(platform, post_format)
    return f"{subject} can have at most {count_range.max_items} images."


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
        post_format = (
            post.post_format.value
            if hasattr(post.post_format, "value")
            else post.post_format
        )
        status = post.status.value if hasattr(post.status, "value") else post.status
        messages: list[str] = []
        # A selectable format with no publisher yet (multi_image until
        # Stories 28.4 and 28.5) must never be published as a feed post. An
        # already-published leg is never re-dispatched, so it is not gated.
        if status != "published" and not is_format_publishable(post.platform, post_format):
            messages.append(format_not_publishable_message(post.platform, post_format))
        media_refs = getattr(post, "media_refs", None)
        messages.extend(
            validate_post(post.platform, post.post_format, post.content, media_refs)
        )
        # LinkedIn Multi-image takes JPG, PNG, and GIF only (Story 28.5); a WEBP
        # from the pool blocks the publish here with a plain message.
        messages.extend(
            await media_file_violations(
                db, campaign_id, post.platform, post_format, media_refs, status
            )
        )
        if messages:
            violations.append(
                {
                    "platform": post.platform,
                    "post_format": post_format,
                    "messages": messages,
                }
            )
    return violations
