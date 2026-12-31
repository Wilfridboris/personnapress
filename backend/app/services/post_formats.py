"""Valid Post Formats per platform (Stories 27.6 and 28.2).

The single backend source of truth for which Post Formats a platform may hold.
The selector endpoint and PATCH route both read from here; the frontend never
hardcodes its own list but fetches it via ``GET /campaigns/{id}/post-formats``.

Scope: X offers Feed, Poll, Thread, Multi-image, and Video (Story 29.8); LinkedIn offers Feed,
Multi-image, Poll (Story 28.8), Document (28.10), and Video (Story 29.9); Instagram offers Feed, Carousel, Story
(Story 28.6), and Reel (Story 29.4); Facebook Page offers
Feed, Story (Story 28.7), and Reel (Story 29.6); Threads offers Feed, Carousel,
and Video (Story 29.10); YouTube offers the Short only (Story 32-5) and has no Feed; non-social platforms (blog/site destinations) have no selectable
Post Format at all and return an empty list.

A selectable format is not necessarily publishable yet: ``carousel`` and
``multi_image`` are selectable from Story 28.2 so a user can build the ordered
media selection; carousel publishes from Story 28.3, X multi_image from 28.4,
LinkedIn multi_image from 28.5, Instagram story from 28.6, and Facebook Page
story from 28.7, Instagram reel from 29.4, Facebook Page reel from 29.6, X
video from 29.8, LinkedIn video from 29.9, Threads carousel and video from 29.10, and the YouTube
Short from 32-5. Until a future format is listed in
``PUBLISHABLE_FORMATS_BY_PLATFORM``, the publish and schedule gate rejects it
and the dispatcher marks the leg failed, so it is never silently published as
a feed post.
"""
from app.db.repositories.models import PostFormat, Platform

# Canonical per-platform allow-list. Social platforms only; a platform absent
# from this map is non-social and offers no Post Format (empty list).
VALID_FORMATS_BY_PLATFORM: dict[str, list[PostFormat]] = {
    Platform.x.value: [
        PostFormat.feed, PostFormat.poll, PostFormat.thread, PostFormat.multi_image, PostFormat.video,
    ],
    Platform.linkedin.value: [
        PostFormat.feed, PostFormat.multi_image, PostFormat.poll, PostFormat.document, PostFormat.video,
    ],
    Platform.instagram.value: [PostFormat.feed, PostFormat.carousel, PostFormat.story, PostFormat.reel],
    Platform.facebook_page.value: [PostFormat.feed, PostFormat.story, PostFormat.reel],
    Platform.threads.value: [PostFormat.feed, PostFormat.carousel, PostFormat.video],
    # The one platform without a Feed post: a post there is always a video.
    Platform.youtube.value: [PostFormat.short],
}

# Formats whose post holds an ordered media selection (``campaign_posts.media_refs``)
# edited through ``PUT /campaigns/{id}/post-formats/{platform}/media``. A Story
# (Story 28.6) is a one-image selection; the same ``story`` key serves the
# Instagram and Facebook image Stories and later video Stories.
MEDIA_SELECTION_FORMATS: frozenset[PostFormat] = frozenset(
    {
        PostFormat.carousel, PostFormat.multi_image, PostFormat.story, PostFormat.reel, PostFormat.video,
        PostFormat.short,
    }
)

# (platform, format) pairs whose selection is exactly ONE ready video item
# (Epic 29). The selection PUT accepts a video only for these pairs (and for the
# pairs in ``VIDEO_OR_IMAGE_PAIRS``); every other media format takes images
# only. 29.4 adds the Instagram Reel; 29.6 (Facebook Reel) and 29.10 (Threads
# video) add theirs here. A count of one is structural, not a video limit, so
# it lives here and not in the constraint-map.
SINGLE_VIDEO_PAIRS: frozenset[tuple[str, str]] = frozenset(
    {
        (Platform.instagram.value, PostFormat.reel.value),
        (Platform.facebook_page.value, PostFormat.reel.value),
        (Platform.x.value, PostFormat.video.value),
        (Platform.linkedin.value, PostFormat.video.value),
        (Platform.threads.value, PostFormat.video.value),
        (Platform.youtube.value, PostFormat.short.value),
    }
)
# Pairs whose one selected item may be an image OR a video (a Story). Story
# 29.5 adds the Instagram Story; 29.7 adds the Facebook Story. The publisher
# branches on the selected item's ``media_type``.
VIDEO_OR_IMAGE_PAIRS: frozenset[tuple[str, str]] = frozenset(
    {
        (Platform.instagram.value, PostFormat.story.value),
        (Platform.facebook_page.value, PostFormat.story.value),
    }
)


