"""Story 31.11: clipping usage limits by plan."""
from __future__ import annotations

import asyncio
import importlib
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.core.constants import CHOOSE_PLAN_PATH, CLIPPING_PLAN_LIMITS, PLAN_LIMITS
from app.services import subscription_service as subs
from app.services.clipping import usage_limits as ul
from app.services.clipping_limits import (
    DEFAULT_CLIPPING_LIMITS,
    TRANSCRIPTION_STALE_MINUTES,
    clipping_limits_for_tier,
    get_clipping_limits,
)
from app.services.transcription import usage
from app.services.transcription.usage import TranscriptionAllowance, month_start, next_month_start

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def _sub(status="active", tier="growth", end=None):
    return SimpleNamespace(status=status, plan_tier=tier, billing_cycle_end=end)


def _sql(stmt) -> str:
    from sqlalchemy.dialects import postgresql

    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


# ── Config ────────────────────────────────────────────────────────────────────


def test_every_paid_tier_and_trial_lapsed_unverified_have_clipping_limits():
    assert set(PLAN_LIMITS) <= set(CLIPPING_PLAN_LIMITS)
    for key in ("trial", "lapsed", "unverified"):
        assert key in CLIPPING_PLAN_LIMITS
    for key, plan in CLIPPING_PLAN_LIMITS.items():
        assert {"transcription_minutes", "max_recording_minutes", "suggestion_runs"} <= set(plan)
        # Reserved cloud allowances exist as data and are not available yet.
        assert plan["cloud_export_minutes"] is None and plan["cloud_mode_minutes"] is None
        assert plan["cloud_mode_max_recording_minutes"] is None


def test_config_matches_the_shared_fixture_the_frontend_lists():
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "shared" / "fixtures" / "plans" / "clipping_allowances.json"
    fixture = {k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    assert set(fixture) == {"trial", "starter", "growth", "agency"}
    for tier, row in fixture.items():
        plan = CLIPPING_PLAN_LIMITS[tier]
        assert {k: plan[k] for k in row} == row, tier


def test_allowances_scale_with_price_and_never_lose_money():
    price = {"starter": 29, "growth": 49, "agency": 149}
    worst_run_usd = 0.58  # 6 windows of 12k input and up to 4k output tokens
    for tier, usd in price.items():
        cost = CLIPPING_PLAN_LIMITS[tier]["transcription_minutes"] * 0.006
        assert cost < usd * 0.15, tier
        worst = cost + CLIPPING_PLAN_LIMITS[tier]["suggestion_runs"] * worst_run_usd
        assert worst < usd * 0.5, tier
    order = ["trial", "starter", "growth", "agency"]
    minutes = [CLIPPING_PLAN_LIMITS[t]["transcription_minutes"] for t in order]
    assert minutes == sorted(minutes) and minutes[0] > 0  # a trial gets a taste


def test_limits_for_tier_converts_and_fails_closed_for_unknown_keys():
    growth = clipping_limits_for_tier("growth")
    assert growth.plan_key == "growth"
    assert growth.monthly_transcription_seconds == 600 * 60
    assert growth.max_recording_seconds == 3 * 3600
    assert growth.monthly_suggestion_runs == 20
    assert growth.max_audio_part_bytes == DEFAULT_CLIPPING_LIMITS.max_audio_part_bytes
    assert growth.monthly_cloud_export_seconds is None
    trial = clipping_limits_for_tier("trial")
    assert trial.max_recording_seconds == 3600 and trial.monthly_transcription_seconds == 3600
    with patch.dict(CLIPPING_PLAN_LIMITS, {"open": {**CLIPPING_PLAN_LIMITS["agency"], "max_recording_minutes": None}}):
        assert clipping_limits_for_tier("open").max_recording_seconds == DEFAULT_CLIPPING_LIMITS.max_recording_seconds
    nope = clipping_limits_for_tier("platinum")
    assert nope.plan_key == "unverified" and nope.monthly_transcription_seconds == 0 and nope.monthly_suggestion_runs == 0
    # Never above the technical cap of the audio pipeline.
    assert clipping_limits_for_tier("agency").max_recording_seconds <= DEFAULT_CLIPPING_LIMITS.max_recording_seconds


# ── Tier resolution ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "sub, expected",
    [
        (None, "starter"),
        (_sub("active", "starter"), "starter"),
        (_sub("active", "growth"), "growth"),
        (_sub("active", "agency"), "agency"),
        (_sub("active", "Agency"), "agency"),
        (_sub("active", "enterprise"), "starter"),
        (_sub("active", None), "starter"),
        (_sub("trialing", "growth", datetime(2026, 12, 20)), "trial"),
        (_sub("trialing", "growth", datetime(2026, 12, 10)), "lapsed"),
        (_sub("trialing", "growth", None), "lapsed"),  # fail closed: a trial must end
        (_sub("trial_expired", "growth"), "lapsed"),
        (_sub("canceled", "agency"), "lapsed"),
        (_sub("expired", "agency"), "lapsed"),
        (_sub("unpaid", "agency"), "lapsed"),
        (_sub("incomplete_expired", "agency"), "lapsed"),
        (_sub("incomplete", "agency"), "lapsed"),
        (_sub("paused", "growth"), "lapsed"),
        (_sub("past_due", "agency"), "lapsed"),  # batch 12: blocked like unpaid
    ],
)
def test_resolve_clipping_tier(sub, expected):
    assert subs.resolve_clipping_tier(sub, now=NOW) == expected


