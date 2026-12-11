"""A Campaign's name, computed on the server (Story 34-25).

Mirrors ``campaignListTitle`` in ``frontend/lib/campaignTitle.ts`` exactly, so
a Campaign has the same title in the Content list, the Calendar, the Clips
library and on its own page: the article's first H1, else the clip title, else
the first post text capped at 60 characters, else "Untitled Campaign".
"""
from __future__ import annotations

import re
from typing import Any, Optional

UNTITLED_CAMPAIGN = "Untitled Campaign"

#: Default cap for a title taken from post text (``POST_TEXT_TITLE_MAX``).
POST_TEXT_TITLE_MAX = 60

#: Post text columns in the order they name a Campaign.
POST_FIELDS = ("x_post", "linkedin_post", "facebook_post", "instagram_caption", "threads_post")

_NAMED_ENTITIES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'", "nbsp": " "}

_ENTITY_RE = re.compile(r"&(#x[0-9a-f]+|#[0-9]+|[a-z]+);", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_H1_RE = re.compile(r"<h1[^>]*>([\s\S]*?)</h1>", re.IGNORECASE)


def decode_entities(text: str) -> str:
    """Decodes named (``&amp;``), decimal (``&#39;``) and hex (``&#x27;``) entities."""

    def _replace(match: re.Match) -> str:
        code = match.group(1)
        if code.startswith("#"):
            is_hex = code[1:2] in ("x", "X")
            try:
                value = int(code[2:] if is_hex else code[1:], 16 if is_hex else 10)
            except ValueError:
                return match.group(0)
            # A surrogate code point is not a character on its own: keep the text.
            if not 0 < value <= 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                return match.group(0)
            return chr(value)
        return _NAMED_ENTITIES.get(code.lower(), match.group(0))

    return _ENTITY_RE.sub(_replace, text)


def _clean(text: str) -> str:
    return _SPACE_RE.sub(" ", decode_entities(_TAG_RE.sub("", text))).strip()


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _cap(text: str, limit: int) -> str:
    """JS ``text.length > max ? text.slice(0, max).trimEnd() + "…" : text``, in UTF-16 units.

    One difference: where JS would cut an emoji in half and keep its lone
    high surrogate, this drops it (a lone surrogate cannot be sent as JSON).
    """
    if _utf16_length(text) <= limit:
        return text
    kept = text.encode("utf-16-le")[: limit * 2].decode("utf-16-le", errors="ignore")
    return f"{kept.rstrip()}…"


def article_title(html: Optional[str]) -> Optional[str]:
    """The text of the article's first H1 anywhere in the HTML, or None."""
    if not html:
        return None
    match = _H1_RE.search(html)
    return (_clean(match.group(1)) if match else "") or None


def _text(campaign: Any, field: str) -> str:
    value = getattr(campaign, field, None)
    return value if isinstance(value, str) else ""


def campaign_title(campaign: Any, post_text_max: int = POST_TEXT_TITLE_MAX) -> Optional[str]:
    """The article H1, else the clip title, else the first post text. None when none."""
    from_article = article_title(_text(campaign, "blog_html"))
    if from_article:
        return from_article
    origin = getattr(campaign, "origin", None)
    # Only a clip origin is sent to the frontend (``CampaignResponse.origin``).
    is_clip = isinstance(origin, dict) and origin.get("type") == "clip"
    origin_title = origin.get("title") if is_clip else None
    if isinstance(origin_title, str):
        cleaned = _clean(origin_title)
        if cleaned:
            return cleaned
    for field in POST_FIELDS:
        cleaned = _SPACE_RE.sub(" ", _text(campaign, field)).strip()
        if cleaned:
            return _cap(cleaned, post_text_max)
    return None


def campaign_list_title(campaign: Any) -> str:
    """For lists and labels: the Campaign title, never empty."""
    return campaign_title(campaign) or UNTITLED_CAMPAIGN
