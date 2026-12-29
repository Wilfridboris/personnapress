"""Story 34-20 (s20 destination cards): platforms removed from a Campaign.

Covers the ``campaigns.excluded_platforms`` migration, the inclusion and
content routes, ``included`` and ``format_limits`` on the post-format state,
and every publish path skipping a removed platform: the shared target rule,
publish now, schedule, reschedule, the publish run (``dispatch_publish``, used
by publish now, the scheduled job and the catch-up worker), retry, the
readiness gate and the Dashboard.
"""
import importlib.util
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.db.repositories.models import Campaign, CampaignPostStatus, PostFormat
from tests.waiting_runs import waiting

DEST = "app.routers.campaign_destinations"
PUB_ROUTER = "app.routers.publishing"
NOTHING = "Add at least one platform to publish this Campaign."


# ── helpers ──────────────────────────────────────────────────────────────────


def _campaign(status="pending_approval", excluded=None, client_id=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        client_id=client_id or uuid.uuid4(),
        status=status,
        excluded_platforms=list(excluded or []),
        scheduled_at=None,
        updated_at=None,
    )


def _client(user_id):
    return SimpleNamespace(user_id=user_id)


def _conn(platform):
    return SimpleNamespace(platform=platform)


def _leg(platform="instagram", post_format="feed", status=CampaignPostStatus.pending, content=None, meta=None):
    return SimpleNamespace(
        platform=platform,
        post_format=PostFormat(post_format),
        status=status,
        content=content if content is not None else {},
        media_refs=[],
        meta=meta or {},
        created_at=datetime(2026, 12, 1),
    )


def _db():
    db = AsyncMock()
    db.add = MagicMock()
    # Row-lock reads (``select ... FOR UPDATE``) find nothing, so the routes
    # keep the object they already hold.
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=result)
    return db


def _waiting(platforms):
    return SimpleNamespace(id=uuid.uuid4(), result={"scheduled_platforms": platforms}, scheduled_at=datetime(2026, 12, 20))


class _DestPatched:
    """Patches the lookups the destination routes make."""

    def __init__(
        self, campaign, user_id, *, connections=("instagram",), legs=(), format_job=None, publish_job=None,
        scheduled_job=None,
    ):
        self.patches = [
            patch(f"{DEST}.get_campaign", AsyncMock(return_value=campaign)),
            patch(f"{DEST}.get_client", AsyncMock(return_value=_client(user_id))),
            patch(f"{DEST}.get_connections_for_client", AsyncMock(return_value=[_conn(p) for p in connections])),
            patch(f"{DEST}.list_campaign_posts_for_campaign", AsyncMock(return_value=list(legs))),
            patch(f"{DEST}.get_active_format_generation_job", AsyncMock(return_value=format_job)),
            patch(f"{DEST}.get_publish_job_for_campaign", AsyncMock(return_value=publish_job)),
            patch(f"{DEST}.waiting_runs", AsyncMock(return_value=[scheduled_job] if scheduled_job else [])),
            patch(f"{DEST}.post_format_file_messages", AsyncMock(return_value=[])),
            patch(f"{DEST}.post_format_file_warnings", AsyncMock(return_value=[])),
            patch(f"{DEST}.selected_item_is_video", AsyncMock(return_value=False)),
            patch(f"{DEST}.leg_video_title", AsyncMock(return_value=None)),
        ]

    def __enter__(self):
        for p in self.patches:
            p.__enter__()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.__exit__(None, None, None)


async def _set_inclusion(campaign, user_id, platform, included, db=None):
    from app.routers.campaign_destinations import set_platform_inclusion
    from app.schemas.campaign import SetInclusionRequest

    return await set_platform_inclusion(
        campaign_id=campaign.id,
        platform=platform,
        body=SetInclusionRequest(included=included),
        current_user={"user_id": str(user_id)},
        db=db or _db(),
    )


async def _set_content(campaign, user_id, platform, content, db=None):
    from app.routers.campaign_destinations import set_post_content
    from app.schemas.campaign import SetPostContentRequest

    return await set_post_content(
        campaign_id=campaign.id,
        platform=platform,
        body=SetPostContentRequest(content=content),
        current_user={"user_id": str(user_id)},
        db=db or _db(),
    )


# ── migration and model ──────────────────────────────────────────────────────