class _Nested:
    def __init__(self, fail=False):
        self.fail = fail

    async def __aenter__(self):
        if self.fail:
            raise RuntimeError("db down")
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_get_clipping_tier_reads_the_subscription_in_a_savepoint():
    db = MagicMock()
    db.begin_nested = MagicMock(return_value=_Nested())
    with patch.object(subs, "_load_subscription", AsyncMock(return_value=_sub("active", "agency"))):
        assert await subs.get_clipping_tier(db, uuid.uuid4()) == "agency"
    db.begin_nested.assert_called_once()


@pytest.mark.asyncio
async def test_plan_lookup_failure_fails_closed_with_a_plain_message():
    db = MagicMock()
    db.begin_nested = MagicMock(return_value=_Nested(fail=True))
    assert await subs.get_clipping_tier(db, uuid.uuid4()) == "unverified"
    db.begin_nested = MagicMock(return_value=_Nested())
    with patch.object(subs, "_load_subscription", AsyncMock(side_effect=RuntimeError("boom"))):
        limits = await get_clipping_limits(db, uuid.uuid4())
    assert limits.plan_key == "unverified" and limits.monthly_transcription_seconds == 0
    allowance = TranscriptionAllowance(False, 0.0, 0, 600.0)
    message = ul.transcription_limit_message(limits, allowance)
    assert "could not check your plan" in message and "Try again" in message
    assert "could not check your plan" in ul.suggestion_limit_message(limits, 0)


# ── Allowance, reservation, release ───────────────────────────────────────────


def _patched_usage(tier="starter", used=0.0, reserved=0.0):
    return (
        patch.object(usage, "get_clipping_limits", AsyncMock(return_value=clipping_limits_for_tier(tier))),
        patch.object(usage, "transcribed_seconds_this_month", AsyncMock(return_value=used)),
        patch.object(usage, "reserved_seconds_in_flight", AsyncMock(return_value=reserved)),
    )


@pytest.mark.asyncio
async def test_allowance_counts_reserved_seconds_of_running_transcriptions():
    a, b, c = _patched_usage("starter", used=10_000.0, reserved=6_000.0)  # limit 18,000
    with a, b, c:
        refused = await usage.check_transcription_allowance(AsyncMock(), uuid.uuid4(), 2_500.0)
        fits = await usage.check_transcription_allowance(AsyncMock(), uuid.uuid4(), 2_000.0)
    assert not refused.allowed and refused.reserved_seconds == 6_000.0 and refused.remaining_seconds == 2_000.0
    assert fits.allowed


@pytest.mark.asyncio
async def test_reservation_query_counts_only_active_recent_transcription_jobs():
    result = MagicMock()
    result.scalars.return_value.all.return_value = [
        {"reserved_seconds": 1200.5},
        {"reserved_seconds": "300"},
        {"reserved_seconds": "bad"},
        {},
        None,
        {"reserved_seconds": -5},
    ]
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    uid = uuid.uuid4()
    total = await usage.reserved_seconds_in_flight(db, uid, now=NOW)
    assert total == pytest.approx(1500.5)
    sql = _sql(db.execute.await_args.args[0])
    assert "'recording_transcription'" in sql
    assert "'pending'" in sql and "'in_progress'" in sql
    # A failed or completed job no longer holds anything (released); a run
    # whose worker died stops holding after the stale window, before the sweep.
    assert "'failed'" not in sql and "'completed'" not in sql
    cutoff = (NOW - timedelta(minutes=TRANSCRIPTION_STALE_MINUTES)).replace(tzinfo=None)
    assert cutoff.isoformat(sep=" ") in sql
    assert str(uid).replace("-", "") in sql.replace("-", "")


