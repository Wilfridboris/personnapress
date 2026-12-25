"""Sign-in for AI apps: apps, requests, connections and tokens (Story 35-5).

Plain async functions over AsyncSession. Every secret (the ticket in the link,
the browser's cookie value, the code and the tokens) is 32 random bytes. The
raw value is returned once and only its SHA-256 is stored.

Rows are locked in one order: the user, then the request, then the connection.
A password reset holds the user row, so it is seen before or after an Allow or
a code exchange, never in between.
"""
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Optional

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.repositories.agent_tokens import hash_token
from app.db.repositories.models import OAuthApp, OAuthConnection, OAuthRequest, OAuthToken, User, utcnow

#: Shown on the AI agents page too: ``MAX_CONNECTED_APPS`` and
#: ``CONNECTION_UNUSED_DAYS`` in frontend/lib/aiAgents.ts.
MAX_CONNECTED_APPS = 20
CONNECTION_UNUSED_DAYS = 90

REQUEST_LIFETIME = timedelta(minutes=10)
CODE_LIFETIME = timedelta(minutes=1)
ACCESS_TOKEN_LIFETIME = timedelta(hours=1)
#: A replaced refresh token still works this long, for an answer lost on the way.
REPLACED_REFRESH_LIFETIME = timedelta(minutes=2)
#: Of one connection. An app needs one an hour; more leaves room for restarts and lost answers.
REFRESHES_PER_HOUR = 60
#: Apps nobody has connected. Registration is open, so their number has a limit.
MAX_UNCONNECTED_APPS = 10_000

# How long rows stay (``clean_up``). Privacy states the first three.
REQUEST_KEPT = timedelta(days=1)
ENDED_CONNECTION_KEPT = timedelta(days=30)
UNUSED_CONNECTION_KEPT = timedelta(days=CONNECTION_UNUSED_DAYS) + ENDED_CONNECTION_KEPT
UNDECIDED_REQUEST_KEPT = timedelta(hours=1)
#: After its last connection was deleted, and for an app nobody ever connected. Some apps keep the id they got
#: from us for good, and one we forgot cannot sign in until the person removes it from the app and adds it again.
DISCONNECTED_APP_KEPT = timedelta(days=30)
UNCONNECTED_APP_KEPT = timedelta(days=90)
#: Long, because two windows of one app can each hold a token of their own.
OVERTAKEN_REFRESH_KEPT = timedelta(days=30)

ACCESS, REFRESH = "access", "refresh"
_PREFIXES = {ACCESS: "ppo_", REFRESH: "ppr_"}
_ACCESS_SHAPE = re.compile(r"ppo_[A-Za-z0-9_-]{43}", re.ASCII)


def looks_like_access_token(token: str) -> bool:
    return bool(_ACCESS_SHAPE.fullmatch(token))


def _secret() -> str:
    return secrets.token_urlsafe(32)


async def lock_user(session: AsyncSession, user_id: uuid.UUID) -> Optional[User]:
    """The user row, locked and read again."""
    return (await session.execute(
        select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
    )).scalar_one_or_none()


def may_sign_in(user: Optional[User]) -> bool:
    """False for a missing user and for the anonymized row a deleted account leaves."""
    return user is not None and bool(user.hashed_password or user.google_sub)


# ── Apps ─────────────────────────────────────────────────────────────────────