def _migration():
    versions = Path(__file__).resolve().parents[2] / "alembic" / "versions"
    path = next(versions.glob("*f3c7a1d9e5b2*.py"))
    spec = importlib.util.spec_from_file_location("excluded_platforms_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_sits_on_the_previous_head_and_only_adds_the_column():
    mig = _migration()
    assert mig.revision == "f3c7a1d9e5b2" and mig.down_revision == "b5d1e8f04a62"
    op = MagicMock()
    with patch.object(mig, "op", op):
        mig.upgrade()
    op.add_column.assert_called_once()
    table, column = op.add_column.call_args.args
    assert table == "campaigns" and column.name == "excluded_platforms"
    assert column.nullable is False
    assert "[]" in str(column.server_default.arg)
    assert not op.drop_column.called and not op.drop_table.called
    with patch.object(mig, "op", op):
        mig.downgrade()
    op.drop_column.assert_called_once_with("campaigns", "excluded_platforms")


def test_model_defaults_to_every_platform_included():
    campaign = Campaign(client_id=uuid.uuid4(), brain_dump="notes")
    assert campaign.excluded_platforms == []
    column = Campaign.__table__.c.excluded_platforms
    assert column.nullable is False


def test_excluded_platforms_reads_only_a_real_list():
    from app.services.post_formats import excluded_platforms, is_platform_included

    assert excluded_platforms(SimpleNamespace(excluded_platforms=["instagram"])) == {"instagram"}
    assert excluded_platforms(SimpleNamespace(excluded_platforms=None)) == frozenset()
    assert excluded_platforms(MagicMock()) == frozenset()
    assert is_platform_included(SimpleNamespace(excluded_platforms=["x"]), "linkedin")
    assert not is_platform_included(SimpleNamespace(excluded_platforms=["x"]), "x")


# ── inclusion route ──────────────────────────────────────────────────────────


async def test_remove_then_add_saves_the_list_and_returns_the_state():
    user_id = uuid.uuid4()
    campaign = _campaign()
    db = _db()
    with _DestPatched(campaign, user_id, connections=("instagram", "x"), legs=[_leg()]):
        removed = await _set_inclusion(campaign, user_id, "instagram", False, db)
        assert campaign.excluded_platforms == ["instagram"]
        assert removed.included is False and removed.platform == "instagram"
        added = await _set_inclusion(campaign, user_id, "instagram", True, db)
    assert campaign.excluded_platforms == []
    assert added.included is True
    assert db.commit.await_count == 2


async def test_inclusion_for_a_platform_with_no_leg_reads_as_feed():
    user_id = uuid.uuid4()
    campaign = _campaign()
    with _DestPatched(campaign, user_id, connections=("threads",)):
        state = await _set_inclusion(campaign, user_id, "threads", False)
    assert state.post_format == "feed" and state.included is False


async def test_inclusion_404_when_not_connected_or_not_social():
    user_id = uuid.uuid4()
    campaign = _campaign()
    with _DestPatched(campaign, user_id, connections=("x",)):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "instagram", False)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "wordpress", False)
        assert exc.value.status_code == 404


async def test_inclusion_404_for_another_users_campaign():
    campaign = _campaign()
    with _DestPatched(campaign, uuid.uuid4()):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, uuid.uuid4(), "instagram", False)
    assert exc.value.status_code == 404


async def test_inclusion_409_when_published():
    user_id = uuid.uuid4()
    campaign = _campaign(status="partially_published")
    with _DestPatched(campaign, user_id, legs=[_leg(status=CampaignPostStatus.published)]):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "instagram", False)
    assert exc.value.status_code == 409
    assert campaign.excluded_platforms == []


async def test_inclusion_409_while_the_leg_is_publishing():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    leg = _leg(meta={"publish_continuation": {"next_check_at": "2026-12-10T10:00:00+00:00"}})
    with _DestPatched(campaign, user_id, legs=[leg]):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "instagram", False)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "MEDIA_PUBLISH_IN_PROGRESS"


async def test_inclusion_409_while_a_publish_run_is_open():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    with _DestPatched(campaign, user_id, publish_job=SimpleNamespace(status="in_progress")):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "instagram", False)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "PUBLISH_IN_PROGRESS"


@pytest.mark.parametrize("status", ["published", "rejected"])
async def test_inclusion_409_outside_the_editable_statuses(status):
    user_id = uuid.uuid4()
    campaign = _campaign(status=status)
    with _DestPatched(campaign, user_id):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "instagram", False)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "CAMPAIGN_NOT_EDITABLE"


# ── included and format_limits on the state ──────────────────────────────────


def test_state_carries_included_and_the_limits_of_every_publishable_format():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats
    from app.services.video_constraints import INSTAGRAM_REEL

    state = build_post_format_state("instagram", available_formats("instagram"), None, included=False)
    assert state.included is False
    limits = {entry.post_format: entry for entry in state.format_limits}
    assert list(limits) == ["feed", "carousel", "story", "reel"]
    # The Reel hint's duration is the backend constraint, not a typed number.
    assert limits["reel"].video_limits.max_duration_seconds == INSTAGRAM_REEL.max_duration_seconds
    assert (limits["carousel"].media_limits.min_items, limits["carousel"].media_limits.max_items) == (2, 10)
    assert limits["feed"].media_limits is None and limits["feed"].video_limits is None


