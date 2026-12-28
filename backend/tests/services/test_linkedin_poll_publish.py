"""Tests for Story 28.8: publish a LinkedIn Poll.

Covers the poll limits in ``platform_limits``, platform-aware poll validation
(X wording unchanged, LinkedIn rules named), the thin ``create_poll_post`` call
and the shared ``/rest/posts`` helper, the registered ``(linkedin, poll)``
step, the shared LinkedIn author and error helpers, the publisher end to end
through the real engine (only repository writers and LinkedIn HTTP calls are
mocked) for member and organization authors, dispatcher routing in both chains,
the publish gate, selectable and publishable formats, poll drafting for
LinkedIn (prompt limits, normalization, one re-draft), and provider parity.
No live API calls.
"""
import json
import uuid
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.integrations.linkedin_version import LINKEDIN_API_VERSION
from app.core.exceptions import PlatformError
from app.db.repositories.models import CampaignPost, CampaignPostStatus, PostFormat


VALID_POLL = {
    "question": "Which planning habit saves your team the most time?",
    "options": ["Weekly reviews", "Daily standups", "Async updates"],
    "duration_minutes": 10080,
}
MEMBER_CREDS = {"access_token": "secret-token", "target": "personal"}
ORG_CREDS = {"access_token": "secret-token", "target": "organization", "org_id": "9001", "org_name": "Press"}


def _leg(content=None, *, meta=None, status=CampaignPostStatus.pending, platform="linkedin"):
    return CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform=platform,
        post_format=PostFormat.poll,
        media_refs=[],
        content=dict(VALID_POLL if content is None else content),
        status=status,
        meta=dict(meta or {}),
    )


def _campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.status = "approved"
    c.image_url = None
    c.linkedin_post = "Legacy LinkedIn text"
    c.blog_html = ""
    return c


class _Repo:
    def __init__(self, leg):
        self.leg = leg
        self.progress_writes = []
        self.upserts = []
        self.failures = []

    async def get_campaign_post(self, db, campaign_id, platform, post_format, for_update=False):
        if self.leg is None:
            return None
        return self.leg if (platform, post_format) == ("linkedin", "poll") else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _mocks(post="urn:li:share:88"):
    return {
        "create_poll_post": AsyncMock(return_value=post),
        "author": AsyncMock(return_value="person-42"),
        "create_ugc_post": AsyncMock(),
    }


