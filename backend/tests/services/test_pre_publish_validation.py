"""Tests for Story 27.8: pre-publish format validation framework (Phase 1).

Covers the I/O & Edge-Case Matrix for ``validate_post`` (per-leg Phase 1 rules)
and ``validate_campaign_for_publish`` (aggregate over all legs):
  - valid thread / over-limit thread post (names index + 280 limit)
  - poll too few / too many options
  - poll missing / None / non-positive duration
  - multiple violations on one poll
  - feed leg (never a Phase 1 violation regardless of length)
  - empty / drafting / unregistered leg (never raises, valid)

Unit tests with mocks (no live DB), matching the project pattern in
tests/services/test_post_format_selection.py.
"""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories.models import PostFormat
from app.services.pre_publish_validation import (
    validate_campaign_for_publish,
    validate_post,
)

# A single X post comfortably over 280 characters.
_OVER_280 = "x" * 281
_UNDER_280 = "a concise thread post."


# ---------------------------------------------------------------------------
# validate_post: thread rules
# ---------------------------------------------------------------------------

def test_validate_post_thread_all_within_limit_returns_empty():
    content = {"posts": [{"text": _UNDER_280}, {"text": _UNDER_280}]}
    assert validate_post("x", PostFormat.thread, content) == []


def test_validate_post_thread_over_limit_names_index_and_limit():
    content = {"posts": [{"text": _UNDER_280}, {"text": _OVER_280}]}
    messages = validate_post("x", PostFormat.thread, content)
    assert messages == ["Thread post 2 is over the 280 character limit for X."]


def test_validate_post_thread_accepts_string_format():
    """post_format may arrive as the raw enum value string."""
    content = {"posts": [{"text": _OVER_280}]}
    messages = validate_post("x", "thread", content)
    assert messages == ["Thread post 1 is over the 280 character limit for X."]


def test_validate_post_thread_multiple_over_limit_posts_name_each_index():
    """Every over-limit post is reported with its 1-based index, in order."""
    content = {
        "posts": [
            {"text": _OVER_280},
            {"text": _UNDER_280},
            {"text": _OVER_280},
        ]
    }
    messages = validate_post("x", PostFormat.thread, content)
    assert messages == [
        "Thread post 1 is over the 280 character limit for X.",
        "Thread post 3 is over the 280 character limit for X.",
    ]


def test_validate_post_thread_over_max_posts_is_rejected():
    """A thread longer than the Phase 1 ceiling is blocked before any tweet posts."""
    content = {"posts": [{"text": _UNDER_280} for _ in range(26)]}
    messages = validate_post("x", PostFormat.thread, content)
    assert "A thread can have at most 25 posts." in messages


def test_validate_post_thread_at_max_posts_is_allowed():
    content = {"posts": [{"text": _UNDER_280} for _ in range(25)]}
    assert validate_post("x", PostFormat.thread, content) == []


# ---------------------------------------------------------------------------
# validate_post: poll rules
# ---------------------------------------------------------------------------

def test_validate_post_poll_valid_returns_empty():
    content = {"question": "?", "options": ["a", "b"], "duration_minutes": 1440}
    assert validate_post("x", PostFormat.poll, content) == []


@pytest.mark.parametrize("count", [1, 5])
def test_validate_post_poll_bad_option_count(count):
    content = {
        "question": "?",
        "options": [f"opt{i}" for i in range(count)],
        "duration_minutes": 1440,
    }
    messages = validate_post("x", PostFormat.poll, content)
    assert "A poll needs between 2 and 4 options." in messages


@pytest.mark.parametrize("duration", [0, -5])
def test_validate_post_poll_non_positive_duration(duration):
    content = {"question": "?", "options": ["a", "b"], "duration_minutes": duration}
    messages = validate_post("x", PostFormat.poll, content)
    assert "A poll needs a duration." in messages


def test_validate_post_poll_multiple_violations():
    """Five options and a zero duration surface both messages for the leg."""
    content = {
        "question": "?",
        "options": ["a", "b", "c", "d", "e"],
        "duration_minutes": 0,
    }
    messages = validate_post("x", PostFormat.poll, content)
    assert messages == [
        "A poll needs between 2 and 4 options.",
        "A poll needs a duration.",
    ]


@pytest.mark.parametrize("duration", [4, 10081])
def test_validate_post_poll_duration_out_of_range_is_rejected(duration):
    """A positive duration outside X's 5 to 10080 minute range is blocked here
    rather than being rejected mid-publish by the X API."""
    content = {"question": "?", "options": ["a", "b"], "duration_minutes": duration}
    messages = validate_post("x", PostFormat.poll, content)
    assert (
        "A poll duration must be between 5 minutes and 10080 minutes." in messages
    )


