"""Clip suggestion run counting (Story 31.4 cost guard; Story 31.11 sets the limit per plan).

A run is counted when it starts, per user, Client and UTC calendar month, in
``clip_suggestion_usage``: every run spends LLM tokens, also one that fails
later. A run that finds no clip is given back when it ends (a few in a row per
recording, see ``suggestion_job.FREE_EMPTY_RUNS``). Joining a run that is
already active is not a new run. The monthly
limit is ``ClippingLimits.monthly_suggestion_runs`` from
:func:`app.services.clipping_limits.get_clipping_limits` (None is unlimited),
so 31.11 changes the value per plan without touching any caller.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import ClipSuggestionUsage, utcnow
from app.services.clipping_limits import ClippingLimits, get_clipping_limits
from app.services.transcription.usage import month_start


@dataclass(frozen=True)
class SuggestionAllowance:
    allowed: bool
    used_runs: int
    limit_runs: Optional[int]
    #: The plan limits the check used (the refusal message names the same plan).
    limits: Optional[ClippingLimits] = None


def _lock_key(user_id: uuid.UUID) -> int:
    """A signed 64-bit advisory lock key for one user's suggestion allowance."""
    return int.from_bytes(user_id.bytes[:8], "big", signed=True) ^ 0x31_04_00_00


async def lock_user_allowance(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Serialise check-then-count for one user until the transaction ends.

    The route locks only the recording row, so starts on two recordings (or
    in two tabs) could both pass the monthly check before either is counted.
    """
    await db.execute(select(func.pg_advisory_xact_lock(_lock_key(user_id))))


async def suggestion_runs_this_month(db: AsyncSession, user_id: uuid.UUID, *, now: Optional[datetime] = None) -> int:
    result = await db.execute(
        select(func.coalesce(func.sum(ClipSuggestionUsage.runs), 0)).where(
            ClipSuggestionUsage.user_id == user_id,
            ClipSuggestionUsage.month == month_start(now),
        )
    )
    return int(result.scalar() or 0)


async def check_suggestion_allowance(
    db: AsyncSession, user_id: uuid.UUID, *, now: Optional[datetime] = None
) -> SuggestionAllowance:
    limits = await get_clipping_limits(db, user_id)
    limit = limits.monthly_suggestion_runs
    used = await suggestion_runs_this_month(db, user_id, now=now)
    return SuggestionAllowance(
        allowed=limit is None or used < limit, used_runs=used, limit_runs=limit, limits=limits
    )


async def record_suggestion_run(
    db: AsyncSession, *, user_id: uuid.UUID, client_id: Optional[uuid.UUID], now: Optional[datetime] = None
) -> None:
    """Count one started run (caller commits with the job)."""
    stmt = pg_insert(ClipSuggestionUsage).values(
        id=uuid.uuid4(), user_id=user_id, client_id=client_id, month=month_start(now), runs=1, updated_at=utcnow()
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_clip_suggestion_usage_user_client_month",
        set_={
            "runs": ClipSuggestionUsage.__table__.c.runs + 1,
            "updated_at": stmt.excluded.updated_at,
        },
    )
    await db.execute(stmt)


async def refund_suggestion_run(
    db: AsyncSession, *, user_id: uuid.UUID, client_id: Optional[uuid.UUID], month: date
) -> bool:
    """Give back one run counted in ``month`` (caller commits). Never goes below zero."""
    table = ClipSuggestionUsage.__table__
    result = await db.execute(
        update(table)
        .where(
            table.c.user_id == user_id,
            table.c.client_id.is_(None) if client_id is None else table.c.client_id == client_id,
            table.c.month == month,
            table.c.runs > 0,
        )
        .values(runs=table.c.runs - 1, updated_at=utcnow())
    )
    return bool(result.rowcount)