async def _run(leg, mocks, *, creds=None, repo=None, snapshot=None):
    from app.services.publishing import _publish_linkedin_poll

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        for p in (
            patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
            patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
            patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
            patch("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
            patch("app.services.publishing.clear_publish_failure", AsyncMock()),
            patch("app.integrations.linkedin._get_linkedin_author_urn", mocks["author"]),
            patch("app.services.publishing.httpx.AsyncClient", MagicMock()),
        ):
            stack.enter_context(p)
        for name in ("create_poll_post", "create_ugc_post"):
            stack.enter_context(patch(f"app.integrations.linkedin.{name}", mocks[name]))
        result = await _publish_linkedin_poll(
            AsyncMock(), _campaign(), dict(creds or MEMBER_CREDS), snapshot or leg
        )
    return result, repo


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------

def test_linkedin_poll_limits_match_the_docs():
    from app.services import platform_limits as pl

    limits = pl.poll_limits("linkedin")
    assert (limits.min_options, limits.max_options) == (2, 4)
    assert limits.max_question_chars == 140
    assert limits.max_option_chars == 30
    assert pl.LINKEDIN_POLL_DURATION_ENUMS == {
        1440: "ONE_DAY", 4320: "THREE_DAYS", 10080: "SEVEN_DAYS", 20160: "FOURTEEN_DAYS"
    }
    assert [limits.duration_allowed(m) for m in (60, 1440, 4320, 10080, 20160, True)] == [
        False, True, True, True, True, False
    ]


def test_x_poll_limits_keep_epic_27_rules():
    from app.services import platform_limits as pl

    limits = pl.poll_limits("x")
    assert (limits.min_options, limits.max_options, limits.max_option_chars) == (2, 4, 25)
    assert limits.max_question_chars == pl.HARD_LIMITS["x"]
    assert limits.duration_allowed(5) and limits.duration_allowed(10080)
    assert not limits.duration_allowed(4) and not limits.duration_allowed(10081)
    # A platform without poll rules falls back to X's.
    assert pl.poll_limits("threads") is pl.X_POLL_LIMITS


def test_duration_enum_and_nearest_snap():
    from app.services.platform_limits import linkedin_poll_duration_enum, nearest_poll_duration

    assert linkedin_poll_duration_enum(4320) == "THREE_DAYS"
    assert linkedin_poll_duration_enum(60) is None
    assert linkedin_poll_duration_enum("1440") is None
    assert nearest_poll_duration("linkedin", 60) == 1440
    assert nearest_poll_duration("linkedin", 5000) == 4320
    assert nearest_poll_duration("linkedin", 40000) == 20160
    assert nearest_poll_duration("linkedin", 20160) == 20160
    assert nearest_poll_duration("x", 360) == 360


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def test_valid_linkedin_poll_has_no_violations():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("linkedin", "poll", VALID_POLL) == []


def test_linkedin_poll_violations_name_each_rule():
    from app.services.pre_publish_validation import validate_post

    content = {
        "question": "Q" * 141,
        "options": ["a", "b" * 31, "c", "d", "e"],
        "duration_minutes": 60,
    }
    assert validate_post("linkedin", "poll", content) == [
        "A LinkedIn poll needs between 2 and 4 options.",
        "The LinkedIn poll question is over the 140 character limit.",
        "LinkedIn poll option 2 is over the 30 character limit.",
        "A LinkedIn poll must run for 1 day, 3 days, 1 week, or 2 weeks.",
    ]


def test_linkedin_poll_boundaries_pass():
    from app.services.pre_publish_validation import validate_post

    content = {"question": "Q" * 140, "options": ["a" * 30, "b"], "duration_minutes": 20160}
    assert validate_post("linkedin", "poll", content) == []
    assert validate_post("linkedin", "poll", {**content, "duration_minutes": 0}) == [
        "A LinkedIn poll needs a duration."
    ]


def test_x_poll_messages_unchanged_and_lengths_now_checked():
    from app.services.pre_publish_validation import validate_post

    base = {"question": "Which?", "options": ["a"], "duration_minutes": 20160}
    assert validate_post("x", "poll", base) == [
        "A poll needs between 2 and 4 options.",
        "A poll duration must be between 5 minutes and 10080 minutes.",
    ]
    long_option = {"question": "Which?", "options": ["a" * 26, "b"], "duration_minutes": 60}
    assert validate_post("x", "poll", long_option) == ["Poll option 1 is over the 25 character limit for X."]
    long_question = {"question": "Q" * 281, "options": ["a", "b"], "duration_minutes": 60}
    assert validate_post("x", "poll", long_question) == [
        "The poll question is over the 280 character limit for X."
    ]


def test_validation_messages_have_no_dashes():
    from app.services.pre_publish_validation import validate_post

    content = {"question": "Q" * 141, "options": ["a" * 31], "duration_minutes": 60}
    for message in validate_post("linkedin", "poll", content):
        assert "—" not in message and "--" not in message


async def test_publish_gate_blocks_invalid_linkedin_poll():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    leg = _leg({**VALID_POLL, "duration_minutes": 360})
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[leg]),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations == [
        {
            "platform": "linkedin",
            "post_format": "poll",
            "messages": ["A LinkedIn poll must run for 1 day, 3 days, 1 week, or 2 weeks."],
        }
    ]


# ---------------------------------------------------------------------------
# Formats
# ---------------------------------------------------------------------------

def test_linkedin_poll_is_selectable_and_publishable():
    from app.services.post_formats import (
        available_formats,
        is_format_publishable,
        is_format_valid,
        unpublishable_formats,
    )

    assert PostFormat.poll in available_formats("linkedin")
    assert is_format_valid("linkedin", "poll")
    assert is_format_publishable("linkedin", "poll")
    assert unpublishable_formats("linkedin") == []  # Story 28.10 made LinkedIn Document publishable


