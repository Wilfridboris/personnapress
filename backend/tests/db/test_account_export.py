"""Account export (app/services/account_export.py) on a real database.

Uses the shared seed (``tests/db/account_seed.py``), which plants distinctive
secret and internal values; none of them may appear anywhere in the body.
Runs on SQLite always and on Postgres when ``TEST_POSTGRES_URL`` is set.
"""
import json
import logging
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import delete, select

from app.db.repositories.models import Client, Clip, Subscription, User
from app.services.account_export import (
    ACCOUNT_KEYS,
    ARTICLE_KEYS,
    AGENT_TOKEN_KEYS,
    CLIP_EXPORT_KEYS,
    CONNECTED_APP_KEYS,
    CLIP_KEYS,
    METRIC_KEYS,
    OMITTED_FIELDS,
    export_account,
    latest_by_recording,
    render_export,
)
from app.services.account_service import wipe_user
from tests.db.account_seed import PLANTED, _seed, db  # noqa: F401  (db is a fixture)


async def _export_body(session, user_id) -> tuple[dict, str]:
    data = await export_account(session, user_id)
    body = render_export(data, user_id).decode("utf-8")
    return json.loads(body), body


@pytest.mark.asyncio
async def test_full_export_has_every_section_and_no_secret(db):
    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        parsed, body = await _export_body(session, ids["user_id"])

    for key, value in PLANTED.items():
        assert value not in body, key
    assert "987654321" not in body  # clip export declared_bytes
    for field in ("hashed_password", "google_sub", "stripe_customer_id", "stripe_sub_id",
                  "github_installation_id", "encrypted_credentials", "token_hash", "fingerprint",
                  "audio_parts", "publish_progress", "storage_path", "storage_bucket",
                  "pending_delete_path", "declared_bytes", "\"raw\"", "\"words\"", "\"result\""):
        assert field not in body, field

    assert parsed["format_version"] == 1
    assert parsed["exported_at"]
    account = parsed["account"]
    assert set(account) == set(ACCOUNT_KEYS)
    assert account["email"] == ids["email"]
    assert account["has_password"] is True
    assert account["google_linked"] is True
    assert account["github_linked"] is True
    assert parsed["subscription"]["plan_tier"] == "growth"
    assert parsed["usage"]["transcription"][0]["seconds"] == 42.0
    assert parsed["usage"]["clip_suggestions"][0]["runs"] == 2
    assert parsed["usage"]["youtube_uploads"][0]["sessions"] == 3

    [agent_token] = parsed["agent_tokens"]
    assert set(agent_token) == set(AGENT_TOKEN_KEYS)
    assert agent_token["name"] == "My agent" and agent_token["scope"] == "draft"

    [connected] = parsed["connected_apps"]
    assert set(connected) == set(CONNECTED_APP_KEYS)
    assert (connected["name"], connected["scope"]) == ("My AI app", "full")
    assert connected["redirect_uri"] == "https://ai.example/callback" and connected["ended_at"] is None

    [client] = parsed["clients"]
    assert client["id"] == str(ids["client_id"])
    assert client["voice_samples"] == [{"text": "Voice sample text"}]
    assert [c["platform"] for c in client["connections"]] == ["x"]
    [token] = client["delivery_tokens"]
    assert token["token_prefix"] == "pp_abc" and token["revoked"] is False
    assert client["roadmaps"][0]["brain_dump"] == "Roadmap brain dump"

    [campaign] = client["campaigns"]
    assert campaign["brain_dump"] == "Campaign brain dump"
    assert campaign["blog_html"] == "<p>Campaign blog body</p>"
    assert campaign["linkedin_post"] == "Campaign LinkedIn text"
    [post] = campaign["posts"]
    assert post["content"] == {"text": "Campaign post text"}
    assert post["meta"] == {"document_render": {
        "status": "ready", "url": "https://storage.example/docs/1.pdf", "page_count": 3,
        "media_item_id": "doc-item-1",
    }}
    [metric] = post["metrics"]
    assert set(metric) == set(METRIC_KEYS)
    assert (metric["impressions"], metric["reach"], metric["avg_watch_ms"]) == (20, 15, 4200)
    urls = [m["url"] for m in campaign["media_items"]]
    # Ready and status-less items only; the pending video upload is left out.
    assert urls == ["https://storage.example/docs/1.pdf", "https://storage.example/pool/image.png"]
    assert all("meta" not in m for m in campaign["media_items"])
    [published] = campaign["published_posts"]
    assert published["platform"] == "x"
    # A reading of the old release, not joined to its post yet, is not lost.
    assert [m["impressions"] for m in published["metrics"]] == [10]

    [article] = client["articles"]
    assert set(article) == {*ARTICLE_KEYS, "revisions"}
    assert {"scheduled_at", "unscheduled_reason", "first_published_at", "origin"} <= set(article)
    assert article["html"] == "<p>Article body</p>"
    assert [r["html"] for r in article["revisions"]] == ["<p>Revision body</p>"]

    [recording] = client["recordings"]
    assert recording["file_name"] == "talk.mp4"
    assert set(recording["transcript"]) == {"text", "segments"}
    assert recording["transcript"] == {
        "text": "Transcript full text",
        "segments": {"v": 1, "start": [0.0], "end": [0.9], "text": ["Transcript segment text"],
                     "first_word": [0]},
    }

    [clip] = client["clips"]
    assert set(clip) == set(CLIP_KEYS)
    assert set(clip["export"]) <= set(CLIP_EXPORT_KEYS)
    assert clip["title"] == "Clip title"
    assert clip["export"] == {"target": "local", "url": "https://storage.example/clip-exports/clip.mp4"}