def test_poll_and_document_limits():
    from app.routers.campaigns import build_post_format_state
    from app.services.platform_limits import DOCUMENT_SLIDE_RANGE, POLL_LIMITS
    from app.services.post_formats import available_formats

    x = {e.post_format: e for e in build_post_format_state("x", available_formats("x"), None).format_limits}
    assert x["poll"].poll.max_options == POLL_LIMITS["x"].max_options
    assert x["poll"].poll.max_option_chars == POLL_LIMITS["x"].max_option_chars
    li = {e.post_format: e for e in build_post_format_state("linkedin", available_formats("linkedin"), None).format_limits}
    assert li["poll"].poll.max_question_chars == POLL_LIMITS["linkedin"].max_question_chars
    assert li["document"].media_limits.max_items == DOCUMENT_SLIDE_RANGE.max_items
    assert build_post_format_state("x", available_formats("x"), None).included is True


async def test_get_post_formats_reports_a_removed_platform():
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign(excluded=["instagram"])
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x"), _conn("instagram")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
    ):
        resp = await get_campaign_post_formats(campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=_db())
    by_platform = {p.platform: p for p in resp.posts}
    assert by_platform["instagram"].included is False
    assert by_platform["x"].included is True


# ── content route ────────────────────────────────────────────────────────────


async def test_content_saves_a_thread():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "thread", content={"posts": [{"text": "one"}]})
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg]):
        state = await _set_content(campaign, user_id, "x", {"posts": [{"text": "one"}, {"text": "two"}]})
    assert leg.content == {"posts": [{"text": "one"}, {"text": "two"}]}
    assert state.content == leg.content


async def test_content_saves_a_linkedin_poll():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("linkedin", "poll", content={"question": "Q?", "options": ["a", "b"], "duration_minutes": 4320})
    poll = {"question": "Which?", "options": ["One", "Two", "Three"], "duration_minutes": 10080}
    with _DestPatched(campaign, user_id, connections=("linkedin",), legs=[leg]):
        await _set_content(campaign, user_id, "linkedin", poll)
    assert leg.content == poll


async def test_content_422_names_the_empty_part():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "thread", content={"posts": [{"text": "one"}]})
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg]):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", {"posts": [{"text": "one"}, {"text": " "}]})
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["detail"]["messages"] == ["Part 2 needs text."]
    assert leg.content == {"posts": [{"text": "one"}]}


async def test_content_422_over_the_part_limit():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "thread", content={"posts": [{"text": "one"}]})
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg]):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", {"posts": [{"text": "a" * 281}]})
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["detail"]["messages"] == ["Thread post 1 is over the 280 character limit for X."]


async def test_content_422_too_many_poll_choices():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "poll", content={"question": "Q?", "options": ["a", "b"], "duration_minutes": 1440})
    poll = {"question": "Q?", "options": ["a", "b", "c", "d", "e"], "duration_minutes": 1440}
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg]):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", poll)
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["detail"]["messages"] == ["A poll needs 2 to 4 choices."]


async def test_content_422_for_a_format_that_is_not_thread_or_poll():
    user_id = uuid.uuid4()
    campaign = _campaign()
    with _DestPatched(campaign, user_id, connections=("x",), legs=[_leg("x", "feed")]):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", {"posts": [{"text": "one"}]})
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "FORMAT_NOT_WRITABLE"


async def test_content_409_when_published():
    user_id = uuid.uuid4()
    campaign = _campaign(status="partially_published")
    leg = _leg("x", "thread", status=CampaignPostStatus.published, content={"posts": [{"text": "one"}]})
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg]):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", {"posts": [{"text": "two"}]})
    assert exc.value.status_code == 409


async def test_content_409_while_in_flight():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    leg = _leg(
        "x", "thread", content={"posts": [{"text": "one"}]},
        meta={"publish_claim": {"expires_at": 9_999_999_999}},
    )
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg]):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", {"posts": [{"text": "two"}]})
    assert exc.value.status_code == 409


async def test_content_409_while_the_format_is_being_drafted():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "poll", content={})
    poll = {"question": "Q?", "options": ["a", "b"], "duration_minutes": 1440}
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg], format_job=SimpleNamespace(id=uuid.uuid4())):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", poll)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "POST_DRAFTING"


async def test_content_404_for_another_users_campaign():
    campaign = _campaign()
    with _DestPatched(campaign, uuid.uuid4(), connections=("x",)):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, uuid.uuid4(), "x", {"posts": [{"text": "one"}]})
    assert exc.value.status_code == 404


# ── the shared target rule ───────────────────────────────────────────────────


