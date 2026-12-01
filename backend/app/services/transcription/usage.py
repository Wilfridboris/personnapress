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

from app.db.repositories.models import Job, TranscriptionUsage, utcnow
from app.services.clipping_limits import ClippingLimits, get_clipping_limits


def month_start(now: Optional[datetime] = None) -> date:
    now = now or datetime.now(timezone.utc)
    return date(now.year, now.month, 1)


def next_month_start(now: Optional[datetime] = None) -> date:
    """The first day of the next UTC month: when this month's allowance resets."""
    start = month_start(now)
    return date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)


#: ``jobs.job_type`` of a transcription run (kept here to avoid an import cycle with job.py).
TRANSCRIPTION_JOB_TYPE = "recording_transcription"
#: The key in ``jobs.result`` that holds the seconds reserved at start (Story 31.11).
RESERVED_SECONDS_KEY = "reserved_seconds"
#: Job statuses that hold a reservation (``job.ACTIVE_JOB_STATUSES``).
ACTIVE_RESERVATION_STATUSES = ("pending", "in_progress")


@dataclass(frozen=True)
class TranscriptionAllowance:
    allowed: bool
    used_seconds: float
    limit_seconds: Optional[int]
    needed_seconds: float
    #: Seconds held by this user's transcriptions that are still running.
    reserved_seconds: float = 0.0
    #: The plan limits the check used (the refusal message names the same plan).
    limits: Optional[ClippingLimits] = None

    @property
    def remaining_seconds(self) -> Optional[float]:
        if self.limit_seconds is None:
            return None
        return max(0.0, self.limit_seconds - self.used_seconds - self.reserved_seconds)


async def reserved_seconds_in_flight(
    db: AsyncSession, user_id: uuid.UUID, *, now: Optional[datetime] = None
) -> float:
    """Seconds reserved by this user's active transcription runs (Story 31.11).

    A start stores the recording's duration in ``jobs.result.reserved_seconds``.
    The reservation lasts while the job is ``pending`` or ``in_progress``: success
    charges ``transcription_usage`` and completes the job in one transaction,
    failure fails the job, so either way the hold ends without a charge for a
    failure. A run whose worker died stays active until the hourly sweep (or the
    next status read or start) reaps the stale recording and fails its job; a
    job older than ``TRANSCRIPTION_STALE_MINUTES`` is ignored here even before
    the sweep runs, so a dead run never holds the allowance longer than that.
    """
    from datetime import timedelta

    from app.services.clipping_limits import TRANSCRIPTION_STALE_MINUTES

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is not None:
        current = current.astimezone(timezone.utc)
    # A healthy run ends well inside this window (run bound 45 minutes plus at
    # most 5 minutes pending), so the cutoff only drops runs that died.
    cutoff = current.replace(tzinfo=None) - timedelta(minutes=TRANSCRIPTION_STALE_MINUTES)
    result = await db.execute(
        select(Job.result).where(
            Job.user_id == user_id,
            Job.job_type == TRANSCRIPTION_JOB_TYPE,
            Job.status.in_(ACTIVE_RESERVATION_STATUSES),
            Job.created_at > cutoff,
        )
    )
    total = 0.0
    for data in result.scalars().all():
        if isinstance(data, dict):
            try:
                total += max(0.0, float(data.get(RESERVED_SECONDS_KEY) or 0.0))
            except (TypeError, ValueError):
                continue
    return total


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
    """Whether ``needed_seconds`` more fit in this month's allowance.

    Counts usage already charged this UTC month plus the seconds reserved by
    running transcriptions. The caller holds the per-user allowance lock
    (``lock_user_allowance``) and reserves in the same transaction, so two
    starts cannot both pass when only one fits.
    """
    limits = await get_clipping_limits(db, user_id)
    limit = limits.monthly_transcription_seconds
    used = await transcribed_seconds_this_month(db, user_id, now=now)
    reserved = await reserved_seconds_in_flight(db, user_id, now=now) if limit is not None else 0.0
    allowed = limit is None or used + reserved + max(0.0, needed_seconds) <= limit
    return TranscriptionAllowance(
        allowed=allowed,
        used_seconds=used,
        limit_seconds=limit,
        needed_seconds=needed_seconds,
        reserved_seconds=reserved,
        limits=limits,
    )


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
