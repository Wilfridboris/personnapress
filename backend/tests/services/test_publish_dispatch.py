"""Tests for Story 27.3: the typed publish-dispatch contract and step registry.

Covers the dispatch I/O rows: resolve the reference step, the reference step
returns a typed PublishStepResult with a mocked create_tweet, resolve-unregistered
raises, and keys are canonical enum values.
"""
from dataclasses import FrozenInstanceError
from unittest.mock import AsyncMock, patch

import pytest

from app.db.repositories.models import PostFormat, Platform
from app.services.publish_dispatch import (
    STEP_REGISTRY,
    PublishStepResult,
    StepNotRegisteredError,
    register_step,
    resolve_step,
)


# ---------------------------------------------------------------------------
# PublishStepResult typed contract
# ---------------------------------------------------------------------------
def test_publish_step_result_defaults_extra_to_empty_dict():
    result = PublishStepResult(ref="123")
    assert result.ref == "123"
    assert result.extra == {}


def test_publish_step_result_is_frozen():
    result = PublishStepResult(ref="123")
    with pytest.raises(FrozenInstanceError):
        result.ref = "456"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Registry keys are canonical enum values
# ---------------------------------------------------------------------------
def test_reference_step_registered_under_canonical_key():
    key = (Platform.x.value, PostFormat.feed)
    assert key in STEP_REGISTRY
    assert key == ("x", PostFormat.feed)


def test_all_registry_keys_are_canonical():
    valid_platforms = {p.value for p in Platform}
    for platform, post_format in STEP_REGISTRY.keys():
        assert platform in valid_platforms
        assert isinstance(post_format, PostFormat)


# ---------------------------------------------------------------------------
# resolve_step
# ---------------------------------------------------------------------------
def test_resolve_reference_step():
    step = resolve_step(Platform.x.value, PostFormat.feed)
    assert callable(step)


def test_resolve_poll_step():
    # Story 27.9: the (x, poll) step is now registered.
    step = resolve_step(Platform.x.value, PostFormat.poll)
    assert callable(step)


@pytest.mark.asyncio
async def test_poll_step_returns_typed_result():
    """The (x, poll) step wraps create_poll_tweet and yields a PublishStepResult."""
    step = resolve_step(Platform.x.value, PostFormat.poll)
    with patch(
        "app.services.publish_dispatch.twitter_integration.create_poll_tweet",
        new=AsyncMock(return_value="poll_999"),
    ) as mock_create:
        result = await step(
            access_token="access-token",
            text="Which matters most?",
            options=["Speed", "Polish"],
            duration_minutes=1440,
        )

    assert isinstance(result, PublishStepResult)
    assert result.ref == "poll_999"
    assert result.extra == {}
    mock_create.assert_awaited_once_with(
        "access-token", "Which matters most?", ["Speed", "Polish"], 1440
    )


def test_resolve_thread_step():
    # Story 27.10: the (x, thread) step is now registered.
    step = resolve_step(Platform.x.value, PostFormat.thread)
    assert callable(step)


@pytest.mark.asyncio
async def test_thread_step_returns_typed_result():
    """The (x, thread) step wraps create_tweet and yields a PublishStepResult."""
    step = resolve_step(Platform.x.value, PostFormat.thread)
    with patch(
        "app.services.publish_dispatch.twitter_integration.create_tweet",
        new=AsyncMock(return_value="thread_777"),
    ) as mock_create:
        result = await step(
            access_token="access-token",
            text="first post",
            in_reply_to_tweet_id="root_1",
        )

    assert isinstance(result, PublishStepResult)
    assert result.ref == "thread_777"
    assert result.extra == {}
    mock_create.assert_awaited_once_with(
        "access-token", "first post", in_reply_to_tweet_id="root_1"
    )


@pytest.mark.asyncio
async def test_thread_step_root_post_has_no_reply_target():
    """The root post defaults in_reply_to_tweet_id to None (a plain tweet)."""
    step = resolve_step(Platform.x.value, PostFormat.thread)
    with patch(
        "app.services.publish_dispatch.twitter_integration.create_tweet",
        new=AsyncMock(return_value="root_1"),
    ) as mock_create:
        result = await step(access_token="access-token", text="root")

    assert result.ref == "root_1"
    mock_create.assert_awaited_once_with(
        "access-token", "root", in_reply_to_tweet_id=None
    )


def test_resolve_unregistered_step_raises():
    with pytest.raises(StepNotRegisteredError) as exc_info:
        resolve_step(Platform.x.value, PostFormat.reel)
    message = str(exc_info.value)
    assert "x" in message
    assert "reel" in message


def test_resolve_accepts_platform_enum_or_value():
    # Passing the Platform enum member resolves to the same step as its .value,
    # so callers cannot silently miss the registry by passing the enum.
    from app.services.publish_dispatch import x_feed_step

    assert resolve_step(Platform.x, PostFormat.feed) is x_feed_step
    assert resolve_step(Platform.x.value, PostFormat.feed) is x_feed_step


# ---------------------------------------------------------------------------
# Reference step executes and returns a typed PublishStepResult
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_reference_step_returns_typed_result():
    step = resolve_step(Platform.x.value, PostFormat.feed)
    with patch(
        "app.services.publish_dispatch.twitter_integration.create_tweet",
        new=AsyncMock(return_value="123"),
    ) as mock_create:
        result = await step("access-token", "hello world")

    assert isinstance(result, PublishStepResult)
    assert result.ref == "123"
    assert result.extra == {}
    mock_create.assert_awaited_once_with("access-token", "hello world")


# ---------------------------------------------------------------------------
# register_step decorator
# ---------------------------------------------------------------------------
def test_register_step_adds_to_registry():
    key = (Platform.linkedin.value, PostFormat.feed)
    assert key not in STEP_REGISTRY
    try:

        @register_step(Platform.linkedin.value, PostFormat.feed)
        async def _dummy(access_token: str) -> PublishStepResult:
            return PublishStepResult(ref="ok")

        assert STEP_REGISTRY[key] is _dummy
    finally:
        STEP_REGISTRY.pop(key, None)


def test_register_duplicate_step_raises():
    # The reference (x, feed) step is already registered; a second registration
    # for the same key must raise rather than silently overwrite.
    with pytest.raises(ValueError):

        @register_step(Platform.x.value, PostFormat.feed)
        async def _dup(access_token: str, text: str) -> PublishStepResult:
            return PublishStepResult(ref="dup")
