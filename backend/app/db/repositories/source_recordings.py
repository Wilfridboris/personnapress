"""Queries for ``source_recordings`` (Epic 31, Story 31.2).

Every read is scoped by ``client_id``; callers check that the caller owns the
Client first (CA-7).
"""
import uuid
from typing import Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import SourceRecording


async def get_recording(
    session: AsyncSession, client_id: uuid.UUID, recording_id: uuid.UUID, *, for_update: bool = False
) -> Optional[SourceRecording]:
    stmt = select(SourceRecording).where(
        SourceRecording.id == recording_id, SourceRecording.client_id == client_id
    )
    if for_update:
        # Re-read the locked row even when the session already holds it.
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_recording_by_fingerprint(
    session: AsyncSession, client_id: uuid.UUID, fingerprint: str
) -> Optional[SourceRecording]:
    result = await session.execute(
        select(SourceRecording).where(
            SourceRecording.client_id == client_id, SourceRecording.fingerprint == fingerprint
        )
    )
    return result.scalar_one_or_none()


async def list_recordings(
    session: AsyncSession, client_id: uuid.UUID, *, limit: int = 100
) -> list[SourceRecording]:
    result = await session.execute(
        select(SourceRecording)
        .where(SourceRecording.client_id == client_id)
        .order_by(SourceRecording.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def list_same_name_recordings(
    session: AsyncSession, client_id: uuid.UUID, file_name: str, exclude_fingerprint: str, *, limit: int = 5
) -> list[SourceRecording]:
    result = await session.execute(
        select(SourceRecording)
        .where(
            SourceRecording.client_id == client_id,
            SourceRecording.file_name == file_name,
            SourceRecording.fingerprint != exclude_fingerprint,
        )
        .order_by(SourceRecording.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def count_recordings(session: AsyncSession, client_id: uuid.UUID) -> int:
    result = await session.execute(
        select(func.count(SourceRecording.id)).where(SourceRecording.client_id == client_id)
    )
    return int(result.scalar_one() or 0)


async def list_recording_ids_for_client(session: AsyncSession, client_id: uuid.UUID) -> list[uuid.UUID]:
    result = await session.execute(
        select(SourceRecording.id).where(SourceRecording.client_id == client_id)
    )
    return [row[0] for row in result.all()]


async def delete_recordings_for_clients(session: AsyncSession, client_ids: list[uuid.UUID]) -> None:
    if client_ids:
        await session.execute(delete(SourceRecording).where(SourceRecording.client_id.in_(client_ids)))
