"""Engine guarantees for ``run_resumable_publish`` (engine hardening before Epic 29).

Run-level claim, attempt marker for non-idempotent post steps, reconcile hook,
and the definite-failure path. Mock-based like the other engine tests: the
repository writers are patched, so these prove the engine's decisions and call
order, not the Postgres semantics of the conditional UPDATE (see
``test_publish_claim_sql_*`` for the statement shape only).
"""
import json
import ssl
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from app.core.exceptions import PlatformError
from app.db.repositories.models import PostFormat
from app.integrations import meta
from app.services.publish_dispatch import (
    PublishAlreadyRunningError,
    PublishOutcomeUnknownError,
    PublishStepResult,
    PublishStoppedError,
    ReconcileResult,
    is_duplicate_refusal,
    is_outcome_unknown,
)

POLL_CONTENT = {"question": "Which?", "options": ["a", "b"], "duration_minutes": 60}


def _leg(meta=None):
    leg = MagicMock()
    leg.meta = meta if meta is not None else {}
    leg.status = "pending"
    leg.published_at = None
    return leg


def _calls(non_idempotent=True):
    return [{"name": "post", "kwargs": {"text": "hi"}, "non_idempotent": non_idempotent}]


class _Repo:
    """Patches every repository writer the engine calls and records the order."""

    def __init__(self, leg=None, claim=True):
        self.events: list = []
        self.leg = leg
        self.claim_results = claim if isinstance(claim, list) else None
        self.claim_default = claim if not isinstance(claim, list) else True

    async def acquire(self, _db, **kw):
        self.events.append(("claim", kw["token"]))
        if self.claim_results:
            return self.claim_results.pop(0)
        return self.claim_default

    async def release(self, _db, **kw):
        self.events.append(("release", kw["token"]))

    async def set_attempt(self, _db, **kw):
        self.events.append(("attempt", kw["step"]))

    async def clear_attempt(self, _db, **kw):
        self.events.append(("clear_attempt",))
        return 1

    async def progress(self, _db, **kw):
        self.events.append(("progress", [r["step"] for r in kw["progress"]]))

    async def upsert(self, _db, **kw):
        self.events.append(("upsert", kw["status"], kw.get("platform_post_id")))

    def patches(self, step, reconcile=None):
        return [
            patch("app.services.publishing.resolve_step", return_value=step),
            patch("app.services.publishing.resolve_reconcile", return_value=reconcile),
            patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=self.leg)),
            patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=self.upsert)),
            patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=self.progress)),
            patch("app.services.publishing.clear_publish_failure", AsyncMock()),
            patch("app.services.publishing.acquire_publish_claim", AsyncMock(side_effect=self.acquire)),
            patch("app.services.publishing.release_publish_claim", AsyncMock(side_effect=self.release)),
            patch("app.services.publishing.set_publish_attempt", AsyncMock(side_effect=self.set_attempt)),
            patch("app.services.publishing.clear_publish_attempt", AsyncMock(side_effect=self.clear_attempt)),
        ]

    def kinds(self):
        return [e[0] for e in self.events]


async def _run(repo, step, step_calls=None, reconcile=None):
    from contextlib import ExitStack

    from app.services import publishing

    with ExitStack() as stack:
        for p in repo.patches(step, reconcile):
            stack.enter_context(p)
        await publishing.run_resumable_publish(
            AsyncMock(),
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format=PostFormat.poll,
            content=POLL_CONTENT,
            step_calls=step_calls or _calls(),
        )


# --- Run-level claim -------------------------------------------------------


@pytest.mark.asyncio
async def test_second_run_without_the_claim_makes_no_platform_call():
    repo = _Repo(leg=_leg(), claim=False)
    step = AsyncMock(return_value=PublishStepResult(ref="1"))
    with pytest.raises(PublishAlreadyRunningError):
        await _run(repo, step)
    step.assert_not_awaited()
    assert "release" not in repo.kinds()  # never held, never released
    assert "upsert" not in repo.kinds()


@pytest.mark.asyncio
async def test_claim_is_released_even_when_a_step_fails():
    repo = _Repo(leg=_leg())
    step = AsyncMock(side_effect=PlatformError("X", 400, "bad"))
    with pytest.raises(PlatformError):
        await _run(repo, step)
    tokens = {e[1] for e in repo.events if e[0] in ("claim", "release")}
    assert len(tokens) == 1  # the same token claimed, renewed, and released
    assert repo.kinds()[-1] == "release"


