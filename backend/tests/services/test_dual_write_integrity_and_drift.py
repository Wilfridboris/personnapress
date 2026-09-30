"""Tests for Story 27.2: dual-write integrity (atomic both-or-neither commit
with a reconcile-context divergence log) and the campaign_posts-vs-PublishedPost
drift metric.

Unit tests use mocks for the atomic-commit / capture behavior (matching the
project pattern in tests/services/test_campaign_post_dual_write.py); the drift
SQL helpers are exercised as compiled statements plus a fake-result path so the
FULL OUTER JOIN shape is asserted without a live DB.
"""
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _make_campaign(client_id=None):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = client_id or uuid.uuid4()
    c.x_post = "X post text"
    c.linkedin_post = "LinkedIn post text"
    c.instagram_caption = None
    c.facebook_post = None
    c.threads_post = None
    c.image_url = None
    return c


# ---------------------------------------------------------------------------
# Atomic dual-write: both upserts run commit=False, then ONE shared commit
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_atomic_dual_write_single_commit_both_execute_only():
    """Both upserts are invoked with commit=False and exactly one db.commit() runs."""
    from app.services.publishing import _capture_linkedin_post

    campaign = _make_campaign()
    db = AsyncMock()

    with (
        patch("app.services.publishing.upsert_published_post", AsyncMock()) as up_pp,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        await _capture_linkedin_post(db, campaign, "urn:li:share:1")

    assert up_pp.await_args.kwargs["commit"] is False
    assert up_cp.await_args.kwargs["commit"] is False
    db.commit.assert_awaited_once()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_atomic_dual_write_success_through_meta_capture():
    """A successful Meta capture commits both legs once, no rollback."""
    from app.services.publishing import _capture_meta_post

    campaign = _make_campaign()
    db = AsyncMock()

    with (
        patch("app.services.publishing.meta_integration.fetch_instagram_permalink", AsyncMock(return_value="https://ig/p/1")),
        patch("app.services.publishing.upsert_published_post", AsyncMock()) as up_pp,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        await _capture_meta_post(db, campaign, "instagram", "media_1", "tok")

    up_pp.assert_awaited_once()
    up_cp.assert_awaited_once()
    db.commit.assert_awaited_once()
    db.rollback.assert_not_awaited()


# ---------------------------------------------------------------------------
# Rolled-back half-write: campaign_posts leg fails -> rollback, divergence log,
# never raises, publish result unchanged (caller swallows)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_campaign_post_failure_rolls_back_and_logs_divergence(caplog):
    """A campaign_posts failure rolls back BOTH writes, logs ONE reconcile-context
    divergence line, and never raises."""
    import logging
    from app.services.publishing import _capture_meta_post

    campaign = _make_campaign()
    db = AsyncMock()

    with (
        patch("app.services.publishing.meta_integration.fetch_facebook_permalink", AsyncMock(return_value="https://fb/p/1")),
        patch("app.services.publishing.upsert_published_post", AsyncMock()),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=RuntimeError("cp down"))),
        caplog.at_level(logging.WARNING, logger="app.services.publishing"),
    ):
        # Must not raise
        await _capture_meta_post(db, campaign, "facebook_page", "fb_1", "tok")

    db.rollback.assert_awaited_once()
    # the campaign_posts leg fails BEFORE the shared commit, so no partial
    # commit can have persisted the PublishedPost leg (no half-write).
    db.commit.assert_not_awaited()
    # exactly one divergence line with reconcile context
    divergence = [r for r in caplog.records if "publish_dual_write_divergence" in r.getMessage()]
    assert len(divergence) == 1
    msg = divergence[0].getMessage()
    assert "platform=facebook_page" in msg
    assert "post_format=feed" in msg
    assert "platform_post_id=fb_1" in msg
    assert "permalink=https://fb/p/1" in msg
    assert str(campaign.id) in msg


@pytest.mark.asyncio
async def test_commit_failure_rolls_back_both_and_logs(caplog):
    """If the shared commit itself fails, both rows roll back and a divergence
    line is logged (the live post is uncaptured but the tables still agree)."""
    import logging
    from app.services.publishing import _capture_linkedin_post

    campaign = _make_campaign()
    db = AsyncMock()
    db.commit = AsyncMock(side_effect=RuntimeError("commit failed"))

    with (
        patch("app.services.publishing.upsert_published_post", AsyncMock()),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()),
        caplog.at_level(logging.WARNING, logger="app.services.publishing"),
    ):
        await _capture_linkedin_post(db, campaign, "urn:li:share:9")

    db.rollback.assert_awaited_once()
    divergence = [r for r in caplog.records if "publish_dual_write_divergence" in r.getMessage()]
    assert len(divergence) == 1


