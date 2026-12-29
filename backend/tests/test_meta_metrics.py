"""Tests for Story 24.2 + 24.4 + 24.5: Meta metrics integration and analytics worker.

AC #11 coverage (24.2):
  1. Mapping of FB/IG/Threads insights payloads to normalized columns
  2. "Due post" cadence selection at representative post ages
  3. Per-item fault isolation (one post raises, others still produce snapshots)
  4. Append-only invariant (poll twice -> two rows, prior row unchanged)

AC #13 coverage (24.4):
  5. Component field mapping (likes/comments/shares) for FB / IG / Threads
  6. FB second-call fault isolation (object call fails -> primary snapshot preserved, components NULL)
  7. (gone with Story 36-5b: the migration that filled old rows has its own copy of that code)
  8. Reason-string alignment: backend emits "page_under_100_likes" (AC #11 from story 24.4)

AC #10 coverage (24.5 — Meta API drift fix):
  9.  Threads fetch uses THREADS_GRAPH_BASE (graph.threads.com), not graph.facebook.com
  10. _values reads values[0].value (list form), not item.get("value")
  11. FB metric set contains no deprecated metric (post_impressions/post_engaged_users/post_reactions_by_type_total)
  12. FB snapshot maps post_reactions_*_total -> likes; impressions=None (no confirmed views metric)
  13. FB row with NULL impressions + real engagements: unavailable_reason is None (not an unavailable row)
  14. NULL-impression rollup: engagement_rate computed only over posts with non-NULL impressions
"""
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _published_post(platform: str, platform_post_id: str = "post_123") -> MagicMock:
    pp = MagicMock()
    pp.id = uuid.uuid4()
    pp.client_id = uuid.uuid4()
    pp.platform = platform
    pp.platform_post_id = platform_post_id
    return pp


def _map_feed(post, raw: dict, platform: str):
    from app.integrations.meta_metrics import MetricSnapshot, _values
    from app.integrations.metric_table import metrics_for

    return MetricSnapshot(
        campaign_post_id=post.id, client_id=post.client_id, platform=platform, captured_at=_NOW, raw=raw,
        **metrics_for(platform, "feed").read(_values(raw)),
    )


@pytest.fixture(autouse=True)
def _fresh_process():
    """What one test's platform refused is not known in the next."""
    from app.integrations import metric_table

    metric_table.forget_all()


def _httpx_response(status_code: int, body: dict) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )


_NOW = datetime(2026, 8, 17, 12, 0, 0, tzinfo=timezone.utc)

FB_CREDS = {"page_access_token": "tok_fb"}
IG_CREDS = {"page_access_token": "tok_ig"}
THREADS_CREDS = {"user_access_token": "tok_threads"}


# ── Story 24.5 AC#10.9 — Threads host ────────────────────────────────────────

async def test_threads_fetch_uses_threads_graph_base():
    """Threads fetch must hit graph.threads.com, not graph.facebook.com (Story 24.5 AC#1/6)."""
    from app.integrations.meta_metrics import fetch, THREADS_GRAPH_BASE

    # Confirm the constant is correct
    assert "graph.threads.com" in THREADS_GRAPH_BASE
    assert "graph.facebook.com" not in THREADS_GRAPH_BASE

    # Confirm the URL built in _fetch_threads uses THREADS_GRAPH_BASE
    good_resp = _httpx_response(200, {
        "data": [
            {"name": "views", "values": [{"value": 900}]},
            {"name": "likes", "values": [{"value": 40}]},
            {"name": "replies", "values": [{"value": 15}]},
            {"name": "reposts", "values": [{"value": 10}]},
            {"name": "quotes", "values": [{"value": 5}]},
        ]
    })

    captured_urls: list[str] = []

    async def capturing_get(url: str, **kwargs):
        captured_urls.append(url)
        return good_resp

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(side_effect=capturing_get)

    post = _published_post("threads", "threads_media_999")

    with patch("app.integrations.meta_metrics.httpx.AsyncClient", return_value=mock_http_client):
        snapshots = await fetch([post], THREADS_CREDS, "threads")

    assert len(snapshots) == 1
    assert len(captured_urls) == 1
    url_called = captured_urls[0]
    assert "graph.threads.com" in url_called, f"Expected graph.threads.com in URL, got: {url_called}"
    assert "graph.facebook.com" not in url_called, f"URL must NOT use graph.facebook.com: {url_called}"