@pytest.mark.asyncio
async def test_claim_is_renewed_before_every_step_and_a_lost_claim_stops_the_run():
    # Initial claim, renewal before s1, then the renewal before s2 fails.
    repo = _Repo(leg=_leg(), claim=[True, True, False])
    step = AsyncMock(return_value=PublishStepResult(ref="1"))
    calls = [{"name": "s1", "kwargs": {"text": "a"}}, {"name": "s2", "kwargs": {"text": "b"}}]
    with pytest.raises(PublishAlreadyRunningError):
        await _run(repo, step, calls)
    assert step.await_count == 1
    assert repo.kinds().count("claim") == 3


@pytest.mark.asyncio
async def test_publisher_returns_already_publishing_without_failing_the_leg():
    from app.services import publishing

    campaign = MagicMock(id=uuid.uuid4(), client_id=uuid.uuid4())
    leg = MagicMock(content=POLL_CONTENT)
    failure = AsyncMock()
    with (
        patch("app.services.publishing._reject_if_invalid", AsyncMock(return_value=None)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock(side_effect=PublishAlreadyRunningError())),
        patch("app.services.publishing.set_publish_failure", failure),
    ):
        result = await publishing._publish_x_poll(AsyncMock(), campaign, {"access_token": "t"}, leg)
    assert result == "already_publishing"
    failure.assert_not_awaited()


def test_already_publishing_is_neutral_and_flags_in_flight():
    from app.services.publishing import derive_campaign_status, has_publish_in_flight

    assert derive_campaign_status({"x": "already_publishing", "linkedin": "success"}).value == "published"
    assert has_publish_in_flight({"x": "already_publishing"})
    assert not has_publish_in_flight({"x": "success"})
    assert derive_campaign_status({"x": "outcome_unknown"}).value == "failed"


# --- Attempt marker ----------------------------------------------------------


@pytest.mark.asyncio
async def test_marker_is_written_before_the_post_call_and_cleared_after():
    repo = _Repo(leg=_leg())

    async def _step(**_kw):
        repo.events.append(("step",))
        return PublishStepResult(ref="tweet-1")

    await _run(repo, AsyncMock(side_effect=_step))
    kinds = repo.kinds()
    assert kinds.index("attempt") < kinds.index("step") < kinds.index("progress") < kinds.index("clear_attempt")
    assert ("upsert", "published", "tweet-1") in repo.events


@pytest.mark.asyncio
async def test_idempotent_step_gets_no_marker():
    repo = _Repo(leg=_leg())
    await _run(repo, AsyncMock(return_value=PublishStepResult(ref="1")), _calls(non_idempotent=False))
    assert "attempt" not in repo.kinds()


@pytest.mark.asyncio
async def test_definite_4xx_clears_the_marker_so_a_normal_retry_is_allowed():
    repo = _Repo(leg=_leg())
    with pytest.raises(PlatformError):
        await _run(repo, AsyncMock(side_effect=PlatformError("X", 403, "duplicate content")))
    kinds = repo.kinds()
    assert kinds.index("attempt") < kinds.index("clear_attempt")


@pytest.mark.parametrize("before, unknown", [({"step": "post"}, True), ({"step": "other"}, False), (None, False)])
async def test_a_duplicate_after_an_unknown_result_stays_unknown(before, unknown):
    """The customer chose "Post again anyway", and X says that it has the post."""
    repo = _Repo(leg=_leg({"publish_sent_before": before} if before else {}))
    refused = AsyncMock(side_effect=PlatformError("X", 403, "Tweet with duplicate content"))
    with pytest.raises(PublishOutcomeUnknownError if unknown else PlatformError) as info:
        await _run(repo, refused)
    assert ("clear_attempt" in repo.kinds()) is not unknown
    if unknown:
        assert "already has this post" in info.value.message and "Retry" not in info.value.message
        assert "It is live" in info.value.message and "Post again anyway" in info.value.message


