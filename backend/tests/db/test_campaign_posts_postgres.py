"""campaign_posts repository functions on a real Postgres database (opt-in).

Mocked sessions and compile-only tests cannot see how a JSONB value is stored.
Set ``TEST_POSTGRES_URL`` to a local database to run these, for example
``postgresql+asyncpg://user:password@127.0.0.1:54322/postgres``. Any host other
than localhost or 127.0.0.1 is refused.

Before running:
- apply the migrations to that database (``alembic upgrade head``);
- stop the local backend: its recovery sweep works on the same database and can
  pick up and change the rows of a running test.

Each test creates its own user, client, campaign and leg, and removes exactly
those rows.
"""
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, DBAPIError, StatementError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.repositories import campaign_posts as repo
from app.db.repositories.models import Campaign, CampaignPost, Client, User, utcnow

TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")

needs_postgres = pytest.mark.skipif(not TEST_POSTGRES_URL, reason="TEST_POSTGRES_URL is not set")

STEPS = [
    {"step": "tweet_1", "ref": "111", "done_at": "2026-12-01T00:00:00"},
    {"step": "tweet_2", "ref": "222", "done_at": "2026-12-01T00:00:01"},
]
LONG_AGO = datetime(2000, 1, 1)
FAR_FUTURE = 4102444800.0  # 2100-01-01
# Serialized as NaN, which is not JSON, so Postgres refuses it.
NAN = float("nan")
# NUL and unpaired surrogates (refused by jsonb), next to a real emoji.
UNSTORABLE = "a\x00b\ud800c\udfffd \U0001f600"
STORED = "ab\ufffdc\ufffdd \U0001f600"


def _require_local(url):
    """The parsed ``url``; raises unless it is an asyncpg URL of a local host."""
    try:
        parsed = make_url(url)
    except ArgumentError:
        raise RuntimeError("TEST_POSTGRES_URL is not a valid database URL") from None
    if parsed.drivername != "postgresql+asyncpg":
        raise RuntimeError("TEST_POSTGRES_URL must start with postgresql+asyncpg://")
    # A query argument could override the host in the URL.
    if parsed.host not in ("localhost", "127.0.0.1") or {"host", "hostaddr"} & set(parsed.query):
        raise RuntimeError("TEST_POSTGRES_URL must point at localhost or 127.0.0.1")
    return parsed


@pytest.mark.parametrize("url, message", [
    ("postgresql+asyncpg://u:p@db.example.com/postgres", "must point at"),
    ("postgresql+asyncpg://u:p@localhost.example.com/postgres", "must point at"),
    ("postgresql+asyncpg:///postgres", "must point at"),
    ("postgresql+asyncpg://u:p@localhost/postgres?host=db.example.com", "must point at"),
    ("postgresql+asyncpg://u:p@localhost/postgres?hostaddr=203.0.113.1", "must point at"),
    ("postgresql://u:p@localhost/postgres", "must start with"),
    ("postgresql+psycopg2://u:p@localhost/postgres", "must start with"),
    ("localhost", "not a valid"),
])
def test_an_unsuitable_database_url_is_refused(url, message):
    with pytest.raises(RuntimeError, match=message):
        _require_local(url)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_a_local_database_is_accepted(host):
    assert _require_local(f"postgresql+asyncpg://u:p@{host}:54322/postgres").host == host


