"""The switch, the start and the end of the process, and what error reports may hold."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport

from app.core.config import Settings, settings
from app.mcp import server
from tests.mcp import real_app
from tests.mcp.conftest import HEADERS, ORIGIN

BACKEND = Path(__file__).resolve().parents[2]
IDEA = "We open a second bakery in Lyon this spring."


def _python(script: str, **env) -> dict:
    """Run a script in a new process, away from the stand-ins the test suite loads. No database is there to reach."""
    done = subprocess.run(
        [sys.executable, "-c", script], cwd=BACKEND, capture_output=True, text=True, timeout=110,
        env={**os.environ, "DATABASE_URL": "postgresql+asyncpg://nobody:none@127.0.0.1:9/none", "SENTRY_DSN": "",
             "GEMINI_API_KEY": "none", **env},
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.splitlines()[-1])


# ── The switch ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("switch", ["false", "true"])
def test_the_server_is_loaded_only_when_it_is_switched_on(switch):
    assert Settings.model_fields["MCP_ENABLED"].default is False
    seen = _python("""
import json, sys
from app import main
paths = [main.app.router.routes[-1].matches({"type": "http", "path": p, "method": "POST"})[0].name
         for p in ("/mcp", "/.well-known/oauth-protected-resource/mcp")]
print(json.dumps({"on": main.agent_server is not None, "paths": paths,
                  "loaded": sorted(n for n in sys.modules if n.startswith("app.mcp"))}))
""", MCP_ENABLED=switch)
    if switch == "true":
        assert seen["on"] and "app.mcp.server" in seen["loaded"] and seen["paths"] == ["FULL", "FULL"]
    else:
        assert seen == {"on": False, "loaded": [], "paths": ["NONE", "NONE"]}


# ── Start and stop ───────────────────────────────────────────────────────────


class Started:
    """``app.main`` with the switch on, its real lifespan, and a scheduler that only writes down its calls."""

    def __init__(self, world, monkeypatch):
        monkeypatch.setattr(settings, "MCP_ENABLED", True)
        loaded = real_app._load()
        self.main, self.campaigns = loaded["app.main"], loaded["app.routers.campaigns"]
        self.events: list[str] = []
        monkeypatch.setattr(self.main, "scheduler", self)
        self.main.app.dependency_overrides.update(real_app.app.dependency_overrides)
        self.http = httpx.AsyncClient(transport=ASGITransport(app=self.main.app), base_url=ORIGIN)

    def start(self):
        self.events.append("scheduler started")

    def pause(self):
        self.events.append("scheduler paused")

    def shutdown(self):
        self.events.append("scheduler shut down")

    async def rpc(self, token, method, **params):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return await self.http.post("/mcp", json=body, headers={**HEADERS, "Authorization": f"Bearer {token}"})


async def test_the_started_app_answers_a_ping(world, monkeypatch):
    app = Started(world, monkeypatch)
    token = await world.token(await world.user())
    async with app.main.lifespan(app.main.app):
        assert (await app.rpc(token, "ping")).status_code == 200
        assert (await app.http.post("/mcp", json={}, headers=HEADERS)).status_code == 401
        assert (await app.http.get("/api/v1/health")).status_code == 200
        assert app.events == ["scheduler started"]
    assert app.events == ["scheduler started", "scheduler paused", "scheduler shut down"]


@pytest.mark.parametrize("ends", [True, False])
async def test_stopping_waits_for_agent_work_with_the_scheduler_paused(world, setup, monkeypatch, ends):
    _, client_id, _, full = setup
    app = Started(world, monkeypatch)
    release = asyncio.Event()

    async def _write(_job_id):
        try:
            await release.wait()
            app.events.append("work ended")
        except asyncio.CancelledError:
            app.events.append("work cut off")
            raise

    app.campaigns.run_generation = _write
    monkeypatch.setattr(server, "SHUTDOWN_WAIT_SECONDS", 10.0 if ends else 0.5)

    async def _live():
        async with app.main.lifespan(app.main.app):
            made = await app.rpc(
                full, "tools/call", name="create_campaign", arguments={"client_id": str(client_id), "brain_dump": IDEA},
            )
            assert not made.json()["result"]["isError"]

    life = asyncio.create_task(_live())
    while "scheduler paused" not in app.events:
        await asyncio.sleep(0.02)
        assert not life.done() or life.result() is None
    await asyncio.sleep(0.2)
    assert app.events == ["scheduler started", "scheduler paused"]
    if ends:
        release.set()
    try:
        await asyncio.wait_for(life, 5)
    except TimeoutError:
        release.set()
        pytest.fail("The process waits for ever for work that does not end")
    if ends:
        assert app.events == ["scheduler started", "scheduler paused", "work ended", "scheduler shut down"]
    else:
        assert app.events == ["scheduler started", "scheduler paused", "scheduler shut down"]
        release.set()
    await asyncio.sleep(0.05)


# ── Error reports ────────────────────────────────────────────────────────────

_REPORTS = """
import asyncio, json, logging, uuid
import sentry_sdk
from sentry_sdk.transport import Transport