@pytest.mark.asyncio
async def test_reservation_cutoff_converts_a_non_utc_now_and_outlasts_a_healthy_run():
    from app.services.clipping_limits import TRANSCRIPTION_JOB_TIMEOUT_SECONDS, TRANSCRIPTION_LOST_PENDING_MINUTES

    # A healthy run (pending at most 5 minutes, then at most 45) ends inside the window.
    assert TRANSCRIPTION_JOB_TIMEOUT_SECONDS / 60 + TRANSCRIPTION_LOST_PENDING_MINUTES < TRANSCRIPTION_STALE_MINUTES
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    paris = timezone(timedelta(hours=1))
    await usage.reserved_seconds_in_flight(db, uuid.uuid4(), now=NOW.astimezone(paris))
    cutoff = (NOW - timedelta(minutes=TRANSCRIPTION_STALE_MINUTES)).replace(tzinfo=None)
    assert cutoff.isoformat(sep=" ") in _sql(db.execute.await_args.args[0])


@pytest.mark.asyncio
async def test_a_refusal_names_the_plan_the_check_used_without_a_second_lookup():
    from app.services.transcription import job as job_mod
    from tests.services.test_transcription_job import FakeProvider, FakeSession, _recording

    rec = _recording(status="audio_ready")
    limits = clipping_limits_for_tier("starter")
    second = AsyncMock(return_value=clipping_limits_for_tier("agency"))
    allowance = TranscriptionAllowance(False, 18_000.0, 18_000, 600.0, limits=limits)
    with (
        patch.object(job_mod, "lock_user_allowance", AsyncMock()),
        patch.object(job_mod, "check_transcription_allowance", AsyncMock(return_value=allowance)),
        patch.object(job_mod, "get_clipping_limits", second),
    ):
        with pytest.raises(job_mod.TranscriptionStartError) as exc:
            await job_mod.start_transcription(FakeSession(rec), rec, rec.user_id, provider=FakeProvider())
    assert "Starter plan" in exc.value.message and exc.value.detail["plan"] == "starter"
    second.assert_not_awaited()


@pytest.mark.asyncio
async def test_two_starts_with_one_slot_only_one_passes():
    """The per-user lock serialises check-then-reserve; the second start sees the first job."""
    from app.services.transcription import job as job_mod
    from tests.services.test_transcription_job import FakeProvider, FakeSession, _recording

    lock = asyncio.Lock()
    jobs: list = []

    async def take_lock(db, user_id):
        await lock.acquire()

    async def reserved(db, user_id, now=None):
        return sum(j.result["reserved_seconds"] for j in jobs if j.status in ("pending", "in_progress"))

    rec_a = _recording(status="audio_ready")
    rec_b = _recording(status="audio_ready", user_id=rec_a.user_id)
    need = rec_a.duration_seconds
    limits = clipping_limits_for_tier("trial")
    limits = type(limits)(**{**limits.__dict__, "monthly_transcription_seconds": int(need * 1.5)})

    async def start(rec):
        try:
            job, _ = await job_mod.start_transcription(FakeSession(rec), rec, rec.user_id, provider=FakeProvider())
            jobs.append(job)
            await asyncio.sleep(0)  # the commit
            return "started"
        except job_mod.TranscriptionStartError as exc:
            return exc
        finally:
            lock.release()  # the transaction ends

    with (
        patch.object(job_mod, "lock_user_allowance", take_lock),
        patch.object(job_mod, "get_clipping_limits", AsyncMock(return_value=limits)),
        patch.object(usage, "get_clipping_limits", AsyncMock(return_value=limits)),
        patch.object(usage, "transcribed_seconds_this_month", AsyncMock(return_value=0.0)),
        patch.object(usage, "reserved_seconds_in_flight", reserved),
    ):
        outcomes = await asyncio.gather(start(rec_a), start(rec_b))
    assert outcomes.count("started") == 1
    refused = next(o for o in outcomes if o != "started")
    assert refused.code == "TRANSCRIPTION_LIMIT"
    assert refused.detail["upgrade_url"] == CHOOSE_PLAN_PATH
    assert jobs[0].result["reserved_seconds"] == pytest.approx(need)

    # The first run fails: its reservation is released and nothing is charged.
    job_mod._fail_job(jobs[0], "provider_unavailable")
    assert await reserved(None, rec_a.user_id) == 0
    with (
        patch.object(job_mod, "lock_user_allowance", take_lock),
        patch.object(usage, "get_clipping_limits", AsyncMock(return_value=limits)),
        patch.object(usage, "transcribed_seconds_this_month", AsyncMock(return_value=0.0)),
        patch.object(usage, "reserved_seconds_in_flight", reserved),
    ):
        assert await start(rec_b) == "started"


