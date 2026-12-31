"""Pre-publish format validation framework (Story 27.8).

The single authority for Phase 1 format BUSINESS rules. The content-schema
registry (Story 27.3) owns SHAPE and type integrity; this layer adds only the
human-facing rules a format must satisfy before it can reach a platform:

  THREAD -- each post must be within X's per-post character limit.
  POLL   -- per-platform rules from ``platform_limits.poll_limits`` (Story
           28.8): option count, question and option length, and duration (X:
           5 minutes to 7 days; LinkedIn: 1 day, 3 days, 1 week, or 2 weeks).
  CAROUSEL / MULTI_IMAGE (Story 28.2) -- the ordered media selection
           (``media_refs``) is within the platform range from
           ``platform_limits.media_count_range``, the caption is within the
           platform character limit, and each per-slide caption is within
           ``platform_limits.slide_caption_limit`` (Instagram Carousel alt
           text is capped at 1,000 characters, Story 28.3).
  REEL (Story 29.4) -- exactly one ready video that fits the platform's
           video rules (``video_constraints.validate_video``), and a caption
           within the platform character limit.
  STORY (Story 28.6) -- exactly one image, and no caption or per-image text:
           Stories publish the image only, so text is reported, never dropped.
           A Facebook Story image must also be a file type Meta accepts
           (Story 28.7: a WEBP from the pool is blocked, never converted).
           An Instagram Story takes one image or one video (Story 29.5); a
           video is checked against the constraint-map's Story rules.
  DOCUMENT (Story 28.9) -- LinkedIn Document title, post text, slide count,
           and per-slide heading and text lengths from ``platform_limits``.
  SHORT (Story 32-5) -- one video that fits, a title, a description YouTube
           takes, and an answer to "made for kids" from the post or from its
           channel. The clauses and their order are in ``youtube_short``.
  POST (feed, Story 34-22) -- an Instagram Post has an image, the text a
           feed publish sends (with the publisher's fallback) is not empty
           and is within ``HARD_LIMITS``, so the card, the gate and the
           publisher (which skips or stops such a Post) agree.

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

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.campaign_posts import list_campaign_posts_for_campaign, pick_active_campaign_post
from app.db.repositories.models import PostFormat
from app.schemas.content_schemas import (
    CarouselContent,
    DocumentContent,
    PollContent,
    ShortContent,
    ThreadContent,
    parse_content,
)
from app.db.repositories.media_items import get_media_items_by_ids
from app.services.document_render import document_post_recorded, document_publish_blocker
from app.services.platform_limits import (
    DOCUMENT_MAX_SLIDE_BODY_CHARS,
    DOCUMENT_MAX_SLIDE_TITLE_CHARS,
    DOCUMENT_MAX_TITLE_CHARS,
    DOCUMENT_SLIDE_RANGE,
    HARD_LIMITS,
    INSTAGRAM_STORY_IMAGE_FORMATS,
    count_chars,
    facebook_story_url_supported,
    threads_image_url_supported,
    image_url_extension,
    instagram_caption_tag_messages,
    linkedin_multi_image_url_supported,
    media_count_range,
    media_text_supported,
    over_limit,
    poll_limits,
    poll_question_chars,
    slide_caption_limit,
)
from app.services.post_formats import (
    format_phrase,
    format_not_publishable_message,
    is_format_publishable,
    is_media_selection_format,
    is_single_video_format,
    is_video_or_image_format,
    media_post_subject,
    platform_display_name,
    takes_video,
    is_mixed_media_format,
)
from app.services import youtube_short
from app.services.video_constraints import validate_video, video_metadata_from_meta
from app.services.video_removed import MEDIA_VIDEO_REMOVED, VIDEO_REMOVED_MESSAGE, is_removed

logger = logging.getLogger(__name__)

# Maximum posts in a single thread, enforced so a pathologically long thread is
# blocked before any tweet is posted rather than firing an unbounded number of
# sequential X writes and failing mid-sequence. Comfortably above a normal
# thread; the generator drafts 3 to 7 posts.
THREAD_MAX_POSTS = 25
_THREAD_MAX_POSTS = THREAD_MAX_POSTS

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


# Formats whose content must be drafted before publishing (FN-9).
_NEEDS_DRAFT_FORMATS = frozenset({PostFormat.poll, PostFormat.thread, PostFormat.document})

# (platform, format) pairs whose per-image text is never published (FN-13): X
# Multi-image keeps it as a note in PersonPress only, so its length never
# blocks publishing (the editor still caps what it stores).
_UNPUBLISHED_SLIDE_TEXT = frozenset(
    {("x", PostFormat.multi_image.value), ("threads", PostFormat.carousel.value)}  # Threads: Story 29.10
)


def not_drafted_message(platform: str, post_format) -> str:
    """Plain message for a Poll, Thread or Document with no drafted content (FN-9)."""
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    return (
        f"The {format_phrase(platform, fmt)} is not drafted yet. "
        "Draft it, then publish."
    )


# The platforms whose Post (feed) text lives on the Campaign columns.
FEED_TEXT_PLATFORMS = frozenset({"x", "linkedin", "instagram", "facebook_page", "threads"})


@dataclass(frozen=True)
class FeedPost:
    """What a Post (feed) publish sends for one platform (Story 34-22).

    ``text`` is the text after the publisher's fallback ("" when there is
    none); ``has_image`` whether the Campaign has its main image.
    """

    text: str
    has_image: bool


FEED_EMPTY_TEXT_MESSAGE = "Add post text."
INSTAGRAM_NEEDS_IMAGE_MESSAGE = "Add an image to post on Instagram."


def feed_post(campaign, platform: str) -> FeedPost | None:
    """The Post (feed) a publish would send for this platform, or None when not a feed platform.

    The same fallback chain as ``dispatch_publish`` (``resolve_platform_text``):
    Instagram and Facebook fall back to the LinkedIn text, Threads to the X
    text. Never raises: a Campaign that cannot be read gives None.
    """
    if campaign is None or platform not in FEED_TEXT_PLATFORMS:
        return None
    from app.services.publishing import resolve_platform_text

    try:
        text = resolve_platform_text(campaign, platform)
        image = getattr(campaign, "image_url", None)
    except Exception:
        return None
    if not isinstance(text, str):
        return None
    return FeedPost(text=text, has_image=isinstance(image, str) and bool(image.strip()))


def feed_post_text(campaign, platform: str) -> str | None:
    """The non-empty text a Post (feed) publish sends for this platform, or None."""
    post = feed_post(campaign, platform)
    return post.text if post is not None and post.text.strip() else None


def feed_post_messages(platform: str, post: FeedPost | None) -> list[str]:
    """Why this Post (feed) cannot publish: the same skips and stop as the publisher.

    The publisher skips an Instagram Post with no image and any Post whose
    text is empty after the fallback, and stops one over the platform limit.
    None (not checked) gives no message.
    """
    if post is None:
        return []
    if platform == "instagram" and not post.has_image:
        return [INSTAGRAM_NEEDS_IMAGE_MESSAGE]
    if not post.text.strip():
        return [FEED_EMPTY_TEXT_MESSAGE]
    message = feed_over_limit_message(platform, post.text)
    return [message] if message else []


def feed_over_limit_message(platform: str, text: str | None) -> str | None:
    """The message "Post text is 12 characters over the X limit.", or None within the limit.

    The same limit as the publisher's ``over_limit`` result (``HARD_LIMITS``).
    Empty text is never over (``feed_post_messages`` reports it as empty).
    """
    if not text:
        return None
    overage = over_limit(platform, text)
    if overage <= 0:
        return None
    unit = "character" if overage == 1 else "characters"
    return f"Post text is {overage} {unit} over the {platform_display_name(platform)} limit."


def validate_post(
    platform: str,
    post_format,
    content: dict | None,
    media_refs: list | None = None,
    *,
    feed: FeedPost | None = None,
) -> list[str]:
    """Return plain-language violations for a single post leg.

    Returns an empty list when the leg is valid, not draftable yet (empty or
    unregistered shape), or a Post (feed) within the platform limit.
    Shape and type integrity are the registry's job; this layer never raises
    for a malformed or in-flight draft, it simply reports no business violation.

    ``media_refs`` is the leg's ordered media selection. It is read only for
    media formats (carousel, multi_image), whose count rule applies even before
    any caption is written.

    ``feed`` (Story 34-22) is what a Post (feed) publish sends
    (``feed_post``); it is checked only when the leg is a Post: an Instagram
    Post needs an image, the text must not be empty after the fallback, and
    it must be within the platform limit. None leaves the Post unchecked.
    """
    fmt = _as_post_format(post_format)
    if fmt is None:
        return []

    if fmt is PostFormat.feed:
        return feed_post_messages(platform, feed)

    if is_media_selection_format(fmt):
        return _validate_media_post(platform, fmt, content, media_refs)

    # FN-9: an empty Poll, Thread or Document would pass the gate and then
    # fail inside the publisher as "failed unexpectedly"; say it plainly.
    if not content and fmt in _NEEDS_DRAFT_FORMATS:
        return [not_drafted_message(platform, fmt)]

    # Other not-yet-draftable legs (empty content, or a job still in flight)
    # carry no Phase 1 violation. The content-schema registry owns shape; a bad
    # shape here means the draft is not ready, not that a business rule is broken.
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
        return _validate_poll(parsed, platform)
    if fmt is PostFormat.document and isinstance(parsed, DocumentContent):
        return _validate_document(parsed, platform)

    # Any other format carries no Phase 1 business rule.
    return []


def _validate_document(parsed: DocumentContent, platform: str) -> list[str]:
    """Plain-language rules for LinkedIn Document content (Story 28.9).

    Every bound comes from ``platform_limits``. The renderer also shrinks or
    continues text so a slide never overflows; these rules keep slides legible.
    """
    messages: list[str] = []
    if len(parsed.title) > DOCUMENT_MAX_TITLE_CHARS:
        messages.append(f"The document title is over the {DOCUMENT_MAX_TITLE_CHARS} character limit.")
    limit = HARD_LIMITS.get(platform)
    if limit is not None and over_limit(platform, parsed.text or "") > 0:
        messages.append(f"The post text is over the {limit} character limit.")
    if not DOCUMENT_SLIDE_RANGE.contains(len(parsed.slides)):
        messages.append(
            f"A {platform_display_name(platform)} Document needs between "
            f"{DOCUMENT_SLIDE_RANGE.min_items} and {DOCUMENT_SLIDE_RANGE.max_items} slides."
        )
    for index, slide in enumerate(parsed.slides, start=1):
        if len(slide.title) > DOCUMENT_MAX_SLIDE_TITLE_CHARS:
            messages.append(
                f"The heading of slide {index} is over the {DOCUMENT_MAX_SLIDE_TITLE_CHARS} character limit."
            )
        if len(slide.body or "") > DOCUMENT_MAX_SLIDE_BODY_CHARS:
            messages.append(
                f"The text of slide {index} is over the {DOCUMENT_MAX_SLIDE_BODY_CHARS} character limit."
            )
    return messages


def _media_count(media_refs) -> int:
    if isinstance(media_refs, (list, tuple)):
        return len(media_refs)
    return 0


def short_content(content: dict | None) -> ShortContent:
    """The stored content of a Short; one that cannot be read counts as empty, so it is never ready."""
    try:
        parsed = parse_content(PostFormat.short, content or {})
    except Exception:
        parsed = None
    return parsed if isinstance(parsed, ShortContent) else ShortContent()


async def short_post_messages(db: AsyncSession, post, *, fire_time: bool = False) -> list[str]:
    """What stops a Short besides its content: YouTube refused this video before, or the channel still needs an
    answer for children or a sign-in that works."""
    if _as_post_format(post.post_format) is not PostFormat.short or getattr(post.status, "value", post.status) == "published":
        return []
    from app.services.youtube_connection import channel_facts
    from app.services.youtube_publish import refused_before

    refused = refused_before(post)
    messages = [refused] if refused else []
    facts = await channel_facts(db, post.client_id)
    if facts is None:  # Not connected: every caller already says so.
        return messages
    return messages + youtube_short.channel_clauses(short_content(post.content), facts, fire_time=fire_time)


def ordered_messages(platform: str, messages: list[str]) -> list[str]:
    """Each message once; those of a Short in the order of the UX design."""
    return youtube_short.in_order(messages) if platform == youtube_short.PLATFORM else list(dict.fromkeys(messages))


def _validate_media_post(
    platform: str, fmt: PostFormat, content: dict | None, media_refs
) -> list[str]:
    if fmt is PostFormat.short:
        no_video = [] if _media_count(media_refs) == 1 else [youtube_short.CHOOSE_VIDEO]
        return no_video + youtube_short.text_clauses(short_content(content))
    messages: list[str] = []
    count = _media_count(media_refs)
    if is_single_video_format(platform, fmt) and count != 1:
        # A Reel (Story 29.4) publishes exactly one video; its fit to the
        # platform's video rules is checked with the item (media_file_violations).
        messages.append(f"{media_post_subject(platform, fmt)} needs exactly one video.")
    count_range = media_count_range(platform, fmt)
    if count_range is not None and not count_range.contains(count):
        subject = media_post_subject(platform, fmt)
        if count_range.min_items == count_range.max_items:
            # A fixed count (a Story takes exactly one image, or for an
            # Instagram Story one image or one video, Story 29.5).
            messages.append(f"{subject} needs exactly {_fixed_items(platform, fmt, count_range.min_items)}.")
        else:
            # A carousel that mixes images and videos (Threads, Story 29.10)
            # counts items; every other ranged format counts images.
            noun = "items" if is_mixed_media_format(platform, fmt) else "images"
            if count > count_range.max_items:
                messages.append(f"{subject} can have at most {count_range.max_items} {noun}.")
            else:
                messages.append(
                    f"{subject} needs between {count_range.min_items} and "
                    f"{count_range.max_items} {noun}."
                )

    parsed = None
    if content:
        try:
            parsed = parse_content(fmt, content)
        except Exception:
            # The registry owns shape; a malformed caption is not a business rule.
            parsed = None
    if not media_text_supported(platform, fmt):
        # Image-only formats (Stories, Story 28.6): any text would be dropped by
        # the platform, so say so plainly instead of publishing without it.
        if isinstance(parsed, CarouselContent):
            single = count_range is not None and count_range.max_items == 1
            messages.extend(_text_not_shown_messages(platform, parsed, single_image=single))
        elif content:
            # Unreadable stored text must not pass silently and then be dropped.
            messages.append(
                f"This {format_phrase(platform, fmt.value)} "
                "could not be read. Select the image again to publish it."
            )
        return messages
    limit = HARD_LIMITS.get(platform)
    if isinstance(parsed, CarouselContent) and limit is not None:
        if over_limit(platform, parsed.caption or "") > 0:
            messages.append(f"The caption is over the {limit} character limit.")
    if platform == "instagram" and is_single_video_format(platform, fmt) and isinstance(parsed, CarouselContent):
        # A Reel caption is refused by Instagram above its tag limits (Story 29.4).
        messages.extend(instagram_caption_tag_messages(parsed.caption or ""))
    # Per-image text has its own cap where the platform publishes it elsewhere
    # (Instagram Carousel alt text, Story 28.3); otherwise the platform limit.
    slide_limit = slide_caption_limit(platform, fmt)
    if (platform, fmt.value) in _UNPUBLISHED_SLIDE_TEXT:
        slide_limit = None
    if isinstance(parsed, CarouselContent) and slide_limit is not None:
        for index, slide in enumerate(parsed.slides or [], start=1):
            if slide.caption and count_chars(platform, slide.caption) > slide_limit:
                messages.append(
                    f"The caption for image {index} is over the {slide_limit} character limit."
                )
    return messages


_NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four"}


def _fixed_items(platform: str, post_format, count: int) -> str:
    """The fixed-count phrase: "one image", or "one image or one video" for a Story that takes either."""
    if count == 1 and is_video_or_image_format(platform, post_format):
        return "one image or one video"
    return _images(count)


def _images(count: int) -> str:
    """Spell an image count for a message: "one image", "two images", "12 images"."""
    word = _NUMBER_WORDS.get(count, str(count))
    return f"{word} image" if count == 1 else f"{word} images"


def _text_not_shown_messages(
    platform: str, parsed: CarouselContent, *, single_image: bool = False
) -> list[str]:
    """Plain messages for text an image-only Story would never show (Story 28.6).

    ``single_image`` drops the image number from the message when the format
    holds exactly one image.
    """
    name = platform_display_name(platform)
    messages: list[str] = []
    if (parsed.caption or "").strip():
        messages.append(
            f"{name} Stories do not show a caption. Remove the caption to publish this Story."
        )
    for index, slide in enumerate(parsed.slides or [], start=1):
        if (slide.caption or "").strip():
            which = "the text on the image" if single_image and index == 1 else f"the text for image {index}"
            messages.append(
                f"{name} Stories do not show text on the image. Remove {which} "
                "to publish this Story."
            )
    return messages


def linkedin_image_format_violations(image_urls: list[str]) -> list[str]:
    """Plain messages for images LinkedIn Multi-image refuses, by position (Story 28.5).

    LinkedIn takes JPG, PNG, and GIF only, while the media pool also accepts
    WEBP. PersonPress does not convert images, so an unsupported image blocks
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


