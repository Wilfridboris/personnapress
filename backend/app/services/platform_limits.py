"""Canonical platform character limits for PersonPress.

This is the single source of truth for all platform hard limits and target ranges.
All code that needs a platform character limit reads from this module only.

NOTE: X (Twitter) URL weighting is partial -- URLs count as 23 chars, but
emoji weighting and Unicode range weighting are NOT implemented per story 26.1 spec.
Full twitter-text weighting is out of scope.
"""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

# Hard limits enforced at generation, approval, and publish time.
# These are the actual platform API limits.
HARD_LIMITS: dict[str, int] = {
    "x": 280,
    "linkedin": 3000,
    "instagram": 2200,
    "facebook_page": 63206,
    "threads": 500,
}

# YouTube (Story 32-5). Read 2026-12-30 on https://developers.google.com/youtube/v3/docs/videos: a title has at
# most 100 characters, a description at most 5,000, and neither may hold < or >. The description is counted in
# UTF-8 bytes, the stricter reading, so YouTube never refuses one we call fine.
YOUTUBE_TITLE_MAX_CHARS = 100
YOUTUBE_DESCRIPTION_MAX_BYTES = 5000

# Instagram caption tag limits (Story 29.4). Verified 2026-11-30 against the IG
# User Media reference: a caption has at most 2,200 characters, 30 hashtags,
# and 20 @ tags. Checked for Reels, whose caption PersonPress publishes.
INSTAGRAM_CAPTION_MAX_HASHTAGS = 30
INSTAGRAM_CAPTION_MAX_MENTIONS = 20
_HASHTAG_RE = re.compile(r"(?<![\w&])#\w+")
_MENTION_RE = re.compile(r"(?<![\w@])@[\w.]+")


def instagram_caption_tag_messages(caption: str) -> list[str]:
    """Plain messages when an Instagram caption has too many hashtags or @ tags."""
    messages: list[str] = []
    hashtags = len(_HASHTAG_RE.findall(caption or ""))
    mentions = len(_MENTION_RE.findall(caption or ""))
    if hashtags > INSTAGRAM_CAPTION_MAX_HASHTAGS:
        messages.append(
            f"The caption has {hashtags} hashtags. Instagram allows at most {INSTAGRAM_CAPTION_MAX_HASHTAGS}."
        )
    if mentions > INSTAGRAM_CAPTION_MAX_MENTIONS:
        messages.append(
            f"The caption tags {mentions} accounts with @. Instagram allows at most {INSTAGRAM_CAPTION_MAX_MENTIONS}."
        )
    return messages


# Target ranges used only in prompt guidance (not enforced).
# These remain stricter than hard limits to produce better content.
TARGET_RANGES: dict[str, tuple[int, int]] = {
    "x": (70, 280),
    "linkedin_linked": (300, 1300),   # blog-linked posts
    "linkedin_standalone": (1200, 2500),  # standalone posts (Plan My Week)
    "instagram": (150, 600),
    "facebook_page": (200, 800),
    "threads": (0, 500),
}


@dataclass(frozen=True)
class MediaCountRange:
    """Inclusive range of media items a post format accepts.

    Models formats that require media, so min_items is at least 1. A format
    where media is optional is not a MediaCountRange.
    """

    min_items: int
    max_items: int

    def __post_init__(self) -> None:
        for value in (self.min_items, self.max_items):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError("min_items and max_items must be integers")
        if self.min_items < 1:
            raise ValueError("min_items must be at least 1")
        if self.max_items < self.min_items:
            raise ValueError("max_items must be greater than or equal to min_items")

    def contains(self, count: int) -> bool:
        """Return True when count is an integer within the inclusive range.

        A bool or non-integer count is never in range.
        """
        if isinstance(count, bool) or not isinstance(count, int):
            return False
        return self.min_items <= count <= self.max_items