# Pairs whose ORDERED selection may mix images and videos (a carousel). Story
# 29.10 adds the Threads Carousel: 2 to 20 items, each an image or a ready
# video, published in ``media_refs`` order.
MIXED_MEDIA_PAIRS: frozenset[tuple[str, str]] = frozenset(
    {(Platform.threads.value, PostFormat.carousel.value)}
)


# Story 36-8a: pairs whose video takes a cover image. Facebook needs a Meta
# permission the app does not ask for; Threads and Stories have no cover.
COVER_PAIRS: frozenset[tuple[str, str]] = frozenset(
    {
        (Platform.instagram.value, PostFormat.reel.value),
        (Platform.x.value, PostFormat.video.value),
        (Platform.linkedin.value, PostFormat.video.value),
    }
)
# Trial Reels exist on Instagram only.
TRIAL_PAIRS: frozenset[tuple[str, str]] = frozenset({(Platform.instagram.value, PostFormat.reel.value)})


def takes_cover(platform: str, post_format) -> bool:
    """True when the leg's video can go out with a cover image (Story 36-8a)."""
    return (platform, _format_value(post_format)) in COVER_PAIRS


def takes_trial(platform: str, post_format) -> bool:
    """True when the leg can go out as a Trial Reel (Story 36-8a)."""
    return (platform, _format_value(post_format)) in TRIAL_PAIRS


def is_mixed_media_format(platform: str, post_format) -> bool:
    """True when the leg's ordered selection may mix images and videos (Threads Carousel, 29.10)."""
    return (platform, _format_value(post_format)) in MIXED_MEDIA_PAIRS


def is_video_or_image_format(platform: str, post_format) -> bool:
    """True when the leg's one item may be an image or a video (an Instagram or Facebook Story, 29.5 and 29.7)."""
    return (platform, _format_value(post_format)) in VIDEO_OR_IMAGE_PAIRS

# Formats the dispatcher can actually publish today, per platform. Feed
# everywhere, X poll and thread, Instagram carousel (Story 28.3), X multi_image
# (Story 28.4), LinkedIn multi_image (Story 28.5), Instagram story
# (Story 28.6), Facebook Page story (Story 28.7), LinkedIn poll (Story 28.8),
# and LinkedIn document (Story 28.10, which uploads and posts the PDF Story
# 28.9 renders). A new selectable format joins this map together with its
# registry step and dispatcher branch.
PUBLISHABLE_FORMATS_BY_PLATFORM: dict[str, frozenset[PostFormat]] = {
    Platform.x.value: frozenset(
        {PostFormat.feed, PostFormat.poll, PostFormat.thread, PostFormat.multi_image, PostFormat.video}
    ),
    Platform.linkedin.value: frozenset(
        {PostFormat.feed, PostFormat.multi_image, PostFormat.poll, PostFormat.document, PostFormat.video}
    ),
    Platform.instagram.value: frozenset(
        {PostFormat.feed, PostFormat.carousel, PostFormat.story, PostFormat.reel}
    ),
    Platform.facebook_page.value: frozenset({PostFormat.feed, PostFormat.story, PostFormat.reel}),
    Platform.threads.value: frozenset({PostFormat.feed, PostFormat.carousel, PostFormat.video}),
    Platform.youtube.value: frozenset({PostFormat.short}),
}


# The blog and site destinations, by the name their results are stored under.
BLOG_DISPLAY_NAMES: dict[str, str] = {
    "wordpress": "WordPress",
    "wordpress-com": "WordPress.com",
    "webflow": "Webflow",
    "github_pages": "GitHub Pages",
}