def facebook_story_image_format_violations(image_urls: list[str]) -> list[str]:
    """Plain message when a Facebook Story image is a file type Meta refuses (Story 28.7).

    Facebook Page photo Stories take JPG, PNG, GIF, BMP, or TIFF photos, while
    the media pool also accepts WEBP. PersonPress does not convert images.
    """
    messages: list[str] = []
    for url in image_urls:
        if facebook_story_url_supported(url):
            continue
        extension = image_url_extension(url)
        kind = "a WEBP file" if extension == "webp" else "not a JPG, PNG, GIF, BMP, or TIFF file"
        messages.append(
            f"The Story image is {kind}. Facebook Stories accept JPG, PNG, GIF, BMP, "
            "or TIFF images, so replace it to publish on Facebook."
        )
    return messages


def threads_carousel_image_violations(image_urls: list[str]) -> list[str]:
    """Plain message per carousel image Threads refuses (JPEG and PNG only, Story 29.10).

    ``image_urls`` is in selection order with "" for a non-image item, so the
    item number matches what the user sees. PersonPress does not convert.
    """
    messages: list[str] = []
    for index, url in enumerate(image_urls, start=1):
        if not url or threads_image_url_supported(url):
            continue
        # Only a named, refused extension reaches here (no extension passes).
        extension = image_url_extension(url)
        messages.append(
            f"Item {index} is a {extension.upper()} file. Threads accepts JPG or PNG images, "
            "so replace it to publish on Threads."
        )
    return messages


