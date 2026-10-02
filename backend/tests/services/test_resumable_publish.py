"""Tests for Story 27.5: the resumable multi-step publish engine.

Unit tests for ``app.services.publishing.run_resumable_publish``. They mock
``resolve_step`` / the step callable and the campaign_posts repository writers,
and exercise every row of the story's I/O & Edge-Case Matrix using the
registered ``(x, feed)`` step name.

No live DB and no live dispatcher: the engine is proven in isolation, mirroring
how Story 27.3 shipped the registry.
"""
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories.models import CampaignPostStatus, PostFormat
from app.services.publish_dispatch import PublishStepResult, StepNotRegisteredError


def _leg_with_progress(progress, status=None, published_at=None):
    """A fake campaign_posts row whose meta carries the given publish_progress."""
    leg = MagicMock()
    leg.meta = {"publish_progress": progress}
    leg.status = status
    leg.published_at = published_at
    return leg


FEED_CONTENT = {"text": "hello world"}
# One step-call for feed; the registered (x, feed) step name is used as the
# opaque stable step id throughout.
FEED_STEP_CALLS = [{"name": "x_feed", "kwargs": {"access_token": "tok", "text": "hello world"}}]
# A two-step sequence (as a thread would supply) to prove append order/resume.
TWO_STEP_CALLS = [
    {"name": "s1", "kwargs": {"text": "one"}},
    {"name": "s2", "kwargs": {"text": "two"}},
]


# ---------------------------------------------------------------------------
# Row 1: Fresh publish, all steps succeed
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fresh_publish_all_steps_succeed_records_ordered_progress_and_stamps_published():
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(side_effect=[PublishStepResult(ref="111"), PublishStepResult(ref="222")])
    resolver = AsyncMock(return_value="https://x.com/i/web/status/222")

    progress_writes = []

    async def _capture_progress(session, **kwargs):
        # snapshot the list at each write to assert order/growth
        progress_writes.append([dict(r) for r in kwargs["progress"]])

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=_capture_progress)) as set_prog,
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.thread,
            content={"posts": [{"text": "one"}, {"text": "two"}]},
            step_calls=TWO_STEP_CALLS,
            permalink_resolver=resolver,
        )

    # Both steps invoked once each, in order.
    assert step.await_count == 2
    assert step.await_args_list[0].kwargs == {"text": "one"}
    assert step.await_args_list[1].kwargs == {"text": "two"}

    # Progress persisted after EACH step, growing in order.
    assert len(progress_writes) == 2
    assert [r["step"] for r in progress_writes[0]] == ["s1"]
    assert [r["step"] for r in progress_writes[1]] == ["s1", "s2"]
    assert progress_writes[1][0]["ref"] == "111"
    assert progress_writes[1][1]["ref"] == "222"
    for record in progress_writes[1]:
        assert set(record.keys()) == {"step", "ref", "done_at"}

    # Final published stamp: terminal ref, resolver permalink, published_at set.
    published_call = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    assert len(published_call) == 1
    stamp = published_call[0].kwargs
    assert stamp["platform_post_id"] == "222"
    assert stamp["permalink"] == "https://x.com/i/web/status/222"
    assert stamp["published_at"] is not None
    resolver.assert_awaited_once_with("222")


# ---------------------------------------------------------------------------
# Row 2: Retry after partial failure — s1 already done, s2 runs
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_retry_skips_completed_step_no_double_post_and_flips_published():
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(return_value=PublishStepResult(ref="222"))
    resolver = AsyncMock(return_value="https://perma/222")

    prior = [{"step": "s1", "ref": "111", "done_at": "2026-09-30T00:00:00"}]
    progress_writes = []

    async def _capture_progress(session, **kwargs):
        progress_writes.append([dict(r) for r in kwargs["progress"]])

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=_leg_with_progress(prior))),
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=_capture_progress)),
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.thread,
            content={"posts": [{"text": "one"}, {"text": "two"}]},
            step_calls=TWO_STEP_CALLS,
            permalink_resolver=resolver,
        )

    # Only s2 invoked (s1 skipped, no double-post).
    step.assert_awaited_once_with(text="two")

    # Exactly one new progress write, appending s2 to the reused s1 record.
    assert len(progress_writes) == 1
    assert [r["step"] for r in progress_writes[0]] == ["s1", "s2"]
    assert progress_writes[0][0]["ref"] == "111"  # s1 ref reused, not re-generated
    assert progress_writes[0][1]["ref"] == "222"

    # Terminal ref is s2's ref; status flips to published.
    published_call = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    assert len(published_call) == 1
    assert published_call[0].kwargs["platform_post_id"] == "222"