@pytest.mark.parametrize("stored", [None, RuntimeError("no database")])
async def test_the_result_is_unknown_also_when_that_cannot_be_stored(stored):
    from app.services import publishing

    halt = PublishOutcomeUnknownError("x", "post")
    with patch("app.services.publishing.set_publish_failure", AsyncMock(side_effect=stored)):
        assert await publishing._publish_halted(
            AsyncMock(), MagicMock(), platform="x", fmt="poll", halt=halt
        ) == "outcome_unknown"


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ReadTimeout("timed out"),
        httpx.RemoteProtocolError("connection reset"),
        PlatformError("X", 503, "unavailable"),
        PlatformError("X", 201, "created but response missing data.id"),
    ],
)
@pytest.mark.asyncio
async def test_lost_response_keeps_the_marker_and_reports_unknown(exc):
    repo = _Repo(leg=_leg())
    with pytest.raises(PublishOutcomeUnknownError) as info:
        await _run(repo, AsyncMock(side_effect=exc))
    assert "clear_attempt" not in repo.kinds()
    assert "may already be live" in info.value.message
    assert not any(e[0] == "upsert" and e[1] == "published" for e in repo.events)


@pytest.mark.asyncio
async def test_later_run_with_open_marker_never_re_executes_the_post():
    repo = _Repo(leg=_leg({"publish_attempt": {"step": "post", "started_at": "x"}}))
    step = AsyncMock(return_value=PublishStepResult(ref="dup"))
    with pytest.raises(PublishOutcomeUnknownError):
        await _run(repo, step)
    step.assert_not_awaited()


@pytest.mark.asyncio
async def test_cleared_marker_after_confirmation_posts_again():
    # The retry route cleared the marker ("post again anyway"): a normal run.
    repo = _Repo(leg=_leg({}))
    step = AsyncMock(return_value=PublishStepResult(ref="2"))
    await _run(repo, step)
    step.assert_awaited_once()


@pytest.mark.asyncio
async def test_reconcile_found_stamps_published_without_posting():
    repo = _Repo(leg=_leg({"publish_attempt": {"step": "post", "started_at": "x"}}))
    step = AsyncMock()
    reconcile = AsyncMock(return_value=ReconcileResult.found("live-9"))
    await _run(repo, step, reconcile=reconcile)
    step.assert_not_awaited()
    reconcile.assert_awaited_once_with(text="hi")
    assert ("progress", ["post"]) in repo.events
    assert ("upsert", "published", "live-9") in repo.events


@pytest.mark.asyncio
async def test_reconcile_not_created_lets_the_step_run_again():
    repo = _Repo(leg=_leg({"publish_attempt": {"step": "post", "started_at": "x"}}))
    step = AsyncMock(return_value=PublishStepResult(ref="3"))
    await _run(repo, step, reconcile=AsyncMock(return_value=ReconcileResult.not_created()))
    step.assert_awaited_once()
    assert ("upsert", "published", "3") in repo.events


@pytest.mark.asyncio
async def test_reconcile_after_a_timeout_in_the_same_run_records_the_found_post():
    repo = _Repo(leg=_leg())
    step = AsyncMock(side_effect=httpx.ReadTimeout("t"))
    await _run(repo, step, reconcile=AsyncMock(return_value=ReconcileResult.found("live-1")))
    assert ("upsert", "published", "live-1") in repo.events


@pytest.mark.asyncio
async def test_reconcile_that_raises_counts_as_cannot_tell():
    repo = _Repo(leg=_leg({"publish_attempt": {"step": "post", "started_at": "x"}}))
    with pytest.raises(PublishOutcomeUnknownError):
        await _run(repo, AsyncMock(), reconcile=AsyncMock(side_effect=RuntimeError("down")))


@pytest.mark.asyncio
async def test_marker_for_a_recorded_step_is_just_cleaned_up():
    leg = _leg({
        "publish_progress": [{"step": "post", "ref": "1", "done_at": "2026-11-30T00:00:00"}],
        "publish_attempt": {"step": "post", "started_at": "x"},
    })
    repo = _Repo(leg=leg)
    step = AsyncMock()
    await _run(repo, step)
    step.assert_not_awaited()
    assert "clear_attempt" in repo.kinds()
    assert ("upsert", "published", "1") in repo.events


@pytest.mark.asyncio
async def test_marker_from_an_earlier_plan_blocks_the_new_plan():
    repo = _Repo(leg=_leg({"publish_attempt": {"step": "post_old_fingerprint", "started_at": "x"}}))
    step = AsyncMock()
    with pytest.raises(PublishOutcomeUnknownError):
        await _run(repo, step)
    step.assert_not_awaited()


_TWO_STEPS = [
    {"name": "container", "kwargs": {}},
    {"name": "post", "kwargs": {}, "refs_from": {"creation_id": "container"}, "non_idempotent": True},
]