# Display names for user-facing messages (no hardcoded lists in the frontend;
# these back the backend's rejection copy only).
PLATFORM_DISPLAY_NAMES: dict[str, str] = {
    Platform.x.value: "X",
    Platform.linkedin.value: "LinkedIn",
    Platform.instagram.value: "Instagram",
    Platform.facebook_page.value: "Facebook",
    Platform.threads.value: "Threads",
    Platform.youtube.value: "YouTube",
    **BLOG_DISPLAY_NAMES,
}

FORMAT_DISPLAY_NAMES: dict[str, str] = {
    PostFormat.feed.value: "Post",
    PostFormat.poll.value: "Poll",
    PostFormat.thread.value: "Thread",
    PostFormat.carousel.value: "Carousel",
    PostFormat.multi_image.value: "Multi-image",
    PostFormat.story.value: "Story",
    PostFormat.reel.value: "Reel",
    PostFormat.video.value: "Video",
    PostFormat.short.value: "Short",
}

# Subject phrases for media-count messages, with the right article for how the
# name is spoken ("An X", "A LinkedIn").
_MEDIA_POST_SUBJECTS: dict[tuple[str, str], str] = {
    (Platform.instagram.value, PostFormat.carousel.value): "An Instagram Carousel",
    (Platform.x.value, PostFormat.multi_image.value): "An X Multi-image post",
    (Platform.linkedin.value, PostFormat.multi_image.value): "A LinkedIn Multi-image post",
    (Platform.instagram.value, PostFormat.story.value): "An Instagram Story",
    (Platform.facebook_page.value, PostFormat.story.value): "A Facebook Story",
    (Platform.instagram.value, PostFormat.reel.value): "An Instagram Reel",
    (Platform.facebook_page.value, PostFormat.reel.value): "A Facebook Reel",
    (Platform.x.value, PostFormat.video.value): "An X Video post",
    (Platform.linkedin.value, PostFormat.video.value): "A LinkedIn Video post",
    (Platform.threads.value, PostFormat.video.value): "A Threads Video post",
    (Platform.threads.value, PostFormat.carousel.value): "A Threads Carousel",
    (Platform.youtube.value, PostFormat.short.value): "A YouTube Short",
}


def _format_value(post_format) -> str:
    return post_format.value if hasattr(post_format, "value") else str(post_format)


def platform_display_name(platform: str) -> str:
    return PLATFORM_DISPLAY_NAMES.get(platform, platform)


def format_display_name(post_format: str) -> str:
    return FORMAT_DISPLAY_NAMES.get(post_format, post_format.capitalize())


def format_phrase(platform: str, post_format: PostFormat | str) -> str:
    """Platform and format as spoken in a sentence: "X post", "Instagram Carousel".

    The plain ``feed`` format is named "Post", so it reads as a lowercase noun
    after the platform instead of "X Post post" or "X Post".
    """
    value = _format_value(post_format)
    name = platform_display_name(platform)
    if value == PostFormat.feed.value:
        return f"{name} post"
    return f"{name} {format_display_name(value)}"


def _indefinite_article(word: str) -> str:
    """Sentence-initial article for ``word``: "An" before a vowel sound ("An X",
    "An Instagram"), "A" otherwise, including for an empty string.

    Capitalised, so only for the start of a sentence.
    """
    first = word[:1].upper()
    return "An" if first and first in "AEIOX" else "A"


def available_formats(platform: str) -> list[PostFormat]:
    """Return the ordered list of valid Post Formats for ``platform``.

    Non-social platforms (not in the allow-list) return an empty list.
    """
    return list(VALID_FORMATS_BY_PLATFORM.get(platform, []))


def is_format_valid(platform: str, post_format: str) -> bool:
    """True when ``post_format`` is a valid Post Format for ``platform``."""
    valid = VALID_FORMATS_BY_PLATFORM.get(platform, [])
    return any(fmt.value == post_format for fmt in valid)


def has_feed_format(platform: str) -> bool:
    """False for YouTube: without a post of its own there is nothing to publish there (Story 32-5)."""
    return platform not in VALID_FORMATS_BY_PLATFORM or is_format_valid(platform, PostFormat.feed.value)


def is_media_selection_format(post_format) -> bool:
    """True when the format holds an ordered media selection."""
    value = _format_value(post_format)
    return any(fmt.value == value for fmt in MEDIA_SELECTION_FORMATS)