async def _selection_image_urls(db: AsyncSession, campaign_id, media_refs) -> list[str]:
    """Resolve a selection to image URLs in ``media_refs`` order.

    A malformed ref, a missing item, or a non-image item yields "" (the
    publisher reports those with its own plain reason), so only known image
    files are checked by the file rules.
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
    return urls


async def _linkedin_media_file_violations(db: AsyncSession, campaign_id, media_refs) -> list[str]:
    """Look up a LinkedIn Multi-image selection and report unsupported image files."""
    urls = await _selection_image_urls(db, campaign_id, media_refs)
    return linkedin_image_format_violations(urls)


async def media_file_violations(
    db: AsyncSession, campaign_id, platform: str, post_format, media_refs, status=None, *, fire_time: bool = False
) -> list[str]:
    """File-type violations for a leg's media selection (Story 28.5).

    File rules: LinkedIn Multi-image (JPG, PNG, or GIF) and the Facebook Story
    (JPG, PNG, GIF, BMP, or TIFF, Story 28.7). Used by the publish gate and by
    the composer's post-format state so an unsupported image shows inline
    before publish. A published leg is never checked.
    """
    status_value = status.value if hasattr(status, "value") else status
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    if status_value == "published":
        return []
    video_messages: list[str] = []
    if takes_video(platform, fmt):
        # Epic 29: a video leg is checked against the platform's video rules
        # from the constraint-map, at approval (review state) and in the gate.
        video_messages = await video_selection_violations(
            db, campaign_id, platform, fmt, media_refs, fire_time=fire_time, for_ready_line=True
        )
        if is_single_video_format(platform, fmt):
            return video_messages
        if video_messages and not is_mixed_media_format(platform, fmt):
            return video_messages
    if platform == "linkedin" and fmt == PostFormat.multi_image.value:
        return await _linkedin_media_file_violations(db, campaign_id, media_refs)
    if platform == "facebook_page" and fmt == PostFormat.story.value:
        urls = await _selection_image_urls(db, campaign_id, media_refs)
        return facebook_story_image_format_violations(urls)
    if platform == "threads" and fmt == PostFormat.carousel.value:
        # Story 29.10: each video item was checked above; images are checked here.
        urls = await _selection_image_urls(db, campaign_id, media_refs)
        return video_messages + threads_carousel_image_violations(urls)
    return []


def _video_subject(platform: str, fmt: str) -> str:
    """Lowercase-led phrase for a video leg, e.g. "this Instagram Reel"."""
    return f"this {format_phrase(platform, fmt)}"


async def video_selection_violations(
    db: AsyncSession, campaign_id, platform: str, post_format, media_refs, *, fire_time: bool = False,
    for_ready_line: bool = False,
) -> list[str]:
    """Plain messages for a video leg's selected video (Epic 29, AD-9).

    For a single-video format (an Instagram Reel, Story 29.4) the one item must
    exist, be a video, and be ready; then its stored, verified facts
    (``video_metadata_from_meta``) are checked with ``validate_video`` against
    the platform's rules from the constraint-map, whose messages name the rule
    and the limit. For a format that takes an image or a video (a Story), only
    a selected video is checked here. Used by the publish and schedule gate and
    by the review state, never at scheduled fire time. A count problem is
    reported by ``validate_post``. ``for_ready_line``: see ``video_item_violations``.
    """
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    if _skips_item_check(platform, fmt, media_refs):
        return []
    known = [item_id for item_id in _ref_ids(media_refs) if item_id is not None]
    items = await get_media_items_by_ids(db, campaign_id, known) if known else []
    return video_item_violations(
        platform, fmt, media_refs, {item.id: item for item in items}, fire_time=fire_time, for_ready_line=for_ready_line
    )


def _skips_item_check(platform: str, fmt: str, media_refs) -> bool:
    """A Reel, or a Story that takes one image or one video (Story 29.5), with
    a wrong count: the count message comes from validate_post; per-item
    messages next to it would only repeat the problem."""
    single = is_single_video_format(platform, fmt)
    return len(media_refs or []) != 1 and (single or is_video_or_image_format(platform, fmt))


def _ref_ids(media_refs) -> list[uuid.UUID | None]:
    ids: list[uuid.UUID | None] = []
    for ref in media_refs or []:
        try:
            ids.append(uuid.UUID(str(ref)))
        except (TypeError, ValueError):
            ids.append(None)
    return ids


def video_item_violations(
    platform: str, post_format, media_refs, by_id: dict, *, fire_time: bool = False, for_ready_line: bool = False,
) -> list[str]:
    """``video_selection_violations`` on items the caller already loaded.

    ``by_id`` maps media item ids (UUID) to the Campaign's own items; a ref
    with no entry reads as gone. Lets a caller that checks many posts (week
    plan approve, batch 13) load their items in one query. ``for_ready_line``: a
    Short says only that its video does not fit; the card names the reason next to the video.
    """
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    if _skips_item_check(platform, fmt, media_refs):
        return []
    single = is_single_video_format(platform, fmt)
    ids = _ref_ids(media_refs)
    subject = _video_subject(platform, fmt)
    # A carousel that mixes images and videos (Threads, Story 29.10) names the
    # item each message is about, in selection order.
    numbered = is_mixed_media_format(platform, fmt)
    messages: list[str] = []
    for position, item_id in enumerate(ids, start=1):
        item = by_id.get(item_id) if item_id is not None else None
        if numbered:
            item_messages = _carousel_video_item_messages(platform, fmt, item, fire_time=fire_time)
            messages.extend(f"Item {position}: {message}" for message in item_messages)
            continue
        if is_removed(item):
            messages.append(VIDEO_REMOVED_MESSAGE)
            continue
        if item is None or not (item.url or "").strip():
            blank_video = item is not None and (item.media_type or "image") == "video"
            if not single and not blank_video:
                # A Story that takes an image or a video (Story 29.5): a
                # missing item may have been an image, so the publisher reports
                # it with its own plain reason, exactly as for image Stories.
                continue
            messages.append(
                f"The video for {subject} is no longer available. Choose a video again."
            )
            continue
        media_type = item.media_type or "image"
        if media_type != "video":
            if single:
                messages.append(
                    f"{subject[0].upper()}{subject[1:]} needs a video. Choose one of the campaign's videos."
                )
            continue
        metadata = video_metadata_from_meta(item.meta if isinstance(item.meta, dict) else None)
        if metadata is None:
            messages.append(
                f"The video for {subject} is not ready yet. Wait until the upload is "
                "checked, then publish."
            )
            continue
        if not fire_time:
            # The fit check never runs at scheduled fire time (AD-9): the
            # facts were verified at upload and checked in the gate; a
            # selection changed after scheduling is fit-checked by the
            # selection and format routes (Epic 29 retro FN-6).
            unfit = validate_video(platform, fmt, metadata)
            as_clause = unfit and for_ready_line and platform == youtube_short.PLATFORM
            messages.extend([youtube_short.DOES_NOT_FIT] if as_clause else unfit)
    return messages


def _carousel_video_item_messages(platform: str, fmt: str, item, *, fire_time: bool = False) -> list[str]:
    """Messages for ONE item of a mixed carousel (Story 29.10), checked at approval and in the gate.

    A missing item (deleted, unknown, or a blank URL) and an item that is not
    an image or a video are reported here, so the gate blocks them instead of
    the scheduled publish failing. A video must be ``ready`` (the publisher's
    own rule) and fit ``validate_video``; images go through the image rules.
    """
    if is_removed(item):
        return [VIDEO_REMOVED_MESSAGE]
    if item is None or not (item.url or "").strip():
        return ["This item is no longer available. Remove it or choose it again."]
    media_type = item.media_type or "image"
    if media_type == "image":
        return []
    if media_type != "video":
        return ["This item is not an image or a video. Remove it to publish."]
    meta = item.meta if isinstance(item.meta, dict) else {}
    metadata = video_metadata_from_meta(meta) if meta.get("status") == "ready" else None
    if metadata is None:
        return ["This video is not ready yet. Wait until the upload is checked, then publish."]
    return [] if fire_time else validate_video(platform, fmt, metadata)


async def uses_removed_video(db: AsyncSession, campaign_id, legs) -> bool:
    """True when one of these posts still has to send a video that was deleted (Story 36-9)."""
    refs = [
        ref
        for leg in legs
        if takes_video(leg.platform, leg.post_format) and getattr(leg.status, "value", leg.status) != "published"
        for ref in (leg.media_refs if isinstance(leg.media_refs, list) else [])
    ]
    ids = [item_id for item_id in _ref_ids(refs) if item_id is not None]
    return bool(ids) and any(is_removed(item) for item in await get_media_items_by_ids(db, campaign_id, ids))


async def selected_item_is_video(db: AsyncSession, campaign_id, row) -> bool:
    """True when a Story leg that takes an image or a video holds one video (Story 29.7),
    or a mixed carousel holds at least one video (Story 29.10).

    Feeds the status line (``publish_activity(selected_is_video=...)``) so a
    published or failed video Story (Instagram or Facebook) reads as a video
    publish, while an image Story never does. Looked up only for a published
    or failed leg with exactly one ref; any failure reads as False.
    """
    if row is None:
        return False
    try:
        platform = row.platform.value if hasattr(row.platform, "value") else row.platform
        fmt = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
        status = row.status.value if hasattr(row.status, "value") else row.status
        refs = row.media_refs if isinstance(row.media_refs, list) else []
        if status not in ("published", "failed") or not refs:
            return False
        if is_mixed_media_format(platform, fmt):
            # Story 29.10: a Threads Carousel holding at least one video reads
            # as a video publish; an image-only carousel never does. A
            # malformed ref is skipped, never fatal for the others.
            ids = []
            for ref in refs:
                try:
                    ids.append(uuid.UUID(str(ref)))
                except (TypeError, ValueError):
                    continue
            items = await get_media_items_by_ids(db, campaign_id, ids) if ids else []
            return any((getattr(item, "media_type", None) or "image") == "video" for item in items)
        if not is_video_or_image_format(platform, fmt) or len(refs) != 1:
            return False
        items = await get_media_items_by_ids(db, campaign_id, [uuid.UUID(str(refs[0]))])
        return bool(items) and (getattr(items[0], "media_type", None) or "image") == "video"
    except Exception:
        logger.warning("Story media type lookup failed campaign=%s", campaign_id, exc_info=True)
        return False


async def leg_video_title(db: AsyncSession, campaign_id, row) -> str | None:
    """The media title a LinkedIn Video leg will send (Story 29.11), else None.

    The Approval Gate preview shows it next to the video. It uses the same
    rule as the publisher (``publishing.linkedin_video_title``: the Campaign
    title, else the chosen file name without its extension), so the preview
    never shows a title that differs from the one sent. Any lookup failure
    reads as None (the preview then says the title is the campaign title).
    """
    if row is None:
        return None
    try:
        platform = row.platform.value if hasattr(row.platform, "value") else row.platform
        fmt = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
        if platform != "linkedin" or fmt != PostFormat.video.value:
            return None
        from app.db.repositories.campaigns import get_campaign
        from app.services.publishing import linkedin_video_title

        campaign = await get_campaign(db, campaign_id)
        if campaign is None:
            return None
        item = None
        if not str(getattr(campaign, "title", "") or "").strip():
            # The file name is needed only when the Campaign has no title.
            refs = row.media_refs if isinstance(row.media_refs, list) else []
            if len(refs) == 1:
                try:
                    ref_id = uuid.UUID(str(refs[0]))
                except (TypeError, ValueError):
                    ref_id = None
                if ref_id is not None:
                    items = await get_media_items_by_ids(db, campaign_id, [ref_id])
                    item = items[0] if items else None
        title = linkedin_video_title(campaign, item)
        return title or None
    except Exception:
        logger.warning("LinkedIn video title lookup failed campaign=%s", campaign_id, exc_info=True)
        return None


_EXTENSION_LABELS = {"png": "PNG", "webp": "WEBP", "gif": "GIF", "bmp": "BMP", "tif": "TIFF", "tiff": "TIFF"}


def instagram_jpeg_warnings(image_urls: list[str], *, single_image: bool) -> list[str]:
    """Non-blocking notes for Instagram Carousel and Story images that are not JPEG (FN-8).

    Instagram documents JPEG only for carousel children and Stories, but
    generated images are PNG and the feed path has always sent PNG; whether
    Meta refuses them is an open live-verification question. So these never
    block publishing: they only warn. A blank URL (missing or non-image item)
    is reported elsewhere.
    """
    warnings: list[str] = []
    for index, url in enumerate(image_urls, start=1):
        if not url:
            continue
        extension = image_url_extension(url)
        if extension in INSTAGRAM_STORY_IMAGE_FORMATS:
            continue
        label = _EXTENSION_LABELS.get(extension, extension.upper() if extension else "")
        thing = f"This {label}" if label else "This image"
        if single_image:
            warnings.append(f"Instagram asks for JPEG images. {thing} may be refused.")
        else:
            kind = f"a {label}" if label else "not a JPEG"
            warnings.append(f"Instagram asks for JPEG images. Image {index} is {kind} and may be refused.")
    return warnings


async def media_file_warnings(
    db: AsyncSession, campaign_id, platform: str, post_format, media_refs, status=None
) -> list[str]:
    """Non-blocking file notes for a leg's media selection (FN-8); never part of the gate."""
    status_value = status.value if hasattr(status, "value") else status
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    if status_value == "published" or platform != "instagram":
        return []
    if fmt not in (PostFormat.carousel.value, PostFormat.story.value):
        return []
    urls = await _selection_image_urls(db, campaign_id, media_refs)
    return instagram_jpeg_warnings(urls, single_image=fmt == PostFormat.story.value)