@pytest.mark.asyncio
async def test_sweep_reaps_a_dead_run_which_releases_its_reservation():
    from app.services.transcription import job as job_mod
    from tests.services.test_transcription_job import FakeSession, _job, _recording
    from app.db.repositories.models import utcnow

    rec = _recording(status="transcribing", updated_at=utcnow() - timedelta(minutes=TRANSCRIPTION_STALE_MINUTES + 1))
    dead = _job(rec, status="in_progress")
    dead.result = {**(dead.result or {}), "reserved_seconds": 900.0}
    db = FakeSession(rec, [dead])
    assert await job_mod.reap_if_stale(db, rec)
    assert dead.status == "failed" and rec.status == "transcription_failed"


# ── Month boundary and plan change ────────────────────────────────────────────


def test_month_rolls_over_at_the_utc_boundary():
    last = datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    first = datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    assert month_start(last) == date(2026, 12, 1) and next_month_start(last) == date(2027, 1, 1)
    assert month_start(first) == date(2027, 1, 1) and next_month_start(first) == date(2027, 2, 1)
    assert next_month_start(datetime(2026, 1, 31, tzinfo=timezone.utc)) == date(2026, 2, 1)


@pytest.mark.asyncio
async def test_month_query_uses_the_utc_month_of_now():
    db = AsyncMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar=MagicMock(return_value=0)))
    await usage.transcribed_seconds_this_month(db, uuid.uuid4(), now=datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert "'2027-01-01'" in _sql(db.execute.await_args.args[0])


@pytest.mark.asyncio
async def test_plan_change_mid_month_applies_at_once_against_recorded_usage():
    uid = uuid.uuid4()
    used = 400 * 60.0  # 400 minutes already this month
    for tier, allowed in (("growth", True), ("starter", False), ("agency", True)):
        a, b, c = _patched_usage(tier, used=used)
        with a, b, c:
            result = await usage.check_transcription_allowance(AsyncMock(), uid, 30 * 60.0)
        assert result.allowed is allowed, tier


# ── Messages ──────────────────────────────────────────────────────────────────


def _clean(text: str) -> None:
    assert "—" not in text and "--" not in text and "!" not in text
    assert all(ord(ch) < 0x2000 for ch in text)


def test_transcription_refusal_says_limit_usage_reset_and_upgrade():
    limits = clipping_limits_for_tier("starter")
    allowance = TranscriptionAllowance(False, 17_000.0, 18_000, 2_700.0, reserved_seconds=600.0)
    message = ul.transcription_limit_message(limits, allowance, now=NOW)
    _clean(message)
    assert "45 minutes" in message  # needed
    assert "Starter plan" in message and "5 hours" in message
    assert "including 10 minutes for transcriptions still running" in message
    assert "1 January 2027" in message and "Choose a plan" in message
    detail = ul.transcription_limit_detail(limits, allowance, now=NOW)
    assert detail["resets_on"] == "2027-01-01" and detail["upgrade_url"] == CHOOSE_PLAN_PATH
    assert detail["remaining_seconds"] == 400.0


def test_suggestion_and_lapsed_and_duration_messages():
    message = ul.suggestion_limit_message(clipping_limits_for_tier("growth"), 20, now=NOW)
    _clean(message)
    assert "20 of the 20" in message and "Growth plan" in message and "1 January 2027" in message
    lapsed = ul.transcription_limit_message(clipping_limits_for_tier("lapsed"), TranscriptionAllowance(False, 0, 0, 60))
    _clean(lapsed)
    assert "not active" in lapsed and "Choose a plan" in lapsed
    # No reset date for a lapsed or unread plan: waiting would not help.
    for key in ("lapsed", "unverified"):
        limits = clipping_limits_for_tier(key)
        assert ul.transcription_limit_detail(limits, TranscriptionAllowance(False, 0, 0, 60))["resets_on"] is None
        assert ul.suggestion_limit_detail(limits, 0)["resets_on"] is None
    assert ul.suggestion_limit_detail(clipping_limits_for_tier("growth"), 3, now=NOW)["resets_on"] == "2027-01-01"
    unread = ul.duration_limit_message(clipping_limits_for_tier("unverified"))
    _clean(unread)
    assert "could not check your plan" in unread and "Try again" in unread
    duration = ul.duration_limit_message(clipping_limits_for_tier("trial"))
    _clean(duration)
    assert "1 hour" in duration and "free trial" in duration


def test_format_duration():
    assert ul.format_duration(0) == "0 minutes"
    assert ul.format_duration(59) == "0 minutes"
    assert ul.format_duration(61, round_up=True) == "2 minutes"
    assert ul.format_duration(3600) == "1 hour"
    assert ul.format_duration(7500) == "2 hours 5 minutes"


@pytest.mark.asyncio
async def test_recording_notice_warns_without_blocking():
    uid = uuid.uuid4()
    with (
        patch.object(ul, "get_clipping_limits", AsyncMock(return_value=clipping_limits_for_tier("trial"))),
        patch.object(ul, "transcribed_seconds_this_month", AsyncMock(return_value=40 * 60.0)),
        patch.object(ul, "reserved_seconds_in_flight", AsyncMock(return_value=0.0)),
    ):
        assert await ul.recording_usage_notice(AsyncMock(), uid, 10 * 60.0, now=NOW) is None
        notice = await ul.recording_usage_notice(AsyncMock(), uid, 30 * 60.0, now=NOW)
    _clean(notice)
    assert "20 minutes" in notice and "30 minutes" in notice and "1 January 2027" in notice
    for key, words in (("lapsed", "not active"), ("unverified", "could not check your plan")):
        with patch.object(ul, "get_clipping_limits", AsyncMock(return_value=clipping_limits_for_tier(key))):
            text = await ul.recording_usage_notice(AsyncMock(), uid, 60.0, now=NOW)
        _clean(text)
        assert words in text and "did not start" not in text


# ── Suggestion cap ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_suggestion_cap_comes_from_the_plan():
    from app.services.clipping import suggestion_usage as su

    for tier, used, allowed in (("trial", 2, True), ("trial", 3, False), ("agency", 79, True), ("lapsed", 0, False)):
        with (
            patch.object(su, "get_clipping_limits", AsyncMock(return_value=clipping_limits_for_tier(tier))),
            patch.object(su, "suggestion_runs_this_month", AsyncMock(return_value=used)),
        ):
            assert (await su.check_suggestion_allowance(AsyncMock(), uuid.uuid4())).allowed is allowed


# ── Usage summary and route ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_usage_summary_and_client_breakdown():
    uid = uuid.uuid4()
    known, gone = uuid.uuid4(), uuid.uuid4()
    rows = [
        MagicMock(all=MagicMock(return_value=[(known, 1200.0, 2), (gone, 300.0, 1), (None, 60.0, 1)])),
        MagicMock(all=MagicMock(return_value=[(known, 3), (None, 1)])),
        MagicMock(all=MagicMock(return_value=[(known, "Acme")])),
    ]
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=rows)
    with (
        patch.object(ul, "get_clipping_limits", AsyncMock(return_value=clipping_limits_for_tier("growth"))),
        patch.object(ul, "transcribed_seconds_this_month", AsyncMock(return_value=1560.0)),
        patch.object(ul, "reserved_seconds_in_flight", AsyncMock(return_value=600.0)),
        patch("app.services.clipping.suggestion_usage.suggestion_runs_this_month", AsyncMock(return_value=4)),
    ):
        summary = await ul.clipping_usage_summary(db, uid, now=NOW)
    assert summary["plan"] == "growth" and summary["resets_on"] == "2027-01-01"
    assert summary["transcription"] == {
        "limit_seconds": 36000, "used_seconds": 1560.0, "reserved_seconds": 600.0, "remaining_seconds": 33840.0,
    }
    assert summary["suggestions"] == {"limit_runs": 20, "used_runs": 4, "remaining_runs": 16}
    assert summary["clients"][0] == {
        "client_id": str(known), "client_name": "Acme", "transcribed_seconds": 1200.0, "recordings": 2, "suggestion_runs": 3,
    }
    assert summary["clients"][1]["client_id"] is None and summary["clients"][1]["transcribed_seconds"] == 360.0
    # Names are looked up only among this user's Clients.
    names_sql = _sql(db.execute.await_args_list[2].args[0])
    assert "clients.user_id" in names_sql


