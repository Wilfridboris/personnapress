"""``not_being_published`` means the same on Postgres and SQLite, and the same as the Python rule."""
import json

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.repositories.campaign_posts import not_being_published
from app.db.repositories.models import CampaignPost
from app.services.video_publish import leg_publish_in_flight
from tests.db.account_seed import TEST_POSTGRES_URL

NOW = 1000.5
#: (status, stored meta, may be changed)
ROWS = [
    ("pending", None, True),
    ("pending", {}, True),
    ("failed", {"publish_failure": {"message": "no"}}, True),
    ("published", {}, False),
    ("pending", {"publish_attempt": {"at": 1}}, False),
    ("failed", {"publish_attempt": {"at": 1}}, False),
    ("pending", {"publish_continuation": {"step": 1}}, False),
    ("failed", {"publish_continuation": {"step": 1}}, True),
    ("pending", {"publish_claim": {"token": "t", "expires_at": NOW + 0.1}}, False),
    ("pending", {"publish_claim": {"token": "t", "expires_at": NOW - 0.1}}, True),
    ("pending", {"publish_claim": {"token": "t"}}, True),
    ("pending", {"publish_claim": None}, True),
]


@pytest.mark.parametrize("database", [
    "sqlite", pytest.param("postgres", marks=pytest.mark.skipif(not TEST_POSTGRES_URL, reason="needs TEST_POSTGRES_URL")),
])
async def test_the_same_rows_on_both_databases_as_in_python(database, monkeypatch):
    monkeypatch.setattr("app.services.video_publish.wall_now", lambda: NOW)
    engine = create_async_engine(TEST_POSTGRES_URL if database == "postgres" else "sqlite+aiosqlite://")
    json_type, status_type = ("jsonb", "campaign_post_status_enum") if database == "postgres" else ("text", "text")
    try:
        async with engine.connect() as c:
            # A temporary table hides the real one for this connection only.
            await c.execute(sa.text(f"CREATE TEMPORARY TABLE campaign_posts (n integer, status {status_type}, meta {json_type})"))
            for n, (status, meta, _) in enumerate(ROWS):
                await c.execute(
                    sa.text(f"INSERT INTO campaign_posts VALUES (:n, CAST(:status AS {status_type}), CAST(:meta AS {json_type}))"),
                    {"n": n, "status": status, "meta": None if meta is None else json.dumps(meta)},
                )
            found = (await c.execute(
                sa.select(sa.literal_column("campaign_posts.n")).select_from(CampaignPost).where(*not_being_published(NOW))
            )).scalars().all()
    finally:
        await engine.dispose()
    assert sorted(found) == [n for n, row in enumerate(ROWS) if row[2]]
    for status, meta, free in ROWS:
        in_python = status != "published" and not leg_publish_in_flight(
            CampaignPost(status=status, meta=meta), include_attempt=True
        )
        assert in_python == free, (status, meta)