reports = []

class Kept(Transport):
    def capture_envelope(self, envelope):
        reports.extend(json.dumps(item.payload.json, default=str) for item in envelope.items if item.payload.json)

real_init = sentry_sdk.init
sentry_sdk.init = lambda **options: real_init(**{**options, "transport": Kept, "traces_sample_rate": 1.0})

import httpx
from app import main
from app.core.security import create_agent_session_token
from app.db.connection import get_session
from app.mcp import caller
from app.routers import campaigns

sessions = []

def _session_token(user_id):
    sessions.append(create_agent_session_token(user_id))
    return sessions[-1]

caller.create_agent_session_token = _session_token

async def _no_database():
    yield None

async def _crash(db, client_id):
    held = "local value"
    try:
        raise ValueError("INSERT INTO campaigns [parameters: ('SECRET IDEA in a statement',)]")
    except ValueError as exc:
        logging.getLogger("app.routers.campaigns").exception("the route logs its error: %s", exc)
    raise RuntimeError("UPDATE campaigns [parameters: ('SECRET IDEA in another',)]")

main.app.dependency_overrides[get_session] = _no_database
campaigns.get_client = _crash
body = {"client_id": str(uuid.uuid4()), "brain_dump": "SECRET IDEA about a second bakery in Lyon"}

async def agent():
    api = caller.ApiCaller(main.app, str(uuid.uuid4()), frozenset({caller.Route("POST", "/campaigns")}))
    try:
        await api.post("/campaigns", body)
    except caller.ApiError as exc:
        return exc.code

async def person():
    cookie = {"Cookie": f"session={create_agent_session_token(uuid.uuid4())}"}
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        await http.post("/api/v1/campaigns", json=body, headers=cookie)

code = asyncio.run(agent())
sentry_sdk.flush()
of_agent = list(reports)
reports.clear()
asyncio.run(person())
sentry_sdk.flush()
print(json.dumps({
    "code": code,
    "agent_reports": len(of_agent),
    "types": sorted({t for t in ("RuntimeError", "ValueError", "logs its error") for r in of_agent if t in r}),
    "with_content": sum("SECRET IDEA" in r for r in of_agent),
    "with_session": sum(sessions[0] in r or sessions[0].split(".")[2] in r for r in of_agent),
    "with_locals": sum('"vars"' in r for r in of_agent),
    "person_with_content": sum("SECRET IDEA" in r for r in reports),
}))
"""


def test_error_reports_hold_no_session_and_no_content_of_an_agent():
    """Checked with the real SDK and the real ``app.main`` set-up, on a route that crashes and logs."""
    seen = _python(_REPORTS, SENTRY_DSN="http://key@127.0.0.1:9/1", MCP_ENABLED="true")
    assert seen["code"] == "INTERNAL_ERROR"
    # The errors themselves are reported.
    assert seen["agent_reports"] >= 4 and seen["types"] == ["RuntimeError", "ValueError", "logs its error"]
    assert (seen["with_content"], seen["with_session"], seen["with_locals"]) == (0, 0, 0)
    # The same crash in a person's own request does hold its variables: this test would see a leak.
    assert seen["person_with_content"] > 0