# ── Story 24.5 AC#10.10 — Threads values[0].value parse ─────────────────────

async def test_threads_values_reads_values_list_form():
    """_values reads values[0].value (list form), not item.get('value') (Story 24.5 AC#2)."""
    from app.integrations.meta_metrics import _values

    raw = {
        "data": [
            {"name": "views", "values": [{"value": 900}]},
            {"name": "likes", "values": [{"value": 40}]},
            {"name": "replies", "values": [{"value": 15}]},
            {"name": "reposts", "values": [{"value": 10}]},
            {"name": "quotes", "values": [{"value": 5}]},
        ]
    }
    m = _values(raw)

    assert m["views"] == 900
    assert m["likes"] == 40
    assert m["replies"] == 15
    assert m["reposts"] == 10
    assert m["quotes"] == 5


async def test_threads_values_flat_value_is_no_number():
    """Old flat item.get('value') payload (incorrect shape) yields no number — not crash, not a zero."""
    from app.integrations.meta_metrics import _values

    raw = {
        "data": [
            {"name": "likes", "value": 40},   # old incorrect shape (no "values" list)
        ]
    }
    m = _values(raw)
    assert m["likes"] is None  # not 40, and never a made-up 0


async def test_map_threads_payload_to_normalized_columns_list_form():
    """Threads insights maps views->impressions, sums engagement fields using list-form payload (Story 24.5)."""
    raw = {
        "data": [
            {"name": "views", "values": [{"value": 900}]},
            {"name": "likes", "values": [{"value": 40}]},
            {"name": "replies", "values": [{"value": 15}]},
            {"name": "reposts", "values": [{"value": 10}]},
            {"name": "quotes", "values": [{"value": 5}]},
        ]
    }
    post = _published_post("threads", "threads_media_001")

    snap = _map_feed(post, raw, "threads")

    assert snap.impressions == 900
    assert snap.engagements == 70    # 40+15+10+5
    assert snap.platform == "threads"
    assert snap.unavailable_reason is None
    # Story 24.4: Threads noun mapping — replies->comments, reposts->shares
    assert snap.likes == 40
    assert snap.comments == 15   # replies
    assert snap.shares == 10     # reposts


# ── Story 24.5 AC#10.11 — FB metric set has no deprecated metrics ────────────

def test_fb_metrics_has_no_deprecated_metrics():
    """No Facebook format may ask for a June-2026-deprecated metric (Story 24.5 AC#4)."""
    from app.integrations.metric_table import METRICS

    asked = {name for (platform, _), metrics in METRICS.items() if platform == "facebook_page" for name in metrics.names}

    deprecated = {"post_impressions", "post_impressions_unique", "post_engaged_users", "post_reactions_by_type_total"}
    assert not deprecated & asked
    assert {"post_reactions_like_total", "post_reactions_love_total"} <= asked


# ── Story 24.5 AC#10.12 — FB snapshot maps reactions -> likes, impressions=None ──

async def test_map_facebook_reactions_to_likes_impressions_null():
    """FB snapshot sums post_reactions_*_total to likes; impressions=None when no views metric (Story 24.5 AC#5/5a)."""
    raw = {
        "data": [
            {"name": "post_reactions_like_total", "values": [{"value": 80, "end_time": "2026-08-17"}]},
            {"name": "post_reactions_love_total", "values": [{"value": 10, "end_time": "2026-08-17"}]},
            {"name": "post_reactions_wow_total", "values": [{"value": 3, "end_time": "2026-08-17"}]},
            {"name": "post_reactions_haha_total", "values": [{"value": 2, "end_time": "2026-08-17"}]},
            {"name": "post_reactions_sorry_total", "values": [{"value": 1, "end_time": "2026-08-17"}]},
            {"name": "post_reactions_anger_total", "values": [{"value": 0, "end_time": "2026-08-17"}]},
            # No post_media_view -> impressions should be None
        ],
        "_object": {
            "comments": {"summary": {"total_count": 12}},
            "shares": {"count": 7},
        },
    }
    post = _published_post("facebook_page", "fb_post_new_metrics")

    snap = _map_feed(post, raw, "facebook_page")

    # impressions=None (no views metric returned)
    assert snap.impressions is None
    # likes = sum of all reaction counters = 80+10+3+2+1+0 = 96
    assert snap.likes == 96
    assert snap.comments == 12
    assert snap.shares == 7
    # engagements = likes + comments + shares = 96 + 12 + 7 = 115
    assert snap.engagements == 115
    assert snap.platform == "facebook_page"
    assert snap.unavailable_reason is None