# LinkedIn Multi-image (Story 28.1, resolves OQ-3). Verified 2026-11-30 against
# https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/multiimage-post-api
# (page versions li-lms-2026-01 to 2026-11, updated 2026-04-30).
# Story 28.5 imports these values; never hardcode the range elsewhere.
LINKEDIN_MULTI_IMAGE_RANGE = MediaCountRange(min_items=2, max_items=20)
# Each image must have fewer than this many pixels (strict upper bound: use <).
LINKEDIN_MULTI_IMAGE_MAX_PIXELS = 36_152_320
# Accepted image formats as lowercase extensions (LinkedIn lists JPG, GIF, PNG;
# "jpeg" is the same JPG format). Consumers must lowercase before comparing.
# Images only, no video.
LINKEDIN_MULTI_IMAGE_FORMATS: frozenset[str] = frozenset({"jpg", "jpeg", "gif", "png"})
# Maximum frames in an animated GIF.
LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES = 250
# Maximum altText length per image, in characters (LinkedIn recommends under 120).
LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS = 4086

# Instagram Carousel (Story 28.2; capped by Epic 28 retro FN-12). Meta's docs
# (checked 2026-11-30) mention up to 20 items, but no live account has
# confirmed more than 10, and above the real cap every child is created before
# the parent fails. Held at the Story 28.3 AC range of 2 to 10 until a live
# 11-image carousel succeeds (live verification list, Instagram item 1).
INSTAGRAM_CAROUSEL_RANGE = MediaCountRange(min_items=2, max_items=10)

# X Multi-image (Story 28.2). X API v2 ``media.media_ids`` accepts 1 to 4 ids.
X_MULTI_IMAGE_RANGE = MediaCountRange(min_items=1, max_items=4)

# Instagram image Story (Story 28.6). Verified 2026-11-30 against the IG User
# Media reference (https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media)
# and the content publishing guide: a Story container is ``media_type=STORIES``
# with one ``image_url``; the Story request takes no ``caption`` and no
# ``alt_text`` ("Reels and stories are not supported"). Exactly one image.
INSTAGRAM_STORY_RANGE = MediaCountRange(min_items=1, max_items=1)
# Story image specifications from the same reference. Recorded as named
# constants; only the count is enforced before publish (the pool already caps
# uploads at 5 MB, and JPEG-only is pre-existing for every Instagram path, see
# deferred-work). The 9:16 ratio is Meta's recommendation, not a rule.
INSTAGRAM_STORY_MAX_IMAGE_BYTES = 8 * 1024 * 1024
INSTAGRAM_STORY_IMAGE_FORMATS: frozenset[str] = frozenset({"jpg", "jpeg"})
INSTAGRAM_STORY_RECOMMENDED_ASPECT_RATIO = (9, 16)

# Facebook Page photo Story (Story 28.7). Verified 2026-11-30 against Meta's
# Page Stories API guide (https://developers.facebook.com/docs/page-stories-api):
# upload the photo to ``/{page-id}/photos`` with ``published=false``, then
# ``POST /{page-id}/photo_stories`` with ``photo_id``. One photo per Story and
# no caption parameter. Photo files: .jpeg, .bmp, .png, .gif, .tiff, at most
# 10 MB (Meta suggests keeping a PNG under 1 MB to avoid pixelation). The
# 9:16 ratio in that guide applies to video Stories only.
FACEBOOK_STORY_RANGE = MediaCountRange(min_items=1, max_items=1)
FACEBOOK_STORY_MAX_IMAGE_BYTES = 10 * 1024 * 1024
FACEBOOK_STORY_RECOMMENDED_MAX_PNG_BYTES = 1 * 1024 * 1024
# By URL extension. The media pool also accepts WEBP, which this list does not
# include, so a WEBP Story image is blocked before publish (never converted).
FACEBOOK_STORY_IMAGE_FORMATS: frozenset[str] = frozenset(
    {"jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff"}
)