# ---------------------------------------------------------------------------
# Row 3: Full resume (all done) — idempotent stamp, no step invoked
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_full_resume_invokes_no_step_and_stamps_from_recorded_terminal_ref():
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock()
    resolver = AsyncMock(return_value="https://perma/222")

    prior = [
        {"step": "s1", "ref": "111", "done_at": "2026-09-30T00:00:00"},
        {"step": "s2", "ref": "222", "done_at": "2026-09-30T00:01:00"},
    ]

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=_leg_with_progress(prior))),
        patch("app.services.publishing.set_publish_progress", AsyncMock()) as set_prog,
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.thread,
            content={"posts": [{"text": "one"}, {"text": "two"}]},
            step_calls=TWO_STEP_CALLS,
            permalink_resolver=resolver,
        )

    # No step invoked, no new progress persisted.
    step.assert_not_awaited()
    set_prog.assert_not_awaited()

    # Still stamps published from the recorded terminal ref (idempotent).
    published_call = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    assert len(published_call) == 1
    assert published_call[0].kwargs["platform_post_id"] == "222"


# ---------------------------------------------------------------------------
# Row 4: Step raises mid-sequence — earlier progress persisted, leg stays pending
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_step_raises_mid_sequence_persists_first_progress_and_leaves_pending():
    from app.services import publishing

    db = AsyncMock()
    boom = RuntimeError("api down")
    step = AsyncMock(side_effect=[PublishStepResult(ref="111"), boom])

    progress_writes = []

    async def _capture_progress(session, **kwargs):
        progress_writes.append([dict(r) for r in kwargs["progress"]])

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=_capture_progress)),
    ):
        with pytest.raises(RuntimeError):
            await publishing.run_resumable_publish(
                db,
                campaign_id=uuid.uuid4(),
                client_id=uuid.uuid4(),
                platform="x",
                post_format=PostFormat.thread,
                content={"posts": [{"text": "one"}, {"text": "two"}]},
                step_calls=TWO_STEP_CALLS,
            )

    # s1 progress persisted before s2 blew up.
    assert len(progress_writes) == 1
    assert [r["step"] for r in progress_writes[0]] == ["s1"]

    # Only the pending leg was upserted; no published stamp.
    statuses = [c.kwargs["status"] for c in up_cp.await_args_list]
    assert "published" not in statuses
    assert "pending" in statuses


# ---------------------------------------------------------------------------
# Row 5: Unregistered pair — raises before any step runs, no leg written
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unregistered_pair_raises_before_any_leg_written():
    from app.services import publishing

    db = AsyncMock()

    # Real resolve_step: as of Story 27.10 every (x, <schema format>) pair is
    # registered (feed/poll/thread), so to exercise the unregistered-pair guard we
    # use a platform with no registered step. The feed content shape still validates
    # (validation runs before resolve_step), so the raise comes from resolve_step.
    with (
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.set_publish_progress", AsyncMock()) as set_prog,
    ):
        with pytest.raises(StepNotRegisteredError):
            await publishing.run_resumable_publish(
                db,
                campaign_id=uuid.uuid4(),
                client_id=uuid.uuid4(),
                platform="instagram",
                post_format=PostFormat.feed,
                content=FEED_CONTENT,
                step_calls=FEED_STEP_CALLS,
            )

    up_cp.assert_not_awaited()
    set_prog.assert_not_awaited()


# ---------------------------------------------------------------------------
# Wiring: engine uses the registered (x, feed) step end to end (single-step feed)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_single_step_feed_via_registered_x_feed_step():
    from app.services import publishing

    db = AsyncMock()
    resolver = AsyncMock(return_value="https://x.com/i/web/status/999")

    progress_writes = []

    async def _capture_progress(session, **kwargs):
        progress_writes.append([dict(r) for r in kwargs["progress"]])

    # Patch the underlying twitter integration so the REAL registered (x, feed)
    # step runs without a live API call.
    with (
        patch("app.integrations.twitter.create_tweet", AsyncMock(return_value="999")),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=_capture_progress)),
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.feed,
            content=FEED_CONTENT,
            step_calls=FEED_STEP_CALLS,
            permalink_resolver=resolver,
        )

    assert len(progress_writes) == 1
    assert progress_writes[0][0]["step"] == "x_feed"
    assert progress_writes[0][0]["ref"] == "999"

    published_call = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    assert published_call[0].kwargs["platform_post_id"] == "999"
    assert published_call[0].kwargs["permalink"] == "https://x.com/i/web/status/999"