# ---------------------------------------------------------------------------
# Thin integration call
# ---------------------------------------------------------------------------

class _FakeClient:
    calls: list = []
    response: httpx.Response = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None, **kwargs):
        _FakeClient.calls.append((url, headers, json))
        return _FakeClient.response


def _response(status, *, headers=None, body=None):
    return httpx.Response(
        status, headers=headers or {}, json=body, request=httpx.Request("POST", "https://li")
    )


async def test_create_poll_post_sends_one_non_sponsored_poll():
    from app.integrations import linkedin

    _FakeClient.calls = []
    _FakeClient.response = _response(201, headers={"x-restli-id": "urn:li:ugcPost:7"})
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        urn = await linkedin.create_poll_post(
            "tok", "urn:li:person:42", "Which?", ["Red", "Blue"], "THREE_DAYS", "Which?"
        )
    assert urn == "urn:li:ugcPost:7"
    assert len(_FakeClient.calls) == 1
    url, headers, body = _FakeClient.calls[0]
    assert url == "https://api.linkedin.com/rest/posts"
    assert headers["LinkedIn-Version"] == LINKEDIN_API_VERSION
    assert headers["X-Restli-Protocol-Version"] == "2.0.0"
    assert body["author"] == "urn:li:person:42"
    assert body["commentary"] == "Which?"
    assert body["lifecycleState"] == "PUBLISHED"
    assert body["distribution"]["feedDistribution"] == "MAIN_FEED"
    assert "adContext" not in body
    assert body["content"] == {
        "poll": {
            "question": "Which?",
            "options": [{"text": "Red"}, {"text": "Blue"}],
            "settings": {"duration": "THREE_DAYS"},
        }
    }


async def test_create_poll_post_errors():
    from app.integrations import linkedin

    _FakeClient.calls = []
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        _FakeClient.response = _response(401)
        with pytest.raises(PlatformError) as exc:
            await linkedin.create_poll_post("tok", "urn:li:person:1", "Q", ["a", "b"], "ONE_DAY", "Q")
        assert exc.value.status_code == 401
        assert "Reconnect" in exc.value.message

        _FakeClient.response = _response(422, body={"message": "Poll option text too long"})
        with pytest.raises(PlatformError) as exc:
            await linkedin.create_poll_post("tok", "urn:li:person:1", "Q", ["a", "b"], "ONE_DAY", "Q")
        assert exc.value.status_code == 422
        assert exc.value.message == "Poll option text too long"

        _FakeClient.response = _response(500)
        with pytest.raises(PlatformError) as exc:
            await linkedin.create_poll_post("tok", "urn:li:person:1", "Q", ["a", "b"], "ONE_DAY", "Q")
        assert exc.value.message == "poll post creation failed"


# ---------------------------------------------------------------------------
# Step
# ---------------------------------------------------------------------------

async def test_step_is_registered_and_wraps_one_call():
    from app.services.publish_dispatch import PublishStepResult, resolve_step

    step = resolve_step("linkedin", PostFormat.poll)
    with patch("app.integrations.linkedin.create_poll_post", AsyncMock(return_value="urn:li:share:3")) as call:
        result = await step(
            access_token="tok", author="urn:li:organization:9", question="Q",
            options=["a", "b"], duration="ONE_DAY", commentary="Q",
        )
    assert result == PublishStepResult(ref="urn:li:share:3", extra={"duration": "ONE_DAY"})
    call.assert_awaited_once_with("tok", "urn:li:organization:9", "Q", ["a", "b"], "ONE_DAY", "Q")
    with pytest.raises(ValueError):
        await step(access_token="tok", author="", question="Q", options=["a"], duration="ONE_DAY")


# ---------------------------------------------------------------------------
# Shared author and error helpers
# ---------------------------------------------------------------------------

