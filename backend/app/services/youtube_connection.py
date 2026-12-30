"""A Client's YouTube channel: connect, answer "made for kids", disconnect (story 32-4).

Ending an access at Google ends the whole grant of that Google account for our app, not
one token. So it happens only when no other Client of the same user has the channel, and a
sign-in that fails ends the new grant only when the user has no YouTube connection at all.

Two limits we accept:
- Ending a grant also ends it for another PersonPress user who connected the same Google
  account. Their card shows "Reconnect needed" after the next daily check. We never reveal
  that such a user exists.
- When two Clients share a channel through two different Google accounts, disconnecting the
  first keeps the grant of its account: we do not know which Google account is behind a token.
"""
import asyncio
import json
import logging
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decrypt_credential, encrypt_credential
from app.db.repositories.models import Client, PlatformConnection, User, utcnow
from app.db.repositories.platform_connections import upsert_connection
from app.integrations import youtube_auth
from app.integrations.youtube_auth import Channel, GoogleError, GoogleTokens
from app.services.connection_health import (
    YOUTUBE_READ_SCOPE,
    YOUTUBE_UPLOAD_SCOPE,
    expiry_from_expires_in,
    parse_scopes,
)

logger = logging.getLogger(__name__)

PLATFORM = "youtube"
#: For all the grants of a deleted Client or account together.
END_GRANTS_SECONDS = 15.0

NOT_AVAILABLE = "Connecting YouTube is not available yet."
_FALLBACK = "YouTube connection failed. Try again."
_NO_CHANNEL = (
    "This Google account has no YouTube channel. Create one on YouTube, or connect again with another account."
)
_NOT_ALLOWED = "Google did not let PersonPress see your YouTube channel. Connect again and tick both boxes."
_NO_LASTING_ACCESS = "Google did not give PersonPress lasting access. Try connecting again."
_NOT_REACHED = "PersonPress could not reach YouTube. Try connecting again."
_PLAIN_REFUSALS = {"invalid_grant": "the sign-in expired or was already used"}

#: revoked: Google confirmed. kept: another Client uses the channel, so Google was not asked.
GoogleAnswer = Literal["revoked", "kept", "not_confirmed"]


class YouTubeConnectionError(Exception):
    """``message`` is for the person, and never quotes Google."""

    def __init__(self, status_code: int, code: str, message: str):
        self.status_code, self.code, self.message = status_code, code, message
        super().__init__(code)


def is_on() -> bool:
    return bool(settings.YOUTUBE_CLIENT_ID and settings.YOUTUBE_CLIENT_SECRET)


def redirect_uri() -> str:
    """Must be a redirect address of the Google OAuth client, letter for letter."""
    return f"{settings.APP_URL.rstrip('/')}/api/auth/youtube/callback"


def authorize_url(state: str, code_challenge: str) -> str:
    return youtube_auth.AUTHORIZE_URL + "?" + urlencode({
        "client_id": settings.YOUTUBE_CLIENT_ID,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": f"{YOUTUBE_UPLOAD_SCOPE} {YOUTUBE_READ_SCOPE}",
        "access_type": "offline",
        # Google gives lasting access only when it asks again, and people have several accounts.
        "prompt": "consent select_account",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })


def read_credential(encrypted: str) -> Optional[dict[str, Any]]:
    try:
        found = json.loads(decrypt_credential(encrypted))
    except Exception:
        return None
    return found if isinstance(found, dict) else None


def credential_with(current: dict[str, Any], tokens: GoogleTokens, channel: Channel) -> str:
    """``current`` with what Google just said, and when, encrypted. Everything else in it stays."""
    expires_at = expiry_from_expires_in(tokens.expires_in)
    return encrypt_credential(json.dumps({
        **current,
        "refresh_token": tokens.refresh_token or current.get("refresh_token"),
        "access_token": tokens.access_token,
        "access_token_expires_at": expires_at.isoformat() if expires_at else None,
        "channel_id": channel.id,
        "channel_title": channel.title,
        "channel_handle": channel.handle,
        # The daily check deletes a connection whose channel was not read for too long.
        "channel_read_at": datetime.now(timezone.utc).isoformat(),
    }))


def _answer(credential: Optional[dict[str, Any]]) -> Optional[bool]:
    answer = (credential or {}).get("made_for_kids")
    return answer if isinstance(answer, bool) else None


def _channel_id(credential: Optional[dict[str, Any]]) -> Optional[str]:
    return (credential or {}).get("channel_id") or None


async def _lock_users(db: AsyncSession, *which) -> None:
    """One change of a user's YouTube connections at a time, until the caller commits. Without it
    two Clients that let go of one channel together would each see the other, and nobody would
    end the grant. Always taken before the locks on connections. Account delete already holds a
    stronger lock on the same row in the same transaction, so there this changes nothing."""
    await db.execute(select(User.id).where(*which).order_by(User.id).with_for_update(key_share=True))