def test_connected_publish_targets_drops_removed_platforms_even_when_requested():
    from app.services.publishing import connected_publish_targets

    names = ["x", "instagram", "wordpress"]
    assert connected_publish_targets(names, None, {"instagram"}) == ["x", "wordpress"]
    assert connected_publish_targets(names, ["instagram", "x"], {"instagram"}) == ["x"]
    assert connected_publish_targets(names, ["instagram"], {"instagram"}) == []
    assert connected_publish_targets(names, ["instagram"]) == ["instagram"]


async def test_resolve_publish_targets_skips_removed_platforms():
    from app.services.publishing import resolve_publish_targets

    campaign = _campaign(status="approved", excluded=["facebook_page"])
    with patch(
        "app.services.publishing.get_connections_for_client",
        AsyncMock(return_value=[_conn("x"), _conn("facebook_page")]),
    ):
        assert await resolve_publish_targets(_db(), campaign, []) == ["x"]
        assert await resolve_publish_targets(_db(), campaign, ["facebook_page"]) == []


async def test_nothing_left_to_publish_only_counts_removals():
    from app.services.publishing import nothing_left_to_publish

    conns = AsyncMock(return_value=[_conn("x"), _conn("instagram")])
    with patch("app.services.publishing.get_connections_for_client", conns):
        assert await nothing_left_to_publish(_db(), _campaign(excluded=["x", "instagram"]), []) is True
        assert await nothing_left_to_publish(_db(), _campaign(excluded=["instagram"]), ["instagram"]) is True
        assert await nothing_left_to_publish(_db(), _campaign(excluded=["instagram"]), []) is False
        assert await nothing_left_to_publish(_db(), _campaign(excluded=[]), []) is False


# ── dispatch_publish (publish now, the scheduled job and the catch-up run) ──


def _dispatch_campaign(excluded):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.status = "approved"
    c.excluded_platforms = excluded
    c.x_post = "Hello X"
    c.linkedin_post = None
    c.instagram_caption = None
    c.facebook_post = "Hello Facebook"
    c.threads_post = None
    c.image_url = None
    return c


def _encrypted_conn(platform):
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = platform
    conn.encrypted_credentials = encrypt_credential(json.dumps({"access_token": "t", "page_id": "p"}))
    return conn


@pytest.mark.parametrize("requested", [[], ["x", "facebook_page"]])
async def test_dispatch_publish_never_posts_a_removed_platform(requested):
    from app.services.publishing import dispatch_publish

    campaign = _dispatch_campaign(["facebook_page"])
    facebook = AsyncMock()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch(
            "app.services.publishing.get_connections_for_client",
            AsyncMock(return_value=[_encrypted_conn("x"), _encrypted_conn("facebook_page")]),
        ),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing._active_x_video_leg", AsyncMock(return_value=None)),
        patch("app.services.publishing._active_x_multi_image_leg", AsyncMock(return_value=None)),
        patch("app.services.publishing._reject_unpublishable_format", AsyncMock(return_value=None)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock(return_value="tweet-1")),
        patch("app.services.publishing.meta_integration.publish_facebook_post", facebook, create=True),
    ):
        results = await dispatch_publish(_db(), campaign.id, uuid.uuid4(), requested)
    assert "facebook_page" not in results
    assert "x" in results
    facebook.assert_not_awaited()


async def test_the_fire_time_gate_ignores_a_removed_platform():
    from app.services.publishing import dispatch_publish

    campaign = _dispatch_campaign(["facebook_page"])
    validate = AsyncMock(return_value=[])
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[])),
        patch("app.services.pre_publish_validation.validate_campaign_for_publish", validate),
    ):
        await dispatch_publish(_db(), campaign.id, uuid.uuid4(), [], fire_time_gate=True)
    assert validate.await_args.kwargs["excluded"] == {"facebook_page"}


async def test_retry_dispatch_skips_a_removed_platform():
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _dispatch_campaign(["x"])
    lookup = AsyncMock()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", lookup),
    ):
        assert await dispatch_publish_for_platform(_db(), campaign.id, "x") == {"x": "skipped"}
    lookup.assert_not_awaited()


# ── readiness gate ───────────────────────────────────────────────────────────


async def test_validate_campaign_for_publish_skips_removed_legs():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    empty_poll = _leg("x", "poll", content={})
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[empty_poll])),
        patch("app.services.pre_publish_validation.media_file_violations", AsyncMock(return_value=[])),
    ):
        assert await validate_campaign_for_publish(_db(), uuid.uuid4(), excluded={"x"}) == []
        blocked = await validate_campaign_for_publish(_db(), uuid.uuid4(), excluded=set())
    assert blocked and blocked[0]["platform"] == "x"