def media_count_violation(platform: str, post_format, count: int) -> str | None:
    """Return the over-maximum message for a selection write, else None.

    Writes reject only an over-maximum selection; an under-minimum selection is
    saved and surfaced by ``validate_post`` so a user can build it up gradually.
    """
    count_range = media_count_range(platform, post_format)
    if count_range is None or count <= count_range.max_items:
        return None
    subject = media_post_subject(platform, post_format)
    if count_range.min_items == count_range.max_items:
        return f"{subject} needs exactly {_fixed_items(platform, post_format, count_range.max_items)}."
    noun = "items" if is_mixed_media_format(platform, post_format) else "images"
    return f"{subject} can have at most {count_range.max_items} {noun}."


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


def _join_labels(labels: list[str]) -> str:
    """Join labels as "a, b, c, or d"."""
    if len(labels) <= 1:
        return "".join(labels)
    return f"{', '.join(labels[:-1])}, or {labels[-1]}"


def _validate_poll(poll: PollContent, platform: str = "x") -> list[str]:
    """Poll business rules for ``platform``, every limit from ``poll_limits`` (Story 28.8).

    X messages keep their Epic 27 wording; LinkedIn messages name LinkedIn.
    """
    limits = poll_limits(platform)
    is_linkedin = platform == "linkedin"
    subject = "A LinkedIn poll" if is_linkedin else "A poll"
    platform_suffix = "" if is_linkedin else " for X"
    messages: list[str] = []

    option_count = len(poll.options)
    if option_count < limits.min_options or option_count > limits.max_options:
        messages.append(
            f"{subject} needs between {limits.min_options} and {limits.max_options} options."
        )
    if poll_question_chars(platform, poll.question) > limits.max_question_chars:
        question_subject = "The LinkedIn poll question" if is_linkedin else "The poll question"
        messages.append(
            f"{question_subject} is over the {limits.max_question_chars} character limit"
            f"{platform_suffix}."
        )
    option_subject = "LinkedIn poll option" if is_linkedin else "Poll option"
    for index, option in enumerate(poll.options, start=1):
        if len(option) > limits.max_option_chars:
            messages.append(
                f"{option_subject} {index} is over the {limits.max_option_chars} character limit"
                f"{platform_suffix}."
            )

    if poll.duration_minutes is None or poll.duration_minutes <= 0:
        messages.append(f"{subject} needs a duration.")
    elif not limits.duration_allowed(poll.duration_minutes):
        if limits.allowed_durations is not None:
            labels = [limits.allowed_durations[m] for m in sorted(limits.allowed_durations)]
            messages.append(f"{subject} must run for {_join_labels(labels)}.")
        else:
            messages.append(
                f"A poll duration must be between {limits.min_duration_minutes} minutes "
                f"and {limits.max_duration_minutes} minutes."
            )
    return messages


