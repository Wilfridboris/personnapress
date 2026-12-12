import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import PlatformConnection, utcnow

logger = logging.getLogger(__name__)


async def get_connections_for_client(
    db: AsyncSession, client_id: uuid.UUID
) -> list[PlatformConnection]:
    result = await db.execute(
        select(PlatformConnection).where(PlatformConnection.client_id == client_id)
    )
    return list(result.scalars().all())


async def get_connection(
    db: AsyncSession, client_id: uuid.UUID, platform: str
) -> PlatformConnection | None:
    result = await db.execute(
        select(PlatformConnection).where(
            PlatformConnection.client_id == client_id,
            PlatformConnection.platform == platform,
        )
    )
    return result.scalar_one_or_none()


_UNSET = object()


async def upsert_connection(
    db: AsyncSession,
    client_id: uuid.UUID,
    platform: str,
    encrypted_credentials: str,
    *,
    token_expires_at=_UNSET,
    granted_scopes=_UNSET,
    clear_reconnect: bool = False,
) -> PlatformConnection:
    """Insert or update a connection's credentials.

    Health fields (Story 34-33) are written in the SAME statement and commit as
    the credentials, so a sign-in or refresh can never store a new token and
    keep a stale "Reconnect needed": pass ``token_expires_at`` and
    ``granted_scopes`` to set them (omitted means unchanged) and
    ``clear_reconnect=True`` to clear the reconnect mark.
    """

    def _apply_health(conn: PlatformConnection) -> None:
        if token_expires_at is not _UNSET:
            conn.token_expires_at = token_expires_at
        if granted_scopes is not _UNSET:
            conn.granted_scopes = granted_scopes
        if clear_reconnect:
            conn.reconnect_reason = None
            conn.reconnect_marked_at = None

    existing = await get_connection(db, client_id, platform)
    if existing:
        existing.encrypted_credentials = encrypted_credentials
        existing.updated_at = utcnow()
        _apply_health(existing)
        db.add(existing)
        await db.commit()
        await db.refresh(existing)
        return existing
    connection = PlatformConnection(
        client_id=client_id,
        platform=platform,
        encrypted_credentials=encrypted_credentials,
    )
    _apply_health(connection)
    db.add(connection)
    await db.commit()
    await db.refresh(connection)
    return connection


async def get_connection_for_platform(
    db: AsyncSession, client_id: uuid.UUID, platform: str
) -> PlatformConnection | None:
    return await get_connection(db, client_id, platform)


async def delete_connection(
    db: AsyncSession, client_id: uuid.UUID, platform: str
) -> bool:
    result = await db.execute(
        delete(PlatformConnection).where(
            PlatformConnection.client_id == client_id,
            PlatformConnection.platform == platform,
        )
    )
    await db.commit()
    return result.rowcount > 0


# ── reconnect marks (Story 34-33) ─────────────────────────────────────────────
#
# Marks and clears from the publish and refresh paths run in their OWN short
# session: the caller's transaction is never committed early, and a failed
# write never leaves the caller's session needing a rollback. Every write is
# best effort: it is logged and never raises.

RECONNECT_CLEARABLE_ON_SUCCESS = ("refresh_failed", "signed_out")


def _health_session_factory():
    """A fresh session from the app's session factory (patched in tests)."""
    from app.db.connection import async_session_factory

    return async_session_factory()


async def _own_session_update(
    client_id: uuid.UUID,
    platform: str,
    values: dict,
    action: str,
    *,
    loaded_updated_at=_UNSET,
    reason_in: Optional[tuple[str, ...]] = None,
) -> bool:
    """Run one UPDATE in its own session. True only when it matched a row."""
    try:
        async with _health_session_factory() as session:
            try:
                stmt = update(PlatformConnection).where(
                    PlatformConnection.client_id == client_id,
                    PlatformConnection.platform == platform,
                )
                if loaded_updated_at is not _UNSET:
                    # Race guard: only the credentials the caller loaded. A fresh
                    # reconnect bumps updated_at, so an old token's failure never
                    # marks the new connection.
                    stmt = stmt.where(PlatformConnection.updated_at == loaded_updated_at)
                if reason_in is not None:
                    stmt = stmt.where(PlatformConnection.reconnect_reason.in_(reason_in))
                result = await session.execute(stmt.values(**values))
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return int(result.rowcount or 0) > 0
    except Exception:
        logger.warning(
            "Could not %s for client=%s platform=%s", action, client_id, platform, exc_info=True
        )
        return False


async def mark_reconnect_needed(
    client_id: uuid.UUID,
    platform: str,
    reason: str,
    *,
    loaded_updated_at: datetime,
) -> bool:
    """Mark a connection as needing a new sign-in (``refresh_failed``, ``signed_out``).

    Applies only while the row's ``updated_at`` still equals the one the
    publish or refresh loaded.
    """
    return await _own_session_update(
        client_id,
        platform,
        {"reconnect_reason": reason, "reconnect_marked_at": datetime.now(timezone.utc)},
        f"mark reconnect needed ({reason})",
        loaded_updated_at=loaded_updated_at,
    )


async def clear_reconnect_mark(
    client_id: uuid.UUID,
    platform: str,
    *,
    loaded_updated_at: datetime,
) -> bool:
    """A publish with these credentials succeeded: clear a ``refresh_failed`` or ``signed_out`` mark."""
    return await _own_session_update(
        client_id,
        platform,
        {"reconnect_reason": None, "reconnect_marked_at": None},
        "clear the reconnect mark",
        loaded_updated_at=loaded_updated_at,
        reason_in=RECONNECT_CLEARABLE_ON_SUCCESS,
    )