async def test_validate_campaign_for_publish_reads_the_campaign_when_not_given():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    empty_poll = _leg("x", "poll", content={})
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[empty_poll])),
        patch("app.services.pre_publish_validation.media_file_violations", AsyncMock(return_value=[])),
        patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=_campaign(excluded=["x"]))),
    ):
        assert await validate_campaign_for_publish(_db(), uuid.uuid4()) == []


# ── publish now, schedule, reschedule and retry routes ──────────────────────


def _route_patches(campaign, user_id, connections):
    return [
        patch(f"{PUB_ROUTER}.check_trial_not_expired", AsyncMock(return_value=None)),
        patch(f"{PUB_ROUTER}.get_campaign", AsyncMock(return_value=campaign)),
        patch(f"{PUB_ROUTER}.get_client", AsyncMock(return_value=_client(user_id))),
        patch(f"{PUB_ROUTER}.get_connections_for_client", AsyncMock(return_value=[_conn(p) for p in connections])),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn(p) for p in connections])),
        patch(f"{PUB_ROUTER}.get_publish_job_for_campaign", AsyncMock(return_value=None)),
        waiting(),
    ]


class _Many:
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        for p in self.patches:
            p.__enter__()

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.__exit__(None, None, None)


async def test_publish_now_422_when_every_platform_is_removed():
    from app.routers.publishing import publish_campaign_now

    user_id = uuid.uuid4()
    campaign = _campaign(status="approved", excluded=["x", "instagram"])
    validate = AsyncMock(return_value=[])
    with _Many(_route_patches(campaign, user_id, ["x", "instagram"]) + [
        patch(f"{PUB_ROUTER}.validate_campaign_for_publish", validate),
    ]):
        with pytest.raises(HTTPException) as exc:
            await publish_campaign_now(
                campaign_id=campaign.id, background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)}, db=_db(),
            )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["message"] == NOTHING
    validate.assert_not_awaited()


async def test_publish_now_gates_only_included_platforms():
    from app.routers.publishing import publish_campaign_now

    user_id = uuid.uuid4()
    campaign = _campaign(status="approved", excluded=["instagram"])
    validate = AsyncMock(return_value=[])
    job = SimpleNamespace(id=uuid.uuid4(), result=None)
    tasks = MagicMock()
    with _Many(_route_patches(campaign, user_id, ["x", "instagram"]) + [
        patch(f"{PUB_ROUTER}.validate_campaign_for_publish", validate),
        patch(f"{PUB_ROUTER}.create_job", AsyncMock(return_value=job)),
    ]):
        await publish_campaign_now(
            campaign_id=campaign.id, background_tasks=tasks,
            current_user={"user_id": str(user_id)}, db=_db(),
        )
    assert validate.await_args.kwargs["excluded"] == {"instagram"}
    assert job.result == {"targets": ["x"]}
    tasks.add_task.assert_called_once()


async def test_schedule_422_when_the_requested_platforms_are_all_removed():
    from app.routers.publishing import ScheduleRequest, schedule_campaign_publish

    user_id = uuid.uuid4()
    campaign = _campaign(status="approved", excluded=["instagram"])
    body = ScheduleRequest(scheduled_at=datetime.now(timezone.utc) + timedelta(days=1), platforms=["instagram"])
    with _Many(_route_patches(campaign, user_id, ["x", "instagram"])):
        with pytest.raises(HTTPException) as exc:
            await schedule_campaign_publish(
                campaign_id=campaign.id, body=body, current_user={"user_id": str(user_id)}, db=_db(),
            )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["message"] == NOTHING


async def test_reschedule_422_when_every_platform_is_removed():
    from app.routers.publishing import ScheduleRequest, reschedule_campaign_publish

    user_id = uuid.uuid4()
    campaign = _campaign(status="approved", excluded=["x"])
    campaign.scheduled_at = datetime(2026, 12, 20)
    job = _waiting([])
    body = ScheduleRequest(scheduled_at=datetime.now(timezone.utc) + timedelta(days=2))
    with _Many(_route_patches(campaign, user_id, ["x"]) + [
        waiting(job),
    ]):
        with pytest.raises(HTTPException) as exc:
            await reschedule_campaign_publish(
                campaign_id=campaign.id, body=body, current_user={"user_id": str(user_id)}, db=_db(),
            )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["message"] == NOTHING


async def test_retry_422_for_a_removed_platform():
    from app.routers.publishing import RetryRequest, retry_platform_publish

    user_id = uuid.uuid4()
    campaign = _campaign(status="partially_published", excluded=["instagram"])
    with _Many(_route_patches(campaign, user_id, ["instagram"])):
        with pytest.raises(HTTPException) as exc:
            await retry_platform_publish(
                campaign_id=campaign.id, body=RetryRequest(platform="instagram"),
                background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=_db(),
            )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["message"] == "Instagram is not in this Campaign. Add it to publish there."


# ── Dashboard and the Campaign page's scheduled list ────────────────────────