@pytest.mark.asyncio
async def test_an_open_marker_without_its_container_never_makes_a_new_one():
    """A new container would read as "never posted", while the first one may be live."""
    repo = _Repo(leg=_leg({"publish_attempt": {"step": "post"}, "publish_progress": []}))
    step, reconcile = AsyncMock(return_value=PublishStepResult(ref="new")), AsyncMock()
    with pytest.raises(PublishOutcomeUnknownError):
        await _run(repo, step, _TWO_STEPS, reconcile)
    step.assert_not_awaited()
    reconcile.assert_not_awaited()
    assert "clear_attempt" not in repo.kinds() and "progress" not in repo.kinds()


@pytest.mark.asyncio
async def test_an_open_marker_is_settled_with_the_recorded_container():
    record = {"step": "container", "ref": "first", "done_at": "2020-01-01T00:00:00"}
    repo = _Repo(leg=_leg({"publish_attempt": {"step": "post"}, "publish_progress": [record]}))
    step = AsyncMock(return_value=PublishStepResult(ref="live"))
    reconcile = AsyncMock(return_value=ReconcileResult.not_created())
    await _run(repo, step, _TWO_STEPS, reconcile)
    reconcile.assert_awaited_once_with(creation_id="first")
    step.assert_awaited_once_with(creation_id="first")


@pytest.mark.parametrize("meta, kept", [
    ({}, False), ({"publish_attempt": None}, False), ({"publish_attempt": {"step": "post"}}, True),
])
def test_records_are_dropped_by_age_only_while_no_result_is_unknown(meta, kept):
    from app.services import publishing

    records = [{"step": "ig_story_container_a", "ref": "c", "done_at": "2020-01-01T00:00:00"}]
    meta = {**meta, "publish_progress": records}
    found = publishing._records_to_resume(
        meta, {"ig_story_container_a"}, publishing.prune_instagram_story_progress
    )
    assert found == (records if kept else [])


def test_outcome_classification():
    assert is_outcome_unknown(httpx.ReadTimeout("t"))
    assert is_outcome_unknown(httpx.WriteError("w"))
    assert is_outcome_unknown(PlatformError("X", 500, "e"))
    assert is_outcome_unknown(PlatformError("X", 408, "e"))
    assert is_outcome_unknown(json.JSONDecodeError("bad", "doc", 0))
    assert not is_outcome_unknown(httpx.ConnectError("refused"))
    assert not is_outcome_unknown(httpx.ConnectTimeout("t"))
    assert not is_outcome_unknown(PlatformError("X", 400, "e"))
    assert not is_outcome_unknown(PlatformError("X", 429, "rate"))
    # Once the request is on its way, everything else is unknown.
    for error in (ssl.SSLError("eof"), httpx.TooManyRedirects("loop"), httpx.InvalidURL("odd"), KeyError("id"),
                  ConnectionResetError(), PlatformError("X", 302, "moved"), PlatformError("X", 201, "no id")):
        assert is_outcome_unknown(error), error
    # PersonPress stopped by itself, or its database did not answer.
    for error in (OperationalError("select 1", {}, Exception()), PublishStoppedError("No."), PlatformError("X", 0, "e")):
        assert not is_outcome_unknown(error), error


@pytest.mark.parametrize("answer, unknown", [
    ({"code": 1}, True), ({"code": 2}, True), ({"code": -1}, True), ({"code": 100, "is_transient": True}, True),
    ({"code": 100, "is_transient": False}, False), ({"code": 190}, False), ({"code": 506}, False),
    # Meta marks its rate limits as temporary. Nothing was posted.
    ({"code": 4, "is_transient": True}, False), ({"code": 32, "is_transient": True}, False),
])
@pytest.mark.parametrize("error_of", [
    lambda r: meta._graph_error("threads", r), meta._instagram_video_error, meta._facebook_page_error,
    meta._facebook_reel_error, meta._threads_error,
])
def test_graph_says_when_a_refusal_is_not_clear(error_of, answer, unknown):
    response = httpx.Response(400, json={"error": {"message": "An unknown error", **answer}})
    assert is_outcome_unknown(error_of(response)) is unknown


def test_a_known_video_refusal_keeps_what_graph_said():
    response = httpx.Response(400, json={"error": {"code": 1, "error_subcode": 2207020, "message": "no"}})
    assert is_outcome_unknown(meta._instagram_video_error(response))