async def test_resolve_linkedin_author_member_and_org():
    from app.services.publishing import resolve_linkedin_author

    with (
        patch("app.integrations.linkedin._get_linkedin_author_urn", AsyncMock(return_value="p-1")) as lookup,
        patch("app.services.publishing.httpx.AsyncClient", MagicMock()),
    ):
        member = await resolve_linkedin_author("tok", MEMBER_CREDS)
        org = await resolve_linkedin_author("tok", ORG_CREDS)
    assert (member.urn, member.person_id, member.org_id, member.is_org) == ("urn:li:person:p-1", "p-1", None, False)
    assert (org.urn, org.person_id, org.org_id, org.is_org) == ("urn:li:organization:9001", "", "9001", True)
    lookup.assert_awaited_once()


async def test_resolve_linkedin_author_org_without_page_never_falls_back():
    from app.services.publish_dispatch import LinkedInPublishError
    from app.services.publishing import LINKEDIN_ORG_MISSING, resolve_linkedin_author

    with patch("app.integrations.linkedin._get_linkedin_author_urn", AsyncMock()) as lookup:
        with pytest.raises(LinkedInPublishError) as exc:
            await resolve_linkedin_author("tok", {"access_token": "tok", "target": "organization"})
    assert exc.value.message == LINKEDIN_ORG_MISSING
    lookup.assert_not_awaited()


def test_linkedin_failure_reason_mapping():
    from app.services.publish_dispatch import LinkedInMultiImageError, LinkedInPublishError
    from app.services.publishing import (
        LINKEDIN_EXPIRED,
        LINKEDIN_ORG_FORBIDDEN,
        _LI_MULTI_IMAGE_ORG_FORBIDDEN,
        linkedin_failure_reason,
    )

    assert _LI_MULTI_IMAGE_ORG_FORBIDDEN == LINKEDIN_ORG_FORBIDDEN
    assert issubclass(LinkedInMultiImageError, LinkedInPublishError)
    forbidden = PlatformError("LinkedIn", 403, "nope")
    assert linkedin_failure_reason(forbidden, is_org=True) == LINKEDIN_ORG_FORBIDDEN
    assert linkedin_failure_reason(forbidden, is_org=False) == "LinkedIn returned 403: nope"
    assert linkedin_failure_reason(PlatformError("LinkedIn", 401, "x"), is_org=False) == LINKEDIN_EXPIRED
    assert linkedin_failure_reason(LinkedInPublishError("Plain."), is_org=True) == "Plain."


# ---------------------------------------------------------------------------
# Publisher
# ---------------------------------------------------------------------------