def _sections(parsed: dict) -> dict[str, list[dict]]:
    """Every dict of each export section, keyed like ``OMITTED_FIELDS``."""
    out: dict[str, list[dict]] = {key: [] for key in OMITTED_FIELDS}
    out["account"].append(parsed["account"])
    if parsed["subscription"]:
        out["subscription"].append(parsed["subscription"])
    out["agent_tokens"] += parsed["agent_tokens"]
    out["connected_apps"] += parsed["connected_apps"]
    for client in parsed["clients"]:
        out["connections"] += client["connections"]
        out["delivery_tokens"] += client["delivery_tokens"]
        out["clips"] += client["clips"]
        for recording in client["recordings"]:
            out["recordings"].append(recording)
            if recording["transcript"]:
                out["transcript"].append(recording["transcript"])
        for campaign in client["campaigns"]:
            out["posts"] += campaign["posts"]
            out["media_items"] += campaign["media_items"]
            for post in campaign["posts"] + campaign["published_posts"]:
                out["metrics"] += post["metrics"]
    return out


def _has_key(data: dict, dotted: str) -> bool:
    head, _, rest = dotted.partition(".")
    if head not in data:
        return False
    return True if not rest else isinstance(data[head], dict) and _has_key(data[head], rest)


@pytest.mark.asyncio
async def test_no_omitted_field_appears_in_its_section(db):
    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        parsed, _ = await _export_body(session, ids["user_id"])
    sections = _sections(parsed)
    for section, names in OMITTED_FIELDS.items():
        assert sections[section], f"no {section} rows to check"
        for row in sections[section]:
            for name in names:
                assert not _has_key(row, name), f"{section}.{name}"


@pytest.mark.asyncio
async def test_an_invalid_row_is_skipped_not_fatal(db, caplog):
    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        bad = Clip(recording_id=ids["recording_id"], client_id=ids["client_id"], user_id=ids["user_id"],
                   start_seconds=1.0, end_seconds=2.0, title="Broken clip", crop=["not", "a", "dict"])
        session.add(bad)
        await session.commit()
        bad_id = bad.id
        with caplog.at_level(logging.WARNING, logger="app.services.account_export"):
            parsed, body = await _export_body(session, ids["user_id"])
    [client] = parsed["clients"]
    assert [c["title"] for c in client["clips"]] == ["Clip title"]
    assert "Broken clip" not in body
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(str(bad_id) in m and "clip" in m for m in warnings)
    assert not any("Broken clip" in m or ids["email"] in m for m in warnings)