async def _connections_of(db: AsyncSession, user_id: uuid.UUID, *, lock: bool = False) -> list[PlatformConnection]:
    """The YouTube connections of all the Clients of this user."""
    query = (
        select(PlatformConnection)
        .join(Client, Client.id == PlatformConnection.client_id)
        .where(Client.user_id == user_id, PlatformConnection.platform == PLATFORM)
        .order_by(PlatformConnection.id)
    )
    if lock:
        query = query.with_for_update(of=PlatformConnection).execution_options(populate_existing=True)
    return list((await db.execute(query)).scalars().all())


async def list_fields(db: AsyncSession, user_id: uuid.UUID, connection: PlatformConnection) -> dict[str, Any]:
    """What the Connections list says about a connected channel, on top of the common fields."""
    credential = read_credential(connection.encrypted_credentials)
    channel_id = _channel_id(credential)
    others = [c for c in await _connections_of(db, user_id) if c.client_id != connection.client_id]
    return {
        "channel_id": channel_id,
        "channel_title": (credential or {}).get("channel_title"),
        "channel_handle": (credential or {}).get("channel_handle"),
        "made_for_kids": _answer(credential),
        # Another Client of this user has the same channel: disconnecting keeps the access at Google.
        "channel_shared": channel_id is not None and channel_id in {
            _channel_id(read_credential(c.encrypted_credentials)) for c in others
        },
        "youtube_on_other_client": bool(others),
    }


def _refused(error: GoogleError) -> YouTubeConnectionError:
    plain = _PLAIN_REFUSALS.get(error.name) or error.name.replace("_", " ")
    if not plain:
        return YouTubeConnectionError(502, "YOUTUBE_FAILED", _FALLBACK)
    return YouTubeConnectionError(
        502, "YOUTUBE_REFUSED", f"Google refused the connection: {plain}. Try connecting again."
    )


async def _channel_behind(tokens: GoogleTokens) -> Channel | YouTubeConnectionError:
    """The channel this sign-in may be saved for, or why it may not."""
    scopes = parse_scopes(tokens.scope)
    if scopes is not None and YOUTUBE_READ_SCOPE not in scopes:
        return YouTubeConnectionError(422, "YOUTUBE_NOT_ALLOWED", _NOT_ALLOWED)
    if not tokens.refresh_token:
        return YouTubeConnectionError(422, "YOUTUBE_NO_LASTING_ACCESS", _NO_LASTING_ACCESS)
    try:
        channel = await youtube_auth.read_own_channel(tokens.access_token)
    except GoogleError as e:
        logger.warning("YouTube channel could not be read (%s): %s", e.status_code, e.message)
        if e.unreachable:
            return YouTubeConnectionError(502, "YOUTUBE_NOT_REACHED", _NOT_REACHED)
        if e.name == "insufficientPermissions":
            return YouTubeConnectionError(422, "YOUTUBE_NOT_ALLOWED", _NOT_ALLOWED)
        return _refused(e)
    return channel or YouTubeConnectionError(422, "YOUTUBE_NO_CHANNEL", _NO_CHANNEL)


async def connect(
    db: AsyncSession, user_id: uuid.UUID, client_id: uuid.UUID, code: str, code_verifier: str
) -> dict[str, Any]:
    """Save the channel of this sign-in. When it raises, nothing was saved, and the new access
    is ended unless it may be one in use."""
    await db.commit()  # holds no database connection while Google answers
    tokens, problem = None, None
    try:
        tokens = await youtube_auth.exchange_code(code, code_verifier, redirect_uri())
    except GoogleError as e:
        logger.warning("YouTube sign-in failed (%s): %s", e.status_code, e.message)
        problem = (
            YouTubeConnectionError(502, "YOUTUBE_NOT_REACHED", _NOT_REACHED) if e.unreachable else _refused(e)
        )
    if tokens is None:  # outside the except, so the error carries no frame that held the code
        raise problem
    try:
        return await _save(db, user_id, client_id, tokens)
    except Exception:
        await end_unused_grant(db, user_id, tokens.refresh_token or tokens.access_token)
        raise


async def end_unused_grant(db: AsyncSession, user_id: uuid.UUID, token: str) -> None:
    """End the access behind ``token`` when this user has no YouTube connection. Never raises.

    With a connection left it stays: it may be the same Google account, and the same grant.
    """
    try:
        await db.rollback()
        await _lock_users(db, User.id == user_id)
        in_use = bool(await _connections_of(db, user_id))
        await db.commit()
    except Exception as e:
        logger.warning("A YouTube access was not ended, its use is unknown: %s", type(e).__name__)
        return
    if not in_use:
        await youtube_auth.revoke_token(token)