@pytest.mark.parametrize("duration", [5, 60, 1440, 10080])
def test_validate_post_poll_duration_in_range_is_allowed(duration):
    content = {"question": "?", "options": ["a", "b"], "duration_minutes": duration}
    assert validate_post("x", PostFormat.poll, content) == []


# ---------------------------------------------------------------------------
# validate_post: feed, empty, unregistered legs never raise / never violate
# ---------------------------------------------------------------------------

def test_validate_post_feed_never_violates_regardless_of_length():
    content = {"text": "x" * 50000}
    assert validate_post("x", PostFormat.feed, content) == []


def test_validate_post_empty_poll_or_thread_is_not_drafted():
    """Epic 28 retro FN-9: an undrafted Poll or Thread blocks with a plain message
    instead of passing the gate and failing as "unexpected" in the publisher."""
    assert validate_post("x", PostFormat.thread, {}) == [
        "The X Thread is not drafted yet. Draft it, then publish."
    ]
    assert validate_post("x", PostFormat.poll, None) == [
        "The X Poll is not drafted yet. Draft it, then publish."
    ]
    assert validate_post("x", PostFormat.feed, {}) == []


def test_validate_post_unparseable_video_shape_does_not_raise():
    # Every format is registered since Story 29.8; a shape the registry would
    # reject (with the one video selected) stays silent at this layer.
    assert validate_post("x", PostFormat.video, {"any": "thing"}, ["a"]) == []


def test_validate_post_malformed_shape_does_not_raise():
    """A shape the registry would reject is the registry's concern, not ours."""
    assert validate_post("x", PostFormat.poll, {"not": "a poll"}) == []


def test_validate_post_unknown_format_string_returns_empty():
    assert validate_post("x", "not_a_real_format", {"text": "hi"}) == []


# ---------------------------------------------------------------------------
# validate_campaign_for_publish: aggregate over all legs
# ---------------------------------------------------------------------------

def _post(platform, post_format, content):
    p = MagicMock()
    p.platform = platform
    p.post_format = post_format
    p.content = content
    return p


@pytest.mark.asyncio
async def test_validate_campaign_clear_returns_empty():
    campaign_id = uuid.uuid4()
    db = AsyncMock()
    posts = [
        _post("x", PostFormat.thread, {"posts": [{"text": _UNDER_280}]}),
        _post("linkedin", PostFormat.feed, {"text": "a feed post"}),
    ]
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=posts),
    ):
        assert await validate_campaign_for_publish(db, campaign_id) == []


@pytest.mark.asyncio
async def test_validate_campaign_reports_one_entry_per_bad_leg():
    campaign_id = uuid.uuid4()
    db = AsyncMock()
    posts = [
        _post("x", PostFormat.poll, {"question": "?", "options": ["a"], "duration_minutes": 0}),
        _post("linkedin", PostFormat.feed, {"text": "fine"}),
    ]
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=posts),
    ):
        violations = await validate_campaign_for_publish(db, campaign_id)

    assert len(violations) == 1
    entry = violations[0]
    assert entry["platform"] == "x"
    assert entry["post_format"] == "poll"
    assert entry["messages"] == [
        "A poll needs between 2 and 4 options.",
        "A poll needs a duration.",
    ]


@pytest.mark.asyncio
async def test_validate_campaign_scopes_to_requested_platforms():
    """A subset publish is not blocked by an unrelated, unselected invalid leg."""
    campaign_id = uuid.uuid4()
    db = AsyncMock()
    posts = [
        # Invalid X poll leg that is NOT in the requested subset.
        _post("x", PostFormat.poll, {"question": "?", "options": ["a"], "duration_minutes": 0}),
        # Valid LinkedIn feed leg that IS being published.
        _post("linkedin", PostFormat.feed, {"text": "fine"}),
    ]
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=posts),
    ):
        # Publishing only linkedin: the invalid X leg is skipped.
        assert await validate_campaign_for_publish(db, campaign_id, platforms=["linkedin"]) == []
        # Publishing x (or publish-all): the invalid X leg is reported.
        reported_subset = await validate_campaign_for_publish(db, campaign_id, platforms=["x"])
        reported_all = await validate_campaign_for_publish(db, campaign_id, platforms=None)

    assert [v["platform"] for v in reported_subset] == ["x"]
    assert [v["platform"] for v in reported_all] == ["x"]


@pytest.mark.asyncio
async def test_validate_campaign_coerces_enum_post_format_to_value():
    """The aggregate reports post_format as its string value, not the enum."""
    campaign_id = uuid.uuid4()
    db = AsyncMock()
    posts = [_post("x", PostFormat.thread, {"posts": [{"text": _OVER_280}]})]
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=posts),
    ):
        violations = await validate_campaign_for_publish(db, campaign_id)

    assert violations[0]["post_format"] == "thread"
    assert isinstance(violations[0]["post_format"], str)
