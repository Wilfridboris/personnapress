"""Whether the account of a signed-in person still exists.

A session is a signed cookie that is good for days, so by itself it outlives its
account. Every request asks here. The answer "yes" is kept for some minutes, as
the database is far away. ``end_sessions`` takes it back the moment an account is
deleted: the service is one process, so nobody else holds an old answer.
"""
import time
import uuid

from sqlalchemy import select

from app.db import connection
from app.db.repositories.models import User

DELETED_EMAIL_DOMAIN = "@anonymized.invalid"  # of the row a deleted account leaves

_KEEP_SECONDS = 300
_KEEP_AT_MOST = 10_000

_open_until: dict[uuid.UUID, float] = {}
_ended: set[uuid.UUID] = set()


async def account_is_open(user_id: uuid.UUID) -> bool:
    if user_id in _ended:
        return False
    if _open_until.get(user_id, 0.0) > time.monotonic():
        return True
    async with connection.AsyncSessionLocal() as db:
        email = (await db.execute(select(User.email).where(User.id == user_id))).scalar_one_or_none()
    # Read again: the account may have been deleted while the database answered.
    if email is None or email.endswith(DELETED_EMAIL_DOMAIN) or user_id in _ended:
        _open_until.pop(user_id, None)
        return False
    if len(_open_until) >= _KEEP_AT_MOST:
        _open_until.clear()
    _open_until[user_id] = time.monotonic() + _KEEP_SECONDS
    return True


def end_sessions(user_id: uuid.UUID) -> None:
    """Call it after the commit that deleted the account."""
    _ended.add(user_id)
    _open_until.pop(user_id, None)
