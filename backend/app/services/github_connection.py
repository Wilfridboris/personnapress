"""The stored GitHub credential of a Client (story 36-3).

GitHub is slow, so what was read before asking it can be old when the answer
comes. A change therefore re-reads the row under a lock and touches only its own
fields, and only while the connection is still to the same installation.
"""
import json
import logging
import uuid
from collections.abc import Callable
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_credential, encrypt_credential
from app.db.repositories.models import PlatformConnection, utcnow

logger = logging.getLogger(__name__)


async def _locked(db: AsyncSession, client_id: uuid.UUID) -> tuple[Optional[PlatformConnection], Optional[dict]]:
    result = await db.execute(
        select(PlatformConnection)
        .where(PlatformConnection.client_id == client_id, PlatformConnection.platform == "github_pages")
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    row = result.scalar_one_or_none()
    if row is None:
        return None, None
    try:
        return row, json.loads(decrypt_credential(row.encrypted_credentials))
    except Exception:
        logger.warning("Unreadable GitHub credential of client %s", client_id)
        return row, None


async def lock_github_credential(db: AsyncSession, client_id: uuid.UUID) -> Optional[dict]:
    """The credential as it is now, locked until the caller commits. None: no readable one."""
    return (await _locked(db, client_id))[1]


async def change_github_credential(
    db: AsyncSession, client_id: uuid.UUID, installation_id: Any, fields: dict[str, Any],
    *, first: Optional[Callable[[dict], None]] = None,
) -> Optional[dict]:
    """Set ``fields`` and commit. ``first`` may change the locked credential before that. None, and nothing is written, when the connection is
    gone or now belongs to another installation."""
    row, cred = await _locked(db, client_id)
    if row is None or cred is None or str(cred.get("installation_id")) != str(installation_id):
        await db.commit()  # ends the lock; a rollback would expire the caller's rows
        return None
    if first is not None:
        first(cred)
    cred.update(fields)
    row.encrypted_credentials = encrypt_credential(json.dumps(cred))
    row.updated_at = utcnow()
    db.add(row)
    await db.commit()
    return cred
