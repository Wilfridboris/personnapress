"""Story 31.4 cost guard: the monthly run limit boundary, unlimited plans, the
upsert that counts a run, the month and user filters, and the per-user lock.
"""
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy.dialects import postgresql

from app.services.clipping import suggestion_usage as usage
from app.services.clipping_limits import DEFAULT_CLIPPING_LIMITS, ClippingLimits

U = "app.services.clipping.suggestion_usage"


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _limits(runs):
    return ClippingLimits(max_recording_seconds=1, max_audio_part_bytes=1, max_audio_parts=1,
                          max_audio_part_seconds=1, monthly_suggestion_runs=runs)


async def test_default_cap_is_set():
    assert DEFAULT_CLIPPING_LIMITS.monthly_suggestion_runs == 100


async def test_limit_boundary_and_unlimited():
    uid = uuid.uuid4()
    for used, limit, allowed in ((99, 100, True), (100, 100, False), (5000, None, True)):
        with (
            patch(f"{U}.get_clipping_limits", AsyncMock(return_value=_limits(limit))),
            patch(f"{U}.suggestion_runs_this_month", AsyncMock(return_value=used)),
        ):
            result = await usage.check_suggestion_allowance(AsyncMock(), uid)
        assert result.allowed is allowed and result.used_runs == used and result.limit_runs == limit


async def test_monthly_sum_filters_user_and_month():
    db = AsyncMock()
    res = MagicMock()
    res.scalar.return_value = 7
    db.execute = AsyncMock(return_value=res)
    uid = uuid.uuid4()
    assert await usage.suggestion_runs_this_month(db, uid, now=datetime(2026, 11, 30, 23, 59, tzinfo=timezone.utc)) == 7
    sql = _sql(db.execute.await_args.args[0])
    assert str(uid) in sql and "'2026-11-01'" in sql and "sum(clip_suggestion_usage.runs)" in sql


async def test_record_upserts_and_increments():
    db = AsyncMock()
    await usage.record_suggestion_run(db, user_id=uuid.uuid4(), client_id=uuid.uuid4())
    sql = _sql(db.execute.await_args.args[0])
    assert "ON CONFLICT ON CONSTRAINT uq_clip_suggestion_usage_user_client_month DO UPDATE" in sql
    assert "runs = (clip_suggestion_usage.runs + 1)" in sql


async def test_lock_is_a_transaction_advisory_lock_per_user():
    db = AsyncMock()
    a, b = uuid.uuid4(), uuid.uuid4()
    await usage.lock_user_allowance(db, a)
    sql = _sql(db.execute.await_args.args[0])
    assert "pg_advisory_xact_lock" in sql
    assert usage._lock_key(a) == usage._lock_key(a) != usage._lock_key(b)
    assert -(2**63) <= usage._lock_key(a) < 2**63