# ---------------------------------------------------------------------------
# Content validation runs before the pending leg is written
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_invalid_content_raises_before_pending_leg():
    from app.services import publishing

    db = AsyncMock()

    with (
        patch("app.services.publishing.resolve_step", return_value=AsyncMock()) as res,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        with pytest.raises(Exception):
            await publishing.run_resumable_publish(
                db,
                campaign_id=uuid.uuid4(),
                client_id=uuid.uuid4(),
                platform="x",
                post_format=PostFormat.feed,
                content={"text": "   "},  # blank text fails FeedContent validation
                step_calls=FEED_STEP_CALLS,
            )

    up_cp.assert_not_awaited()


# ---------------------------------------------------------------------------
# Permalink resolution: absent resolver stamps None; a failing resolver never
# blocks the published stamp (fault-isolated, AD-A10)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_permalink_resolver_stamps_none_permalink():
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(return_value=PublishStepResult(ref="999"))

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_progress", AsyncMock()),
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.feed,
            content=FEED_CONTENT,
            step_calls=FEED_STEP_CALLS,
            permalink_resolver=None,
        )

    published = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    assert published[0].kwargs["permalink"] is None
    assert published[0].kwargs["platform_post_id"] == "999"


@pytest.mark.asyncio
async def test_permalink_resolver_failure_still_stamps_published():
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(return_value=PublishStepResult(ref="999"))
    resolver = AsyncMock(side_effect=RuntimeError("permalink API down"))

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_progress", AsyncMock()),
    ):
        # The externally-published post must never be left marked pending because
        # a permalink lookup failed.
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.feed,
            content=FEED_CONTENT,
            step_calls=FEED_STEP_CALLS,
            permalink_resolver=resolver,
        )

    published = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    assert len(published) == 1
    assert published[0].kwargs["permalink"] is None
    assert published[0].kwargs["platform_post_id"] == "999"


# ---------------------------------------------------------------------------
# Step-plan validation: empty or duplicate-name step_calls raise before writes
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_empty_step_calls_raises_before_any_write():
    from app.services import publishing

    db = AsyncMock()
    with (
        patch("app.services.publishing.resolve_step") as res,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        with pytest.raises(ValueError):
            await publishing.run_resumable_publish(
                db,
                campaign_id=uuid.uuid4(),
                client_id=uuid.uuid4(),
                platform="x",
                post_format=PostFormat.feed,
                content=FEED_CONTENT,
                step_calls=[],
            )

    res.assert_not_called()
    up_cp.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_step_names_raise_before_any_write():
    from app.services import publishing

    db = AsyncMock()
    dup = [
        {"name": "post", "kwargs": {"text": "one"}},
        {"name": "post", "kwargs": {"text": "two"}},
    ]
    with (
        patch("app.services.publishing.resolve_step") as res,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        with pytest.raises(ValueError):
            await publishing.run_resumable_publish(
                db,
                campaign_id=uuid.uuid4(),
                client_id=uuid.uuid4(),
                platform="x",
                post_format=PostFormat.thread,
                content={"posts": [{"text": "one"}, {"text": "two"}]},
                step_calls=dup,
            )

    res.assert_not_called()
    up_cp.assert_not_awaited()


# ---------------------------------------------------------------------------
# Retry/resume must not clobber an existing leg
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_full_resume_preserves_original_published_at():
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock()
    original_ts = datetime(2026, 9, 30, 12, 0, 0, tzinfo=timezone.utc)
    prior = [
        {"step": "s1", "ref": "111", "done_at": "2026-09-30T00:00:00"},
        {"step": "s2", "ref": "222", "done_at": "2026-09-30T00:01:00"},
    ]
    leg = _leg_with_progress(
        prior, status=CampaignPostStatus.published.value, published_at=original_ts
    )

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=leg)),
        patch("app.services.publishing.set_publish_progress", AsyncMock()) as set_prog,
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.thread,
            content={"posts": [{"text": "one"}, {"text": "two"}]},
            step_calls=TWO_STEP_CALLS,
            permalink_resolver=AsyncMock(return_value="https://perma/222"),
        )

    step.assert_not_awaited()
    set_prog.assert_not_awaited()
    published = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    # Original publish timestamp is preserved, not overwritten with utcnow().
    assert published[0].kwargs["published_at"] == original_ts