@pytest.mark.asyncio
async def test_usage_route_requires_a_valid_session_and_is_scoped_to_the_user():
    from app.routers.clipping_usage import get_clipping_usage

    with pytest.raises(HTTPException) as exc:
        await get_clipping_usage({"user_id": "not-a-uuid"}, AsyncMock())
    assert exc.value.status_code == 401

    uid = uuid.uuid4()
    summary = AsyncMock(return_value={
        "plan": "trial", "plan_label": "free trial", "month": "2026-12-01", "resets_on": "2027-01-01",
        "max_recording_seconds": 3600,
        "transcription": {"limit_seconds": 3600, "used_seconds": 0.0, "reserved_seconds": 0.0, "remaining_seconds": 3600.0},
        "suggestions": {"limit_runs": 3, "used_runs": 0, "remaining_runs": 3},
        "clients": [], "upgrade_url": CHOOSE_PLAN_PATH,
    })
    with patch("app.routers.clipping_usage.clipping_usage_summary", summary):
        res = await get_clipping_usage({"user_id": str(uid)}, AsyncMock())
    assert summary.await_args.args[1] == uid
    assert res.plan == "trial" and res.near_limit_share == ul.NEAR_LIMIT_SHARE


def test_usage_route_is_mounted_behind_auth():
    from app.core.dependencies import get_current_user
    from app.main import app

    (route,) = [r for r in app.routes if getattr(r, "path", "").endswith("/clipping/usage")]
    calls = {d.call for d in route.dependant.dependencies}
    assert get_current_user in calls