# Threads carousel (Story 29.1, for Story 29.10). Verified 2026-11-30 against
# https://developers.facebook.com/docs/threads/posts: 2 to 20 items, images,
# videos, or a mix. Video items follow ``video_constraints.THREADS_CAROUSEL_VIDEO``.
# Story 29.10 made the format selectable and added it to MEDIA_COUNT_RANGES.
THREADS_CAROUSEL_RANGE = MediaCountRange(min_items=2, max_items=20)
# Threads image rules (Story 29.10, verified 2026-11-30 on the same page):
# JPEG and PNG, at most 8 MB, minimum width 320 (smaller is scaled up), at most
# 10:1 width to height, over 4096x4096 scaled down, sRGB (others converted).
# Enforced before publish: the type, by URL extension. The scale-up and
# convert rules are Threads' own and are not refusals.
# Not enforced here (recorded): 8 MB (the media pool takes images under 5 MB
# only), the 10:1 shape and the 320 pixel width (the pool stores no image
# dimensions; deferred-work).
THREADS_IMAGE_FORMATS: frozenset[str] = frozenset({"jpg", "jpeg", "png"})

# Media count range per (platform, post_format) for formats that take an ordered
# media selection. Keys are plain strings so this module stays import-free of
# the ORM models. Read through ``media_count_range``; never hardcode a range.
MEDIA_COUNT_RANGES: dict[tuple[str, str], MediaCountRange] = {
    ("instagram", "carousel"): INSTAGRAM_CAROUSEL_RANGE,
    ("x", "multi_image"): X_MULTI_IMAGE_RANGE,
    ("linkedin", "multi_image"): LINKEDIN_MULTI_IMAGE_RANGE,
    ("instagram", "story"): INSTAGRAM_STORY_RANGE,
    ("facebook_page", "story"): FACEBOOK_STORY_RANGE,
    ("threads", "carousel"): THREADS_CAROUSEL_RANGE,
}

# Media formats that publish the image only: the platform shows no caption and
# no per-image text, so any text is reported as a plain validation message
# rather than silently dropped (Story 28.6). Each entry carries the plain note
# shown in place of the caption fields; a key here IS the image-only rule, so
# the rule and its note cannot drift apart. The ``story`` key is shared by
# every Story publisher (Instagram 28.6, Facebook Page 28.7).
MEDIA_TEXT_NOTES: dict[tuple[str, str], str] = {
    ("instagram", "story"): (
        "Instagram Stories do not show a caption or text. "
        "The Story publishes the image or video only."
    ),
    ("facebook_page", "story"): (
        "Facebook Stories do not show a caption or text. "
        "The Story publishes the image or video only."
    ),
}
MEDIA_FORMATS_WITHOUT_TEXT: frozenset[tuple[str, str]] = frozenset(MEDIA_TEXT_NOTES)


def media_text_supported(platform: str, post_format) -> bool:
    """False when the media format publishes the image only (no caption, no per-image text)."""
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    return (platform, fmt) not in MEDIA_FORMATS_WITHOUT_TEXT


def media_text_note(platform: str, post_format) -> str | None:
    """Return the plain note for an image-only media format, or None."""
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    return MEDIA_TEXT_NOTES.get((platform, fmt))


def media_count_range(platform: str, post_format) -> MediaCountRange | None:
    """Return the media count range for a (platform, post_format), or None.

    ``post_format`` may be a string or a str-valued enum. None means the pair
    takes no ordered media selection.
    """
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    return MEDIA_COUNT_RANGES.get((platform, fmt))


# Instagram Carousel per-image text (Story 28.3). Instagram has no visible
# caption per carousel image: child containers take no caption. They do take
# ``alt_text`` ("up to 1000 character, for an image"; IG User Media reference,
# checked 2026-11-30), so ``content.slides[i].caption`` is published as the alt
# text of image i and is capped here, below the 2,200 post caption limit.
INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS = 1000

# X Multi-image per-image text (Story 28.4). X has no per-image caption and the
# publisher never sends ``content.slides[i].caption`` to X; only the post
# caption becomes the tweet text. The note stays bounded at the X post length.
X_MULTI_IMAGE_MAX_IMAGE_NOTE_CHARS = 280