async def create_app(
    session: AsyncSession, app_id: uuid.UUID, name: Optional[str], redirect_uris: list[str], auth_method: str
) -> None:
    waiting = (await session.execute(
        select(func.count()).select_from(OAuthApp).where(OAuthApp.connected_at.is_(None))
    )).scalar_one()
    if waiting >= MAX_UNCONNECTED_APPS:
        # A flood pushes out the oldest, not the person who is connecting now.
        oldest = (await session.execute(
            select(OAuthApp.id).where(OAuthApp.connected_at.is_(None))
            .order_by(OAuthApp.created_at).limit(waiting - MAX_UNCONNECTED_APPS + max(1, MAX_UNCONNECTED_APPS // 20))
        )).scalars().all()
        await _delete_apps(session, oldest)
    session.add(OAuthApp(id=app_id, name=name, redirect_uris=redirect_uris, auth_method=auth_method))
    await session.flush()


async def _delete_apps(session: AsyncSession, app_ids: list[uuid.UUID]) -> None:
    """Delete apps without a connection, except any somebody is connecting at this moment."""
    app_ids = list((await session.execute(
        select(OAuthApp.id).where(
            OAuthApp.id.in_(app_ids), ~exists().where(OAuthConnection.app_id == OAuthApp.id),
            ~exists().where(OAuthRequest.app_id == OAuthApp.id, or_(
                OAuthRequest.decided_at.is_not(None), OAuthRequest.created_at > utcnow() - REQUEST_LIFETIME,
            )),
        ).with_for_update(skip_locked=True)
    )).scalars().all())
    if app_ids:
        await session.execute(delete(OAuthRequest).where(OAuthRequest.app_id.in_(app_ids)))
        await session.execute(delete(OAuthApp).where(OAuthApp.id.in_(app_ids)))


async def get_app(session: AsyncSession, app_id: uuid.UUID) -> Optional[OAuthApp]:
    return await session.get(OAuthApp, app_id)


# ── Requests ─────────────────────────────────────────────────────────────────


async def open_request(
    session: AsyncSession, app_id: uuid.UUID, redirect_uri: str, redirect_uri_sent: bool,
    state: Optional[str], code_challenge: str,
) -> str:
    """Keep what an app asked for. Returns the ticket for the link to the consent page."""
    ticket = _secret()
    session.add(OAuthRequest(
        app_id=app_id, ticket_hash=hash_token(ticket), redirect_uri=redirect_uri,
        redirect_uri_sent=redirect_uri_sent, state=state, code_challenge=code_challenge,
    ))
    await session.flush()
    return ticket


def is_open(request: OAuthRequest) -> bool:
    return request.decided_at is None and request.created_at > utcnow() - REQUEST_LIFETIME


async def claim_request(
    session: AsyncSession, ticket: str, browser_key: Optional[str]
) -> tuple[Literal["ok", "expired", "invalid"], Optional[str]]:
    """Tie the request to the first browser that opens its link.

    Returns that browser's own key. The link is dead for every other browser,
    so one seen in a log or a history cannot be used to answer the request with
    another account. The same browser may open it again.
    """
    request = (await session.execute(
        select(OAuthRequest).where(OAuthRequest.ticket_hash == hash_token(ticket))
    )).scalar_one_or_none()
    if request is None:
        return "invalid", None
    if request.browser_hash is not None:
        mine = browser_key is not None and secrets.compare_digest(request.browser_hash, hash_token(browser_key))
        return ("ok", browser_key) if mine else ("expired", None)
    if not is_open(request):
        return "expired", None
    key = _secret()
    taken = await session.execute(
        update(OAuthRequest).where(OAuthRequest.id == request.id, OAuthRequest.browser_hash.is_(None))
        .values(browser_hash=hash_token(key)).execution_options(synchronize_session=False)
    )
    return ("ok", key) if taken.rowcount == 1 else ("expired", None)


async def request_of_browser(session: AsyncSession, browser_key: str, *, lock: bool = False) -> Optional[OAuthRequest]:
    query = select(OAuthRequest).where(OAuthRequest.browser_hash == hash_token(browser_key))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return (await session.execute(query)).scalar_one_or_none()


async def allow_request(session: AsyncSession, request: OAuthRequest, user_id: uuid.UUID, scope: str) -> str:
    """Record the person's yes. Returns the code for the app; the caller holds the locks."""
    code = _secret()
    request.decided_at, request.user_id, request.scope = utcnow(), user_id, scope
    request.code_hash = hash_token(code)
    await session.flush()
    return code


async def cancel_request(session: AsyncSession, request: OAuthRequest) -> None:
    request.decided_at = utcnow()
    await session.flush()


async def request_of_code(
    session: AsyncSession, app_id: uuid.UUID, code: str
) -> Optional[OAuthRequest]:
    return (await session.execute(
        select(OAuthRequest).where(OAuthRequest.code_hash == hash_token(code), OAuthRequest.app_id == app_id)
    )).scalar_one_or_none()


# ── Connections ──────────────────────────────────────────────────────────────


class TooManyRefreshes(Exception):
    """This connection fetched its share of tokens. It keeps its access and may go on in ``wait`` seconds."""

    def __init__(self, wait: int):
        super().__init__()
        self.wait = wait


@dataclass(frozen=True)
class Tokens:
    """A new pair. The raw values are here and nowhere else."""

    access: str
    refresh: str
    scope: str


def _in_use(now: datetime):
    """Not ended, and used (or made) in the last 90 days."""
    return (
        OAuthConnection.ended_at.is_(None),
        func.coalesce(OAuthConnection.last_used_at, OAuthConnection.created_at)
        > now - timedelta(days=CONNECTION_UNUSED_DAYS),
    )


def is_expired(connection: OAuthConnection) -> bool:
    return (connection.last_used_at or connection.created_at) <= utcnow() - timedelta(days=CONNECTION_UNUSED_DAYS)


async def count_connections(session: AsyncSession, user_id: uuid.UUID) -> int:
    return int((await session.execute(
        select(func.count()).select_from(OAuthConnection).where(OAuthConnection.user_id == user_id, *_in_use(utcnow()))
    )).scalar_one())


async def list_connections(session: AsyncSession, user_id: uuid.UUID) -> list[OAuthConnection]:
    """The connections that have access and the expired ones, newest first."""
    return list((await session.execute(
        select(OAuthConnection).where(OAuthConnection.user_id == user_id, OAuthConnection.ended_at.is_(None))
        .order_by(OAuthConnection.created_at.desc())
    )).scalars().all())


async def _new_tokens(session: AsyncSession, connection: OAuthConnection) -> Tokens:
    raw = {kind: prefix + _secret() for kind, prefix in _PREFIXES.items()}
    session.add_all([
        OAuthToken(connection_id=connection.id, kind=kind, token_hash=hash_token(token)) for kind, token in raw.items()
    ])
    await session.flush()
    return Tokens(access=raw[ACCESS], refresh=raw[REFRESH], scope=connection.scope)


async def exchange_code(session: AsyncSession, request: OAuthRequest) -> Optional[Tokens]:
    """The first tokens for a code, once, and with them the connection.

    None when the code does not work any more. Using it a second time ends the
    access it made. The caller has checked the app, the address and the PKCE
    verifier, and commits either way.
    """
    user = None
    if request.code_used_at is None:
        user = await lock_user(session, request.user_id)
        request = (await session.execute(
            select(OAuthRequest).where(OAuthRequest.id == request.id).with_for_update()
            .execution_options(populate_existing=True)
        )).scalar_one_or_none()
        if request is None:
            return None
    if request.code_used_at is not None:
        if request.connection_id is not None:
            await end_connection(session, request.connection_id)
        return None
    request.code_used_at = utcnow()
    await session.flush()
    if (
        request.decided_at <= utcnow() - CODE_LIFETIME
        or not may_sign_in(user) or not user.verified
        or await count_connections(session, user.id) >= MAX_CONNECTED_APPS
    ):
        return None
    app = (await session.execute(select(OAuthApp).where(OAuthApp.id == request.app_id).with_for_update())).scalar_one()
    app.connected_at = utcnow()
    connection = OAuthConnection(
        user_id=user.id, app_id=app.id, name=app.name, redirect_uri=request.redirect_uri, scope=request.scope,
    )
    session.add(connection)
    await session.flush()
    request.connection_id = connection.id
    return await _new_tokens(session, connection)


async def find_refresh_token(
    session: AsyncSession, app_id: uuid.UUID, token: str
) -> Optional[tuple[OAuthToken, OAuthConnection]]:
    row = (await session.execute(
        select(OAuthToken, OAuthConnection)
        .join(OAuthConnection, OAuthConnection.id == OAuthToken.connection_id)
        .where(
            OAuthToken.token_hash == hash_token(token), OAuthToken.kind == REFRESH, OAuthConnection.app_id == app_id,
        )
    )).one_or_none()
    return None if row is None else (row[0], row[1])


async def _refresh_wait(session: AsyncSession, connection: OAuthConnection) -> int:
    """Seconds until this connection may refresh again, 0 for now. The caller holds the connection's lock."""
    now, hour = utcnow(), timedelta(hours=1)
    # Each refresh made one refresh token. The first of a connection came with the code.
    limit = REFRESHES_PER_HOUR + (1 if connection.created_at > now - hour else 0)
    made = (await session.execute(
        select(OAuthToken.created_at).where(
            OAuthToken.connection_id == connection.id, OAuthToken.kind == REFRESH, OAuthToken.created_at > now - hour,
        ).order_by(OAuthToken.created_at.desc()).limit(limit)
    )).scalars().all()
    return 0 if len(made) < limit else int((made[-1] + hour - now).total_seconds()) + 1


async def exchange_refresh_token(session: AsyncSession, token_id: uuid.UUID, connection_id: uuid.UUID) -> Optional[Tokens]:
    """A new pair at the connection's own level, or None (caller commits either way).

    A token replaced over two minutes ago was copied, or the app that holds it
    was: the connection ends. Accepted risk: when a thief and the app both use
    one token within those two minutes, each gets a line of tokens of its own
    and nothing notices, until the person disconnects the app.

    Raises ``TooManyRefreshes`` over the limit, with nothing changed.
    """
    connection = (await session.execute(
        select(OAuthConnection).where(OAuthConnection.id == connection_id).with_for_update()
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()
    token = await session.get(OAuthToken, token_id, populate_existing=True)
    if connection is None or token is None or connection.ended_at is not None or is_expired(connection):
        return None
    if token.replaced_at is not None and token.replaced_at <= utcnow() - REPLACED_REFRESH_LIFETIME:
        await end_connection(session, connection.id)
        return None
    user = await session.get(User, connection.user_id, populate_existing=True)
    if not may_sign_in(user) or not user.verified:
        return None
    wait = await _refresh_wait(session, connection)
    if wait:
        raise TooManyRefreshes(wait)
    token.replaced_at = token.replaced_at or utcnow()
    return await _new_tokens(session, connection)


@dataclass(frozen=True)
class Access:
    """An access token somebody was given, with its connection. ``works`` says if it opens anything now."""

    connection: OAuthConnection
    expires_at: datetime
    works: bool


async def find_access(session: AsyncSession, token_hash: str) -> Optional[Access]:
    row = (await session.execute(
        select(OAuthToken, OAuthConnection, User)
        .join(OAuthConnection, OAuthConnection.id == OAuthToken.connection_id)
        .join(User, User.id == OAuthConnection.user_id)
        .where(OAuthToken.token_hash == token_hash, OAuthToken.kind == ACCESS)
    )).one_or_none()
    if row is None:
        return None
    token, connection, user = row
    expires_at = token.created_at + ACCESS_TOKEN_LIFETIME
    works = (
        expires_at > utcnow() and connection.ended_at is None and not is_expired(connection)
        and user.verified and may_sign_in(user)
    )
    return Access(connection, expires_at, works)


async def touch_connection(session: AsyncSession, connection_id: uuid.UUID) -> None:
    await session.execute(
        update(OAuthConnection).where(OAuthConnection.id == connection_id).values(last_used_at=utcnow())
        .execution_options(synchronize_session=False)
    )


async def end_connection(
    session: AsyncSession, connection_id: uuid.UUID, user_id: Optional[uuid.UUID] = None
) -> bool:
    """Take the access away. False when there is no such connection (of this user)."""
    owned = [OAuthConnection.id == connection_id]
    if user_id is not None:
        owned.append(OAuthConnection.user_id == user_id)
    ended = await session.execute(
        update(OAuthConnection).where(*owned)
        .values(ended_at=func.coalesce(OAuthConnection.ended_at, utcnow()))
        .execution_options(synchronize_session=False)
    )
    return ended.rowcount == 1


async def end_user_connections(session: AsyncSession, user_id: uuid.UUID) -> None:
    """End every connection of the user, and every code an app has not used yet (caller commits)."""
    await session.execute(
        update(OAuthRequest).where(OAuthRequest.user_id == user_id, OAuthRequest.code_used_at.is_(None))
        .values(code_used_at=utcnow()).execution_options(synchronize_session=False)
    )
    await session.execute(
        update(OAuthConnection).where(OAuthConnection.user_id == user_id, OAuthConnection.ended_at.is_(None))
        .values(ended_at=utcnow()).execution_options(synchronize_session=False)
    )


async def delete_user_connections(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Delete every trace of the user's connections (caller commits)."""
    await lock_user(session, user_id)
    connection_ids = (await session.execute(
        select(OAuthConnection.id).where(OAuthConnection.user_id == user_id).with_for_update()
    )).scalars().all()
    await session.execute(delete(OAuthRequest).where(
        or_(OAuthRequest.user_id == user_id, OAuthRequest.connection_id.in_(connection_ids))
    ))
    await _delete_connections(session, connection_ids)


async def _delete_connections(session: AsyncSession, connection_ids: list[uuid.UUID]) -> None:
    if connection_ids:
        await session.execute(delete(OAuthToken).where(OAuthToken.connection_id.in_(connection_ids)))
        await session.execute(
            update(OAuthRequest).where(OAuthRequest.connection_id.in_(connection_ids)).values(connection_id=None)
            .execution_options(synchronize_session=False)
        )
        app_ids = (await session.execute(
            select(OAuthConnection.app_id).where(OAuthConnection.id.in_(connection_ids)).distinct()
        )).scalars().all()
        await session.execute(delete(OAuthConnection).where(OAuthConnection.id.in_(connection_ids)))
        # Counts from here if it was the last one. In one order, for two deletions at a time.
        for app_id in sorted(app_ids):
            await session.execute(update(OAuthApp).where(OAuthApp.id == app_id).values(connected_at=utcnow())
                                  .execution_options(synchronize_session=False))


# ── Clean-up ─────────────────────────────────────────────────────────────────

_BATCH = 1000


async def clean_up(session: AsyncSession) -> None:
    """Delete what no longer serves a purpose (caller commits).

    - requests a day after they were made, and those nobody answered after an hour;
    - connections 30 days after they ended or expired, with their tokens;
    - refresh tokens 90 days after they were replaced (until then a second use is noticed);
    - refresh tokens never used, 30 days after a newer one was used: siblings
      from a repeated request. An app that holds one token never loses it: that
      one always came after the last one it used, however long the app is quiet.
      When two windows of an app each kept their own, the one that stays quiet
      that long while the other goes on has to sign in again;
    - access tokens after a week, except a connection's newest: an app coming
      back after a long time is told "expired" and is not taken for a guess;
    - apps 30 days after their last connection was deleted, and 90 days after
      they registered when nobody ever connected them.
    """
    now = utcnow()
    await session.execute(delete(OAuthRequest).where(or_(
        OAuthRequest.created_at < now - REQUEST_KEPT,
        and_(OAuthRequest.decided_at.is_(None), OAuthRequest.created_at < now - UNDECIDED_REQUEST_KEPT),
    )))

    unused = func.coalesce(OAuthConnection.last_used_at, OAuthConnection.created_at)
    gone = (await session.execute(
        select(OAuthConnection.id).where(or_(
            OAuthConnection.ended_at < now - ENDED_CONNECTION_KEPT, unused < now - UNUSED_CONNECTION_KEPT,
        )).limit(_BATCH).with_for_update(skip_locked=True)
    )).scalars().all()
    await _delete_connections(session, list(gone))

    newer = aliased(OAuthToken)
    await session.execute(delete(OAuthToken).where(or_(
        OAuthToken.replaced_at < now - timedelta(days=CONNECTION_UNUSED_DAYS),
        and_(
            OAuthToken.kind == ACCESS, OAuthToken.created_at < now - timedelta(days=7),
            exists().where(
                newer.connection_id == OAuthToken.connection_id, newer.kind == ACCESS,
                newer.created_at > OAuthToken.created_at,
            ),
        ),
        and_(
            OAuthToken.kind == REFRESH, OAuthToken.replaced_at.is_(None),
            exists().where(
                newer.connection_id == OAuthToken.connection_id, newer.kind == REFRESH,
                newer.created_at > OAuthToken.created_at, newer.replaced_at < now - OVERTAKEN_REFRESH_KEPT,
            ),
        ),
    )).execution_options(synchronize_session=False))

    unused_apps = (await session.execute(
        select(OAuthApp.id).where(
            ~exists().where(OAuthConnection.app_id == OAuthApp.id), or_(
                OAuthApp.connected_at < now - DISCONNECTED_APP_KEPT,
                and_(OAuthApp.connected_at.is_(None), OAuthApp.created_at < now - UNCONNECTED_APP_KEPT),
            ),
        ).limit(_BATCH)
    )).scalars().all()
    await _delete_apps(session, list(unused_apps))
