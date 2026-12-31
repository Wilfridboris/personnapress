"""Tokens stay out of logs and URLs (Epic 28 retro FN-2)."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import httpx

TOKEN = "SECRET-PAGE-TOKEN"


def test_app_startup_quiets_http_client_loggers():
    import app.main  # noqa: F401  (module import runs the logging setup)

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING


def _recording_client(seen: list[httpx.Request], body: dict):
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    def factory(*args, **kwargs):
        kwargs.pop("transport", None)
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    return factory


async def test_meta_graph_reads_send_the_token_in_the_header_not_the_url():
    from app.integrations import meta

    seen: list[httpx.Request] = []
    body = {"status_code": "FINISHED", "permalink": "p", "permalink_url": "p", "data": []}
    with patch.object(meta.httpx, "AsyncClient", _recording_client(seen, body)):
        await meta.get_instagram_container_status("c-1", TOKEN)
        await meta.fetch_instagram_permalink("m-1", TOKEN)
        await meta.fetch_instagram_media_details("m-1", TOKEN)
        await meta.fetch_facebook_permalink("p-1", TOKEN)
        await meta.fetch_facebook_story_url("page-1", TOKEN, "s-1")
        await meta.discover_accounts(TOKEN)
        await meta.discover_threads_user_id("ig-1", TOKEN)

    assert len(seen) == 7
    for request in seen:
        assert TOKEN not in str(request.url)
        assert request.headers["authorization"] == f"Bearer {TOKEN}"


async def test_meta_metrics_reads_send_the_token_in_the_header_not_the_url():
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.integrations import meta_metrics

    seen: list[httpx.Request] = []
    post = SimpleNamespace(id="pp-1", client_id="c-1", platform_post_id="123_456")
    async with _recording_client(seen, {"data": []})() as client:
        now = datetime.now(timezone.utc)
        for platform in ("facebook_page", "instagram"):
            await meta_metrics._fetch_one(client, post, {"page_access_token": TOKEN}, platform, now)

    assert len(seen) >= 3
    for request in seen:
        assert TOKEN not in str(request.url)
        assert request.headers["authorization"] == f"Bearer {TOKEN}"


_REFUSED_THREADS_NUMBER = """
import asyncio, json
from datetime import datetime, timezone
from types import SimpleNamespace
import httpx, sentry_sdk
from sentry_sdk.transport import Transport

events = []

class Kept(Transport):
    def capture_envelope(self, envelope):
        events.extend(item.payload.json for item in envelope.items)

sentry_sdk.init(dsn="http://key@127.0.0.1:9/1", transport=Kept, traces_sample_rate=1.0, default_integrations=True)
from app.integrations import meta_metrics

asked = []

def answer(request):
    asked.append(str(request.url))
    return httpx.Response(400, json={"error": {"code": 100, "message": "metric THE POST TEXT"}})

async def run():
    post = SimpleNamespace(id="p", client_id="c", platform_post_id="1", post_format="feed")
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        await client.get("https://example.com/watched")  # Sentry does watch requests here.
        with sentry_sdk.start_transaction(name="sweep"):
            snap = await meta_metrics._fetch_one(
                client, post, {"user_access_token": "SECRET-TOKEN"}, "threads", datetime.now(timezone.utc))
    return snap.unavailable_reason

reason = asyncio.run(run())
sentry_sdk.flush()
print(json.dumps({"reason": reason, "asked": asked, "events": json.dumps(events, default=str)}))
"""


def test_a_threads_number_that_is_refused_is_reported_without_the_token():
    """With the real Sentry SDK: Threads takes its token in the address, which Sentry keeps of every request it sees."""
    done = subprocess.run(
        [sys.executable, "-c", _REFUSED_THREADS_NUMBER], capture_output=True, text=True, timeout=120,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout.splitlines()[-1])
    assert seen["reason"] == "metric_unsupported"
    watched, *read = seen["asked"]
    assert "SECRET-TOKEN" not in watched and len(read) > 1 and all("SECRET-TOKEN" in url for url in read)
    assert "threads refused a number of a feed post" in seen["events"] and "example.com/watched" in seen["events"]
    assert "SECRET-TOKEN" not in seen["events"] and "THE POST TEXT" not in seen["events"]


_READING_FAILS = """
import asyncio, json, logging, os, uuid
from datetime import datetime, timezone
from types import SimpleNamespace
import httpx, sentry_sdk
from sentry_sdk.transport import Transport

events, asked, failure = [], [], None

class Kept(Transport):
    def capture_envelope(self, envelope):
        events.extend(item.payload.json for item in envelope.items)

real_init = sentry_sdk.init
sentry_sdk.init = lambda **options: real_init(**{**options, "transport": Kept, "traces_sample_rate": 1.0})
from app import main  # Its own settings of Sentry and of the log.
from app.core.security import encrypt_credential
from app.integrations import linkedin_metrics, meta, meta_metrics, threads_auth, youtube_video
from app.workers import analytics as worker

TOKEN = "SECRET-TOKEN"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=SECRET-UPLOAD"
CREDS = {
    "facebook_page": {"page_access_token": TOKEN}, "instagram": {"page_access_token": TOKEN},
    "threads": {"user_access_token": TOKEN},
    "linkedin": {"access_token": TOKEN, "org_id": "1", "target": "organization", "scopes": "rw_organization_admin"},
}