@pytest.mark.asyncio
async def test_retry_does_not_re_create_pending_leg_when_one_exists():
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(return_value=PublishStepResult(ref="222"))
    prior = [{"step": "s1", "ref": "111", "done_at": "2026-09-30T00:00:00"}]
    leg = _leg_with_progress(prior, status=CampaignPostStatus.pending.value)

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=leg)),
        patch("app.services.publishing.set_publish_progress", AsyncMock()),
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.thread,
            content={"posts": [{"text": "one"}, {"text": "two"}]},
            step_calls=TWO_STEP_CALLS,
        )

    # The existing leg is never re-upserted to pending (no clobber); the only
    # upsert is the terminal published stamp.
    assert len(up_cp.await_args_list) == 1
    assert up_cp.await_args_list[0].kwargs["status"] == "published"


# ---------------------------------------------------------------------------
# Story 27.10: thread reply chaining + ROOT ref selection (primary_ref_index)
# ---------------------------------------------------------------------------

# A three-post thread plan, each post marked chain_from_prior so the engine
# injects the prior completed ref as in_reply_to_tweet_id.
THREAD_STEP_CALLS = [
    {"name": "x_thread_0", "kwargs": {"access_token": "tok", "text": "p0"}, "chain_from_prior": True},
    {"name": "x_thread_1", "kwargs": {"access_token": "tok", "text": "p1"}, "chain_from_prior": True},
    {"name": "x_thread_2", "kwargs": {"access_token": "tok", "text": "p2"}, "chain_from_prior": True},
]

THREE_POST_CONTENT = {"posts": [{"text": "p0"}, {"text": "p1"}, {"text": "p2"}]}


@pytest.mark.asyncio
async def test_thread_chains_each_post_to_prior_and_stamps_root_ref():
    """Fresh thread: post 0 is a root tweet (reply None), each later post replies
    to the prior ref; the ROOT (index 0) tweet is stamped as platform_post_id."""
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(
        side_effect=[
            PublishStepResult(ref="root0"),
            PublishStepResult(ref="child1"),
            PublishStepResult(ref="child2"),
        ]
    )
    resolver = AsyncMock(return_value="https://x.com/acme/status/root0")

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_progress", AsyncMock()),
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.thread,
            content=THREE_POST_CONTENT,
            step_calls=THREAD_STEP_CALLS,
            permalink_resolver=resolver,
            primary_ref_index=0,
        )

    # Reply targets: root has None, each later post replies to the prior ref.
    assert step.await_args_list[0].kwargs["in_reply_to_tweet_id"] is None
    assert step.await_args_list[1].kwargs["in_reply_to_tweet_id"] == "root0"
    assert step.await_args_list[2].kwargs["in_reply_to_tweet_id"] == "child1"
    # Original text kwargs preserved on each post.
    assert step.await_args_list[0].kwargs["text"] == "p0"
    assert step.await_args_list[2].kwargs["text"] == "p2"

    # The ROOT tweet is the canonical id/permalink, not the terminal tweet.
    published = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    assert len(published) == 1
    assert published[0].kwargs["platform_post_id"] == "root0"
    assert published[0].kwargs["permalink"] == "https://x.com/acme/status/root0"
    resolver.assert_awaited_once_with("root0")


@pytest.mark.asyncio
async def test_thread_retry_resumes_from_first_absent_post_and_rechains():
    """Retry after a mid-thread failure: recorded posts are skipped (no double
    call), and post k chains from the last recorded tweet's ref."""
    from app.services import publishing

    db = AsyncMock()
    # Posts 0 and 1 already recorded; only post 2 should be invoked.
    step = AsyncMock(return_value=PublishStepResult(ref="child2"))
    prior = [
        {"step": "x_thread_0", "ref": "root0", "done_at": "2026-09-30T00:00:00"},
        {"step": "x_thread_1", "ref": "child1", "done_at": "2026-09-30T00:01:00"},
    ]

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=_leg_with_progress(prior))),
        patch("app.services.publishing.set_publish_progress", AsyncMock()),
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.thread,
            content=THREE_POST_CONTENT,
            step_calls=THREAD_STEP_CALLS,
            primary_ref_index=0,
        )

    # Only the first absent post runs; recorded posts are never re-sent.
    step.assert_awaited_once()
    assert step.await_args.kwargs["text"] == "p2"
    # It chains from the last recorded tweet (post 1's ref), not None.
    assert step.await_args.kwargs["in_reply_to_tweet_id"] == "child1"

    # ROOT ref still stamped from the recorded post 0.
    published = [c for c in up_cp.await_args_list if c.kwargs["status"] == "published"]
    assert published[0].kwargs["platform_post_id"] == "root0"