async def test_member_happy_path_posts_once_and_stamps_published():
    leg = _leg()
    mocks = _mocks()
    result, repo = await _run(leg, mocks)

    assert result == "success"
    mocks["author"].assert_awaited_once()
    mocks["create_poll_post"].assert_awaited_once_with(
        "secret-token",
        "urn:li:person:person-42",
        VALID_POLL["question"],
        VALID_POLL["options"],
        "SEVEN_DAYS",
        VALID_POLL["question"],
    )
    mocks["create_ugc_post"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "urn:li:share:88"
    assert stamp[0]["permalink"] == "https://www.linkedin.com/feed/update/urn:li:share:88"
    assert repo.failures == []
    # Tokens are never recorded in progress.
    assert "secret-token" not in json.dumps(repo.progress_writes)


async def test_organization_posts_as_page_without_member_lookup():
    leg = _leg()
    mocks = _mocks()
    result, _ = await _run(leg, mocks, creds=ORG_CREDS)
    assert result == "success"
    mocks["author"].assert_not_awaited()
    assert mocks["create_poll_post"].await_args.args[1] == "urn:li:organization:9001"


async def test_organization_without_page_fails_plainly_before_any_call():
    from app.services.publishing import LINKEDIN_ORG_MISSING

    leg = _leg()
    mocks = _mocks()
    result, repo = await _run(leg, mocks, creds={"access_token": "t", "target": "organization"})
    assert result == LINKEDIN_ORG_MISSING
    mocks["create_poll_post"].assert_not_awaited()
    mocks["author"].assert_not_awaited()
    assert repo.failures[0]["reason"] == LINKEDIN_ORG_MISSING


async def test_organization_403_maps_to_community_management_message():
    from app.services.publishing import LINKEDIN_ORG_FORBIDDEN

    mocks = _mocks()
    mocks["create_poll_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 403, "ACCESS_DENIED"))
    result, repo = await _run(_leg(), mocks, creds=ORG_CREDS)
    assert result == LINKEDIN_ORG_FORBIDDEN
    assert "personal profile" in result
    assert repo.failures[0]["post_format"] == "poll"


async def test_expired_token_maps_to_reconnect_message():
    from app.services.publishing import LINKEDIN_EXPIRED

    mocks = _mocks()
    mocks["create_poll_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 401, "expired"))
    result, _ = await _run(_leg(), mocks)
    assert result == LINKEDIN_EXPIRED


async def test_other_platform_error_and_unexpected_error():
    mocks = _mocks()
    mocks["create_poll_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 400, "busy"))
    result, _ = await _run(_leg(), mocks)
    assert result == "LinkedIn returned 400: busy"

    # A 5xx after sending may have created the poll: unknown, not a plain failure.
    mocks = _mocks()
    mocks["create_poll_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 500, "busy"))
    result, _ = await _run(_leg(), mocks)
    assert result == "outcome_unknown"

    mocks = _mocks()
    mocks["create_poll_post"] = AsyncMock(side_effect=RuntimeError("boom secret-token"))
    result, _ = await _run(_leg(), mocks)
    assert result == "LinkedIn Poll publishing failed unexpectedly. Try publishing again."


async def test_invalid_locked_row_is_blocked_before_any_call():
    # The dispatcher snapshot is valid, but the locked row (edited since) is not.
    snapshot = _leg()
    locked = _leg({**VALID_POLL, "options": ["a", "b", "c", "d", "e"], "duration_minutes": 60})
    mocks = _mocks()
    result, repo = await _run(locked, mocks, snapshot=snapshot)
    assert result == (
        "A LinkedIn poll needs between 2 and 4 options. "
        "A LinkedIn poll must run for 1 day, 3 days, 1 week, or 2 weeks."
    )
    mocks["create_poll_post"].assert_not_awaited()
    assert repo.failures[0]["platform"] == "linkedin"


async def test_published_snapshot_and_published_locked_row_never_post():
    mocks = _mocks()
    result, _ = await _run(_leg(status=CampaignPostStatus.published), mocks)
    assert result == "already_published"

    locked = _leg(status=CampaignPostStatus.published)
    result, _ = await _run(locked, mocks, snapshot=_leg())
    assert result == "already_published"
    mocks["create_poll_post"].assert_not_awaited()


async def test_vanished_row_fails_plainly():
    mocks = _mocks()
    repo = _Repo(None)
    result, _ = await _run(_leg(), mocks, repo=repo)
    assert result == "This LinkedIn post is no longer a Poll. Review it and publish again."
    mocks["create_poll_post"].assert_not_awaited()


async def test_post_recorded_for_earlier_plan_is_stamped_not_reposted():
    leg = _leg(meta={"publish_progress": [
        {"step": "li_poll_post_oldfingerprint", "ref": "urn:li:share:1", "done_at": "2026-11-30T10:00:00"}
    ]})
    mocks = _mocks()
    result, repo = await _run(leg, mocks)
    assert result == "already_published"
    mocks["create_poll_post"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["platform_post_id"] == "urn:li:share:1"
    assert stamp["permalink"] == "https://www.linkedin.com/feed/update/urn:li:share:1"


async def test_retry_after_success_does_not_post_again():
    leg = _leg()
    mocks = _mocks()
    result, repo = await _run(leg, mocks)
    assert result == "success"
    # Same plan resumed (for example a retry after the stamp failed): the
    # recorded step is skipped by the engine.
    leg.status = CampaignPostStatus.pending
    result, _ = await _run(leg, mocks, repo=repo)
    assert result == "already_published"
    assert mocks["create_poll_post"].await_count == 1


def test_plan_fingerprint_changes_with_poll_and_author():
    from app.services.publishing import build_linkedin_poll_step_calls

    def name(**overrides):
        kwargs = dict(
            access_token="tok", author="urn:li:person:1", question="Q",
            options=["a", "b"], duration="ONE_DAY",
        )
        kwargs.update(overrides)
        calls = build_linkedin_poll_step_calls(**kwargs)
        assert len(calls) == 1 and "tok" not in calls[0]["name"]
        return calls[0]["name"]

    base = name()
    assert base.startswith("li_poll_post_")
    assert name(access_token="other") == base
    assert len({base, name(author="urn:li:organization:2"), name(question="Q2"),
                name(options=["a", "c"]), name(duration="THREE_DAYS")}) == 5


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

def _conn(creds=None):
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "linkedin"
    conn.encrypted_credentials = encrypt_credential(json.dumps(creds or ORG_CREDS))
    return conn


def _rows_getter(rows):
    async def _get(db, campaign_id, platform, post_format, for_update=False):
        for row in rows:
            fmt = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
            if (row.platform, fmt) == (platform, post_format):
                return row
        return None
    return _get


async def test_dispatch_publish_routes_active_poll_even_without_linkedin_post():
    from app.services.publishing import dispatch_publish

    leg = _leg()
    campaign = _campaign()
    campaign.linkedin_post = None
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_linkedin_poll", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing._publish_linkedin_multi_image", AsyncMock()) as multi,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as ugc,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"linkedin": "success"}
    pub.assert_awaited_once()
    assert pub.await_args.args[3] is leg
    multi.assert_not_awaited()
    ugc.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_poll():
    from app.services.publishing import dispatch_publish_for_platform

    leg = _leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_linkedin_poll", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as ugc,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "linkedin")
    assert results == {"linkedin": "success"}
    pub.assert_awaited_once()
    ugc.assert_not_awaited()


async def test_x_poll_leg_does_not_route_to_linkedin_poll():
    from app.services.publishing import _active_linkedin_poll_leg

    x_leg = _leg(platform="x")
    with patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([x_leg]))):
        assert await _active_linkedin_poll_leg(AsyncMock(), uuid.uuid4()) is None


# ---------------------------------------------------------------------------
# Drafting
# ---------------------------------------------------------------------------

def test_linkedin_poll_prompt_reads_limits_and_has_no_dashes():
    from app.integrations.generation_prompts import build_poll_prompt

    prompt = build_poll_prompt({}, "ideas", "", platform="linkedin")
    assert "LinkedIn poll" in prompt
    assert "at most 140 characters" in prompt
    assert "between 2 and 4 options" in prompt
    assert "at most 30 characters" in prompt
    assert "1440 (1 day), 4320 (3 days), 10080 (1 week), or 20160 (2 weeks)" in prompt
    assert "--" not in prompt and "—" not in prompt

    x_prompt = build_poll_prompt({}, "ideas", "", 280)
    assert "X poll" in x_prompt and "at most 25 characters" in x_prompt
    assert "60 (1 hour), 360 (6 hours), 1440 (1 day), 4320 (3 days), or 10080 (7 days)" in x_prompt
    assert "--" not in x_prompt and "—" not in x_prompt


def test_normalize_poll_draft_snaps_duration_and_caps_options():
    from app.services.generation import normalize_poll_draft

    drafted = {"question": "Q", "options": ["a", "b", "c", "d", "e"], "duration_minutes": 360, "stray": 1}
    result = normalize_poll_draft(drafted, "linkedin")
    assert result == {"question": "Q", "options": ["a", "b", "c", "d"], "duration_minutes": 1440, "stray": 1}
    assert normalize_poll_draft({"question": "Q", "options": ["a", "b"], "duration_minutes": 360}, "x")[
        "duration_minutes"
    ] == 360


def _gen_db(job, campaign, client):
    db = AsyncMock()

    def _result(value):
        res = MagicMock()
        res.scalar_one_or_none.return_value = value
        return res

    db.execute = AsyncMock(side_effect=[_result(job), _result(campaign), _result(client)])
    return db


@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_drafts_linkedin_poll_with_platform(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), brain_dump="ideas")
    client = SimpleNamespace(brand_voice_profile={}, voice_samples=None)
    job = SimpleNamespace(id=uuid.uuid4(), campaign_id=campaign.id, status="pending",
                          started_at=None, completed_at=None, error_details=None)
    mock_list.return_value = [_leg({})]
    mock_update.return_value = 1
    mock_llm.generate_poll = AsyncMock(
        return_value={"question": "Which?", "options": ["a", "b"], "duration_minutes": 360}
    )

    await run_format_generation(job.id, _gen_db(job, campaign, client))

    assert mock_llm.generate_poll.await_args.kwargs["platform"] == "linkedin"
    assert mock_llm.generate_poll.await_count == 1
    assert mock_update.await_args.kwargs["content"]["duration_minutes"] == 1440
    assert job.status == "complete"


@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_redrafts_once_on_length_overrun(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), brain_dump="ideas")
    client = SimpleNamespace(brand_voice_profile={}, voice_samples=None)
    job = SimpleNamespace(id=uuid.uuid4(), campaign_id=campaign.id, status="pending",
                          started_at=None, completed_at=None, error_details=None)
    mock_list.return_value = [_leg({})]
    mock_update.return_value = 1
    mock_llm.generate_poll = AsyncMock(side_effect=[
        {"question": "Which?", "options": ["a" * 40, "b"], "duration_minutes": 1440},
        {"question": "Which?", "options": ["short", "b"], "duration_minutes": 1440},
    ])

    await run_format_generation(job.id, _gen_db(job, campaign, client))

    assert mock_llm.generate_poll.await_count == 2
    assert mock_update.await_args.kwargs["content"]["options"] == ["short", "b"]
    assert job.status == "complete"


