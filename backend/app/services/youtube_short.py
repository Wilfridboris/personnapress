"""What a YouTube Short may say, and what it starts with (Story 32-5). Pure: no network, no database.

The sentences are the ones of the UX design (B1 and B2). A clause of ``CLAUSES`` is shown after "Not ready:",
so the card, the publish bar and Publish now agree, and always in the same order.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

from app.schemas.content_schemas import ShortContent
from app.services.campaign_title import campaign_title
from app.services.platform_limits import YOUTUBE_DESCRIPTION_MAX_BYTES, YOUTUBE_TITLE_MAX_CHARS

PLATFORM = "youtube"
FORMAT = "short"

CHOOSE_VIDEO = "Choose a video."
DOES_NOT_FIT = "The video does not fit a Short."
ADD_TITLE = "Add a title."
TITLE_SIGNS = "YouTube does not allow < or > in a title."
DESCRIPTION_TOO_LONG = "The description is too long for YouTube."
DESCRIPTION_SIGNS = "YouTube does not allow < or > in a description."
SAY_MADE_FOR_KIDS = "Say if this video is made for kids."
RECONNECT = "Reconnect YouTube in Connections."

_LAST = (TITLE_SIGNS, DESCRIPTION_TOO_LONG, DESCRIPTION_SIGNS, SAY_MADE_FOR_KIDS, RECONNECT)


@dataclass(frozen=True)
class ChannelFacts:
    """What the connection says about a Short: the channel's own answer, and whether it can be used."""

    made_for_kids: Optional[bool] = None
    reconnect: bool = False


def title_overage(title: str) -> int:
    """Characters over the limit, counted like the page does (code points)."""
    return max(0, len(title) - YOUTUBE_TITLE_MAX_CHARS)


def description_is_too_long(description: str) -> bool:
    # surrogatepass: half a character from a broken client is refused elsewhere, never a crash here.
    return len(description.encode("utf-8", "surrogatepass")) > YOUTUBE_DESCRIPTION_MAX_BYTES


def _has_signs(text: str) -> bool:
    return "<" in text or ">" in text


def text_clauses(content: ShortContent) -> list[str]:
    """What is wrong with the title and the description, as clauses of the ready line."""
    clauses: list[str] = []
    if not content.title.strip():
        clauses.append(ADD_TITLE)
    over = title_overage(content.title)
    if over:
        clauses.append(f"The title is {over} {'character' if over == 1 else 'characters'} over the limit.")
    if _has_signs(content.title):
        clauses.append(TITLE_SIGNS)
    if description_is_too_long(content.caption):
        clauses.append(DESCRIPTION_TOO_LONG)
    if _has_signs(content.caption):
        clauses.append(DESCRIPTION_SIGNS)
    return clauses


def field_error(*, title: Optional[str] = None, description: Optional[str] = None) -> Optional[str]:
    """Why a text cannot be saved, else None. An empty title is saved: the post then waits for one."""
    if title is not None:
        over = title_overage(title)
        if over:
            return f"{over} {'character' if over == 1 else 'characters'} over the limit. Shorten it to save."
        if _has_signs(title):
            return f"{TITLE_SIGNS} Remove them to save."
    if description is not None:
        if description_is_too_long(description):
            return f"{DESCRIPTION_TOO_LONG} Shorten it to save."
        if _has_signs(description):
            return f"{DESCRIPTION_SIGNS} Remove them to save."
    return None


def made_for_kids(content: ShortContent, channel: ChannelFacts) -> Optional[bool]:
    """The answer that is sent: the post's own, else the channel's, else None (nothing may be sent)."""
    return content.made_for_kids if content.made_for_kids is not None else channel.made_for_kids


def channel_clauses(content: Optional[ShortContent], channel: ChannelFacts, *, fire_time: bool = False) -> list[str]:
    """``fire_time``: the publisher itself finds out whether the connection still works."""
    clauses: list[str] = []
    if made_for_kids(content or ShortContent(caption=""), channel) is None:
        clauses.append(SAY_MADE_FOR_KIDS)
    if channel.reconnect and not fire_time:
        clauses.append(RECONNECT)
    return clauses


def in_order(clauses: Iterable[str]) -> list[str]:
    """Each clause once: the video, the title, the description, the children's question, the connection."""
    def rank(clause: str) -> int:
        if clause in _LAST:
            return 3 + _LAST.index(clause)
        if clause.startswith("The title is "):
            return 2
        return 1 if clause == ADD_TITLE else 0

    return sorted(dict.fromkeys(clauses), key=rank)


def one_line(title: str) -> str:
    """A title has one line: a pasted line break becomes a space."""
    return " ".join(title.splitlines())


def seeded_title(source: Optional[str]) -> str:
    """The title a new Short starts with: ``source`` cut at the last whole word that fits."""
    text = " ".join((source or "").replace("<", "").replace(">", "").split())
    if len(text) <= YOUTUBE_TITLE_MAX_CHARS:
        return text
    head, space, _ = text[: YOUTUBE_TITLE_MAX_CHARS + 1].rpartition(" ")
    return head if space else text[:YOUTUBE_TITLE_MAX_CHARS]


def seed_for(campaign) -> dict:
    """``seed`` with the title of the clip or the Campaign, uncut: here it may be longer than in a list."""
    return seed(campaign_title(campaign, post_text_max=100 * YOUTUBE_TITLE_MAX_CHARS))


def seed(title: Optional[str] = None) -> dict:
    """The content a new Short starts with. The description stays empty until somebody writes one, and
    the children's question stays open: only a person answers it."""
    return ShortContent(title=seeded_title(title), caption="").model_dump(mode="json")