async def test_dashboard_scheduled_platforms_drop_removed_platforms():
    from tests.test_client_dashboard import _Patched, _call, _client as dash_client, _connections, _job, _scheduled

    user_id, client_id = uuid.uuid4(), uuid.uuid4()
    every, chosen = (_scheduled(client_id, d) for d in (18, 19))
    every.excluded_platforms = ["x"]
    chosen.excluded_platforms = ["linkedin"]
    jobs = {every.id: _job(every, []), chosen.id: _job(chosen, ["linkedin", "x"])}
    with _Patched(dash_client(user_id, client_id), scheduled=[every, chosen], jobs=jobs,
                  connections=_connections("linkedin", "x")):
        result = await _call(client_id, user_id)
    assert result.going_out_next[0].platforms == ["linkedin"]
    assert result.going_out_next[1].platforms == ["x"]


def test_campaign_page_scheduled_list_drops_removed_platforms():
    from app.routers.campaigns import _without_excluded

    campaign = _campaign(excluded=["x"])
    assert _without_excluded(["x", "linkedin"], campaign) == ["linkedin"]
    assert _without_excluded([], campaign) == []
    assert _without_excluded(None, campaign) is None
    # A named list whose every platform was removed never reads as [] (all connected).
    assert _without_excluded(["x"], campaign) is None


# ── review fixes: lock, schedule, results, Plan My Week, poll, copy ─────────


async def test_inclusion_locks_the_campaign_row_and_reads_the_locked_copy():
    from sqlalchemy.dialects import postgresql

    user_id = uuid.uuid4()
    stale = _campaign(status="approved")
    fresh = Campaign(
        id=stale.id, client_id=stale.client_id, brain_dump="notes", status="approved",
        excluded_platforms=["x"],
    )
    db = _db()
    db.execute.return_value.scalar_one_or_none.return_value = fresh
    with _DestPatched(stale, user_id, connections=("instagram", "x")):
        state = await _set_inclusion(stale, user_id, "instagram", False, db)
    stmt = db.execute.await_args_list[0].args[0]
    assert "FOR UPDATE" in str(stmt.compile(dialect=postgresql.dialect()))
    # The write builds on the locked row, so a removal made meanwhile is kept.
    assert fresh.excluded_platforms == ["instagram", "x"]
    assert state.included is False


async def test_inclusion_rechecks_the_publish_run_under_the_lock():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    db = _db()
    order = []
    db.execute.side_effect = lambda *a, **k: order.append("lock") or db.execute.return_value
    publish = AsyncMock(side_effect=lambda *a: order.append("publish_job") or SimpleNamespace(status="pending"))
    with _DestPatched(campaign, user_id), patch(f"{DEST}.get_publish_job_for_campaign", publish):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "instagram", False, db)
    assert exc.value.detail["error"]["code"] == "PUBLISH_IN_PROGRESS"
    assert order[0] == "lock" and "publish_job" in order


SCHEDULE_MESSAGE = "This Campaign is scheduled. Keep at least one of its platforms, or cancel the schedule first."


async def test_removal_409_when_the_schedule_names_only_that_platform():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    job = _waiting(["instagram"])
    with _DestPatched(campaign, user_id, connections=("instagram", "x"), scheduled_job=job):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "instagram", False)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == {"code": "SCHEDULE_NEEDS_PLATFORM", "message": SCHEDULE_MESSAGE, "detail": {}}
    assert campaign.excluded_platforms == []


async def test_removal_409_when_no_included_platform_would_remain():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved", excluded=["x"])
    job = _waiting([])
    with _DestPatched(campaign, user_id, connections=("instagram", "x"), scheduled_job=job):
        with pytest.raises(HTTPException) as exc:
            await _set_inclusion(campaign, user_id, "instagram", False)
    assert exc.value.detail["error"]["code"] == "SCHEDULE_NEEDS_PLATFORM"
    assert campaign.excluded_platforms == ["x"]


async def test_removal_allowed_when_the_schedule_keeps_a_platform():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    job = _waiting(["instagram", "x"])
    with _DestPatched(campaign, user_id, connections=("instagram", "x"), scheduled_job=job):
        state = await _set_inclusion(campaign, user_id, "instagram", False)
    assert state.included is False and campaign.excluded_platforms == ["instagram"]


async def test_adding_a_platform_back_never_checks_the_schedule():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved", excluded=["instagram"])
    job = _waiting(["instagram"])
    with _DestPatched(campaign, user_id, connections=("instagram",), scheduled_job=job):
        state = await _set_inclusion(campaign, user_id, "instagram", True)
    assert state.included is True


def _publish_job(results, status="failed"):
    from app.db.repositories.models import Job

    return Job(
        id=uuid.uuid4(), job_type="publish", status=status, error_details=json.dumps(results),
    )