# Threads Carousel per-item text (Story 29.10). Threads has no caption per
# carousel item and no alt text parameter, so the text on an item is never
# sent; it stays in PersonPress as a note, bounded at the post length.
THREADS_CAROUSEL_MAX_ITEM_NOTE_CHARS = 500

# Per-image text limit for media formats whose per-image text has its own cap.
# Pairs absent here fall back to the platform text hard limit.
SLIDE_CAPTION_LIMITS: dict[tuple[str, str], int] = {
    ("threads", "carousel"): THREADS_CAROUSEL_MAX_ITEM_NOTE_CHARS,
    ("instagram", "carousel"): INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS,
    ("x", "multi_image"): X_MULTI_IMAGE_MAX_IMAGE_NOTE_CHARS,
    # LinkedIn Multi-image (Story 28.5): per-image text is the image altText.
    ("linkedin", "multi_image"): LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS,
}

# Plain-language note shown next to the per-image text fields when the platform
# publishes that text somewhere other than a visible caption.
SLIDE_CAPTION_HINTS: dict[tuple[str, str], str] = {
    ("threads", "carousel"): (
        "Threads does not show a caption on each item. Only the post text is published "
        "on Threads; the text you add to an item stays in PersonPress as a note. "
        "Images must be JPG or PNG files."
    ),
    ("instagram", "carousel"): (
        "Instagram does not show a caption on each image. The text you add to an "
        "image is published as its alt text, the description screen readers announce."
    ),
    ("x", "multi_image"): (
        "X does not show a caption on each image. Only the post text is published "
        "on X; the text you add to an image stays in PersonPress as a note."
    ),
    ("linkedin", "multi_image"): (
        "LinkedIn does not show a caption on each image. The text you add to an "
        "image is published as its alt text, the description screen readers announce. "
        "Images must be JPG, PNG, or GIF files."
    ),
}


@dataclass(frozen=True)
class PollLimits:
    """Poll rules for one platform (Story 28.8). Read through ``poll_limits``.

    ``allowed_durations`` maps each accepted duration in minutes to a plain
    label; when it is set, only those values are valid. Otherwise any duration
    from ``min_duration_minutes`` to ``max_duration_minutes`` is valid.
    ``suggested_durations`` are the values the drafting prompt offers.
    ``question_counter`` names the counting rule for the question ("x" uses
    X's weighted count; anything else counts characters).
    """

    min_options: int
    max_options: int
    max_question_chars: int
    max_option_chars: int
    min_duration_minutes: int
    max_duration_minutes: int
    allowed_durations: dict[int, str] | None
    suggested_durations: dict[int, str]
    question_counter: str = "plain"
    # The duration a poll gets when none is given (Story 34-21). None falls
    # back to the first allowed duration, then the first suggested one.
    default_duration_minutes: int | None = None

    @property
    def default_duration(self) -> int:
        """The duration a new or incomplete poll gets on this platform."""
        if self.default_duration_minutes is not None:
            return self.default_duration_minutes
        if self.allowed_durations:
            return min(self.allowed_durations)
        if self.suggested_durations:
            return min(self.suggested_durations)
        return self.min_duration_minutes

    def duration_allowed(self, minutes) -> bool:
        if isinstance(minutes, bool) or not isinstance(minutes, int):
            return False
        if self.allowed_durations is not None:
            return minutes in self.allowed_durations
        return self.min_duration_minutes <= minutes <= self.max_duration_minutes


# X poll (Stories 27.8 and 27.9): 2 to 4 options of at most 25 characters, a
# duration from 5 minutes to 7 days, and the question is the post text (280).
X_POLL_MIN_OPTIONS = 2
X_POLL_MAX_OPTIONS = 4
X_POLL_MAX_OPTION_CHARS = 25
X_POLL_MIN_DURATION_MINUTES = 5
X_POLL_MAX_DURATION_MINUTES = 10080
X_POLL_SUGGESTED_DURATIONS: dict[int, str] = {
    60: "1 hour",
    360: "6 hours",
    1440: "1 day",
    4320: "3 days",
    10080: "7 days",
}

