"""The real app and the real ``/mcp`` endpoint on a throwaway database.

A SQLite file always, and Postgres when ``TEST_POSTGRES_URL`` is set
(localhost only, migrations applied). Users are made for each test and wiped
after it. Workers and the scheduler are stubs: nothing here writes with a
model, reaches a platform or a real account.
"""
import asyncio
import contextlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import delete, event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel

from app.core.config import settings
from app.core.security import create_agent_session_token
from app.db import connection
from app.db.connection import get_session
from app.db.repositories.agent_tokens import create_agent_token
from app.db.repositories.models import (
    Campaign,
    Client,
    PlatformConnection,
    Subscription,
    User,
    utcnow,
)
from app.mcp.server import AgentServer
from app.services.account_service import wipe_user
from app.services.auth_service import session_token_for
from tests.db.account_seed import TEST_POSTGRES_URL, _postgres_engine  # noqa: F401  (JSONB on SQLite)
from tests.mcp.real_app import app, router
from tests.services.test_media_staging import FACTS

#: The address of our API as agents use it: the endpoint answers to no other host name.
ORIGIN = settings.MCP_RESOURCE_URL.removesuffix("/mcp")
HEADERS = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}


async def _sqlite_engine(path):
    # Kept in the file: a reader never waits for the one writer.
    with contextlib.closing(sqlite3.connect(path)) as setup:
        setup.execute("PRAGMA journal_mode=WAL")
    # A file, not memory: a route and the agent's next call each need a transaction of their own.
    engine = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}", poolclass=NullPool, connect_args={"timeout": 30})

    @event.listens_for(engine.sync_engine, "connect")
    def _connect(dbapi_conn, _record):
        # The media locks are Postgres functions; one connection needs no lock.
        dbapi_conn.execute("PRAGMA foreign_keys=ON").close()
        dbapi_conn.create_function("hashtextextended", 2, lambda _key, _seed: 0)
        dbapi_conn.create_function("pg_advisory_xact_lock", 1, lambda _key: None)

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    return engine


@dataclass
class Reply:
    """One HTTP answer of ``/mcp``."""

    http: httpx.Response

    @property
    def status(self) -> int:
        return self.http.status_code

    @property
    def result(self) -> dict:
        return self.http.json()["result"]

    @property
    def data(self) -> dict:
        """The tool's JSON; fails when the tool refused."""
        payload = json.loads(self.result["content"][0]["text"])
        assert not self.result.get("isError"), payload
        return payload

    @property
    def error(self) -> dict:
        """The tool's refusal; fails when it did not refuse."""
        payload = json.loads(self.result["content"][0]["text"])
        assert self.result.get("isError"), payload
        return payload["error"]

    @property
    def payload(self) -> dict:
        return json.loads(self.result["content"][0]["text"])


class Held:
    """Inner calls stopped at the door of the app: ``reached`` once one is there, on again after ``release``."""

    def __init__(self, method: str, path: str):
        self.method, self.path = method, path
        self.reached, self._go = asyncio.Event(), asyncio.Event()

    def release(self) -> None:
        self._go.set()

    async def pass_through(self) -> None:
        self.reached.set()
        await self._go.wait()


class Gate:
    """The app as the tools call it, where a test can hold a route open."""

    def __init__(self, inner):
        self._inner = inner
        self.held: list[Held] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def __call__(self, scope, receive, send):
        for held in self.held:
            if scope["method"] == held.method and scope["path"] == "/api/v1" + held.path:
                await held.pass_through()
        await self._inner(scope, receive, send)