@pytest.mark.parametrize("module", ["app.integrations.anthropic_client", "app.integrations.gemini"])
async def test_providers_pass_platform_to_the_prompt(module):
    import importlib

    mod = importlib.import_module(module)
    payload = json.dumps({"question": "Q", "options": ["a", "b"], "duration_minutes": 4320})
    with patch(f"{module}.build_poll_prompt", return_value="prompt") as builder:
        if module.endswith("anthropic_client"):
            with patch(f"{module}._call", AsyncMock(return_value=payload)):
                result = await mod.generate_poll("ideas", {}, platform="linkedin")
        else:
            response = SimpleNamespace(text=payload)
            fake = MagicMock()
            fake.aio.models.generate_content = AsyncMock(return_value=response)
            with patch(f"{module}._client", fake):
                result = await mod.generate_poll("ideas", {}, platform="linkedin")
    assert builder.call_args.kwargs["platform"] == "linkedin"
    assert result == {"question": "Q", "options": ["a", "b"], "duration_minutes": 4320}


async def test_create_poll_post_escapes_commentary_little_text():
    from app.integrations import linkedin

    _FakeClient.calls = []
    _FakeClient.response = _response(201, headers={"x-restli-id": "urn:li:share:9"})
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        await linkedin.create_poll_post(
            "tok", "urn:li:person:1", "Which tool (if any)?", ["A (new)", "B"], "ONE_DAY", "Which tool (if any)?"
        )
    body = _FakeClient.calls[0][2]
    assert body["commentary"] == r"Which tool \(if any\)?"
    # The poll question and options are plain text, never escaped.
    assert body["content"]["poll"]["question"] == "Which tool (if any)?"
    assert body["content"]["poll"]["options"][0] == {"text": "A (new)"}


