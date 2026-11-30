"""Source transcript reads (Story 31.3; used by Stories 31.4 to 31.8).

Callers must already have checked that the recording belongs to the caller's
Client (the routes do through ``_get_owned_recording``); ``client_id`` is
still part of every query so a wrong id finds nothing (CA-7).
"""
import uuid
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import SourceTranscript
from app.services.transcription.store import StoredTranscript


async def get_transcript_row(
    session: AsyncSession, client_id: uuid.UUID, recording_id: uuid.UUID
) -> Optional[SourceTranscript]:
    result = await session.execute(
        select(SourceTranscript).where(
            SourceTranscript.recording_id == recording_id,
            SourceTranscript.client_id == client_id,
        )
    )
    return result.scalars().first()


async def load_transcript(
    session: AsyncSession, client_id: uuid.UUID, recording_id: uuid.UUID
) -> Optional[StoredTranscript]:
    """The decoded transcript (bisectable word columns), or None."""
    row = await get_transcript_row(session, client_id, recording_id)
    if row is None:
        return None
    return StoredTranscript.from_columns(
        row.words, row.segments, language=row.language, duration_seconds=row.duration_seconds
    )