@pytest.mark.parametrize("with_blog", [True, False])
async def test_removing_the_only_failed_platform_publishes_the_campaign(with_blog):
    user_id = uuid.uuid4()
    campaign = _campaign(status="partially_published")
    job = _publish_job({"x": "success", "instagram": "Instagram refused the image."})
    if not with_blog:
        job.result = {"with_blog": False}
    article = AsyncMock()
    with (
        _DestPatched(campaign, user_id, connections=("instagram", "x"), publish_job=job),
        patch("app.services.articles.create_or_update_article_from_campaign", article),
    ):
        await _set_inclusion(campaign, user_id, "instagram", False)
    assert json.loads(job.error_details) == {"x": "success"}
    assert campaign.status == "published"
    assert job.status == "complete"
    article.assert_awaited_once()
    assert article.await_args.kwargs == {"with_blog": with_blog}


async def test_removing_one_of_two_failures_keeps_the_campaign_failed():
    user_id = uuid.uuid4()
    campaign = _campaign(status="failed")
    job = _publish_job({"x": "X refused.", "instagram": "Instagram refused."})
    with _DestPatched(campaign, user_id, connections=("instagram", "x"), publish_job=job):
        await _set_inclusion(campaign, user_id, "instagram", False)
    assert json.loads(job.error_details) == {"x": "X refused."}
    assert campaign.status == "failed" and job.status == "failed"


async def test_removal_leaves_results_alone_for_an_approved_campaign():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    job = _publish_job({"instagram": "Instagram refused."})
    with _DestPatched(campaign, user_id, connections=("instagram", "x"), publish_job=job):
        await _set_inclusion(campaign, user_id, "instagram", False)
    assert json.loads(job.error_details) == {"instagram": "Instagram refused."}
    # Story 34-24 (D5): the results stay, but removing a platform is a
    # content edit, so the Approved Campaign needs review again.
    assert campaign.status == "pending_approval"


async def test_retry_worker_drops_removed_platforms_before_merging():
    from app.workers.publish_retry import run_publish_retry

    job = MagicMock()
    job.error_details = json.dumps({"instagram": "Instagram refused.", "x": "X refused."})
    finalize = AsyncMock()
    db = AsyncMock()
    db.__aenter__ = AsyncMock(return_value=db)
    db.__aexit__ = AsyncMock(return_value=False)
    with (
        patch("app.workers.publish_retry.get_session_context", return_value=db),
        patch("app.workers.publish_retry.get_job", AsyncMock(return_value=job)),
        patch("app.workers.publish_retry.dispatch_publish_for_platform", AsyncMock(return_value={"x": "success"})),
        patch("app.workers.publish_retry.finalize_publish_results", finalize),
        patch("app.workers.publish_retry.update_job", AsyncMock()),
        patch("app.workers.publish_retry.get_campaign", AsyncMock(return_value=_campaign(excluded=["instagram"]))),
    ):
        await run_publish_retry(uuid.uuid4(), uuid.uuid4(), "x")
    finalize.assert_awaited_once_with(db, ANY_ID, ANY_ID, {"x": "success"}, final=True)


class _AnyId:
    def __eq__(self, other):
        return isinstance(other, uuid.UUID)


ANY_ID = _AnyId()


def test_a_skipped_result_is_neutral():
    from app.db.repositories.models import CampaignStatus
    from app.services.publishing import derive_campaign_status

    assert derive_campaign_status({"x": "success", "instagram": "skipped"}) == CampaignStatus.published
    assert derive_campaign_status({"x": "X refused.", "instagram": "skipped"}) == CampaignStatus.failed


def test_plan_my_week_never_targets_a_removed_platform():
    from app.routers.roadmaps import _targets_for

    social = SimpleNamespace(
        campaign_type="social_only", blog_html=None, x_post="Hi", linkedin_post=None,
        instagram_caption=None, facebook_post=None, threads_post=None, excluded_platforms=["x"],
    )
    with patch("app.routers.roadmaps._campaign_platform", return_value="x"):
        assert _targets_for(social, {"x", "linkedin"}) == []
        social.excluded_platforms = []
        assert _targets_for(social, {"x", "linkedin"}) == ["x"]
    blog = SimpleNamespace(excluded_platforms=["wordpress"])
    with patch("app.routers.roadmaps._campaign_platform", return_value="blog_full"):
        assert _targets_for(blog, {"wordpress", "webflow"}) == ["webflow"]


