"""Clip suggestion run counting on a real Postgres database (opt-in, local only).

Same rules as ``test_campaign_posts_postgres.py``: set ``TEST_POSTGRES_URL``.
"""
import uuid
from datetime import date, datetime, timezone

import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.repositories.models import ClipSuggestionUsage, User
from app.services.clipping.suggestion_usage import (
    record_suggestion_run,
    refund_suggestion_run,
    suggestion_runs_this_month,
)
from tests.db.test_campaign_posts_postgres import TEST_POSTGRES_URL, _require_local, needs_postgres

NOV = datetime(2026, 11, 20, tzinfo=timezone.utc)
DEC = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def account():
    engine = create_async_engine(_require_local(TEST_POSTGRES_URL), poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    user = User(email=f"usage-test-{uuid.uuid4()}@example.com")
    user_id = user.id
    try:
        async with sessions() as s:
            s.add(user)
            await s.commit()
        yield sessions, user_id
    finally:
        try:
            async with sessions() as s:
                await s.execute(sa.delete(ClipSuggestionUsage).where(ClipSuggestionUsage.user_id == user_id))
                await s.execute(sa.delete(User).where(User.id == user_id))
                await s.commit()
        finally:
            await engine.dispose()


@needs_postgres
async def test_refund_takes_one_run_from_its_own_month_and_client(account):
    sessions, user_id = account
    client_id = uuid.uuid4()
    async with sessions() as s:
        for client, now in ((client_id, NOV), (client_id, DEC), (client_id, DEC), (None, DEC)):
            await record_suggestion_run(s, user_id=user_id, client_id=client, now=now)
        await s.commit()
        assert await refund_suggestion_run(s, user_id=user_id, client_id=client_id, month=date(2026, 12, 1))
        await s.commit()
        assert await suggestion_runs_this_month(s, user_id, now=DEC) == 2
        assert await suggestion_runs_this_month(s, user_id, now=NOV) == 1
        assert await refund_suggestion_run(s, user_id=user_id, client_id=None, month=date(2026, 12, 1))
        assert await suggestion_runs_this_month(s, user_id, now=DEC) == 1
        await s.rollback()


@needs_postgres
async def test_refund_never_goes_below_zero(account):
    sessions, user_id = account
    async with sessions() as s:
        await record_suggestion_run(s, user_id=user_id, client_id=None, now=DEC)
        assert await refund_suggestion_run(s, user_id=user_id, client_id=None, month=date(2026, 12, 1))
        assert not await refund_suggestion_run(s, user_id=user_id, client_id=None, month=date(2026, 12, 1))
        assert await suggestion_runs_this_month(s, user_id, now=DEC) == 0
        await s.rollback()