# LinkedIn Poll (Story 28.8). Verified 2026-11-30 against
# https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/poll-post-api
# (page versions li-lms-2026-01 to 2026-11, updated 2026-04-30; the version we
# send, LINKEDIN_API_VERSION, is in range): question max 140 characters, 2 to 4 options, option text
# max 30 characters, duration ONE_DAY, THREE_DAYS, SEVEN_DAYS, or FOURTEEN_DAYS,
# non-sponsored only, w_member_social (member) or w_organization_social
# (organization), and poll content cannot be updated after publishing.
LINKEDIN_POLL_MIN_OPTIONS = 2
LINKEDIN_POLL_MAX_OPTIONS = 4
LINKEDIN_POLL_MAX_QUESTION_CHARS = 140
LINKEDIN_POLL_MAX_OPTION_CHARS = 30
# Stored minutes -> LinkedIn PollDuration enum value.
LINKEDIN_POLL_DURATION_ENUMS: dict[int, str] = {
    1440: "ONE_DAY",
    4320: "THREE_DAYS",
    10080: "SEVEN_DAYS",
    20160: "FOURTEEN_DAYS",
}
# Stored minutes -> the label LinkedIn uses ("one week", "two weeks").
LINKEDIN_POLL_DURATION_LABELS: dict[int, str] = {
    1440: "1 day",
    4320: "3 days",
    10080: "1 week",
    20160: "2 weeks",
}

X_POLL_LIMITS = PollLimits(
    min_options=X_POLL_MIN_OPTIONS,
    max_options=X_POLL_MAX_OPTIONS,
    max_question_chars=HARD_LIMITS["x"],
    max_option_chars=X_POLL_MAX_OPTION_CHARS,
    min_duration_minutes=X_POLL_MIN_DURATION_MINUTES,
    max_duration_minutes=X_POLL_MAX_DURATION_MINUTES,
    allowed_durations=None,
    suggested_durations=X_POLL_SUGGESTED_DURATIONS,
    question_counter="x",
    # One day, the default X itself offers.
    default_duration_minutes=1440,
)
LINKEDIN_POLL_LIMITS = PollLimits(
    min_options=LINKEDIN_POLL_MIN_OPTIONS,
    max_options=LINKEDIN_POLL_MAX_OPTIONS,
    max_question_chars=LINKEDIN_POLL_MAX_QUESTION_CHARS,
    max_option_chars=LINKEDIN_POLL_MAX_OPTION_CHARS,
    min_duration_minutes=min(LINKEDIN_POLL_DURATION_ENUMS),
    max_duration_minutes=max(LINKEDIN_POLL_DURATION_ENUMS),
    allowed_durations=LINKEDIN_POLL_DURATION_LABELS,
    suggested_durations=LINKEDIN_POLL_DURATION_LABELS,
)

# Poll rules per platform. A platform without an entry falls back to X's rules
# (the first poll platform), so the Epic 27 behaviour is unchanged.
POLL_LIMITS: dict[str, PollLimits] = {
    "x": X_POLL_LIMITS,
    "linkedin": LINKEDIN_POLL_LIMITS,
}


def poll_limits(platform: str) -> PollLimits:
    """Return the poll rules for ``platform`` (X's rules when it has none)."""
    return POLL_LIMITS.get(platform, X_POLL_LIMITS)


def poll_question_chars(platform: str, question: str) -> int:
    """Count a poll question the way ``platform`` counts it."""
    if poll_limits(platform).question_counter == "x":
        return count_chars("x", question)
    return len(question or "")


def linkedin_poll_duration_enum(duration_minutes) -> str | None:
    """Return LinkedIn's PollDuration value for stored minutes, or None when not accepted."""
    if isinstance(duration_minutes, bool) or not isinstance(duration_minutes, int):
        return None
    return LINKEDIN_POLL_DURATION_ENUMS.get(duration_minutes)


