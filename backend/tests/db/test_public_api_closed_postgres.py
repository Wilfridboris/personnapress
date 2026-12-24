"""The public Supabase API roles can reach no table (migration c194ebfad44f).

Runs on a local Postgres with the migrations applied (``TEST_POSTGRES_URL``).
"""
import pytest
from sqlalchemy import text

from tests.db.account_seed import TEST_POSTGRES_URL
from tests.db.test_campaign_posts_postgres import _require_local

pytestmark = pytest.mark.skipif(not TEST_POSTGRES_URL, reason="TEST_POSTGRES_URL is not set")


async def test_no_table_is_open_to_the_public_api_roles():
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(_require_local(TEST_POSTGRES_URL), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            unprotected = (await conn.execute(text(
                "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
                " AND relkind IN ('r', 'p') AND NOT relrowsecurity"
            ))).scalars().all()
            granted = (await conn.execute(text(
                "SELECT DISTINCT table_name FROM information_schema.role_table_grants"
                " WHERE table_schema = 'public' AND grantee IN ('anon', 'authenticated', 'PUBLIC')"
            ))).scalars().all()
            # A table made from now on is closed too.
            await conn.execute(text("CREATE TABLE zz_closed_check (id int)"))
            later = (await conn.execute(text(
                "SELECT count(*) FROM pg_roles WHERE rolname IN ('anon', 'authenticated')"
                " AND has_table_privilege(rolname, 'zz_closed_check', 'select, insert, update, delete')"
            ))).scalar_one()
            await conn.rollback()
    finally:
        await engine.dispose()
    assert unprotected == [] and granted == [] and later == 0
