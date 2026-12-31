"""Daily check of the connected YouTube channels (story 32-4).

Google's rules: what we keep about a channel is refreshed or deleted within 30 days, and
goes when the person takes our access away. So once a day each channel's name is read again.

- Access that is gone marks the connection, and one that stays marked for ``DELETE_AFTER`` is
  deleted. Gone means: Google says so, the channel or its account is closed, or our stored
  credential cannot be used. An outage, a limit or a wrong key of ours marks nothing.
- The addresses of upload sessions that nobody needs any more go too (story 32-5).
- Whatever the reason, a connection whose channel was not read for ``KEEP_UNREAD`` is deleted.
  This also runs without our Google keys, when no channel can be read.
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import delete, select, update

from app.core.sentry import error_place
from app.db.connection import async_session_factory
from app.db.repositories.models import Client, PlatformConnection, utcnow
from app.db.repositories.platform_connections import mark_reconnect_needed
from app.integrations import youtube_auth
from app.integrations.youtube_auth import GoogleError
from app.services import youtube_connection, youtube_publish
from app.services.connection_health import RECONNECT_REFRESH_FAILED, parse_scopes

logger = logging.getLogger(__name__)

DELETE_AFTER = timedelta(days=14)
#: Two days inside Google's 30: a day for the next check, and one to spare.
KEEP_UNREAD = timedelta(days=28)
#: Google's names for "this account or channel will not answer again". Names we do not know change nothing.
_LASTING_REFUSALS = frozenset({
    "insufficientPermissions", "channelClosed", "channelSuspended", "youtubeSignupRequired",
    "authenticatedUserAccountClosed", "authenticatedUserAccountSuspended",
})


async def check_youtube_connections() -> None:
    """APScheduler entry point."""
    async with async_session_factory() as db:
        found = await db.execute(
            select(PlatformConnection.id).where(PlatformConnection.platform == youtube_connection.PLATFORM)
        )
        ids = [row[0] for row in found.all()]
    for connection_id in ids:
        try:
            await _check(connection_id)
        except Exception as e:  # one connection never stops the others
            logger.error("YouTube check of connection %s failed: %s", connection_id, error_place(e))
    try:
        async with async_session_factory() as db:
            await youtube_publish.forget_old_sessions(db)
    except Exception as e:
        logger.error("Old YouTube upload sessions could not be removed: %s", error_place(e))


async def _check(connection_id: uuid.UUID) -> None:
    # No session is open while Google answers. Every write below counts only for the row read here.
    async with async_session_factory() as db:
        connection = await db.get(PlatformConnection, connection_id)
    if connection is None:
        return
    credential = youtube_connection.read_credential(connection.encrypted_credentials)
    if youtube_connection.is_on():
        try:
            if await _read_again(connection, credential):
                return
        except Exception as e:  # nor does it stop the rule below
            logger.error("YouTube check of connection %s failed: %s", connection_id, error_place(e))
    if _age(_last_read(connection, credential)) >= KEEP_UNREAD and await _delete(connection, credential):
        logger.error(
            "YouTube connection %s deleted: its channel was not read for %s days", connection_id, KEEP_UNREAD.days
        )


async def _read_again(connection: PlatformConnection, credential: Optional[dict[str, Any]]) -> bool:
    """True when the channel was read."""
    if credential is None or not credential.get("refresh_token"):
        await _access_is_gone(connection, credential)
        return False
    try:
        tokens = await youtube_auth.refresh_access_token(credential["refresh_token"])
        channel = await youtube_auth.read_own_channel(tokens.access_token)
    except GoogleError as e:
        if e.name == "invalid_grant" or (e.name in _LASTING_REFUSALS and not e.unreachable):
            await _access_is_gone(connection, credential)
        else:
            logger.warning("YouTube check of connection %s: %s", connection.id, e.message)
        return False
    if channel is None or channel.id != credential.get("channel_id"):
        # The channel was deleted: nothing to post to, and nothing we may keep.
        await _access_is_gone(connection, credential)
        return False
    scopes = parse_scopes(tokens.scope)
    await _write(update(PlatformConnection).values(
        encrypted_credentials=youtube_connection.credential_with(credential, tokens, channel),
        updated_at=utcnow(),
        reconnect_reason=None,
        reconnect_marked_at=None,
        **({"granted_scopes": scopes} if scopes else {}),
    ), connection)
    return True


async def _access_is_gone(connection: PlatformConnection, credential: Optional[dict[str, Any]]) -> None:
    marked_at = connection.reconnect_marked_at
    if connection.reconnect_reason != RECONNECT_REFRESH_FAILED or marked_at is None:
        await mark_reconnect_needed(
            connection.client_id, youtube_connection.PLATFORM, RECONNECT_REFRESH_FAILED,
            loaded_updated_at=connection.updated_at,
        )
    elif _age(marked_at) >= DELETE_AFTER and await _delete(connection, credential):
        logger.info(
            "YouTube connection %s deleted: it needed a new sign-in for %s days", connection.id, DELETE_AFTER.days
        )


def _last_read(connection: PlatformConnection, credential: Optional[dict[str, Any]]) -> datetime:
    """When the channel was last read. A credential nobody can read tells no time: then the last
    change of the row, which only a sign-in, a check or an answer to a readable one makes."""
    try:
        return datetime.fromisoformat((credential or {})["channel_read_at"])
    except (KeyError, TypeError, ValueError):
        return connection.updated_at


def _age(moment: datetime) -> timedelta:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - moment


async def _delete(connection: PlatformConnection, credential: Optional[dict[str, Any]]) -> bool:
    """Delete the row, then end what is left of its access. False when somebody changed it meanwhile."""
    async with async_session_factory() as db:
        user_id = await db.scalar(select(Client.user_id).where(Client.id == connection.client_id))
    if not await _write(delete(PlatformConnection), connection):
        return False
    token = (credential or {}).get("refresh_token")
    if token and user_id:
        # The channel may be gone while its Google account serves another Client.
        async with async_session_factory() as db:
            await youtube_connection.end_unused_grant(db, user_id, token)
    return True


async def _write(statement, connection: PlatformConnection) -> bool:
    async with async_session_factory() as db:
        result = await db.execute(
            statement
            .where(PlatformConnection.id == connection.id, PlatformConnection.updated_at == connection.updated_at)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
    return result.rowcount > 0
