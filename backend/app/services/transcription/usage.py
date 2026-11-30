"""Transcription usage accounting (Story 31.3 hook; Story 31.11 enforces and displays it).

Seconds are added to ``transcription_usage`` (per user, Client and UTC
calendar month) only when a transcription job succeeds, in the same
transaction that stores the transcript, so failed parts and failed jobs are
never charged and a success is charged once. The monthly allowance comes
from :func:`app.services.clipping_limits.get_clipping_limits`
(``monthly_transcription_seconds``; None means unlimited), which 31.11 makes
plan-aware.

31.11 reads :func:`transcribed_seconds_this_month` (whole account) and
:func:`usage_by_client_this_month` for display, and keeps
:func:`check_transcription_allowance` as the gate the start route calls.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import TranscriptionUsage, utcnow
from app.services.clipping_limits import get_clipping_limits


def month_start(now: Optional[datetime] = None) -> date:
    now = now or datetime.now(timezone.utc)
    return date(now.year, now.month, 1)


@dataclass(frozen=True)
class TranscriptionAllowance:
    allowed: bool
    used_seconds: float
    limit_seconds: Optional[int]
    needed_seconds: float

    @property
    def remaining_seconds(self) -> Optional[float]:
        if self.limit_seconds is None:
            return None
        return max(0.0, self.limit_seconds - self.used_seconds)


async def transcribed_seconds_this_month(db: AsyncSession, user_id: uuid.UUID, *, now: Optional[datetime] = None) -> float:
    result = await db.execute(
        select(func.coalesce(func.sum(TranscriptionUsage.seconds), 0.0)).where(
            TranscriptionUsage.user_id == user_id,
            TranscriptionUsage.month == month_start(now),
        )
    )
    return float(result.scalar() or 0.0)


async def usage_by_client_this_month(
    db: AsyncSession, user_id: uuid.UUID, *, now: Optional[datetime] = None
) -> dict[Optional[uuid.UUID], float]:
    result = await db.execute(
        select(TranscriptionUsage.client_id, func.sum(TranscriptionUsage.seconds))
        .where(TranscriptionUsage.user_id == user_id, TranscriptionUsage.month == month_start(now))
        .group_by(TranscriptionUsage.client_id)
    )
    return {row[0]: float(row[1] or 0.0) for row in result.all()}


async def check_transcription_allowance(
    db: AsyncSession, user_id: uuid.UUID, needed_seconds: float, *, now: Optional[datetime] = None
) -> TranscriptionAllowance:
    """Whether ``needed_seconds`` more fit in this month's allowance."""
    limits = await get_clipping_limits(db, user_id)
    limit = limits.monthly_transcription_seconds
    used = await transcribed_seconds_this_month(db, user_id, now=now)
    allowed = limit is None or used + max(0.0, needed_seconds) <= limit
    return TranscriptionAllowance(allowed=allowed, used_seconds=used, limit_seconds=limit, needed_seconds=needed_seconds)


async def record_transcription_usage(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    client_id: Optional[uuid.UUID],
    seconds: float,
    now: Optional[datetime] = None,
) -> None:
    """Add a successful transcription's seconds (caller commits with the transcript)."""
    if seconds <= 0:
        return
    stmt = pg_insert(TranscriptionUsage).values(
        id=uuid.uuid4(),
        user_id=user_id,
        client_id=client_id,
        month=month_start(now),
        seconds=float(seconds),
        recordings=1,
        updated_at=utcnow(),
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_transcription_usage_user_client_month",
        set_={
            "seconds": TranscriptionUsage.__table__.c.seconds + stmt.excluded.seconds,
            "recordings": TranscriptionUsage.__table__.c.recordings + 1,
            "updated_at": stmt.excluded.updated_at,
        },
    )
    await db.execute(stmt)