def is_format_publishable(platform: str, post_format) -> bool:
    """True when the dispatcher can publish ``post_format`` on ``platform`` today.

    A platform with no Post Format concept (blog destinations) is always
    publishable here; this gate only concerns selectable social formats.
    """
    if platform not in VALID_FORMATS_BY_PLATFORM:
        return True
    value = _format_value(post_format)
    return any(
        fmt.value == value for fmt in PUBLISHABLE_FORMATS_BY_PLATFORM.get(platform, frozenset())
    )


def unpublishable_formats(platform: str) -> list[PostFormat]:
    """Selectable formats for ``platform`` that cannot be published yet."""
    publishable = PUBLISHABLE_FORMATS_BY_PLATFORM.get(platform, frozenset())
    return [fmt for fmt in available_formats(platform) if fmt not in publishable]


def format_not_publishable_message(platform: str, post_format) -> str:
    """Plain-language reason a selectable format cannot be published yet."""
    value = _format_value(post_format)
    return f"{format_phrase(platform, value)} publishing is not available yet."


def media_post_subject(platform: str, post_format) -> str:
    """Return the message subject for a media post, e.g. "An Instagram Carousel"."""
    value = _format_value(post_format)
    subject = _MEDIA_POST_SUBJECTS.get((platform, value))
    if subject is not None:
        return subject
    phrase = format_phrase(platform, value)
    if value != PostFormat.feed.value:
        phrase = f"{phrase} post"
    return f"{_indefinite_article(phrase)} {phrase}"


def selection_media_types(platform: str, post_format) -> frozenset[str]:
    """The ``media_items.media_type`` values a leg's selection may hold (Epic 29).

    ``{"video"}`` for a single-video format (an Instagram Reel), ``{"image",
    "video"}`` for a Story that also takes a video, ``{"image"}`` otherwise.
    """
    key = (platform, _format_value(post_format))
    if key in SINGLE_VIDEO_PAIRS:
        return frozenset({"video"})
    if key in VIDEO_OR_IMAGE_PAIRS or key in MIXED_MEDIA_PAIRS:
        return frozenset({"image", "video"})
    return frozenset({"image"})


def is_single_video_format(platform: str, post_format) -> bool:
    """True when the leg publishes exactly one video (an Instagram Reel, Story 29.4)."""
    return (platform, _format_value(post_format)) in SINGLE_VIDEO_PAIRS


def takes_video(platform: str, post_format) -> bool:
    """True when the leg's selection may hold a video."""
    return "video" in selection_media_types(platform, post_format)


# Story 34-20: the user may remove a connected social platform from one
# Campaign. The ids live in ``campaigns.excluded_platforms``; this is the one
# reader every publish path, the readiness gate and the Dashboard go through.
NOTHING_INCLUDED_MESSAGE = "Add at least one platform to publish this Campaign."


def excluded_platforms(campaign) -> frozenset[str]:
    """The platform ids removed from ``campaign`` (empty when none or unknown).

    Reads only a real list of strings, so an older row, a ``None`` or a test
    double reads as "every platform included", the behaviour before 34-20.
    """
    value = getattr(campaign, "excluded_platforms", None)
    if not isinstance(value, (list, tuple, set, frozenset)):
        return frozenset()
    return frozenset(str(item) for item in value if isinstance(item, str))


#: One destination with two names: a publish goes to one of them, and the page calls both WordPress.
_WORDPRESS_NAMES = ("wordpress", "wordpress-com")


def same_destination(platform: str) -> tuple[str, ...]:
    """The names under which a result of this destination can be stored, ``platform`` first."""
    if platform not in _WORDPRESS_NAMES:
        return (platform,)
    return (platform, *(name for name in _WORDPRESS_NAMES if name != platform))


def as_connected(platforms, connected) -> list[str]:
    """The requested platforms by the names their connections have, each once.

    The page calls a WordPress.com site ``wordpress``, like a site of its own, and the client may have
    switched from one to the other since: the one that is connected is meant.
    """
    return list(dict.fromkeys(
        next((name for name in same_destination(p) if name in connected), p) for p in platforms))


def is_platform_included(campaign, platform: str) -> bool:
    """True unless the user removed ``platform`` from this Campaign."""
    return platform not in excluded_platforms(campaign)