async def test_map_facebook_with_post_media_view_sets_impressions():
    """When post_media_view is present and non-zero, FB impressions is populated (Story 24.5 AC#5)."""
    raw = {
        "data": [
            {"name": "post_reactions_like_total", "values": [{"value": 50}]},
            {"name": "post_reactions_love_total", "values": [{"value": 5}]},
            {"name": "post_reactions_wow_total", "values": [{"value": 0}]},
            {"name": "post_reactions_haha_total", "values": [{"value": 0}]},
            {"name": "post_reactions_sorry_total", "values": [{"value": 0}]},
            {"name": "post_reactions_anger_total", "values": [{"value": 0}]},
            {"name": "post_media_view", "values": [{"value": 1234}]},
        ],
    }
    post = _published_post("facebook_page", "fb_post_with_views")

    snap = _map_feed(post, raw, "facebook_page")

    assert snap.impressions == 1234
    assert snap.likes == 55  # 50+5
    assert snap.unavailable_reason is None


# ── Story 24.5 AC#10.13 — FB NULL impressions is NOT an unavailable row ──────

async def test_facebook_null_impressions_not_unavailable_row():
    """FB post with NULL impressions + real engagements: unavailable_reason=None (Story 24.5 AC#5a/9)."""
    from app.integrations.meta_metrics import fetch

    # API returns 200 with reactions but no post_media_view -> impressions=None
    insights_body = {
        "data": [
            {"name": "post_reactions_like_total", "values": [{"value": 30}]},
            {"name": "post_reactions_love_total", "values": [{"value": 5}]},
            {"name": "post_reactions_wow_total", "values": [{"value": 0}]},
            {"name": "post_reactions_haha_total", "values": [{"value": 0}]},
            {"name": "post_reactions_sorry_total", "values": [{"value": 0}]},
            {"name": "post_reactions_anger_total", "values": [{"value": 0}]},
            # no post_media_view
        ]
    }
    obj_body = {
        "comments": {"summary": {"total_count": 5}},
        "shares": {"count": 3},
        "id": "123",
    }

    call_count = 0

    async def side_effect(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return _httpx_response(200, insights_body)
        return _httpx_response(200, obj_body)

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(side_effect=side_effect)

    post = _published_post("facebook_page", "fb_null_impressions_post")

    with patch("app.integrations.meta_metrics.httpx.AsyncClient", return_value=mock_http_client):
        snapshots = await fetch([post], FB_CREDS, "facebook_page")

    assert len(snapshots) == 1
    snap = snapshots[0]
    # NULL impressions is NOT an unavailable row — engagements are real
    assert snap.impressions is None
    assert snap.unavailable_reason is None
    assert snap.likes == 35  # 30+5
    assert snap.comments == 5
    assert snap.shares == 3
    assert snap.engagements == 43  # 35+5+3


# ── AC #11.1 / 24.4 AC#13 — payload mapping (IG unchanged) ──────────────────

async def test_map_instagram_payload_uses_views_for_impressions():
    """IG insights maps `views` into impressions (impressions removed in Graph v21)."""
    raw = {
        "data": [
            {"name": "views", "values": [{"value": 2000}]},
            {"name": "reach", "values": [{"value": 1800}]},
            {"name": "likes", "values": [{"value": 50}]},
            {"name": "comments", "values": [{"value": 12}]},
            {"name": "saved", "values": [{"value": 8}]},
            {"name": "shares", "values": [{"value": 5}]},
        ]
    }
    post = _published_post("instagram", "ig_media_001")

    snap = _map_feed(post, raw, "instagram")

    assert snap.impressions == 2000  # views, not reach
    assert snap.engagements == 75    # 50+12+8+5
    assert snap.platform == "instagram"
    assert snap.unavailable_reason is None
    # Story 24.4: component fields
    assert snap.likes == 50
    assert snap.comments == 12
    assert snap.shares == 5


async def test_map_instagram_reach_is_not_stored_as_views():
    """Without `views` the views are unknown: `reach` has a column of its own (Story 36-5b)."""
    raw = {
        "data": [
            {"name": "reach", "values": [{"value": 1200}]},
            {"name": "likes", "values": [{"value": 30}]},
            {"name": "comments", "values": [{"value": 5}]},
            {"name": "saved", "values": [{"value": 2}]},
            {"name": "shares", "values": [{"value": 1}]},
        ]
    }
    post = _published_post("instagram")

    snap = _map_feed(post, raw, "instagram")

    assert (snap.impressions, snap.reach) == (None, 1200)
    assert snap.engagements == 38
    assert snap.likes == 30
    assert snap.comments == 5
    assert snap.shares == 1


async def test_facebook_page_under_100_likes_returns_unavailable_not_exception():
    """FB Page with fewer than 100 likes yields an unavailable snapshot, not a raised error.
    Story 24.4 AC#11: reason string is 'page_under_100_likes' (not 'facebook_under_100_likes').
    """
    from app.integrations.meta_metrics import fetch

    error_body = {
        "error": {
            "message": "Unsupported operation on call to this endpoint.",
            "type": "OAuthException",
            "code": 100,
            "error_subcode": 33,
        }
    }
    mock_resp = _httpx_response(400, error_body)

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(return_value=mock_resp)

    post = _published_post("facebook_page", "fb_small_page_post")

    with patch("app.integrations.meta_metrics.httpx.AsyncClient", return_value=mock_http_client):
        with patch("app.integrations.meta_metrics.sentry_sdk"):
            snapshots = await fetch([post], FB_CREDS, "facebook_page")

    assert len(snapshots) == 1
    snap = snapshots[0]
    assert snap.unavailable_reason == "page_under_100_likes"
    assert snap.impressions is None
    assert snap.engagements is None


async def test_instagram_permission_missing_returns_unavailable():
    """IG fetch with missing permission returns unavailable_reason=permission_missing."""
    from app.integrations.meta_metrics import fetch

    error_body = {"error": {"code": 10, "message": "Permission not granted"}}
    mock_resp = _httpx_response(400, error_body)

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(return_value=mock_resp)

    post = _published_post("instagram")

    with patch("app.integrations.meta_metrics.httpx.AsyncClient", return_value=mock_http_client):
        snapshots = await fetch([post], IG_CREDS, "instagram")

    assert len(snapshots) == 1
    assert snapshots[0].unavailable_reason == "permission_missing"


async def test_threads_permission_missing_returns_unavailable():
    """Threads fetch with missing permission returns unavailable_reason=permission_missing."""
    from app.integrations.meta_metrics import fetch

    error_body = {"error": {"code": 10, "message": "Permission not granted"}}
    mock_resp = _httpx_response(400, error_body)

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(return_value=mock_resp)

    post = _published_post("threads")

    with patch("app.integrations.meta_metrics.httpx.AsyncClient", return_value=mock_http_client):
        snapshots = await fetch([post], THREADS_CREDS, "threads")

    assert len(snapshots) == 1
    assert snapshots[0].unavailable_reason == "permission_missing"
    assert snapshots[0].impressions is None
    assert snapshots[0].engagements is None


# ── 24.4 AC#13 — FB second call fault isolation ──────────────────────────────

async def test_facebook_object_edge_failure_preserves_primary_snapshot():
    """If the FB second (object-edge) call fails, the reactions are still recorded and
    comments/shares are NULL (not raised, not lost) — AD-A10 fault isolation. So is the
    sum, which would be too low, and the reading says why (Story 36-5b)."""
    from app.integrations.meta_metrics import fetch

    insights_resp = _httpx_response(200, {
        "data": [
            {"name": "post_reactions_like_total", "values": [{"value": 20}]},
            {"name": "post_reactions_love_total", "values": [{"value": 0}]},
            {"name": "post_reactions_wow_total", "values": [{"value": 0}]},
            {"name": "post_reactions_haha_total", "values": [{"value": 0}]},
            {"name": "post_reactions_sorry_total", "values": [{"value": 0}]},
            {"name": "post_reactions_anger_total", "values": [{"value": 0}]},
        ]
    })

    call_count = 0

    async def side_effect(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return insights_resp
        # Second call (object-edge) raises a network error
        raise httpx.ConnectError("object edge call failed")

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(side_effect=side_effect)

    post = _published_post("facebook_page", "fb_post_fault")

    with patch("app.integrations.meta_metrics.httpx.AsyncClient", return_value=mock_http_client):
        snapshots = await fetch([post], FB_CREDS, "facebook_page")

    assert len(snapshots) == 1
    snap = snapshots[0]
    assert snap.impressions is None
    assert snap.unavailable_reason == "unknown"
    # likes from reactions
    assert snap.likes == 20
    # The last full sum stays the newest one.
    assert snap.engagements is None
    # Object-edge data degraded to NULL — not raised, not fabricated
    assert snap.comments is None
    assert snap.shares is None


async def test_facebook_object_edge_non200_preserves_primary_snapshot():
    """FB second call returning non-200 degrades comments/shares to NULL without error."""
    from app.integrations.meta_metrics import fetch

    insights_resp = _httpx_response(200, {
        "data": [
            {"name": "post_reactions_like_total", "values": [{"value": 10}]},
            {"name": "post_reactions_love_total", "values": [{"value": 0}]},
            {"name": "post_reactions_wow_total", "values": [{"value": 0}]},
            {"name": "post_reactions_haha_total", "values": [{"value": 0}]},
            {"name": "post_reactions_sorry_total", "values": [{"value": 0}]},
            {"name": "post_reactions_anger_total", "values": [{"value": 0}]},
        ]
    })
    obj_error_resp = _httpx_response(400, {"error": {"code": 100, "message": "Not found"}})

    call_count = 0

    async def side_effect(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return insights_resp if call_count == 1 else obj_error_resp

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(side_effect=side_effect)

    post = _published_post("facebook_page", "fb_post_obj_non200")

    with patch("app.integrations.meta_metrics.httpx.AsyncClient", return_value=mock_http_client):
        snapshots = await fetch([post], FB_CREDS, "facebook_page")

    assert len(snapshots) == 1
    snap = snapshots[0]
    assert snap.impressions is None  # no views metric
    assert snap.likes == 10
    assert snap.comments is None
    assert snap.shares is None


# ── AC #11.2 — cadence selection ─────────────────────────────────────────────

@pytest.mark.parametrize("age_hours,last_poll_offset_hours,expected_due", [
    # Under 24 h: due every 1 h → due if last_poll >= 1 h ago
    (6,  0.5, False),   # 6 h old post, polled 30 min ago → not due yet
    (6,  1.5, True),    # 6 h old, polled 90 min ago → due (hourly cadence)
    (6,  None, True),   # 6 h old, never polled → due
    # 1-7 days: due daily
    (50, 20,  False),   # 50 h old, polled 20 h ago → not due
    (50, 25,  True),    # 50 h old, polled 25 h ago → due (daily cadence)
    (50, None, True),   # 50 h old, never polled → due
    # 7-90 days: due weekly
    (200, 160, False),  # 200 h old, polled 160 h ago → not due
    (200, 170, True),   # 200 h old, polled 170 h ago → due (weekly cadence = 168 h)
    # Beyond 90 days: never due
    (2200, None, False),  # 91+ days old → not due
])
def test_is_due_cadence(age_hours, last_poll_offset_hours, expected_due):
    """is_due() returns correct due status across all cadence buckets."""
    from app.workers.analytics import is_due

    now = _NOW
    published_at = now - timedelta(hours=age_hours)
    last_captured_at = (
        now - timedelta(hours=last_poll_offset_hours)
        if last_poll_offset_hours is not None
        else None
    )

    assert is_due(published_at, last_captured_at, now) is expected_due


def test_is_due_never_due_past_90_days():
    """Posts older than 90 days are never due regardless of last_captured_at."""
    from app.workers.analytics import is_due

    now = _NOW
    published_at = now - timedelta(days=91)
    # Even if never polled, beyond 90-day horizon → not due
    assert is_due(published_at, None, now) is False


# ── AC #11.3 — per-item fault isolation ──────────────────────────────────────

async def test_fetch_continues_after_one_post_raises(caplog):
    """If one post breaks our code, the integration skips it and returns snapshots for others."""
    from app.integrations.meta_metrics import fetch

    good_resp = _httpx_response(200, {
        "data": [
            {"name": "views", "values": [{"value": 500}]},
            {"name": "likes", "values": [{"value": 20}]},
            {"name": "comments", "values": [{"value": 3}]},
            {"name": "saved", "values": [{"value": 1}]},
            {"name": "shares", "values": [{"value": 0}]},
        ]
    })

    call_count = 0

    async def side_effect(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RuntimeError("SECRET in a message")
        return good_resp

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(side_effect=side_effect)

    bad_post = _published_post("instagram", "ig_bad_001")
    good_post = _published_post("instagram", "ig_good_002")

    with patch("app.integrations.meta_metrics.httpx.AsyncClient", return_value=mock_http_client):
        with caplog.at_level("ERROR"):
            snapshots = await fetch([bad_post, good_post], IG_CREDS, "instagram")

    # Only the good post produces a snapshot; bad post is skipped
    assert len(snapshots) == 1
    assert snapshots[0].campaign_post_id == good_post.id
    # Reported once, by platform, format and place, without the message or the exception.
    [record] = caplog.records
    assert "platform=instagram format=" in record.getMessage() and "RuntimeError at " in record.getMessage()
    assert "SECRET" not in caplog.text and record.exc_info is None


# ── A reading without a single number (Story 36-5a) ───────────────────────────

def test_a_reading_without_any_number_says_no_data_yet():
    from app.integrations.meta_metrics import MetricSnapshot

    def reason(**values):
        return MetricSnapshot(
            campaign_post_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="instagram", captured_at=_NOW, **values,
        ).unavailable_reason

    assert reason() == "no_data_yet"
    assert reason(unavailable_reason="token_expired") == "token_expired"
    for column in ("impressions", "engagements", "likes", "comments", "shares", "reach", "avg_watch_ms"):
        assert reason(**{column: 0}) is None, column


# ── Story 24.5 AC#10.14 — NULL-impression rollup ─────────────────────────────

async def test_client_summary_engagement_rate_excludes_null_impression_posts():
    """engagement_rate is computed only over posts with non-NULL impressions (Story 24.5 AC#5a).

    A FB post (impressions=NULL, engagements=43) alongside an IG post (impressions=5000,
    engagements=200) must yield rate=200/5000=0.04, not (200+43)/5000=0.0486.

    The SQL CASE expression in get_client_summary ensures the FB engagements are excluded
    from the numerator when impressions is NULL. This test mocks the session to return
    the rate the SQL should produce, then asserts the service passes it through cleanly.
    Full SQL formula verification requires a Postgres integration test.
    """
    from app.services.analytics import get_client_summary

    client_id = uuid.uuid4()
    expected_rate = 200.0 / 5000.0  # only IG post counted

    mock_row = MagicMock()
    mock_row.__getitem__ = lambda self, k: {
        "posts_tracked": 2,
        "posts_total": 3,
        "posts_with_impressions": 1,
        "total_impressions": 5000,
        "total_engagements": 243,  # both posts
        "total_likes": None,
        "total_comments": None,
        "total_shares": None,
        "engagement_rate": expected_rate,  # SQL formula: only IG post in numerator
        "freshest_captured_at": _NOW,
        "last_checked_at": _NOW,
        "best_post_id": None,
    }[k]

    mock_result = MagicMock()
    mock_result.mappings.return_value.first.return_value = mock_row
    mock_session = AsyncMock()
    mock_session.execute = AsyncMock(return_value=mock_result)

    summary = await get_client_summary(mock_session, client_id)

    assert summary.posts_tracked == 2
    assert summary.total_impressions == 5000
    assert summary.total_engagements == 243
    # Rate must be 0.04 (IG only), not 0.0486 (IG+FB engagements / IG impressions)
    assert abs(summary.engagement_rate - expected_rate) < 1e-9, (
        f"engagement_rate={summary.engagement_rate} should be {expected_rate} "
        f"(only impressions-bearing posts in numerator)"
    )