def test_latest_transcript_per_recording_wins():
    recording = uuid.uuid4()
    other = uuid.uuid4()
    t0 = datetime(2026, 12, 1, 10, 0)
    older = SimpleNamespace(id=uuid.uuid4(), recording_id=recording, created_at=t0)
    newer = SimpleNamespace(id=uuid.uuid4(), recording_id=recording, created_at=t0 + timedelta(minutes=5))
    single = SimpleNamespace(id=uuid.uuid4(), recording_id=other, created_at=t0)
    for rows in ([older, newer, single], [newer, single, older]):
        result = latest_by_recording(rows)
        assert result[recording] is newer
        assert result[other] is single


async def test_postgres_export_reads_in_one_read_only_repeatable_read_transaction():
    from app.services import account_export

    statements: list[str] = []
    session = MagicMock()
    session.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    session.new = session.dirty = session.deleted = ()
    session.in_transaction.return_value = True
    session.rollback = AsyncMock()

    async def _execute(stmt, *args, **kwargs):
        statements.append(str(stmt))
        result = MagicMock()
        result.scalar_one_or_none.return_value = None
        return result

    session.execute = AsyncMock(side_effect=_execute)
    assert await account_export.export_account(session, uuid.uuid4()) is None
    assert statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    # The open read transaction is ended before, and the snapshot after.
    assert session.rollback.await_count == 2


async def test_sqlite_export_skips_the_snapshot():
    from app.services import account_export

    session = MagicMock()
    session.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    session.rollback = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session.execute = AsyncMock(return_value=result)
    assert await account_export.export_account(session, uuid.uuid4()) is None
    assert "SET TRANSACTION" not in str(session.execute.await_args_list[0].args[0])
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_account_exports_no_clients(db):
    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        await wipe_user(session, ids["user_id"])  # removes clients and subscription
        await session.commit()
        user = (await session.execute(select(User).where(User.id == ids["user_id"]))).scalar_one()
        user.email = f"fresh-{ids['user_id'].hex}@example.com"
        session.add(Subscription(user_id=user.id, plan_tier="trial", status="trialing",
                                 billing_cycle_start=user.created_at, billing_cycle_end=user.created_at))
        await session.commit()

        parsed, _ = await _export_body(session, ids["user_id"])
    assert parsed["clients"] == []
    assert parsed["account"]["email"].startswith("fresh-")
    assert parsed["subscription"]["plan_tier"] == "trial"
    assert parsed["usage"] == {"transcription": [], "clip_suggestions": [], "youtube_uploads": []}


@pytest.mark.asyncio
async def test_no_subscription_row_exports_null(db):
    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        await session.execute(delete(Subscription).where(Subscription.user_id == ids["user_id"]))
        await session.commit()
        parsed, _ = await _export_body(session, ids["user_id"])
    assert parsed["subscription"] is None
    assert len(parsed["clients"]) == 1


@pytest.mark.asyncio
async def test_other_users_rows_never_appear(db):
    sessions, seeded = db
    async with sessions() as session:
        mine = await _seed(session, seeded)
        theirs = await _seed(session, seeded)
        other_client = Client(user_id=theirs["user_id"], name="Their second client")
        session.add(other_client)
        await session.commit()

        parsed, body = await _export_body(session, mine["user_id"])
    assert [c["id"] for c in parsed["clients"]] == [str(mine["client_id"])]
    for value in (theirs["email"], str(theirs["user_id"]), str(theirs["client_id"]), str(theirs["campaign_id"]),
                  str(theirs["recording_id"]), str(theirs["article_id"]), "Their second client"):
        assert value not in body


@pytest.mark.asyncio
async def test_deleted_account_exports_no_former_data(db):
    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        await wipe_user(session, ids["user_id"])
        await session.commit()
        parsed, body = await _export_body(session, ids["user_id"])
    assert parsed["clients"] == []
    assert parsed["subscription"] is None
    assert parsed["usage"] == {"transcription": [], "clip_suggestions": [], "youtube_uploads": []}
    assert ids["email"] not in body
    assert str(ids["client_id"]) not in body
    assert parsed["account"]["has_password"] is False
    assert parsed["account"]["google_linked"] is False
    assert parsed["account"]["github_linked"] is False


@pytest.mark.asyncio
async def test_unknown_user_exports_nothing(db):
    sessions, _ = db
    async with sessions() as session:
        assert await export_account(session, uuid.uuid4()) is None