# ── Migration ─────────────────────────────────────────────────────────────────


def test_usage_key_migration_merges_duplicates_and_keeps_data():
    import importlib.util
    from pathlib import Path

    path = next(Path(__file__).resolve().parents[2].joinpath("alembic", "versions").glob("*b5d1e8f04a62*.py"))
    spec = importlib.util.spec_from_file_location("mig_31_11", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "b5d1e8f04a62" and mig.down_revision == "e7b2c4a91d30"
    update, delete = mig.merge_null_rows_sql("transcription_usage", ("seconds", "recordings"))
    assert "SUM(seconds)" in update and "SUM(recordings)" in update and "HAVING COUNT(*) > 1" in update
    assert "DISTINCT ON (user_id, month)" in update and "client_id IS NULL" in update
    assert "DELETE FROM transcription_usage" in delete and "t.id <> k.id" in delete
    # The kept row is chosen by id alone, so the DELETE keeps the row the UPDATE summed into.
    assert "ORDER BY user_id, month, id ASC" in update and "ORDER BY user_id, month, id ASC" in delete
    assert "updated_at ASC" not in update + delete
    runs_update, _ = mig.merge_null_rows_sql("clip_suggestion_usage", ("runs",))
    assert "SUM(runs)" in runs_update

    executed: list[str] = []
    with patch.object(mig, "op", SimpleNamespace(execute=executed.append)):
        mig.upgrade()
    text = "\n".join(executed)
    assert text.index("SUM(seconds)") < text.index("NULLS NOT DISTINCT")  # merge before the new key
    assert text.count("UNIQUE NULLS NOT DISTINCT (user_id, client_id, month)") == 2
    # Safe on servers older than Postgres 15: version-checked, plain key otherwise.
    assert text.count("server_version_num')::int >= 150000") == 2
    assert text.count("UNIQUE (user_id, client_id, month)'") == 2
    assert "contype = 'f'" in text and "DROP TABLE" not in text and "DROP COLUMN" not in text

    executed.clear()
    with patch.object(mig, "op", SimpleNamespace(execute=executed.append)):
        mig.downgrade()
    text = "\n".join(executed)
    assert text.index("NOT EXISTS (SELECT 1 FROM clients") < text.index("SUM(seconds)")
    assert text.count("ON DELETE SET NULL") == 2 and "DROP TABLE" not in text


def test_usage_models_match_the_migration():
    from app.db.repositories.models import ClipSuggestionUsage, TranscriptionUsage

    for model in (TranscriptionUsage, ClipSuggestionUsage):
        table = model.__table__
        assert not table.c.client_id.foreign_keys
        (uq,) = [c for c in table.constraints if c.name and c.name.startswith("uq_")]
        assert uq.dialect_options["postgresql"]["nulls_not_distinct"] is True