def nearest_poll_duration(platform: str, duration_minutes) -> int:
    """Snap a drafted duration to the closest value the platform accepts.

    Used by poll drafting only, so a model that picks an X duration for a
    LinkedIn poll still yields a publishable draft. Never used on user edits.
    """
    limits = poll_limits(platform)
    choices = sorted(limits.allowed_durations or limits.suggested_durations)
    if isinstance(duration_minutes, bool) or not isinstance(duration_minutes, int):
        return choices[0]
    if limits.duration_allowed(duration_minutes):
        return duration_minutes
    return min(choices, key=lambda value: (abs(value - duration_minutes), value))


# LinkedIn Document posts (Story 28.9). Verified 2026-11-30 against the
# LinkedIn Documents API page on learn.microsoft.com (versions li-lms-2026-01
# to 2026-11, so LINKEDIN_API_VERSION is in range; page updated 2026-06-24):
# "The file size can't exceed 100MB and 300 pages. The following file types
# are supported: PPT, PPTX, DOC, DOCX, and PDF." The post is
# ``POST /rest/posts`` with ``content.media {title, id: urn:li:document:...}``.
# 100MB is read as 100,000,000 bytes, the stricter reading.
LINKEDIN_DOCUMENT_MAX_BYTES = 100_000_000
LINKEDIN_DOCUMENT_MAX_PAGES = 300
LINKEDIN_DOCUMENT_FILE_TYPES: frozenset[str] = frozenset({"ppt", "pptx", "doc", "docx", "pdf"})

# PersonPress's own document bounds, far inside LinkedIn's: a carousel
# reads best at a handful of slides, and the renderer runs on a small API
# host. ``DOCUMENT_SLIDE_RANGE`` bounds the drafted slides; the rendered PDF
# adds one cover page and may split an overlong slide onto a continuation
# page, never past ``DOCUMENT_MAX_RENDERED_PAGES``.
DOCUMENT_SLIDE_RANGE = MediaCountRange(min_items=1, max_items=10)
DOCUMENT_MAX_RENDERED_PAGES = 20
DOCUMENT_MAX_TITLE_CHARS = 120
DOCUMENT_MAX_SLIDE_TITLE_CHARS = 90
DOCUMENT_MAX_SLIDE_BODY_CHARS = 500
# Drafting targets (the prompt), inside the validation bounds above: a deck of
# at least three slides, and post text in LinkedIn's readable range (the hard
# cap stays HARD_LIMITS["linkedin"]).
DOCUMENT_DRAFT_MIN_SLIDES = 3
DOCUMENT_POST_TEXT_TARGET_CHARS = 1300
# Wall-clock bound for one render (seconds); a render past it fails plainly.
DOCUMENT_RENDER_TIMEOUT_SECONDS = 60


def document_page_limit() -> int:
    """The page cap the renderer enforces: ours, never above LinkedIn's."""
    return min(DOCUMENT_MAX_RENDERED_PAGES, LINKEDIN_DOCUMENT_MAX_PAGES)


def image_url_extension(url: str) -> str:
    """Return the lowercase file extension of an image URL, or "" when it has none.

    Query strings and fragments are ignored. Used to tell an image's format from
    its storage URL before anything is downloaded.
    """
    try:
        path = urlsplit(url or "").path
    except ValueError:
        return ""
    last = path.rsplit("/", 1)[-1]
    if "." not in last:
        return ""
    return last.rsplit(".", 1)[-1].lower()


# Other extensions JPEG files are stored under; LinkedIn accepts them as JPG.
_JPEG_EXTENSION_ALIASES = frozenset({"jpe", "jfif"})


def linkedin_multi_image_url_supported(url: str) -> bool:
    """True unless the URL's extension names a format LinkedIn Multi-image refuses.

    A URL without an extension passes here; the publisher still checks the
    image bytes before uploading.
    """
    extension = image_url_extension(url)
    return (
        not extension
        or extension in LINKEDIN_MULTI_IMAGE_FORMATS
        or extension in _JPEG_EXTENSION_ALIASES
    )


