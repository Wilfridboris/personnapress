"""Clipping usage by plan: refusal messages and the usage summary (Story 31.11).

The numbers come from ``CLIPPING_PLAN_LIMITS`` through
:func:`app.services.clipping_limits.get_clipping_limits`. Every refusal says
what the limit is, how much is used, when it resets (the first day of the next
UTC month) and links to choosing a plan (``CHOOSE_PLAN_PATH``, the trial
banner's link). Copy rule: no em dash, double hyphen, emoji or exclamation.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import CHOOSE_PLAN_PATH, CLIPPING_PLAN_LABELS
from app.db.repositories.models import Client, ClipSuggestionUsage, TranscriptionUsage
from app.services.clipping_limits import ClippingLimits, get_clipping_limits
from app.services.transcription.usage import (
    TranscriptionAllowance,
    month_start,
    next_month_start,
    reserved_seconds_in_flight,
    transcribed_seconds_this_month,
)

#: Shown at or above this share of an allowance ("near limit" in the UI too).
NEAR_LIMIT_SHARE = 0.8


def plan_label(limits: ClippingLimits) -> str:
    return CLIPPING_PLAN_LABELS.get(limits.plan_key, "plan")


def format_reset(day: date) -> str:
    return f"{day.day} {day.strftime('%B')} {day.year}"


def format_duration(seconds: float, *, round_up: bool = False) -> str:
    """Whole minutes in words: "2 hours 5 minutes", "45 minutes", "1 hour"."""
    value = max(0.0, float(seconds)) / 60
    minutes = int(math.ceil(value - 1e-9) if round_up else math.floor(value + 1e-9))
    hours, rest = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour" + ("" if hours == 1 else "s"))
    if rest or not hours:
        parts.append(f"{rest} minute" + ("" if rest == 1 else "s"))
    return " ".join(parts)


def _closed_message(limits: ClippingLimits, what: str) -> Optional[str]:
    if limits.plan_key == "unverified":
        return f"We could not check your plan just now, so {what} did not start. Try again in a few minutes."
    if limits.plan_key == "lapsed":
        return (
            f"Your subscription is not active, so {what} cannot start. "
            "Choose a plan to continue clipping."
        )
    return None


def _resets_on(limits: ClippingLimits, now: Optional[datetime]) -> Optional[str]:
    """No reset date for a lapsed or unread plan: waiting for the reset would not help."""
    if limits.plan_key in ("lapsed", "unverified"):
        return None
    return next_month_start(now).isoformat()


def transcription_limit_message(
    limits: ClippingLimits, allowance: TranscriptionAllowance, *, now: Optional[datetime] = None
) -> str:
    closed = _closed_message(limits, "this transcription")
    if closed:
        return closed
    limit = float(allowance.limit_seconds or 0)
    held = allowance.used_seconds + allowance.reserved_seconds
    left = max(0.0, limit - held)
    running = (
        f", including {format_duration(allowance.reserved_seconds, round_up=True)} for transcriptions still running"
        if allowance.reserved_seconds > 0
        else ""
    )
    return (
        f"This recording needs {format_duration(allowance.needed_seconds, round_up=True)} of transcription, "
        f"and your {plan_label(limits)} has {format_duration(left)} left this month. "
        f"You have used {format_duration(held, round_up=True)} of {format_duration(limit)}{running}. "
        f"Your allowance resets on {format_reset(next_month_start(now))}. "
        "Choose a plan with more transcription time, or try a shorter recording."
    )


def transcription_limit_detail(
    limits: ClippingLimits, allowance: TranscriptionAllowance, *, now: Optional[datetime] = None
) -> dict[str, Any]:
    return {
        "plan": limits.plan_key,
        "limit_seconds": allowance.limit_seconds,
        "used_seconds": round(allowance.used_seconds, 3),
        "reserved_seconds": round(allowance.reserved_seconds, 3),
        "needed_seconds": round(allowance.needed_seconds, 3),
        "remaining_seconds": None if allowance.remaining_seconds is None else round(allowance.remaining_seconds, 3),
        "resets_on": _resets_on(limits, now),
        "upgrade_url": CHOOSE_PLAN_PATH,
    }


def suggestion_limit_message(limits: ClippingLimits, used_runs: int, *, now: Optional[datetime] = None) -> str:
    closed = _closed_message(limits, "finding clips")
    if closed:
        return closed
    limit = limits.monthly_suggestion_runs or 0
    runs = "run" if limit == 1 else "runs"
    return (
        f"You have used {used_runs} of the {limit} clip suggestion {runs} on your {plan_label(limits)} this month. "
        f"They reset on {format_reset(next_month_start(now))}. "
        "Make clips from the transcript for now, or choose a plan with more runs."
    )


def suggestion_limit_detail(
    limits: ClippingLimits, used_runs: int, *, now: Optional[datetime] = None
) -> dict[str, Any]:
    return {
        "plan": limits.plan_key,
        "limit_runs": limits.monthly_suggestion_runs,
        "used_runs": used_runs,
        "resets_on": _resets_on(limits, now),
        "upgrade_url": CHOOSE_PLAN_PATH,
    }


def duration_limit_message(limits: ClippingLimits) -> str:
    span = format_duration(limits.max_recording_seconds)
    if limits.plan_key == "unverified":
        return (
            f"We could not check your plan just now, so only recordings up to {span} can be opened. "
            "Try again in a few minutes."
        )
    return (
        f"This recording is longer than the {span} limit on your {plan_label(limits)}. "
        f"Choose a recording up to {span} long, or choose a plan that allows longer recordings."
    )


async def recording_usage_notice(
    db: AsyncSession, user_id: uuid.UUID, duration_seconds: float, *, now: Optional[datetime] = None
) -> Optional[str]:
    """A warning when a new recording needs more transcription than is left (never blocks)."""
    limits = await get_clipping_limits(db, user_id)
    limit = limits.monthly_transcription_seconds
    if limit is None:
        return None
    if limits.plan_key == "unverified":
        return (
            "We could not check your plan just now, so we cannot say how much transcription is left. "
            "You can prepare this recording now and try transcribing it in a few minutes."
        )
    if limits.plan_key == "lapsed":
        return (
            "Your subscription is not active, so this recording cannot be transcribed until you choose a plan. "
            "You can still prepare it now."
        )
    used = await transcribed_seconds_this_month(db, user_id, now=now)
    reserved = await reserved_seconds_in_flight(db, user_id, now=now)
    left = max(0.0, limit - used - reserved)
    if duration_seconds <= left:
        return None
    return (
        f"This recording is {format_duration(duration_seconds, round_up=True)} long, and your {plan_label(limits)} "
        f"has {format_duration(left)} of transcription left this month. You can prepare it now, but it cannot be "
        f"transcribed until your allowance resets on {format_reset(next_month_start(now))} "
        "unless you choose a plan with more transcription time."
    )


# ── Usage summary (GET /clipping/usage) ──────────────────────────────────────


@dataclass(frozen=True)
class ClientUsage:
    client_id: Optional[uuid.UUID]
    client_name: Optional[str]
    transcribed_seconds: float
    recordings: int
    suggestion_runs: int


async def _client_rows(db: AsyncSession, user_id: uuid.UUID, month: date) -> list[ClientUsage]:
    t_rows = (
        await db.execute(
            select(
                TranscriptionUsage.client_id,
                func.sum(TranscriptionUsage.seconds),
                func.sum(TranscriptionUsage.recordings),
            )
            .where(TranscriptionUsage.user_id == user_id, TranscriptionUsage.month == month)
            .group_by(TranscriptionUsage.client_id)
        )
    ).all()
    s_rows = (
        await db.execute(
            select(ClipSuggestionUsage.client_id, func.sum(ClipSuggestionUsage.runs))
            .where(ClipSuggestionUsage.user_id == user_id, ClipSuggestionUsage.month == month)
            .group_by(ClipSuggestionUsage.client_id)
        )
    ).all()
    seconds: dict[Optional[uuid.UUID], tuple[float, int]] = {}
    for client_id, total, count in t_rows:
        seconds[client_id] = (float(total or 0.0), int(count or 0))
    runs: dict[Optional[uuid.UUID], int] = {cid: int(total or 0) for cid, total in s_rows}
    ids = [cid for cid in set(seconds) | set(runs) if cid is not None]
    names: dict[uuid.UUID, str] = {}
    if ids:
        name_rows = (
            await db.execute(select(Client.id, Client.name).where(Client.user_id == user_id, Client.id.in_(ids)))
        ).all()
        names = {cid: name for cid, name in name_rows}
    # A Client that no longer exists (or a usage row without one) is folded
    # into one "deleted Clients" entry so the breakdown always adds up.
    merged: dict[Optional[uuid.UUID], list] = {}
    for cid in set(seconds) | set(runs):
        key = cid if cid in names else None
        entry = merged.setdefault(key, [0.0, 0, 0])
        t = seconds.get(cid, (0.0, 0))
        entry[0] += t[0]
        entry[1] += t[1]
        entry[2] += runs.get(cid, 0)
    rows = [
        ClientUsage(
            client_id=cid,
            client_name=names.get(cid) if cid is not None else None,
            transcribed_seconds=round(v[0], 3),
            recordings=v[1],
            suggestion_runs=v[2],
        )
        for cid, v in merged.items()
    ]
    rows.sort(key=lambda r: (r.client_id is None, -r.transcribed_seconds, -r.suggestion_runs, r.client_name or ""))
    return rows


async def clipping_usage_summary(db: AsyncSession, user_id: uuid.UUID, *, now: Optional[datetime] = None) -> dict:
    """This UTC month's clipping usage and limits for one user."""
    from app.services.clipping.suggestion_usage import suggestion_runs_this_month

    limits = await get_clipping_limits(db, user_id)
    month = month_start(now)
    used = await transcribed_seconds_this_month(db, user_id, now=now)
    reserved = await reserved_seconds_in_flight(db, user_id, now=now)
    limit = limits.monthly_transcription_seconds
    runs_used = await suggestion_runs_this_month(db, user_id, now=now)
    runs_limit = limits.monthly_suggestion_runs
    return {
        "plan": limits.plan_key,
        "plan_label": plan_label(limits),
        "month": month.isoformat(),
        "resets_on": next_month_start(now).isoformat(),
        "max_recording_seconds": limits.max_recording_seconds,
        "transcription": {
            "limit_seconds": limit,
            "used_seconds": round(used, 3),
            "reserved_seconds": round(reserved, 3),
            "remaining_seconds": None if limit is None else round(max(0.0, limit - used - reserved), 3),
        },
        "suggestions": {
            "limit_runs": runs_limit,
            "used_runs": runs_used,
            "remaining_runs": None if runs_limit is None else max(0, runs_limit - runs_used),
        },
        "clients": [
            {
                "client_id": str(r.client_id) if r.client_id else None,
                "client_name": r.client_name,
                "transcribed_seconds": r.transcribed_seconds,
                "recordings": r.recordings,
                "suggestion_runs": r.suggestion_runs,
            }
            for r in await _client_rows(db, user_id, month)
        ],
        "upgrade_url": CHOOSE_PLAN_PATH,
    }