async def test_recorded_post_with_expired_token_is_stamped_not_failed():
    leg = _leg(meta={"publish_progress": [
        {"step": "li_poll_post_abc", "ref": "urn:li:share:5", "done_at": "2026-11-30T10:00:00"}
    ]})
    mocks = _mocks()
    mocks["author"] = AsyncMock(side_effect=PlatformError("LinkedIn", 401, "expired"))
    result, repo = await _run(leg, mocks)
    assert result == "already_published"
    mocks["author"].assert_not_awaited()
    assert repo.failures == []


def test_duration_message_is_built_from_the_limits():
    from app.services.publishing import _LI_POLL_DURATION_UNSUPPORTED

    assert _LI_POLL_DURATION_UNSUPPORTED.startswith(
        "A LinkedIn poll must run for 1 day, 3 days, 1 week, or 2 weeks."
    )
    assert "--" not in _LI_POLL_DURATION_UNSUPPORTED


def test_fingerprint_separators_cannot_collide():
    from app.services.publishing import _linkedin_poll_fingerprint

    assert _linkedin_poll_fingerprint("a", "q", ["x" + chr(0x1E) + "y"], "ONE_DAY") != _linkedin_poll_fingerprint(
        "a", "q", ["x", "y"], "ONE_DAY"
    )


