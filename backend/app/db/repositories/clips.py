"""Clip reads and writes (Epic 31, Story 31.4 onward).

Callers must already have checked that the recording belongs to the caller's
Client (the routes do through ``_get_owned_recording``); ``client_id`` is
still part of every query so a wrong id finds nothing (CA-7).
"""
import uuid
from typing import Iterable, Optional, Sequence

from sqlalchemy import and_, delete, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import Clip, ClipOrigin, ClipStatus, utcnow

#: Clips a suggestion run replaces: still ``suggested`` and made by a run.
#: A new suggestion run replaces untouched suggestions only. A clip with an
#: export file (exporting, exported, or an object still waiting to be deleted)
#: or a Campaign video is kept (31.9); a failed or cancelled export is not.
_REPLACEABLE = and_(
    Clip.status == ClipStatus.suggested.value,
    Clip.origin == ClipOrigin.suggested.value,
    or_(Clip.export_state.is_(None), Clip.export_state == "failed"),
    or_(Clip.export.is_(None), not_(Clip.export.has_key("pending_delete_path"))),
    Clip.video_media_item_id.is_(None),
)


async def get_clip(
    session: AsyncSession,
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    clip_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> Optional[Clip]:
    stmt = select(Clip).where(Clip.id == clip_id, Clip.recording_id == recording_id, Clip.client_id == client_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await session.execute(stmt)).scalars().first()


async def list_clips(
    session: AsyncSession,
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    *,
    statuses: Optional[Sequence[str]] = None,
) -> list[Clip]:
    """Clips of a recording, best score first (manual clips without a score last), then by start."""
    stmt = select(Clip).where(Clip.recording_id == recording_id, Clip.client_id == client_id)
    if statuses:
        stmt = stmt.where(Clip.status.in_(list(statuses)))
    stmt = stmt.order_by(Clip.score.desc().nulls_last(), Clip.start_seconds.asc(), Clip.created_at.asc())
    return list((await session.execute(stmt)).scalars().all())


async def kept_clip_ranges(
    session: AsyncSession, client_id: uuid.UUID, recording_id: uuid.UUID
) -> list[tuple[float, float]]:
    """Ranges of clips a new run must not suggest over (accepted, discarded or manual)."""
    result = await session.execute(
        select(Clip.start_seconds, Clip.end_seconds).where(
            Clip.recording_id == recording_id, Clip.client_id == client_id, not_(_REPLACEABLE)
        )
    )
    return [(float(s), float(e)) for s, e in result.all()]


async def count_clips(
    session: AsyncSession,
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    *,
    statuses: Optional[Sequence[str]] = None,
) -> int:
    stmt = select(func.count(Clip.id)).where(Clip.recording_id == recording_id, Clip.client_id == client_id)
    if statuses:
        stmt = stmt.where(Clip.status.in_(list(statuses)))
    result = await session.execute(stmt)
    return int(result.scalar() or 0)


#: ``clips.export_state`` of a finished export (``clip_export.STATE_EXPORTED``;
#: repeated here because the service imports this module).
EXPORT_STATE_EXPORTED = "exported"

#: Keys of ``clip_counts_by_recording`` (Story 31.12 library). Discarded clips are not counted.
CLIP_COUNT_KEYS = ("suggested", "accepted", "exported", "in_campaign")


async def clip_counts_by_recording(
    session: AsyncSession,
    client_id: uuid.UUID,
    recording_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, dict[str, int]]:
    """Clip counts per recording in one grouped query (Story 31.12).

    ``suggested`` and ``accepted`` count by status; ``exported`` counts clips
    with a finished export (fresh or stale); ``in_campaign`` counts clips linked
    to a Campaign. Discarded clips count nowhere. A recording without clips is
    absent from the result (the caller treats it as zeros).
    """
    if not recording_ids:
        return {}
    live = Clip.status != ClipStatus.discarded.value

    def _count(condition):
        return func.count(Clip.id).filter(and_(live, condition))

    stmt = (
        select(
            Clip.recording_id,
            _count(Clip.status == ClipStatus.suggested.value),
            _count(Clip.status == ClipStatus.accepted.value),
            _count(Clip.export_state == EXPORT_STATE_EXPORTED),
            _count(Clip.campaign_id.is_not(None)),
        )
        .where(Clip.client_id == client_id, Clip.recording_id.in_(list(recording_ids)))
        .group_by(Clip.recording_id)
    )
    rows = (await session.execute(stmt)).all()
    return {row[0]: dict(zip(CLIP_COUNT_KEYS, (int(v or 0) for v in row[1:]))) for row in rows}


async def replace_suggested_clips(
    session: AsyncSession,
    *,
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    candidates: Iterable[dict],
) -> list[Clip]:
    """Delete the previous run's untouched suggestions and add the new ones (caller commits)."""
    await session.execute(
        delete(Clip).where(Clip.recording_id == recording_id, Clip.client_id == client_id, _REPLACEABLE)
    )
    now = utcnow()
    clips = [
        Clip(
            recording_id=recording_id,
            client_id=client_id,
            user_id=user_id,
            status=ClipStatus.suggested.value,
            origin=ClipOrigin.suggested.value,
            start_seconds=float(c["start"]),
            end_seconds=float(c["end"]),
            title=str(c["title"]),
            hook=c.get("hook"),
            score=int(c["score"]),
            reason=c.get("reason"),
            suggestion_job_id=job_id,
            created_at=now,
            updated_at=now,
        )
        for c in candidates
    ]
    for clip in clips:
        session.add(clip)
    return clips


def create_manual_clip(
    session: AsyncSession,
    *,
    client_id: uuid.UUID,
    recording_id: uuid.UUID,
    user_id: uuid.UUID,
    start: float,
    end: float,
    title: str,
    hook: Optional[str],
) -> Clip:
    """Add a clip the user made from the transcript (Story 31.5; caller locks the recording and commits).

    Manual clips start ``accepted``, with no score or reason.
    """
    now = utcnow()
    clip = Clip(
        id=uuid.uuid4(),
        recording_id=recording_id,
        client_id=client_id,
        user_id=user_id,
        status=ClipStatus.accepted.value,
        origin=ClipOrigin.manual.value,
        start_seconds=float(start),
        end_seconds=float(end),
        title=title,
        hook=hook,
        score=None,
        reason=None,
        export_stale=False,
        created_at=now,
        updated_at=now,
    )
    session.add(clip)
    return clip


#: The Clips library lists at most this many Campaigns per recording (Story 34-25).
RECORDING_CAMPAIGN_LIMIT = 3


async def campaigns_by_recording(
    session: AsyncSession,
    client_id: uuid.UUID,
    recording_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list]:
    """Per recording, the distinct Campaigns its clips are in, newest first (one query).

    Discarded clips count nowhere, as in ``clip_counts_by_recording``. The
    Campaign must belong to the same Client. Each entry is a row with the
    Campaign ``id`` and only the columns its title is derived from
    (``campaign_title``); the caller slices to ``RECORDING_CAMPAIGN_LIMIT``.
    A recording without one is absent.
    """
    from app.db.repositories.models import Campaign

    if not recording_ids:
        return {}
    stmt = (
        select(
            Clip.recording_id,
            Campaign.id,
            Campaign.created_at,
            Campaign.blog_html,
            Campaign.origin,
            Campaign.x_post,
            Campaign.linkedin_post,
            Campaign.facebook_post,
            Campaign.instagram_caption,
            Campaign.threads_post,
        )
        .distinct()
        .join(Campaign, Campaign.id == Clip.campaign_id)
        .where(
            Clip.client_id == client_id,
            Campaign.client_id == client_id,
            Clip.recording_id.in_(list(recording_ids)),
            Clip.status != ClipStatus.discarded.value,
        )
        .order_by(Clip.recording_id, Campaign.created_at.desc(), Campaign.id.desc())
    )
    rows = (await session.execute(stmt)).all()
    by_recording: dict[uuid.UUID, list] = {}
    for row in rows:
        campaigns = by_recording.setdefault(row.recording_id, [])
        if all(c.id != row.id for c in campaigns):
            campaigns.append(row)
    return by_recording