@pytest_asyncio.fixture
async def pg():
    """A session factory plus one campaign for a thread leg on X, removed afterwards."""
    engine = create_async_engine(_require_local(TEST_POSTGRES_URL), poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    user = User(email=f"jsonb-test-{uuid.uuid4()}@example.com")
    client = Client(user_id=user.id, name="JSONB test")
    campaign = Campaign(client_id=client.id, brain_dump="JSONB test")
    user_id, client_id, campaign_id = user.id, client.id, campaign.id
    leg_key = {"campaign_id": campaign_id, "platform": "x", "post_format": "thread"}

    async def add_leg(**fields):
        row = {
            "id": uuid.uuid4(), "client_id": client_id, "content": {}, "meta": {}, "media_refs": [],
            "status": "pending", "created_at": utcnow(), "updated_at": utcnow(), **leg_key, **fields,
        }
        async with sessions() as s:
            await s.execute(sa.insert(CampaignPost).values(**row))
            await s.commit()

    async def leg():
        """The campaign's leg; fails when there is not exactly one."""
        async with sessions() as s:
            result = await s.execute(sa.select(CampaignPost).where(CampaignPost.campaign_id == campaign_id))
            (row,) = result.scalars().all()
            return row

    async def json_type(column, *path):
        """``jsonb_typeof`` of one stored value, as Postgres sees it."""
        async with sessions() as s:
            result = await s.execute(
                sa.text(
                    f"SELECT jsonb_typeof({column} #> CAST(:path AS text[])) FROM campaign_posts"
                    " WHERE campaign_id = :cid"
                ),
                {"path": list(path), "cid": campaign_id},
            )
            return result.scalar_one()

    async def make_idle():
        async with sessions() as s:
            await s.execute(
                sa.update(CampaignPost)
                .where(CampaignPost.campaign_id == campaign_id)
                .values(updated_at=LONG_AGO)
            )
            await s.commit()

    try:
        async with sessions() as s:
            for row in (user, client, campaign):
                s.add(row)
                await s.flush()
            await s.commit()
        yield SimpleNamespace(
            sessions=sessions, key=leg_key, campaign_id=campaign_id,
            add_leg=add_leg, leg=leg, json_type=json_type, make_idle=make_idle,
        )
    finally:
        try:
            async with sessions() as s:
                await s.execute(sa.delete(CampaignPost).where(CampaignPost.campaign_id == campaign_id))
                await s.execute(sa.delete(Campaign).where(Campaign.id == campaign_id))
                await s.execute(sa.delete(Client).where(Client.id == client_id))
                await s.execute(sa.delete(User).where(User.id == user_id))
                await s.commit()
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# Drafts
# ---------------------------------------------------------------------------

DRAFT = {"tweets": [{"text": "one"}, {"text": "two"}]}


async def _draft(pg):
    async with pg.sessions() as s:
        return await repo.update_campaign_post_content_if_empty(s, **pg.key, content=DRAFT, status="pending")


@needs_postgres
async def test_draft_into_an_empty_leg_is_saved_as_an_object(pg):
    await pg.add_leg()
    assert await _draft(pg) == 1
    assert (await pg.leg()).content == DRAFT
    assert await pg.json_type("content") == "object"


@needs_postgres
async def test_draft_into_a_filled_leg_changes_nothing(pg):
    await pg.add_leg(content={"tweets": [{"text": "mine"}]})
    assert await _draft(pg) == 0
    assert (await pg.leg()).content == {"tweets": [{"text": "mine"}]}


@needs_postgres
async def test_draft_after_a_format_switch_writes_and_inserts_nothing(pg):
    await pg.add_leg(post_format="poll")
    assert await _draft(pg) == 0
    row = await pg.leg()
    assert row.post_format.value == "poll" and row.content == {}


@needs_postgres
async def test_uncommitted_draft_belongs_to_the_caller(pg):
    await pg.add_leg()
    async with pg.sessions() as s:
        assert await repo.update_campaign_post_content_if_empty(
            s, **pg.key, content=DRAFT, status="pending", commit=False
        ) == 1
        await s.rollback()
    assert (await pg.leg()).content == {}


@needs_postgres
@pytest.mark.parametrize("choices", [
    {}, {"trial": "auto"}, {"cover_media_id": "c", "cover_offset_ms": 0, "trial": "manual"},
], ids=["seed", "trial", "all"])
async def test_a_late_clip_caption_is_written_beside_a_cover_and_a_trial(pg, choices):
    """Story 36-8a."""
    from app.services.clipping.clip_copy import write_leg_captions

    seed = {"caption": "", "slides": None, "share_to_feed": True}
    await pg.add_leg(platform="instagram", post_format="reel", media_refs=["v"], content={**seed, **choices})
    async with pg.sessions() as s:
        assert await write_leg_captions(s, pg.campaign_id, {"instagram": "Hello"}) == ["instagram"]
        # Text that is there is never replaced.
        assert await write_leg_captions(s, pg.campaign_id, {"instagram": "Again"}) == []
        await s.commit()
    assert (await pg.leg()).content == {**seed, **choices, "caption": "Hello"}
    assert await pg.json_type("content") == "object"


# ---------------------------------------------------------------------------
# Progress and failure
# ---------------------------------------------------------------------------


@needs_postgres
@pytest.mark.parametrize("progress", [STEPS, []], ids=["steps", "empty"])
async def test_progress_is_an_array_and_other_meta_survives(pg, progress):
    await pg.add_leg(meta={"keep": {"a": 1}})
    async with pg.sessions() as s:
        await repo.set_publish_progress(s, **pg.key, progress=progress)
    assert (await pg.leg()).meta == {"keep": {"a": 1}, "publish_progress": progress}
    assert await pg.json_type("meta", "publish_progress") == "array"


@needs_postgres
async def test_failure_is_an_object_and_marks_the_leg_failed(pg):
    await pg.add_leg(meta={"publish_progress": STEPS})
    async with pg.sessions() as s:
        await repo.set_publish_failure(s, **pg.key, reason="Rejected by the platform.")
    row = await pg.leg()
    assert row.status.value == "failed"
    assert await pg.json_type("meta", "publish_failure") == "object"
    assert row.meta["publish_failure"]["reason"] == "Rejected by the platform."
    assert row.meta["publish_progress"] == STEPS


@needs_postgres
async def test_uncommitted_progress_belongs_to_the_caller(pg):
    await pg.add_leg(meta={"keep": 1})
    async with pg.sessions() as s:
        await repo.set_publish_progress(s, **pg.key, progress=STEPS, commit=False)
        assert s.in_transaction()
        await s.rollback()
    assert (await pg.leg()).meta == {"keep": 1}
    async with pg.sessions() as s:
        await repo.set_publish_progress(s, **pg.key, progress=STEPS, commit=False)
        await s.commit()
    assert (await pg.leg()).meta == {"keep": 1, "publish_progress": STEPS}


@needs_postgres
async def test_failure_with_unstorable_text_is_still_recorded(pg):
    await pg.add_leg(meta={"keep": 1})
    async with pg.sessions() as s:
        await repo.set_publish_failure(s, **pg.key, reason=UNSTORABLE)
    row = await pg.leg()
    assert row.status.value == "failed"
    assert row.meta["publish_failure"]["reason"] == STORED and row.meta["keep"] == 1


@needs_postgres
async def test_progress_with_unstorable_text_is_still_recorded(pg):
    await pg.add_leg()
    progress = [{"step": "tweet_1", "ref": UNSTORABLE, "extra": {"k\x00": [UNSTORABLE]}}]
    async with pg.sessions() as s:
        await repo.set_publish_progress(s, **pg.key, progress=progress)
    assert (await pg.leg()).meta["publish_progress"] == [
        {"step": "tweet_1", "ref": STORED, "extra": {"k": [STORED]}}
    ]


# ---------------------------------------------------------------------------
# Refused writes
# ---------------------------------------------------------------------------

REFUSED_WRITES = {
    "draft": lambda s, key: repo.update_campaign_post_content_if_empty(
        s, **key, content={"n": NAN}, status="pending"
    ),
    "progress": lambda s, key: repo.set_publish_progress(s, **key, progress=[{"n": NAN}]),
    "failure": lambda s, key: repo.set_publish_failure(s, **key, reason=NAN),
    "claim": lambda s, key: repo.acquire_publish_claim(s, **key, token="run-a", ttl_seconds=NAN),
    "attempt": lambda s, key: repo.set_publish_attempt(s, **key, step=NAN),
    **{
        key_name: lambda s, key, key_name=key_name: repo.set_publish_meta(
            s, **key, key=key_name, value={"n": NAN}
        )
        for key_name in sorted(repo._ENGINE_META_KEYS)
    },
}


async def _assert_rolls_back(pg, write, error):
    await pg.add_leg(meta={"keep": 1})
    async with pg.sessions() as s:
        # Pending work in the same transaction must not survive the failure.
        await s.execute(
            sa.update(CampaignPost)
            .where(CampaignPost.campaign_id == pg.campaign_id)
            .values(permalink="https://example.com/pending")
        )
        with pytest.raises(error):
            await write(s, pg.key)
        assert not s.in_transaction()
        assert (await s.execute(sa.text("SELECT 1"))).scalar_one() == 1
    row = await pg.leg()
    assert row.meta == {"keep": 1} and row.content == {}
    assert row.status.value == "pending" and row.permalink is None


@needs_postgres
@pytest.mark.parametrize("name", REFUSED_WRITES)
async def test_a_write_postgres_refuses_rolls_back_and_raises(pg, name):
    await _assert_rolls_back(pg, REFUSED_WRITES[name], DBAPIError)


@needs_postgres
async def test_a_value_that_is_not_json_rolls_back_and_raises(pg):
    await _assert_rolls_back(
        pg, lambda s, key: repo.set_publish_progress(s, **key, progress=[{"n": object()}]), StatementError
    )


# ---------------------------------------------------------------------------
# Claim
# ---------------------------------------------------------------------------


async def _claim(pg, token, ttl_seconds=600):
    async with pg.sessions() as s:
        return await repo.acquire_publish_claim(s, **pg.key, token=token, ttl_seconds=ttl_seconds)


async def _release(pg, token):
    async with pg.sessions() as s:
        await repo.release_publish_claim(s, **pg.key, token=token)


@needs_postgres
async def test_claim_held_by_another_run_is_not_acquired(pg):
    await pg.add_leg(meta={"keep": 1})
    assert await _claim(pg, "run-a")
    assert not await _claim(pg, "run-b")
    assert await pg.json_type("meta", "publish_claim") == "object"
    meta = (await pg.leg()).meta
    assert meta["publish_claim"]["token"] == "run-a" and meta["keep"] == 1


@needs_postgres
async def test_claim_is_renewed_by_its_holder(pg):
    await pg.add_leg()
    assert await _claim(pg, "run-a", 60)
    assert await _claim(pg, "run-a", 6000)
    expires_at = (await pg.leg()).meta["publish_claim"]["expires_at"]
    assert expires_at > datetime.now(timezone.utc).timestamp() + 5000


@needs_postgres
async def test_claim_is_released_only_by_its_holder(pg):
    await pg.add_leg(meta={"keep": 1})
    assert await _claim(pg, "run-a")
    await _release(pg, "run-b")
    assert "publish_claim" in (await pg.leg()).meta
    await _release(pg, "run-a")
    assert (await pg.leg()).meta == {"keep": 1}
    assert await _claim(pg, "run-b")


@needs_postgres
async def test_expired_claim_is_taken_over(pg):
    await pg.add_leg()
    assert await _claim(pg, "run-a", -60)
    assert await _claim(pg, "run-b")
    assert (await pg.leg()).meta["publish_claim"]["token"] == "run-b"


async def _claim_at_the_same_time(pg, tokens):
    """Run one claim per token, all blocked on the row lock before any may finish."""
    waiting = sa.text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
        " AND wait_event_type = 'Lock' AND query LIKE 'UPDATE campaign_posts%publish_claim%'"
    )
    async with pg.sessions() as holder, pg.sessions() as watcher:
        await holder.execute(
            sa.select(CampaignPost.id).where(CampaignPost.campaign_id == pg.campaign_id).with_for_update()
        )
        tasks = [asyncio.create_task(_claim(pg, token)) for token in tokens]
        try:
            async with asyncio.timeout(20):
                while (await watcher.execute(waiting)).scalar_one() < len(tokens):
                    await watcher.rollback()
                    await asyncio.sleep(0.05)
        finally:
            await holder.rollback()
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
    return dict(zip(tokens, outcomes))


