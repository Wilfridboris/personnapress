"""Tests for GET /api/v1/analytics/clients/{client_id}/summary and /posts.

Story 24.4 additions (AC #13):
  - engagement_rate field: NULL when impressions=0 or NULL (no divide-by-zero)
  - latest_likes/comments/shares in PostMetricItem
  - total_likes/comments/shares/engagement_rate in ClientSummaryResponse
  - reason-string alignment: unavailable_reason uses 'page_under_100_likes'
"""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _user_id():
    return uuid.uuid4()


def _client_id():
    return uuid.uuid4()


def _make_client(user_id, client_id=None):
    c = MagicMock()
    c.id = client_id or uuid.uuid4()
    c.user_id = user_id
    return c


# ---------------------------------------------------------------------------
# Summary endpoint tests
# ---------------------------------------------------------------------------

async def test_summary_returns_200_for_valid_client():
    from app.routers.analytics import client_analytics_summary

    user_id = _user_id()
    client_id = _client_id()
    client = _make_client(user_id, client_id)

    from app.schemas.analytics import ClientSummaryResponse
    mock_summary = ClientSummaryResponse(
        client_id=client_id,
        total_impressions=1000,
        total_engagements=50,
        total_likes=30,
        total_comments=10,
        total_shares=5,
        engagement_rate=0.05,
        posts_tracked=3,
        best_post=None,
        freshest_captured_at=None,
    )

    request = MagicMock()
    db = AsyncMock()

    with (
        patch("app.routers.analytics.get_current_user", return_value={"user_id": str(user_id)}),
        patch("app.routers.analytics.get_client", AsyncMock(return_value=client)),
        patch("app.routers.analytics.get_client_summary", AsyncMock(return_value=mock_summary)),
    ):
        result = await client_analytics_summary(
            request=request,
            client_id=client_id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.client_id == client_id
    assert result.posts_tracked == 3
    assert result.total_impressions == 1000
    assert result.total_likes == 30
    assert result.total_comments == 10
    assert result.total_shares == 5
    assert result.engagement_rate == 0.05


async def test_summary_returns_404_for_wrong_client():
    from app.routers.analytics import client_analytics_summary
    from fastapi import HTTPException

    user_id = _user_id()
    other_user_id = _user_id()
    client_id = _client_id()
    client = _make_client(other_user_id, client_id)  # owned by different user

    request = MagicMock()
    db = AsyncMock()

    with (
        patch("app.routers.analytics.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc:
            await client_analytics_summary(
                request=request,
                client_id=client_id,
                current_user={"user_id": str(user_id)},
                db=db,
            )
    assert exc.value.status_code == 404


async def test_summary_returns_401_for_bad_session():
    from app.routers.analytics import client_analytics_summary
    from fastapi import HTTPException

    request = MagicMock()
    db = AsyncMock()

    with pytest.raises(HTTPException) as exc:
        await client_analytics_summary(
            request=request,
            client_id=uuid.uuid4(),
            current_user={"bad": "payload"},
            db=db,
        )
    assert exc.value.status_code == 401


async def test_summary_empty_client_returns_zero_posts():
    from app.routers.analytics import client_analytics_summary
    from app.schemas.analytics import ClientSummaryResponse

    user_id = _user_id()
    client_id = _client_id()
    client = _make_client(user_id, client_id)

    empty_summary = ClientSummaryResponse(
        client_id=client_id,
        total_impressions=None,
        total_engagements=None,
        total_likes=None,
        total_comments=None,
        total_shares=None,
        engagement_rate=None,
        posts_tracked=0,
        best_post=None,
        freshest_captured_at=None,
    )

    request = MagicMock()
    db = AsyncMock()

    with (
        patch("app.routers.analytics.get_client", AsyncMock(return_value=client)),
        patch("app.routers.analytics.get_client_summary", AsyncMock(return_value=empty_summary)),
    ):
        result = await client_analytics_summary(
            request=request,
            client_id=client_id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.posts_tracked == 0
    assert result.total_impressions is None
    assert result.engagement_rate is None


# ---------------------------------------------------------------------------
# Posts endpoint tests
# ---------------------------------------------------------------------------

async def test_posts_returns_200_for_valid_client():
    from app.routers.analytics import client_post_metrics
    from app.schemas.analytics import ClientPostMetricsResponse, PostMetricItem

    user_id = _user_id()
    client_id = _client_id()
    client = _make_client(user_id, client_id)
    ppid = uuid.uuid4()

    mock_metrics = ClientPostMetricsResponse(
        client_id=client_id,
        items=[
            PostMetricItem(
                published_post_id=ppid,
                campaign_id=uuid.uuid4(),
                platform="instagram",
                campaign_title="Test campaign",
                campaign_excerpt=None,
                latest_impressions=500,
                latest_engagements=30,
                latest_likes=20,
                latest_comments=6,
                latest_shares=4,
                engagement_rate=0.06,
                permalink="https://instagram.com/p/test",
                captured_at=None,
                series=[],
                unavailable_reason=None,
            )
        ],
        freshest_captured_at=None,
    )

    request = MagicMock()
    db = AsyncMock()

    with (
        patch("app.routers.analytics.get_client", AsyncMock(return_value=client)),
        patch("app.routers.analytics.get_client_post_metrics", AsyncMock(return_value=mock_metrics)),
    ):
        result = await client_post_metrics(
            request=request,
            client_id=client_id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert len(result.items) == 1
    item = result.items[0]
    assert item.platform == "instagram"
    assert item.latest_impressions == 500
    assert item.latest_likes == 20
    assert item.latest_comments == 6
    assert item.latest_shares == 4
    assert item.engagement_rate == 0.06


async def test_posts_unavailable_marker_returned():
    """Posts with no snapshots return explicit unavailable marker, not fabricated zeros.
    Story 24.4 AC#11: reason string uses 'page_under_100_likes' (not 'facebook_under_100_likes').
    """
    from app.routers.analytics import client_post_metrics
    from app.schemas.analytics import ClientPostMetricsResponse, PostMetricItem

    user_id = _user_id()
    client_id = _client_id()
    client = _make_client(user_id, client_id)
    ppid = uuid.uuid4()

    mock_metrics = ClientPostMetricsResponse(
        client_id=client_id,
        items=[
            PostMetricItem(
                published_post_id=ppid,
                campaign_id=uuid.uuid4(),
                platform="facebook_page",
                campaign_title="FB campaign",
                campaign_excerpt=None,
                latest_impressions=None,
                latest_engagements=None,
                latest_likes=None,
                latest_comments=None,
                latest_shares=None,
                engagement_rate=None,
                permalink=None,
                captured_at=None,
                series=[],
                unavailable_reason="page_under_100_likes",
            )
        ],
        freshest_captured_at=None,
    )

    request = MagicMock()
    db = AsyncMock()

    with (
        patch("app.routers.analytics.get_client", AsyncMock(return_value=client)),
        patch("app.routers.analytics.get_client_post_metrics", AsyncMock(return_value=mock_metrics)),
    ):
        result = await client_post_metrics(
            request=request,
            client_id=client_id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    item = result.items[0]
    assert item.unavailable_reason == "page_under_100_likes"
    assert item.latest_impressions is None
    assert item.latest_engagements is None
    assert item.latest_likes is None
    assert item.latest_comments is None
    assert item.latest_shares is None
    assert item.engagement_rate is None


async def test_posts_empty_client_returns_empty_list():
    from app.routers.analytics import client_post_metrics
    from app.schemas.analytics import ClientPostMetricsResponse

    user_id = _user_id()
    client_id = _client_id()
    client = _make_client(user_id, client_id)

    empty = ClientPostMetricsResponse(
        client_id=client_id,
        items=[],
        freshest_captured_at=None,
    )

    request = MagicMock()
    db = AsyncMock()

    with (
        patch("app.routers.analytics.get_client", AsyncMock(return_value=client)),
        patch("app.routers.analytics.get_client_post_metrics", AsyncMock(return_value=empty)),
    ):
        result = await client_post_metrics(
            request=request,
            client_id=client_id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.items == []


# ---------------------------------------------------------------------------
# Service-level rollup SQL correctness (unit tests via mocked session)
# ---------------------------------------------------------------------------

async def test_service_summary_empty_db_returns_zero():
    """get_client_summary must not 500 when post_metrics has no rows (AD-A10)."""
    from app.services.analytics import get_client_summary

    client_id = uuid.uuid4()
    session = AsyncMock()

    mock_row = {
        "posts_total": 3,
        "posts_tracked": 0,
        "posts_with_impressions": 0,
        "total_impressions": None,
        "total_engagements": None,
        "total_likes": None,
        "total_comments": None,
        "total_shares": None,
        "engagement_rate": None,
        "freshest_captured_at": None,
        "last_checked_at": None,
        "best_post_id": None,
    }
    mock_result = MagicMock()
    mock_result.mappings.return_value.first.return_value = mock_row
    session.execute = AsyncMock(return_value=mock_result)

    result = await get_client_summary(session, client_id)

    assert (result.posts_total, result.posts_tracked, result.posts_with_impressions) == (3, 0, 0)
    assert result.total_impressions is None
    assert result.total_likes is None
    assert result.engagement_rate is None
    assert result.best_post is None


async def test_service_posts_empty_db_returns_empty_list():
    """get_client_post_metrics must not 500 and return empty list (AD-A10)."""
    from app.services.analytics import get_client_post_metrics

    client_id = uuid.uuid4()
    session = AsyncMock()

    # No published posts
    mock_posts_result = MagicMock()
    mock_posts_result.mappings.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=mock_posts_result)

    result = await get_client_post_metrics(session, client_id)

    assert result.items == []
    assert result.freshest_captured_at is None


_CHECKED = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)


async def _service_item(series=(), **row):
    """The one item of get_client_post_metrics when the posts query gives ``row``, and the response."""
    from app.services.analytics import get_client_post_metrics

    post = {
        "published_post_id": uuid.uuid4(), "platform": "instagram", "post_format": "feed", "permalink": None,
        "published_at": datetime(2026, 12, 19, 9, 0), "has_post_id": True, "campaign_id": uuid.uuid4(),
        "blog_html": None, "origin_type": None, "origin_title": None, "x_post": None, "linkedin_post": None,
        "facebook_post": None, "instagram_caption": "Spring", "threads_post": None, "trial": None,
        "connected_at": datetime(2026, 1, 1), "campaign_excerpt": None, "impressions": None, "engagements": None, "likes": None, "comments": None,
        "shares": None, "reach": None, "avg_watch_ms": None, "engagement_rate": None, "captured_at": None,
        "last_checked_at": None, "unavailable_reason": None, "freshest_captured_at": None, "client_checked_at": None,
        **row,
    }
    answers = [[post], [{"published_post_id": post["published_post_id"], **point} for point in series]]
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=[
        MagicMock(**{"mappings.return_value.all.return_value": rows}) for rows in answers])
    data = await get_client_post_metrics(session, uuid.uuid4())
    [item] = data.items
    assert item.published_post_id == post["published_post_id"]
    return item, data


async def test_service_posts_no_snapshot_marker():
    """Posts with no matching snapshot in post_metrics get unavailable_reason='no_snapshot'."""
    published_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
    item, _ = await _service_item(published_at=published_at)
    assert item.unavailable_reason == "no_snapshot"
    assert {item.latest_impressions, item.latest_engagements, item.latest_likes, item.latest_comments,
            item.latest_shares, item.latest_reach, item.latest_avg_watch_ms, item.engagement_rate} == {None}
    assert item.captured_at is None and item.last_checked_at is None


@pytest.mark.parametrize("post, reason", [
    ({"has_post_id": False}, "post_unknown"),
    ({"published_at": None}, "post_unknown"),
    ({"published_at": datetime(2026, 1, 1)}, "too_old"),
])
async def test_service_says_why_a_post_is_never_read(post, reason):
    item, _ = await _service_item(**post)
    assert item.unavailable_reason == reason


@pytest.mark.parametrize("post, reason", [
    ({"hours": 25}, "story_ended"),
    ({"hours": 24 * 100}, "story_ended"),
    ({"hours": 25, "last_checked_at": _CHECKED, "unavailable_reason": "not_enough_viewers"}, "story_ended"),
    ({"hours": 25, "last_checked_at": _CHECKED, "captured_at": _CHECKED, "impressions": 9}, None),
    # It is not read again, so nothing can be waited for.
    ({"hours": 25, "last_checked_at": _CHECKED, "captured_at": _CHECKED, "impressions": 9,
      "unavailable_reason": "unknown"}, None),
    ({"hours": 25, "last_checked_at": _CHECKED, "captured_at": _CHECKED, "impressions": 9,
      "unavailable_reason": "no_data_yet"}, None),
    ({"hours": 23, "last_checked_at": _CHECKED, "captured_at": _CHECKED, "impressions": 9,
      "unavailable_reason": "unknown"}, "unknown"),
    ({"hours": 25, "last_checked_at": _CHECKED, "captured_at": _CHECKED, "impressions": 9,
      "unavailable_reason": "token_expired"}, "token_expired"),
    ({"hours": 23}, "no_snapshot"),
    ({"hours": 23, "last_checked_at": _CHECKED, "unavailable_reason": "not_enough_viewers"}, "not_enough_viewers"),
    ({"hours": 25, "has_post_id": False}, "post_unknown"),
    ({"hours": 25, "post_format": "reel"}, "no_snapshot"),
])
async def test_service_a_story_that_is_over(post, reason):
    """Without numbers it says so; the last numbers stay (Story 36-5b)."""
    row = dict(post)
    published_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=row.pop("hours"))
    item, _ = await _service_item(**{"post_format": "story", "published_at": published_at, **row})
    assert item.unavailable_reason == reason
    assert item.latest_impressions == post.get("impressions")
    # The reason that ``story_ended`` stands in front of, so that the screen can name a broken connection.
    assert item.last_reason == (post.get("unavailable_reason") if reason == "story_ended" else None)


async def test_service_gives_every_number_with_the_reason_next_to_it():
    captured, checked = _CHECKED - timedelta(hours=2), _CHECKED
    item, data = await _service_item(
        post_format="reel", impressions=400, engagements=40, likes=30, comments=6, shares=4, reach=350,
        avg_watch_ms=4200, engagement_rate=0.1, captured_at=captured, last_checked_at=checked,
        unavailable_reason="token_expired", freshest_captured_at=captured, client_checked_at=checked,
        series=[{"captured_at": captured, "impressions": 400, "engagements": 40}],
    )
    assert (item.latest_impressions, item.latest_engagements, item.latest_likes) == (400, 40, 30)
    assert (item.latest_comments, item.latest_shares, item.latest_reach, item.latest_avg_watch_ms) == (6, 4, 350, 4200)
    assert (item.post_format, item.engagement_rate, item.unavailable_reason) == ("reel", 0.1, "token_expired")
    assert item.published_at == datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)
    assert (item.captured_at, item.last_checked_at) == (captured, checked)
    assert [point.impressions for point in item.series] == [400]
    assert (data.freshest_captured_at, data.last_checked_at) == (captured, checked)


def _recent(**delta) -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(**delta)


async def test_service_an_old_reading_without_numbers_or_reason_is_no_data_yet():
    item, _ = await _service_item(published_at=_recent(days=3), last_checked_at=_CHECKED)
    assert item.unavailable_reason == "no_data_yet"


_NUMBERS = {"last_checked_at": _CHECKED, "captured_at": _CHECKED, "impressions": 9}


@pytest.mark.parametrize("post, reason", [
    ({}, "not_connected"),
    ({**_NUMBERS}, "not_connected"),  # beside the last known numbers
    ({"last_checked_at": _CHECKED, "unavailable_reason": "token_expired"}, "not_connected"),
    ({"has_post_id": False}, "post_unknown"),
    ({"published_at": _recent(days=100)}, "too_old"),
    ({"published_at": _recent(days=100), **_NUMBERS}, None),  # A connection would not change that.
    ({"post_format": "story", "published_at": _recent(hours=30)}, "story_ended"),
    ({"post_format": "story", "published_at": _recent(hours=30), **_NUMBERS}, None),
])
async def test_service_a_platform_that_is_not_connected(post, reason):
    item, _ = await _service_item(**{"published_at": _recent(days=3), "connected_at": None, **post})
    assert (item.unavailable_reason, item.last_reason) == (reason, None)


@pytest.mark.parametrize("renewed, reason", [(timedelta(hours=1), None), (-timedelta(hours=1), "token_expired")])
async def test_service_a_reconnect_ends_the_warning_on_posts_that_are_not_read_again(renewed, reason):
    item, _ = await _service_item(
        published_at=_recent(days=100), **_NUMBERS, unavailable_reason="token_expired",
        connected_at=(_CHECKED + renewed).replace(tzinfo=None))
    assert item.unavailable_reason == reason


@pytest.mark.parametrize("post, trial", [
    ({"trial": "manual"}, "manual"),
    ({"trial": "auto"}, "auto"),
    ({"trial": None}, None),
    ({"trial": "yes"}, None),
    ({"trial": '{"mode": "auto"}'}, None),
    ({"trial": "auto", "post_format": "feed"}, None),
    ({"trial": "auto", "platform": "facebook_page"}, None),
])
async def test_service_marks_a_trial_reel(post, trial):
    item, _ = await _service_item(**{"post_format": "reel", **post})
    assert item.trial == trial


@pytest.mark.parametrize("campaign, title", [
    ({"blog_html": "<h1 class='a'>Bread &amp; butter</h1><p>x"}, "Bread & butter"),
    ({"origin_type": "clip", "origin_title": "A clip"}, "A clip"),
    ({"origin_type": "import", "origin_title": "Not a clip"}, "Spring"),
    ({"x_post": "First"}, "First"),
    ({"instagram_caption": " "}, "Untitled Campaign"),
])
async def test_service_calls_a_campaign_what_the_other_lists_call_it(campaign, title):
    item, _ = await _service_item(**campaign)
    assert item.campaign_title == title


async def test_service_the_chart_of_a_story_shows_its_whole_day():
    series = [{"captured_at": _CHECKED + timedelta(minutes=30 * i), "impressions": i, "engagements": None}
              for i in range(48)]
    item, _ = await _service_item(post_format="story", series=series)
    shown = [point.impressions for point in item.series]
    assert (len(shown), shown[0], shown[-1]) == (10, 0, 47) and shown == sorted(set(shown))
    assert {b - a for a, b in zip(shown, shown[1:])} <= {5, 6}


# ---------------------------------------------------------------------------
# 24.4 AC#13 — engagement_rate NULL-safety
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("impressions", [0, None])
async def test_service_posts_engagement_rate_null_without_impressions(impressions):
    """engagement_rate must be NULL (not infinity/error) when impressions is 0 or NULL. (AC #5, #13)"""
    item, _ = await _service_item(
        impressions=impressions, engagements=5, likes=3, captured_at=_CHECKED, last_checked_at=_CHECKED)
    assert item.engagement_rate is None and item.unavailable_reason is None
    assert (item.latest_impressions, item.latest_engagements, item.latest_likes) == (impressions, 5, 3)