@pytest.mark.asyncio
async def test_divergence_log_carries_no_token(caplog):
    """The divergence log line contains ids/permalinks only, never a token."""
    import logging
    from app.services.publishing import _capture_meta_post

    campaign = _make_campaign()
    db = AsyncMock()
    secret_token = "SUPER_SECRET_ACCESS_TOKEN_should_never_log"

    with (
        patch("app.services.publishing.meta_integration.fetch_instagram_permalink", AsyncMock(return_value="https://ig/p/2")),
        patch("app.services.publishing.upsert_published_post", AsyncMock()),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=RuntimeError("cp down"))),
        caplog.at_level(logging.WARNING, logger="app.services.publishing"),
    ):
        await _capture_meta_post(db, campaign, "instagram", "media_2", secret_token)

    all_text = " ".join(r.getMessage() for r in caplog.records)
    assert secret_token not in all_text


# ---------------------------------------------------------------------------
# Pending/failed leg: the capture path only ever writes a published result
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_capture_path_only_writes_published_status():
    """The capture path always writes status='published' (pending/failed legs
    never reach it, so they write no PublishedPost and no published campaign_posts)."""
    from app.services.publishing import _capture_linkedin_post

    campaign = _make_campaign()
    db = AsyncMock()

    with (
        patch("app.services.publishing.upsert_published_post", AsyncMock()),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        await _capture_linkedin_post(db, campaign, "urn:li:share:3")

    assert up_cp.await_args.kwargs["status"] == "published"


# ---------------------------------------------------------------------------
# Drift SQL: FULL OUTER JOIN on (campaign_id, platform), published-only filter
# ---------------------------------------------------------------------------

def test_count_publish_drift_sql_shape():
    """count_publish_drift compiles to a FULL OUTER JOIN filtered to published
    feed campaign_posts vs published_posts on (campaign_id, platform), using
    IS DISTINCT FROM for the platform_post_id comparison.

    Pins the value of each filter (not just that the column is referenced) so a
    mutation -- dropping the status filter, flipping ``published``->``pending``,
    swapping IS DISTINCT FROM for ``=``, losing a join key, or dropping the
    feed scope -- fails this test."""
    from app.db.repositories.campaign_posts import _drift_join, _drift_predicate
    import sqlalchemy as sa
    from sqlalchemy.dialects import postgresql

    cp, pp, join = _drift_join()
    stmt = sa.select(sa.func.count()).select_from(join).where(_drift_predicate(cp, pp))
    # literal_binds so the filter VALUES ('published', 'feed') appear inline
    compiled = str(
        stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    ).upper()
    assert "FULL OUTER JOIN" in compiled
    assert "PUBLISHED_POSTS" in compiled
    assert "CAMPAIGN_POSTS" in compiled
    assert "IS DISTINCT FROM" in compiled
    # join keyed on BOTH campaign_id and platform
    assert "CAMPAIGN_ID" in compiled and "PLATFORM" in compiled
    # published-only, feed-scoped filter on the campaign_posts side (values pinned)
    assert "'PUBLISHED'" in compiled
    assert "'FEED'" in compiled


@pytest.mark.asyncio
async def test_count_publish_drift_zero_steady_state():
    """With no diverging rows the count reads 0."""
    from app.db.repositories.campaign_posts import count_publish_drift

    session = AsyncMock()
    result = MagicMock()
    result.scalar_one.return_value = 0
    session.execute = AsyncMock(return_value=result)

    assert await count_publish_drift(session) == 0


@pytest.mark.asyncio
async def test_count_publish_drift_counts_fault():
    """A diverging pair is included in the count."""
    from app.db.repositories.campaign_posts import count_publish_drift

    session = AsyncMock()
    result = MagicMock()
    result.scalar_one.return_value = 1
    session.execute = AsyncMock(return_value=result)

    assert await count_publish_drift(session) == 1


@pytest.mark.asyncio
async def test_list_publish_drift_returns_reasoned_rows():
    """list_publish_drift returns (campaign_id, platform, reason) dicts."""
    from app.db.repositories.campaign_posts import list_publish_drift

    cid = uuid.uuid4()
    row = MagicMock()
    row.campaign_id = cid
    row.platform = "linkedin"
    row.reason = "missing_published_post"

    session = AsyncMock()
    result = MagicMock()
    result.all.return_value = [row]
    session.execute = AsyncMock(return_value=result)

    out = await list_publish_drift(session)
    assert out == [{"campaign_id": cid, "platform": "linkedin", "reason": "missing_published_post"}]


# ---------------------------------------------------------------------------
# evaluate_publish_drift: token-free structured log line + count/keys return
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_evaluate_publish_drift_logs_count_only(caplog):
    """evaluate_publish_drift logs a token-free 'publish_drift' line and returns
    count + diverging keys."""
    import logging
    from app.services import publishing

    cid = uuid.uuid4()
    diverging = [{"campaign_id": cid, "platform": "x", "reason": "platform_post_id_mismatch"}]
    session = AsyncMock()

    with (
        patch("app.services.publishing.count_publish_drift", AsyncMock(return_value=1)),
        patch("app.services.publishing.list_publish_drift", AsyncMock(return_value=diverging)),
        caplog.at_level(logging.INFO, logger="app.services.publishing"),
    ):
        out = await publishing.evaluate_publish_drift(session)

    assert out == {"count": 1, "diverging": diverging}
    lines = [r.getMessage() for r in caplog.records if "publish_drift" in r.getMessage()]
    assert len(lines) == 1
    assert "count=1" in lines[0]
    # no credential-shaped content
    assert "token" not in lines[0].lower()
    assert "access" not in lines[0].lower()


# ---------------------------------------------------------------------------
# Repo-level deferred-commit contract: commit=False must NOT commit or rollback
# (the caller owns the transaction). This pins the exact invariant the atomic
# dual-write relies on -- if a repo silently committed under commit=False, the
# "both-or-neither" guarantee would break while the mock-session capture tests
# above stayed green.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upsert_published_post_commit_false_defers_commit():
    from app.db.repositories.published_posts import upsert_published_post

    session = AsyncMock()
    await upsert_published_post(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="linkedin",
        platform_post_id="urn:li:share:1",
        permalink="https://li/1",
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
        commit=False,
    )
    session.execute.assert_awaited_once()
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_upsert_published_post_commit_true_commits():
    """Default (commit=True) preserves the self-committing contract for every
    existing caller."""
    from app.db.repositories.published_posts import upsert_published_post

    session = AsyncMock()
    await upsert_published_post(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="linkedin",
        platform_post_id="urn:li:share:2",
        permalink="https://li/2",
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    session.execute.assert_awaited_once()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_upsert_campaign_post_commit_false_defers_commit():
    from app.db.repositories.campaign_posts import upsert_campaign_post

    session = AsyncMock()
    await upsert_campaign_post(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="linkedin",
        post_format="feed",
        content={"text": "hi"},
        status="published",
        platform_post_id="urn:li:share:3",
        permalink="https://li/3",
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
        commit=False,
    )
    session.execute.assert_awaited_once()
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_upsert_campaign_post_commit_true_commits():
    from app.db.repositories.campaign_posts import upsert_campaign_post

    session = AsyncMock()
    await upsert_campaign_post(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="linkedin",
        post_format="feed",
        content={"text": "hi"},
        status="published",
        platform_post_id="urn:li:share:4",
        permalink="https://li/4",
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    session.execute.assert_awaited_once()
    session.commit.assert_awaited_once()


# ---------------------------------------------------------------------------
# No-token guarantee on the OUTER capture failure handler: drive a path where
# the access_token is genuinely in scope near a log record (permalink fetch
# raises -> "_capture_meta_post failed" handler) and assert it never surfaces.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_capture_outer_failure_log_carries_no_token(caplog):
    import logging
    from app.services.publishing import _capture_meta_post

    campaign = _make_campaign()
    db = AsyncMock()
    secret_token = "SUPER_SECRET_ACCESS_TOKEN_should_never_log"

    with (
        patch(
            "app.services.publishing.meta_integration.fetch_instagram_permalink",
            AsyncMock(side_effect=RuntimeError("permalink fetch failed")),
        ),
        caplog.at_level(logging.ERROR, logger="app.services.publishing"),
    ):
        # permalink fetch raises -> outer _capture_meta_post handler fires; must not raise
        await _capture_meta_post(db, campaign, "instagram", "media_9", secret_token)

    all_text = " ".join(r.getMessage() for r in caplog.records)
    assert "_capture_meta_post failed" in all_text
    assert secret_token not in all_text