class World:
    """A database, the app on it, and helpers to seed rows and call tools."""

    def __init__(self, sessions, http: httpx.AsyncClient, is_postgres: bool, gate: Gate):
        self.gate = gate
        self.is_postgres = is_postgres
        self.sessions = sessions
        self.http = http
        self.users: list[uuid.UUID] = []
        self.inner: list[tuple[str, str]] = []
        self.last: Optional[tuple] = None
        #: The last one that was not a read.
        self.sent: Optional[tuple] = None

    async def user(self, **fields) -> uuid.UUID:
        async with self.sessions() as s:
            user = User(**{
                "email": f"agent-{uuid.uuid4().hex}@example.com", "hashed_password": "x", "verified": True, **fields,
            })
            s.add(user)
            await s.flush()
            s.add(Subscription(
                user_id=user.id, plan_tier="agency", status="active",
                billing_cycle_start=utcnow(), billing_cycle_end=utcnow() + timedelta(days=30),
            ))
            await s.commit()
            self.users.append(user.id)
            return user.id

    async def session(self, user_id) -> dict:
        """The headers of a browser where this person signed in just now."""
        async with self.sessions() as s:
            return {"Cookie": f"session={await session_token_for(await s.get(User, user_id), s)}"}

    def hold(self, method: str, path: str) -> Held:
        held = Held(method, path)
        self.gate.held.append(held)
        return held

    async def token(self, user_id, scope: str = "full", expires_at=None) -> str:
        async with self.sessions() as s:
            _, raw = await create_agent_token(s, user_id, "Test agent", scope, expires_at)
            await s.commit()
            return raw

    async def client(self, user_id, *platforms: str) -> uuid.UUID:
        async with self.sessions() as s:
            client = Client(user_id=user_id, name="Acme", brand_voice_profile={"tone": "warm"})
            s.add(client)
            await s.flush()
            for platform in platforms:
                s.add(PlatformConnection(client_id=client.id, platform=platform, encrypted_credentials="x"))
            await s.commit()
            return client.id

    async def campaign(self, client_id, **fields) -> uuid.UUID:
        async with self.sessions() as s:
            campaign = Campaign(**{
                "client_id": client_id, "brain_dump": "An idea about spring planting", "campaign_type": "social_only",
                "x_post": "Plant early.", "linkedin_post": "Plant early this spring.", **fields,
            })
            s.add(campaign)
            await s.commit()
            return campaign.id

    async def add(self, row) -> Any:
        async with self.sessions() as s:
            s.add(row)
            await s.commit()
            return row

    async def load(self, model, row_id) -> Any:
        async with self.sessions() as s:
            return await s.get(model, uuid.UUID(str(row_id)))

    async def rest_error(self, user_id) -> dict:
        """What the web app's own session gets from the last REST call a tool made."""
        method, path, query, body = self.last
        reply = await self.http.request(
            method, path, params=query, json=body, headers={"Cookie": f"session={create_agent_session_token(user_id)}"}
        )
        assert reply.status_code >= 400
        detail = reply.json()["detail"]
        return {k: v for k, v in detail["error"].items() if v} if isinstance(detail, dict) else {"message": detail}

    async def rpc(self, method: str, params: Optional[dict] = None, token: Optional[str] = None, **headers) -> Reply:
        sent = {**HEADERS, **headers}
        if token is not None:
            sent["Authorization"] = f"Bearer {token}".encode("utf-8")
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        return Reply(await self.http.post("/mcp", json=body, headers=sent))

    async def call(self, tool: str, token: str, **arguments) -> Reply:
        self.inner.clear()
        return await self.rpc(
            "tools/call", {"name": tool, "arguments": json.loads(json.dumps(arguments, default=str))}, token
        )


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def world(request, monkeypatch, tmp_path):
    if request.param == "postgres":
        if not TEST_POSTGRES_URL:
            pytest.skip("TEST_POSTGRES_URL is not set")
        engine = _postgres_engine()
    else:
        engine = await _sqlite_engine(tmp_path / "agents.db")
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _session():
        async with sessions() as s:
            yield s

    monkeypatch.setitem(app.dependency_overrides, get_session, _session)
    monkeypatch.setattr(connection, "AsyncSessionLocal", sessions)

    gate = Gate(app)
    server = AgentServer(gate)
    app.router.routes.append(server.route)
    # One task owns the session manager from start to end.
    started, stop = asyncio.Event(), asyncio.Event()

    async def _hold():
        async with server.running():
            started.set()
            await stop.wait()

    holder = asyncio.create_task(_hold())
    await started.wait()

    http = httpx.AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN)
    here = World(sessions, http, request.param == "postgres", gate)

    # Every inner REST call, seen from the outside.
    from app.mcp.caller import ApiCaller

    real_send = ApiCaller._send

    async def _seen(self, method, path, query, body):
        here.inner.append((method, path.removeprefix("/api/v1")))
        here.last = (method, path, query, body)
        if method != "GET":
            here.sent = here.last
        return await real_send(self, method, path, query, body)

    monkeypatch.setattr(ApiCaller, "_send", _seen)
    try:
        yield here
    finally:
        await http.aclose()
        stop.set()
        await holder
        app.router.routes.remove(server.route)
        async with sessions() as s:
            for user_id in here.users:
                await wipe_user(s, user_id)
                await s.execute(delete(User).where(User.id == user_id))
            await s.commit()
        await engine.dispose()


#: Every piece of background work an agent's call can start, by router module.
_WORKERS = {
    "generation": ("campaigns", "run_generation"),
    "format_draft": ("campaigns", "run_format_generation"),
    "copy_again": ("campaigns", "run_clip_copy_generation"),
    "clip_copy": ("media_campaigns", "run_clip_copy_generation"),
    "publish": ("publishing", "run_publish"),
    "retry": ("publishing", "run_publish_retry"),
    "github": ("publishing", "publish_github_job"),
    "ingest": ("clients", "ingest_worker"),
    "questionnaire": ("clients", "questionnaire_worker"),
    "week_plan": ("roadmaps", "_run_roadmap_generation"),
    "media_import": ("media_imports", "run_media_import"),
    "transcription": ("recordings", "run_recording_transcription"),
    "suggestions": ("clips", "run_clip_suggestions"),
    "clip_campaign_copy": ("clips", "run_clip_copy_generation"),
}


@pytest.fixture
def workers(monkeypatch):
    """Stand-ins for the background workers the routes start."""
    stubs = SimpleNamespace(**{name: AsyncMock() for name in _WORKERS})
    for name, (module, function) in _WORKERS.items():
        monkeypatch.setattr(router(module), function, getattr(stubs, name))
    return stubs


@pytest.fixture
def storage(world, monkeypatch):
    """Storage that takes every file and finds a real video in it."""
    module = "app.integrations.supabase_storage"
    for name in ("ensure_public_bucket", "copy_object", "delete_file", "delete_prefix"):
        monkeypatch.setattr(f"{module}.{name}", AsyncMock())
    monkeypatch.setattr(f"{module}.create_signed_upload", AsyncMock(return_value="signed-token"))
    monkeypatch.setattr(
        f"{module}.resumable_upload_endpoint",
        MagicMock(return_value="https://store.example/storage/v1/upload/resumable/sign"),
    )
    monkeypatch.setattr("app.services.video_assets.verify_stored_video", AsyncMock(return_value=dict(FACTS)))
    if not world.is_postgres:  # it looks in a JSON list with a Postgres function
        monkeypatch.setattr("app.services.media_campaign.find_existing_media_campaign", AsyncMock(return_value=None))


@pytest_asyncio.fixture
async def setup(world, workers):
    """A user with a Client on X and LinkedIn, and one token of each level."""
    user_id = await world.user()
    client_id = await world.client(user_id, "x", "linkedin")
    return user_id, client_id, await world.token(user_id, "draft"), await world.token(user_id, "full")


def writes(world) -> list[tuple[str, str]]:
    return [call for call in world.inner if call[0] != "GET"]