async def _campaign_excluded_platforms(db: AsyncSession, campaign_id) -> frozenset[str]:
    """The Campaign's removed platforms, or none when it cannot be read."""
    from app.db.repositories.campaigns import get_campaign
    from app.services.post_formats import excluded_platforms

    try:
        return excluded_platforms(await get_campaign(db, campaign_id))
    except Exception:
        logger.warning("could not read the removed platforms of campaign=%s", campaign_id, exc_info=True)
        return frozenset()


async def _feed_posts_to_check(db: AsyncSession, campaign_id, platforms, excluded) -> dict[str, FeedPost]:
    """The Post (feed) of each platform this publish reaches (Story 34-22).

    The publish targets come from ``resolve_publish_targets`` (the connections,
    a requested list, the removed platforms and, on a re-publish, the
    platforms already reached), so a platform that will not be posted to never
    blocks. Best effort: when the Campaign or its connections cannot be read,
    nothing is checked here and the publisher's own skips and ``over_limit``
    stop still apply.
    """
    from app.db.repositories.campaigns import get_campaign
    from app.services.publishing import resolve_publish_targets

    try:
        campaign = await get_campaign(db, campaign_id)
        if campaign is None:
            return {}
        targets = await resolve_publish_targets(db, campaign, list(platforms or []))
    except Exception:
        logger.warning("could not read the publish targets of campaign=%s", campaign_id, exc_info=True)
        return {}
    feeds: dict[str, FeedPost] = {}
    for platform in targets if isinstance(targets, (list, tuple, set, frozenset)) else []:
        if platform in excluded:
            continue
        post = feed_post(campaign, platform)
        if post is not None:
            feeds[platform] = post
    return feeds