@pytest.mark.parametrize("error, duplicate", [
    (PlatformError("X", 403, "You are not allowed to create a Tweet with duplicate content."), True),
    (PlatformError("LinkedIn", 422, "Content is a duplicate of urn:li:share:7"), True),
    (PlatformError("LinkedIn", 409, "Duplicate post is detected"), True),
    (meta._facebook_page_error(httpx.Response(400, json={"error": {"code": 506, "message": "Same status"}})), True),
    # Threads shows a generic line for a text with an address in it.
    (meta._threads_error(httpx.Response(400, json={"error": {"code": 9, "message": "Duplicate of https://t"}})), True),
    (PlatformError("X", 403, "Not permitted"), False),
    (PlatformError("X", 500, "duplicate key"), False),
    (RuntimeError("duplicate"), False),
])
def test_a_duplicate_refusal(error, duplicate):
    assert is_duplicate_refusal(error) is duplicate


# --- Unknown outcome through a publisher -------------------------------------


@pytest.mark.asyncio
async def test_publisher_marks_unknown_outcome_with_the_plain_message():
    from app.services import publishing
    from app.services.publish_dispatch import publish_outcome_unknown_message

    campaign = MagicMock(id=uuid.uuid4(), client_id=uuid.uuid4())
    leg = MagicMock(content=POLL_CONTENT)
    failure = AsyncMock()
    with (
        patch("app.services.publishing._reject_if_invalid", AsyncMock(return_value=None)),
        patch(
            "app.services.publishing.run_resumable_publish",
            AsyncMock(side_effect=PublishOutcomeUnknownError("x", "x_poll")),
        ),
        patch("app.services.publishing.set_publish_failure", failure),
    ):
        result = await publishing._publish_x_poll(AsyncMock(), campaign, {"access_token": "t"}, leg)
    assert result == "outcome_unknown"
    assert failure.await_args.kwargs["reason"] == publish_outcome_unknown_message("x")
    assert "—" not in publish_outcome_unknown_message("x")
    assert "--" not in publish_outcome_unknown_message("x")


def test_every_existing_publisher_flags_its_post_step():
    from app.services import publishing

    plans = {
        "ig_carousel": publishing.build_instagram_carousel_step_calls(
            access_token="t", instagram_user_id="u", images=[("m1", "https://a/1.jpg", None), ("m2", "https://a/2.jpg", None)], caption="c",
        ),
        "ig_story": publishing.build_instagram_story_step_calls(
            access_token="t", instagram_user_id="u", image=("m1", "https://a/1.jpg", None),
        ),
        "fb_story": publishing.build_facebook_story_step_calls(
            access_token="t", page_id="p", image=("m1", "https://a/1.jpg", None),
        ),
        "x_multi": publishing.build_x_multi_image_step_calls(
            access_token="t", account="h", images=[("m1", "https://a/1.jpg", None)], caption="c",
        ),
        "li_multi": publishing.build_linkedin_multi_image_step_calls(
            access_token="t", author="urn:li:person:1", person_id="1", org_id=None,
            images=[("m1", "https://a/1.jpg", None), ("m2", "https://a/2.jpg", None)], caption="c",
        ),
        "li_poll": publishing.build_linkedin_poll_step_calls(
            access_token="t", author="urn:li:person:1", question="q", options=["a", "b"], duration="ONE_DAY",
        ),
        "li_doc": publishing.build_linkedin_document_step_calls(
            access_token="t", author="urn:li:person:1", storage_path="p", pdf_url=None, sha256="s", title="T", commentary="c",
        ),
    }
    for name, plan in plans.items():
        flagged = [call for call in plan if call.get("non_idempotent")]
        assert flagged == [plan[-1]], name  # exactly the final post step


@pytest.mark.asyncio
async def test_x_poll_and_thread_steps_are_flagged():
    from app.services import publishing

    captured = {}

    async def _capture(_db, **kw):
        captured.setdefault("plans", []).append(kw["step_calls"])

    campaign = MagicMock(id=uuid.uuid4(), client_id=uuid.uuid4())
    with (
        patch("app.services.publishing._reject_if_invalid", AsyncMock(return_value=None)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock(side_effect=_capture)),
    ):
        await publishing._publish_x_poll(AsyncMock(), campaign, {"access_token": "t"}, MagicMock(content=POLL_CONTENT))
        await publishing._publish_x_thread(
            AsyncMock(), campaign, {"access_token": "t"},
            MagicMock(content={"posts": [{"text": "1"}, {"text": "2"}]}),
        )
    poll_plan, thread_plan = captured["plans"]
    assert all(call["non_idempotent"] for call in poll_plan)
    assert all(call["non_idempotent"] for call in thread_plan)