def _gen_fixture(platform):
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), brain_dump="ideas")
    client = SimpleNamespace(brand_voice_profile={}, voice_samples=None)
    job = SimpleNamespace(id=uuid.uuid4(), campaign_id=campaign.id, status="pending",
                          started_at=None, completed_at=None, error_details=None)
    return campaign, client, job, _leg({}, platform=platform)


@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_x_poll_redrafts_on_x_option_overrun(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    campaign, client, job, leg = _gen_fixture("x")
    mock_list.return_value = [leg]
    mock_update.return_value = 1
    mock_llm.generate_poll = AsyncMock(side_effect=[
        {"question": "Which?", "options": ["a" * 28, "b"], "duration_minutes": 360},
        {"question": "Which?", "options": ["short", "b"], "duration_minutes": 360},
    ])
    await run_format_generation(job.id, _gen_db(job, campaign, client))
    assert mock_llm.generate_poll.await_count == 2
    assert all(c.kwargs["platform"] == "x" for c in mock_llm.generate_poll.await_args_list)
    assert mock_update.await_args.kwargs["content"] == {
        "question": "Which?", "options": ["short", "b"], "duration_minutes": 360
    }


@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_failed_or_worse_redraft_keeps_first_draft(mock_llm, mock_list, mock_update):
    from app.services.generation import run_format_generation

    first = {"question": "Which?", "options": ["a" * 31, "b"], "duration_minutes": 1440}
    for second in (ValueError("garbage"), {"question": "Q" * 200, "options": ["a" * 31, "b" * 31], "duration_minutes": 1440}):
        campaign, client, job, leg = _gen_fixture("linkedin")
        mock_list.return_value = [leg]
        mock_update.reset_mock()
        mock_update.return_value = 1
        mock_llm.generate_poll = AsyncMock(side_effect=[dict(first), second])
        await run_format_generation(job.id, _gen_db(job, campaign, client))
        assert job.status == "complete"
        assert mock_update.await_args.kwargs["content"] == first


async def test_recorded_post_is_stamped_before_validation_even_after_an_edit():
    """FN-10: a live poll is never marked failed because its content became invalid since."""
    leg = _leg(
        content={"question": "", "options": ["only one"], "duration_minutes": 1},
        meta={"publish_progress": [
            {"step": "li_poll_post_abc", "ref": "urn:li:share:7", "done_at": "2026-11-30T10:00:00"}
        ]},
    )
    mocks = _mocks()
    result, repo = await _run(leg, mocks)
    assert result == "already_published"
    assert repo.failures == []
    mocks["create_poll_post"].assert_not_awaited()
    mocks["author"].assert_not_awaited()
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "urn:li:share:7"


@pytest.mark.parametrize("content", [{}, {"question": ["not", "text"]}], ids=["empty", "unreadable"])
async def test_undrafted_poll_fails_with_a_plain_reason(content):
    """FN-9: never "failed unexpectedly" for a poll that is not drafted."""
    leg = _leg(content=content)
    mocks = _mocks()
    result, repo = await _run(leg, mocks)
    assert result == "The LinkedIn Poll is not drafted yet. Draft it, then publish."
    mocks["create_poll_post"].assert_not_awaited()