def test_poll_limits_carry_the_default_duration_and_threads_their_max_parts():
    from app.routers.campaigns import build_post_format_state
    from app.services.platform_limits import POLL_LIMITS
    from app.services.post_formats import available_formats
    from app.services.pre_publish_validation import THREAD_MAX_POSTS

    x = {e.post_format: e for e in build_post_format_state("x", available_formats("x"), None).format_limits}
    assert x["poll"].poll.default_duration_minutes == 1440
    assert POLL_LIMITS["x"].duration_allowed(x["poll"].poll.default_duration_minutes)
    assert x["thread"].max_parts == THREAD_MAX_POSTS
    assert x["feed"].max_parts is None and x["poll"].max_parts is None
    li = {e.post_format: e for e in build_post_format_state("linkedin", available_formats("linkedin"), None).format_limits}
    assert li["poll"].poll.default_duration_minutes == min(POLL_LIMITS["linkedin"].allowed_durations)


@pytest.mark.parametrize("duration", [None, 0, "missing"])
async def test_content_gives_a_poll_without_a_duration_the_platform_default(duration):
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("linkedin", "poll", content={"question": "Q?", "options": ["a", "b"], "duration_minutes": 4320})
    poll = {"question": "Which?", "options": ["One", "Two"]}
    if duration != "missing":
        poll["duration_minutes"] = duration
    with _DestPatched(campaign, user_id, connections=("linkedin",), legs=[leg]):
        await _set_content(campaign, user_id, "linkedin", poll)
    assert leg.content["duration_minutes"] == 1440


async def test_content_409_while_a_publish_run_is_open():
    user_id = uuid.uuid4()
    campaign = _campaign(status="approved")
    leg = _leg("x", "thread", content={"posts": [{"text": "one"}]})
    with _DestPatched(
        campaign, user_id, connections=("x",), legs=[leg], publish_job=SimpleNamespace(status="in_progress"),
    ):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", {"posts": [{"text": "two"}]})
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "PUBLISH_IN_PROGRESS"
    assert leg.content == {"posts": [{"text": "one"}]}


async def test_content_saves_a_filled_leg_while_another_leg_is_drafted():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "thread", content={"posts": [{"text": "one"}]})
    job = SimpleNamespace(id=uuid.uuid4(), status="pending", started_at=None)
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg], format_job=job):
        await _set_content(campaign, user_id, "x", {"posts": [{"text": "two"}]})
    assert leg.content == {"posts": [{"text": "two"}]}


async def test_content_saves_a_leg_switched_after_the_running_job_picked_its_legs():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "poll", content={})
    leg.updated_at = datetime(2026, 12, 10, 12, 5)
    job = SimpleNamespace(id=uuid.uuid4(), status="in_progress", started_at=datetime(2026, 12, 10, 12, 0))
    poll = {"question": "Q?", "options": ["a", "b"], "duration_minutes": 1440}
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg], format_job=job):
        await _set_content(campaign, user_id, "x", poll)
    assert leg.content == poll


async def test_the_drafting_worker_never_overwrites_a_saved_post():
    from sqlalchemy.dialects import postgresql

    from app.db.repositories.campaign_posts import update_campaign_post_content_if_empty

    db = _db()
    db.execute.return_value.rowcount = 0
    await update_campaign_post_content_if_empty(
        db, campaign_id=uuid.uuid4(), platform="x", post_format="poll",
        content={"question": "Q?"}, status="pending", commit=False,
    )
    sql = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "content IS NULL" in sql


async def test_content_422_with_too_few_poll_choices():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "poll", content={"question": "Q?", "options": ["a", "b"], "duration_minutes": 1440})
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg]):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", {"question": "Q?", "options": [], "duration_minutes": 60})
    assert exc.value.detail["error"]["detail"]["messages"] == ["A poll needs 2 to 4 choices."]


async def test_content_422_for_an_empty_poll_choice():
    user_id = uuid.uuid4()
    campaign = _campaign()
    leg = _leg("x", "poll", content={"question": "Q?", "options": ["a", "b"], "duration_minutes": 1440})
    with _DestPatched(campaign, user_id, connections=("x",), legs=[leg]):
        with pytest.raises(HTTPException) as exc:
            await _set_content(campaign, user_id, "x", {"question": "Q?", "options": ["a", " "], "duration_minutes": 60})
    assert exc.value.detail["error"]["detail"]["messages"] == ["Each choice needs text."]


async def test_a_social_only_campaign_with_a_blog_connection_still_targets_the_blog():
    """dispatch_publish does not skip blog targets for a social-only Campaign,
    so removing every social platform leaves the blog as a real target and the
    422 does not fire (documented behaviour, unchanged by 34-20)."""
    from app.services.publishing import nothing_left_to_publish

    campaign = _campaign(excluded=["x"])
    campaign.campaign_type = "social_only"
    with patch(
        "app.services.publishing.get_connections_for_client",
        AsyncMock(return_value=[_conn("x"), _conn("wordpress")]),
    ):
        assert await nothing_left_to_publish(_db(), campaign, []) is False