def threads_image_url_supported(url: str) -> bool:
    """True unless the URL's extension names a format Threads refuses (JPEG and PNG only, Story 29.10).

    A URL without an extension passes here; Threads reports anything it cannot read.
    """
    extension = image_url_extension(url)
    return not extension or extension in THREADS_IMAGE_FORMATS or extension in _JPEG_EXTENSION_ALIASES


def facebook_story_url_supported(url: str) -> bool:
    """True unless the URL's extension names a format a Facebook Story refuses (Story 28.7).

    A URL without an extension passes here; Meta reports anything it cannot read.
    """
    extension = image_url_extension(url)
    return (
        not extension
        or extension in FACEBOOK_STORY_IMAGE_FORMATS
        or extension in _JPEG_EXTENSION_ALIASES
    )


def slide_caption_limit(platform: str, post_format) -> int | None:
    """Return the per-image text limit for a media format, or the platform hard limit."""
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    return SLIDE_CAPTION_LIMITS.get((platform, fmt), HARD_LIMITS.get(platform))


def slide_caption_hint(platform: str, post_format) -> str | None:
    """Return the per-image text note for a media format, or None."""
    fmt = post_format.value if hasattr(post_format, "value") else post_format
    return SLIDE_CAPTION_HINTS.get((platform, fmt))


# Regex for URL detection matching X's t.co wrapping behavior.
# Same pattern used by the onboarding link detector.
_URL_PATTERN = re.compile(r"https?://[^\s]+")

# X counts every URL as 23 characters regardless of actual length.
_X_URL_WEIGHT = 23


def count_chars(platform: str, text: str) -> int:
    """Return the character count for a platform post.

    For X, URLs are replaced by a 23-char token before counting
    (matching X's weighted count behavior for URLs).
    For all other platforms, returns the Unicode code point count.

    NOTE: This implements URL weighting only. Emoji weighting and
    Unicode range weighting are not implemented (out of scope per story 26.1).
    """
    if not text:
        return 0
    if platform == "x":
        weighted = _URL_PATTERN.sub("x" * _X_URL_WEIGHT, text)
        return len(weighted)
    return len(text)


def over_limit(platform: str, text: str) -> int:
    """Return how many characters the text exceeds the hard limit.

    Returns 0 if within or at the limit.
    Returns a positive integer indicating overage if over the limit.
    """
    limit = HARD_LIMITS.get(platform)
    if limit is None:
        return 0
    count = count_chars(platform, text)
    return max(0, count - limit)


def sentence_boundary_truncate(text: str, limit: int, platform: str | None = None) -> str:
    """Truncate text at the last sentence boundary at or below limit.

    Splits on '.', '!', '?', or newline. Takes the longest prefix
    that fits within the limit. Never cuts mid-word. No ellipsis appended.
    If no sentence boundary found, truncates at the last word boundary.

    When platform is provided, the final result is re-checked with
    over_limit(platform, result) to account for weighted character counting
    (e.g. X URL weighting). If still over, trims further to the last word
    boundary within the weighted limit.
    """
    if len(text) <= limit:
        return text

    prefix = text[:limit]
    # Find the last sentence-ending punctuation in the prefix
    last_boundary = -1
    for i in range(len(prefix) - 1, -1, -1):
        if prefix[i] in ".!?\n":
            last_boundary = i
            break

    if last_boundary > 0:
        result = text[:last_boundary + 1].rstrip()
    else:
        # Fall back to last word boundary
        last_space = prefix.rfind(" ")
        if last_space > 0:
            result = text[:last_space].rstrip()
        else:
            result = prefix

    # Re-check with weighted counting when platform is provided
    if platform is not None and over_limit(platform, result) > 0:
        # Trim further: walk back from current result's length
        trimmed = result
        for i in range(len(result) - 1, -1, -1):
            if result[i] in " \t\n.!?":
                candidate = result[:i].rstrip()
                if over_limit(platform, candidate) == 0:
                    return candidate
        # No boundary found; return as-is (edge case)
        return trimmed

    return result