async def answer(_self, request):
    asked.append(str(request.url))
    raise failure(request)

httpx.AsyncHTTPTransport.handle_async_request = answer
# Reading the certificates takes a second for each client, and nothing is connected.
httpx._transports.default.create_ssl_context = lambda *_args, **_kwargs: None

async def nothing(*_args, **_kwargs):
    return None

async def broken_insert(_db, snapshots):
    raise httpx.ConnectError("no route", request=httpx.Request("GET", "https://x.example/?access_token=" + TOKEN))

def posts(platform):
    return [worker.DuePost(uuid.uuid4(), uuid.uuid4(), platform, "feed", "urn:li:share:1", datetime.now(timezone.utc))]

async def run():
    global failure
    asyncio.sleep = nothing
    db = SimpleNamespace(commit=nothing, rollback=nothing)
    stored = []

    async def insert(_db, snapshots):
        stored.extend((s.platform, s.unavailable_reason) for s in snapshots)
        return len(snapshots)

    async def connection(_db, _client_id, platform):
        return SimpleNamespace(encrypted_credentials=encrypt_credential(json.dumps(CREDS[platform])))

    async def joined(_db):
        return SimpleNamespace(joined=0, left=0)

    async def due(_db, _now):
        return [post for platform in CREDS for post in posts(platform)]

    worker.get_connection_for_platform, worker.adopt_old_readings, worker._select_due_posts = connection, joined, due
    failures = [
        lambda request: httpx.ReadTimeout("slow", request=request),
        lambda request: httpx.ConnectError("no route", request=request),
        lambda request: RuntimeError("cannot read " + str(request.url)),
    ]
    for failure in failures:
        with sentry_sdk.start_transaction(name="sweep"):
            for platform, creds in CREDS.items():
                reader = linkedin_metrics if platform == "linkedin" else meta_metrics
                await reader.fetch(posts(platform), creds, platform)
                worker.bulk_insert_snapshots = insert
                await worker._process_batch(db, uuid.uuid4(), platform, posts(platform))
            worker.bulk_insert_snapshots = broken_insert
            await worker._run_sweep(db)
            for request in (
                lambda: meta.exchange_short_lived_for_long_lived_token(TOKEN),
                lambda: meta.renew_long_lived_user_token(TOKEN),
                lambda: threads_auth.exchange_short_lived_for_long_lived_token(TOKEN),
                lambda: threads_auth.renew_long_lived_token(TOKEN),
                lambda: threads_auth.get_threads_user(TOKEN),
                lambda: meta.get_threads_container_status("1", TOKEN),
                lambda: meta.fetch_threads_permalink("1", TOKEN),
                lambda: youtube_video.start_session(
                    TOKEN, title="THE TITLE", description="D", visibility="public", made_for_kids=False,
                    altered_content=False, total_bytes=9, media_type="video/mp4"),
                lambda: youtube_video.ask_session(UPLOAD, TOKEN, 9),
                lambda: youtube_video.send_piece(UPLOAD, TOKEN, b"12345", 0, 9),
                lambda: youtube_video.read_status(TOKEN, "video-1"),
            ):
                try:
                    await request()
                except Exception as exc:
                    sentry_sdk.capture_exception(exc)
    return stored

stored = asyncio.run(run())
sentry_sdk.flush()
print(json.dumps({"variables": sentry_sdk.get_client().options["include_local_variables"], "stored": stored, "asked": asked, "events": json.dumps(events, default=str)}))
"""


def test_a_reading_that_fails_takes_no_token_into_events_or_the_log():
    """The real SDK with the settings of ``main.py``: timeouts, refused connections and an error that quotes the address."""
    done = subprocess.run(
        [sys.executable, "-c", _READING_FAILS], capture_output=True, text=True, timeout=120,
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "DATABASE_URL": "postgresql+asyncpg://nobody:none@127.0.0.1:9/none", "GEMINI_API_KEY": "none",
             "SENTRY_DSN": "http://key@127.0.0.1:9/1", "MCP_ENABLED": "false"},
    )
    assert done.returncode == 0, done.stderr[-3000:]
    seen = json.loads(done.stdout.splitlines()[-1])
    events, log = seen["events"], done.stderr + "".join(done.stdout.splitlines(keepends=True)[:-1])
    assert seen["variables"] is False
    # The token did travel, and the troubles were reported.
    assert sum("SECRET-TOKEN" in url for url in seen["asked"]) >= 15
    assert sum("SECRET-UPLOAD" in url for url in seen["asked"]) == 6
    assert "metrics_poll batch error" in events and "ReadTimeout" in events and "RuntimeError" in events
    assert "metrics_poll batch error" in log and "threads" in log
    assert {tuple(row) for row in seen["stored"]} >= {
        (platform, "unknown") for platform in ("facebook_page", "instagram", "threads", "linkedin")}
    assert "SECRET-TOKEN" not in events
    assert "SECRET-TOKEN" not in log
    # The address of a YouTube upload works like a password (Story 32-5).
    # Two things keep it out: its requests are not recorded, and an address that an error quotes loses its secret.
    recorded = "PUT https" in events
    assert not recorded
    assert "upload_id=[removed]" in events
    assert "SECRET-UPLOAD" not in events and "SECRET-UPLOAD" not in log and "THE TITLE" not in events