@pytest.mark.asyncio
async def test_thread_mid_post_failure_persists_prior_progress_and_reraises():
    """Mid-thread failure: posts before it are persisted in progress, no published
    stamp, and the error re-raises so the caller records the failed leg."""
    from app.services import publishing

    db = AsyncMock()
    boom = RuntimeError("api down")
    step = AsyncMock(side_effect=[PublishStepResult(ref="root0"), boom])

    progress_writes = []

    async def _capture_progress(session, **kwargs):
        progress_writes.append([dict(r) for r in kwargs["progress"]])

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=_capture_progress)),
    ):
        with pytest.raises(RuntimeError):
            await publishing.run_resumable_publish(
                db,
                campaign_id=uuid.uuid4(),
                client_id=uuid.uuid4(),
                platform="x",
                post_format=PostFormat.thread,
                content=THREE_POST_CONTENT,
                step_calls=THREAD_STEP_CALLS,
                primary_ref_index=0,
            )

    # Post 0 is recorded before post 1 blew up; nothing double-posted.
    assert len(progress_writes) == 1
    assert [r["step"] for r in progress_writes[0]] == ["x_thread_0"]
    statuses = [c.kwargs["status"] for c in up_cp.await_args_list]
    assert "published" not in statuses


@pytest.mark.asyncio
async def test_chain_from_prior_absent_leaves_kwargs_unchanged():
    """A step_call without chain_from_prior (feed/poll) gets no injected
    in_reply_to_tweet_id kwarg, so feed/poll behavior is byte-for-byte unchanged."""
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(return_value=PublishStepResult(ref="111"))

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_progress", AsyncMock()),
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.feed,
            content=FEED_CONTENT,
            step_calls=FEED_STEP_CALLS,
        )

    assert "in_reply_to_tweet_id" not in step.await_args.kwargs
    assert step.await_args.kwargs == {"access_token": "tok", "text": "hello world"}


# ---------------------------------------------------------------------------
# F7: the engine locks the leg for update to serialize concurrent runs
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_engine_loads_existing_leg_for_update():
    """run_resumable_publish reads the leg with for_update=True so a concurrent
    run for the same leg blocks instead of both posting the same step."""
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(return_value=PublishStepResult(ref="111"))

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)) as get_leg,
        patch("app.services.publishing.set_publish_progress", AsyncMock()),
        patch("app.services.publishing.clear_publish_failure", AsyncMock()),
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.feed,
            content=FEED_CONTENT,
            step_calls=FEED_STEP_CALLS,
        )

    get_leg.assert_awaited_once()
    assert get_leg.await_args.kwargs.get("for_update") is True


# ---------------------------------------------------------------------------
# F13: a previously-failed leg has its stale failure cleared on success
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_successful_stamp_clears_stale_publish_failure():
    """When a leg that previously failed is re-published successfully, the engine
    clears meta.publish_failure so a published leg carries no misleading failure."""
    from app.services import publishing

    db = AsyncMock()
    step = AsyncMock(return_value=PublishStepResult(ref="999"))
    prior_failed = _leg_with_progress([], status=CampaignPostStatus.failed.value)

    with (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=prior_failed)),
        patch("app.services.publishing.set_publish_progress", AsyncMock()),
        patch("app.services.publishing.clear_publish_failure", AsyncMock()) as clear_fail,
    ):
        await publishing.run_resumable_publish(
            db,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.poll,
            content={"question": "q", "options": ["a", "b"], "duration_minutes": 1440},
            step_calls=FEED_STEP_CALLS,
        )

    clear_fail.assert_awaited_once()
    assert clear_fail.await_args.kwargs["post_format"] == "poll"
