"""Valid Post Formats per platform (Story 27.6).

The single backend source of truth for which Post Formats a platform may hold.
The selector endpoint and PATCH route both read from here; the frontend never
hardcodes its own list but fetches it via ``GET /campaigns/{id}/post-formats``.

Phase 1 scope: X offers Feed, Poll, and Thread; every other social platform is
Feed-only; non-social platforms (blog/site destinations) have no selectable
Post Format at all and return an empty list.
"""
from app.db.repositories.models import PostFormat, Platform

# Canonical per-platform allow-list. Social platforms only; a platform absent
# from this map is non-social and offers no Post Format (empty list).
VALID_FORMATS_BY_PLATFORM: dict[str, list[PostFormat]] = {
    Platform.x.value: [PostFormat.feed, PostFormat.poll, PostFormat.thread],
    Platform.linkedin.value: [PostFormat.feed],
    Platform.instagram.value: [PostFormat.feed],
    Platform.facebook_page.value: [PostFormat.feed],
    Platform.threads.value: [PostFormat.feed],
}


# Display names for user-facing messages (no hardcoded lists in the frontend;
# these back the backend's rejection copy only).
PLATFORM_DISPLAY_NAMES: dict[str, str] = {
    Platform.x.value: "X",
    Platform.linkedin.value: "LinkedIn",
    Platform.instagram.value: "Instagram",
    Platform.facebook_page.value: "Facebook",
    Platform.threads.value: "Threads",
}

FORMAT_DISPLAY_NAMES: dict[str, str] = {
    PostFormat.feed.value: "Feed",
    PostFormat.poll.value: "Poll",
    PostFormat.thread.value: "Thread",
}


def platform_display_name(platform: str) -> str:
    return PLATFORM_DISPLAY_NAMES.get(platform, platform)


def format_display_name(post_format: str) -> str:
    return FORMAT_DISPLAY_NAMES.get(post_format, post_format.capitalize())


def available_formats(platform: str) -> list[PostFormat]:
    """Return the ordered list of valid Post Formats for ``platform``.

    Non-social platforms (not in the allow-list) return an empty list.
    """
    return list(VALID_FORMATS_BY_PLATFORM.get(platform, []))


def is_format_valid(platform: str, post_format: str) -> bool:
    """True when ``post_format`` is a valid Post Format for ``platform``."""
    valid = VALID_FORMATS_BY_PLATFORM.get(platform, [])
    return any(fmt.value == post_format for fmt in valid)