async def _save(
    db: AsyncSession, user_id: uuid.UUID, client_id: uuid.UUID, tokens: GoogleTokens
) -> dict[str, Any]:
    found = await _channel_behind(tokens)
    if isinstance(found, YouTubeConnectionError):
        raise found
    await _lock_users(db, User.id == user_id)
    connections = await _connections_of(db, user_id, lock=True)
    owned = await db.execute(select(Client.id).where(Client.id == client_id, Client.user_id == user_id))
    if owned.scalar_one_or_none() is None:
        raise YouTubeConnectionError(404, "NOT_FOUND", "Client not found.")

    current = next((c for c in connections if c.client_id == client_id), None)
    before = read_credential(current.encrypted_credentials) if current else None
    same = _channel_id(before) == found.id
    answer = _answer(before) if same else None
    scopes = parse_scopes(tokens.scope)
    await upsert_connection(
        db, client_id, PLATFORM, credential_with({"made_for_kids": answer}, tokens, found),
        token_expires_at=None,  # renews itself
        granted_scopes=scopes,
        clear_reconnect=True,
    )
    can_upload = scopes is None or YOUTUBE_UPLOAD_SCOPE in scopes
    return {
        "can_upload": can_upload,
        "ask_made_for_kids": can_upload and answer is None,
        "channel_changed": _channel_id(before) is not None and not same,
    }


async def set_made_for_kids(
    db: AsyncSession, client_id: uuid.UUID, made_for_kids: bool, channel_id: Optional[str]
) -> dict[str, Any]:
    """``channel_id``: the channel the person was asked about. An answer never lands on another one."""
    result = await db.execute(
        select(PlatformConnection)
        .where(PlatformConnection.client_id == client_id, PlatformConnection.platform == PLATFORM)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    connection = result.scalar_one_or_none()
    credential = read_credential(connection.encrypted_credentials) if connection else None
    problem = None
    if connection is None:
        problem = YouTubeConnectionError(404, "NOT_FOUND", "Connection not found.")
    elif credential is None:
        problem = YouTubeConnectionError(409, "YOUTUBE_RECONNECT", "Reconnect YouTube first.")
    elif channel_id is not None and channel_id != _channel_id(credential):
        problem = YouTubeConnectionError(
            409, "YOUTUBE_CHANNEL_CHANGED", "Another channel is connected now. Answer again for this channel."
        )
    if problem:
        await db.commit()  # ends the lock
        raise problem
    credential["made_for_kids"] = made_for_kids
    connection.encrypted_credentials = encrypt_credential(json.dumps(credential))
    connection.updated_at = utcnow()
    db.add(connection)
    await db.commit()
    return {"made_for_kids": made_for_kids}


async def disconnect(db: AsyncSession, user_id: uuid.UUID, client_id: uuid.UUID) -> Optional[GoogleAnswer]:
    """Delete the connection, then end the access at Google. None: there was no connection."""
    await _lock_users(db, User.id == user_id)
    connections = await _connections_of(db, user_id, lock=True)
    connection = next((c for c in connections if c.client_id == client_id), None)
    if connection is None:
        await db.commit()
        return None
    encrypted = connection.encrypted_credentials
    channel_id = _channel_id(read_credential(encrypted))
    shared = channel_id is not None and any(
        _channel_id(read_credential(c.encrypted_credentials)) == channel_id for c in connections if c is not connection
    )
    await db.delete(connection)
    await db.commit()  # first: our copy goes, whatever Google says
    if shared:
        return "kept"
    return "revoked" if await _end_grant(encrypted) else "not_confirmed"


async def _end_grant(encrypted: str) -> bool:
    credential = read_credential(encrypted) or {}
    token = credential.get("refresh_token") or credential.get("access_token")
    return bool(token) and await youtube_auth.revoke_token(token)


async def grants_of_deleted_clients(db: AsyncSession, client_ids: Sequence[uuid.UUID]) -> list[str]:
    """Read before the delete, in its transaction: the credentials whose access ends with these Clients."""
    if not client_ids:
        return []
    owners = select(Client.user_id).where(Client.id.in_(client_ids))
    await _lock_users(db, User.id.in_(owners))
    result = await db.execute(
        select(PlatformConnection.client_id, PlatformConnection.encrypted_credentials)
        .join(Client, Client.id == PlatformConnection.client_id)
        .where(PlatformConnection.platform == PLATFORM, Client.user_id.in_(owners))
    )
    going, stay = [], set()
    for client_id, encrypted in result.all():
        if client_id in client_ids:
            going.append(encrypted)
        else:
            stay.add(_channel_id(read_credential(encrypted)))
    stay.discard(None)
    return [encrypted for encrypted in going if _channel_id(read_credential(encrypted)) not in stay]


async def end_grants(encrypted_credentials: Sequence[str]) -> None:
    if not encrypted_credentials:
        return
    tasks = [asyncio.create_task(_end_grant(encrypted)) for encrypted in encrypted_credentials]
    done, late = await asyncio.wait(tasks, timeout=END_GRANTS_SECONDS)
    for task in late:
        task.cancel()
    confirmed = sum(task.exception() is None and task.result() for task in done)
    if confirmed < len(tasks):
        logger.warning("Google did not confirm the end of YouTube access: %s of %s", len(tasks) - confirmed, len(tasks))
