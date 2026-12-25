"""AgentToken repository: plain async functions over AsyncSession (Story 35-2).

An agent token is ``ppa_`` plus 32 random bytes. The raw value is returned once
by ``create_agent_token`` and never stored: lookups go through its SHA-256,
which is unique, so there is no prefix search and nothing to compare in Python.
"""

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import AgentToken, User, utcnow

TOKEN_PREFIX = "ppa_"
SCOPE_DRAFT = "draft"
SCOPE_FULL = "full"
AGENT_TOKEN_SCOPES = (SCOPE_DRAFT, SCOPE_FULL)
#: Active tokens (not revoked, not expired) one user may hold.
MAX_ACTIVE_TOKENS = 20

_TOUCH_INTERVAL_SECONDS = 60
# ``token_urlsafe(32)`` is always 43 characters.
_TOKEN_SHAPE = re.compile(r"ppa_[A-Za-z0-9_-]{43}", re.ASCII)


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def looks_like_agent_token(token: str) -> bool:
    """Cheap shape check, so random bearer values never reach the database."""
    return bool(_TOKEN_SHAPE.fullmatch(token))


def _active(now: datetime):
    return (
        AgentToken.revoked_at.is_(None),
        or_(AgentToken.expires_at.is_(None), AgentToken.expires_at > now),
    )


async def create_agent_token(
    session: AsyncSession,
    user_id: uuid.UUID,
    name: str,
    scope: str = SCOPE_DRAFT,
    expires_at: Optional[datetime] = None,
) -> tuple[AgentToken, str]:
    """Create a token. Returns (record, raw token); the raw token is shown once."""
    token = generate_token()
    record = AgentToken(
        user_id=user_id,
        name=name,
        token_prefix=token[:8],
        token_hash=hash_token(token),
        scope=scope,
        expires_at=expires_at,
    )
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return record, token


async def list_agent_tokens(session: AsyncSession, user_id: uuid.UUID) -> list[AgentToken]:
    """Every token of the user, newest first: active, expired and revoked."""
    result = await session.execute(
        select(AgentToken).where(AgentToken.user_id == user_id).order_by(AgentToken.created_at.desc())
    )
    return list(result.scalars().all())


async def count_active_agent_tokens(session: AsyncSession, user_id: uuid.UUID) -> int:
    result = await session.execute(
        select(func.count()).select_from(AgentToken).where(AgentToken.user_id == user_id, *_active(utcnow()))
    )
    return int(result.scalar_one())


async def get_user_agent_token(
    session: AsyncSession, user_id: uuid.UUID, token_id: uuid.UUID
) -> Optional[AgentToken]:
    result = await session.execute(
        select(AgentToken).where(AgentToken.id == token_id, AgentToken.user_id == user_id)
    )
    return result.scalar_one_or_none()


async def get_active_agent_token(session: AsyncSession, token_hash: str) -> Optional[AgentToken]:
    """The usable token with this hash (see ``hash_token``): not revoked, not expired, its user verified.

    A deleted account keeps an anonymized users row with no way to sign in, so
    such a user never matches (its tokens are deleted with the account too).
    """
    result = await session.execute(
        select(AgentToken)
        .join(User, User.id == AgentToken.user_id)
        .where(AgentToken.token_hash == token_hash, User.verified.is_(True), *_active(utcnow()))
        .where(or_(User.hashed_password.is_not(None), User.google_sub.is_not(None)))
    )
    return result.scalar_one_or_none()


async def agent_token_exists(session: AsyncSession, token_hash: str) -> bool:
    """True for every token we gave out and still list, working or not."""
    found = await session.execute(select(AgentToken.id).where(AgentToken.token_hash == token_hash))
    return found.scalar_one_or_none() is not None


async def revoke_agent_token(session: AsyncSession, record: AgentToken) -> AgentToken:
    if record.revoked_at is None:
        record.revoked_at = utcnow()
        session.add(record)
        await session.flush()
    return record


async def revoke_user_agent_tokens(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Revoke every token of the user (caller commits)."""
    await session.execute(
        update(AgentToken)
        .where(AgentToken.user_id == user_id, AgentToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
        .execution_options(synchronize_session=False)
    )


def needs_touch(record: AgentToken) -> bool:
    """True when ``last_used_at`` is over a minute old (or never set)."""
    return record.last_used_at is None or utcnow() - record.last_used_at >= timedelta(
        seconds=_TOUCH_INTERVAL_SECONDS
    )


async def touch_last_used(session: AsyncSession, token_id: uuid.UUID) -> None:
    await session.execute(
        update(AgentToken)
        .where(AgentToken.id == token_id)
        .values(last_used_at=utcnow())
        .execution_options(synchronize_session=False)
    )