async def _missing_short_messages(db: AsyncSession, campaign_id) -> list[str]:
    """What a Campaign without a Short needs before it can go to its channel, [] without a channel."""
    from app.db.repositories.campaigns import get_campaign
    from app.services.youtube_connection import channel_facts

    campaign = await get_campaign(db, campaign_id)
    facts = await channel_facts(db, campaign.client_id) if campaign is not None else None
    if facts is None:
        return []
    return youtube_short.in_order(
        validate_post(youtube_short.PLATFORM, PostFormat.short, None, [])
        + youtube_short.channel_clauses(None, facts)
    )


async def validate_campaign_for_publish(
    db: AsyncSession,
    campaign_id: uuid.UUID,
    platforms: list[str] | None = None,
    *,
    fire_time: bool = False,
    excluded=None,
) -> list[dict]:
    """Aggregate Phase 1 violations across the legs of a campaign.

    Returns one entry ``{platform, post_format, messages}`` per leg that has at
    least one violation, with ``code`` ``MEDIA_VIDEO_REMOVED`` when it would
    send a video that was deleted (Story 36-9). An empty list means the campaign is clear to publish.

    ``platforms`` scopes validation to the platforms actually being published.
    When it is falsy (``None`` or empty), every leg is validated (publish-all).
    When a subset is given, legs for other platforms are skipped so a valid
    partial publish is never blocked by an unrelated, unselected leg.

    ``fire_time`` (Epic 29 retro FN-6): the same gate inside the publish
    worker, for the content and selection rules only; the video fit check
    (``validate_video``) is skipped there by design.

    ``excluded`` (Story 34-20) is the Campaign's removed platforms: their legs
    are never published, so they never block. ``None`` reads them from the
    Campaign.
    """
    if excluded is None:
        excluded = await _campaign_excluded_platforms(db, campaign_id)
    posts = await list_campaign_posts_for_campaign(db, campaign_id)
    feeds = await _feed_posts_to_check(db, campaign_id, platforms, excluded)
    violations: list[dict] = []
    active_by_platform: dict[str, object] = {}
    for post in posts:
        active_by_platform.setdefault(post.platform, [])
        active_by_platform[post.platform].append(post)
    for platform, legs in list(active_by_platform.items()):
        try:
            active_by_platform[platform] = pick_active_campaign_post(legs)
        except Exception:
            active_by_platform[platform] = legs[0]
    # Story 34-22: a platform with no leg yet publishes its Post (feed) text.
    for platform in sorted(feeds):
        if platform in active_by_platform:
            continue
        messages = feed_post_messages(platform, feeds[platform])
        if messages:
            violations.append(
                {"platform": platform, "post_format": PostFormat.feed.value, "messages": messages}
            )
    # YouTube has no Post to fall back on: named without a Short, it has nothing to send (Story 32-5).
    if youtube_short.PLATFORM in (platforms or []) and youtube_short.PLATFORM not in {*active_by_platform, *excluded}:
        missing = await _missing_short_messages(db, campaign_id)
        if missing:
            violations.append({
                "platform": youtube_short.PLATFORM, "post_format": youtube_short.FORMAT, "messages": missing,
            })
    for post in posts:
        if platforms and post.platform not in platforms:
            continue
        if post.platform in excluded:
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
        # Only the platform's one active leg sends the Post text, and only
        # while it is not published yet.
        feed = (
            feeds.get(post.platform)
            if status != "published" and active_by_platform.get(post.platform) is post
            else None
        )
        messages.extend(
            validate_post(post.platform, post.post_format, post.content, media_refs, feed=feed)
        )
        # LinkedIn Multi-image takes JPG, PNG, and GIF only (Story 28.5) and a
        # Facebook Story JPG, PNG, GIF, BMP, or TIFF (Story 28.7); any other
        # file from the pool (such as WEBP) blocks the publish here plainly.
        messages.extend(
            await media_file_violations(
                db, campaign_id, post.platform, post_format, media_refs, status, fire_time=fire_time
            )
        )
        if post.platform == youtube_short.PLATFORM:
            messages.extend(await short_post_messages(db, post, fire_time=fire_time))
        # A LinkedIn Document publishes the rendered PDF only when it is
        # ready, referenced, and matches the slides (Story 28.10).
        # Only the platform's ONE active leg is checked (a stray row never
        # blocks), and a leg whose post LinkedIn already accepted is left to
        # the publisher, which stamps it published instead of posting again.
        if (
            status != "published"
            and post.platform == "linkedin"
            and post_format == PostFormat.document.value
            and pick_active_campaign_post([p for p in posts if p.platform == post.platform]) is post
            and not document_post_recorded(post)
        ):
            blocker = document_publish_blocker(post)
            if blocker:
                messages.append(blocker)
        if messages:
            violation = {
                "platform": post.platform,
                "post_format": post_format,
                "messages": ordered_messages(post.platform, messages),
            }
            if await uses_removed_video(db, campaign_id, [post]):
                violation["code"] = MEDIA_VIDEO_REMOVED
            violations.append(violation)
    return violations