# --- Instagram reconcile -----------------------------------------------------


@pytest.mark.asyncio
async def test_instagram_reconcile_reads_the_container_status():
    from app.services.publish_dispatch import resolve_reconcile

    reconcile = resolve_reconcile("instagram", PostFormat.carousel)
    assert reconcile is resolve_reconcile("instagram", PostFormat.story)
    with patch(
        "app.services.publish_dispatch.meta_integration.get_instagram_container_status",
        AsyncMock(return_value="FINISHED"),
    ):
        result = await reconcile(action="publish", access_token="t", instagram_user_id="u", creation_id="c1")
    assert result == ReconcileResult.not_created()
    with patch(
        "app.services.publish_dispatch.meta_integration.get_instagram_container_status",
        AsyncMock(return_value="PUBLISHED"),
    ):
        # Live but the status read carries no media id: cannot tell which post.
        assert await reconcile(action="publish", access_token="t", creation_id="c1") is None
    with patch(
        "app.services.publish_dispatch.meta_integration.get_instagram_container_status",
        AsyncMock(side_effect=PlatformError("instagram", 500, "e")),
    ):
        assert await reconcile(action="publish", access_token="t", creation_id="c1") is None
    for platform, fmt in [("x", PostFormat.poll), ("linkedin", PostFormat.document)]:
        assert resolve_reconcile(platform, fmt) is None
    # Story 29.7: the Facebook Story reconciles its video finish only; the
    # 28.7 photo publish still cannot be reconciled.
    fb_story = resolve_reconcile("facebook_page", PostFormat.story)
    assert await fb_story(action="publish", access_token="t", photo_id="p1") is None


# --- Repository statements ----------------------------------------------------


@pytest.mark.asyncio
async def test_publish_claim_sql_is_one_conditional_update():
    from app.db.repositories import campaign_posts

    db = AsyncMock()
    db.execute.return_value = MagicMock(rowcount=0)
    held = await campaign_posts.acquire_publish_claim(
        db, campaign_id=uuid.uuid4(), platform="x", post_format="poll", token="tok", ttl_seconds=900,
    )
    assert held is False
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert sql.startswith("UPDATE campaign_posts")
    assert "publish_claim" in sql and "expires_at" in sql and "publish_claim,token" in sql
    db.commit.assert_awaited_once()

    db.execute.return_value = MagicMock(rowcount=1)
    assert await campaign_posts.acquire_publish_claim(
        db, campaign_id=uuid.uuid4(), platform="x", post_format="poll", token="tok", ttl_seconds=900,
    )


@pytest.mark.asyncio
async def test_release_only_drops_our_own_claim():
    from app.db.repositories import campaign_posts

    db = AsyncMock()
    await campaign_posts.release_publish_claim(
        db, campaign_id=uuid.uuid4(), platform="x", post_format="poll", token="mine",
    )
    sql = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "publish_claim,token" in sql


# --- Retry worker ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_retry_worker_leaves_campaign_status_to_the_running_publish():
    from app.workers import publish_retry

    job = MagicMock(error_details=json.dumps({"x": "retrying"}))
    session = AsyncMock()

    class _Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *a):
            return False

    finalize = AsyncMock()
    update_job = AsyncMock()
    with (
        patch.object(publish_retry, "get_session_context", lambda: _Ctx()),
        patch.object(publish_retry, "get_job", AsyncMock(return_value=job)),
        patch.object(publish_retry, "update_job", update_job),
        patch.object(publish_retry, "finalize_publish_results", finalize),
        patch.object(publish_retry, "get_campaign", AsyncMock(return_value=None)),
        patch.object(
            publish_retry, "dispatch_publish_for_platform", AsyncMock(return_value={"x": "already_publishing"})
        ),
    ):
        await publish_retry.run_publish_retry(uuid.uuid4(), uuid.uuid4(), "x")
    finalize.assert_not_awaited()
    assert json.loads(update_job.await_args.kwargs["error_details"]) == {"x": "already_publishing"}