@needs_postgres
@pytest.mark.parametrize("expired", [False, True], ids=["free", "expired"])
async def test_only_one_of_two_simultaneous_runs_gets_the_claim(pg, expired):
    await pg.add_leg()
    if expired:
        assert await _claim(pg, "run-old", -60)
    outcomes = await _claim_at_the_same_time(pg, ["run-a", "run-b"])
    assert sorted(outcomes.values()) == [False, True]
    (winner,) = [token for token, won in outcomes.items() if won]
    assert (await pg.leg()).meta["publish_claim"]["token"] == winner


# ---------------------------------------------------------------------------
# Attempt, continuation, checkpoint, timeout, sweeps
# ---------------------------------------------------------------------------


@needs_postgres
async def test_attempt_is_an_object_and_can_be_cleared(pg):
    await pg.add_leg(meta={"keep": 1})
    async with pg.sessions() as s:
        await repo.set_publish_attempt(s, **pg.key, step="tweet_1")
    assert await pg.json_type("meta", "publish_attempt") == "object"
    meta = (await pg.leg()).meta
    assert meta["publish_attempt"]["step"] == "tweet_1" and meta["keep"] == 1
    async with pg.sessions() as s:
        assert await repo.clear_publish_attempt(s, **pg.key) == 1
    assert (await pg.leg()).meta == {"keep": 1}


@needs_postgres
@pytest.mark.parametrize("key", sorted(repo._ENGINE_META_KEYS))
async def test_engine_meta_is_an_object(pg, key):
    value = {"step": "wait", "n": [1, 2], "next_run_at": 5.5}
    await pg.add_leg(meta={"keep": 1})
    async with pg.sessions() as s:
        await repo.set_publish_meta(s, **pg.key, key=key, value=value)
    assert (await pg.leg()).meta == {"keep": 1, key: value}
    assert await pg.json_type("meta", key) == "object"


@needs_postgres
async def test_only_a_due_continuation_is_found_by_the_sweep(pg):
    await pg.add_leg()

    async def found(next_run_at, overdue_before):
        async with pg.sessions() as s:
            await repo.set_publish_meta(
                s, **pg.key, key=repo.PUBLISH_CONTINUATION_KEY,
                value={"next_run_at": next_run_at, "step": "wait"},
            )
        async with pg.sessions() as s:
            legs = await repo.list_legs_with_continuation(s, overdue_before=overdue_before, limit=10_000)
        return pg.campaign_id in [row.campaign_id for row in legs]

    now = datetime.now(timezone.utc).timestamp()
    assert await found(1.0, now)
    assert not await found(FAR_FUTURE, now)


@needs_postgres
async def test_stranded_leg_with_recorded_progress_is_listed(pg):
    await pg.add_leg()
    async with pg.sessions() as s:
        await repo.set_publish_progress(s, **pg.key, progress=STEPS)

    async def listed():
        async with pg.sessions() as s:
            found = await repo.list_stranded_publish_legs(
                s,
                idle_before=LONG_AGO + timedelta(days=1),
                now_epoch=datetime.now(timezone.utc).timestamp(),
            )
        return pg.campaign_id in [row.campaign_id for row in found]

    assert not await listed()  # just touched
    await pg.make_idle()
    assert await listed()

    assert await _claim(pg, "run-a")
    await pg.make_idle()
    assert not await listed()  # a live run holds it
