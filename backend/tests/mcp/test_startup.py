"""The switch, the start and the end of the process, and what error reports may hold."""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport

from app.core.config import Settings, settings
from app.mcp import server
from app.services.media_import import INTERRUPTED
from tests.mcp import real_app
from tests.mcp.conftest import HEADERS, ORIGIN
from tests.mcp.import_bench import bench  # noqa: F401  (a fixture)
from tests.mcp.media_world import PNG, reply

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

    def __init__(self, world, monkeypatch, switch=True):
        monkeypatch.setattr(settings, "MCP_ENABLED", switch)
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


@pytest.mark.parametrize("switch", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("ends", [True, False], ids=["ends", "hangs"])
async def test_a_stop_lets_a_running_publish_end(world, monkeypatch, switch, ends):
    """Story 36-4: with and without the agents. One that hangs is cut off with the process, not waited for."""
    from app.workers import running_publishes

    app = Started(world, monkeypatch, switch)
    release = asyncio.Event()

    @running_publishes.tracked
    async def publish(name):
        app.events.append(f"{name} started")
        await release.wait()
        app.events.append(f"{name} recorded")

    async def _no_imports():
        app.events.append("imports ended")

    monkeypatch.setattr(app.main, "stop_imports", _no_imports)
    monkeypatch.setattr(running_publishes, "STOP_WAIT_SECONDS", 10.0 if ends else 0.3)

    async def _live():
        async with app.main.lifespan(app.main.app):
            await running_publishes.detached(publish)("first")
            await asyncio.sleep(0)

    life = asyncio.create_task(_live())
    while "imports ended" not in app.events:
        await asyncio.sleep(0.02)
        assert not life.done() or life.result() is None
    await asyncio.wait_for(publish("second"), 1)
    if ends:
        await asyncio.sleep(0.1)
        assert not life.done()
        release.set()
    await asyncio.wait_for(life, 5)
    done = ["first recorded"] if ends else []
    assert app.events == [
        "scheduler started", "first started", "scheduler paused", "imports ended", *done, "scheduler shut down",
    ]
    release.set()
    await asyncio.sleep(0.05)


@pytest.mark.parametrize("switch", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("goes_wrong", ["nothing", "the pause", "the imports", "the imports hang"])
async def test_a_stop_always_waits_for_publishes_once(world, monkeypatch, switch, goes_wrong):
    """Story 36-4: whatever goes wrong before it, and with the time the drop-in counts on."""
    from app.workers import running_publishes

    app = Started(world, monkeypatch, switch)
    waits = []

    async def _wait(seconds):
        waits.append((seconds, running_publishes.stopping()))

    async def _imports():
        if goes_wrong == "the imports":
            raise RuntimeError("no database")
        if goes_wrong == "the imports hang":
            await asyncio.Event().wait()

    def _pause():
        raise RuntimeError("not running")

    monkeypatch.setattr(running_publishes, "wait_for_running", _wait)
    monkeypatch.setattr(app.main, "stop_imports", _imports)
    monkeypatch.setattr(app.main, "STOP_IMPORTS_SECONDS", 0.2)
    if goes_wrong == "the pause":
        app.pause = _pause

    async def _live():
        async with app.main.lifespan(app.main.app):
            assert not running_publishes.stopping()

    await asyncio.wait_for(_live(), 5)
    assert waits == [(90.0, True)] and app.events[-1] == "scheduler shut down"


def test_the_whole_stop_fits_in_the_time_systemd_gives():
    """The drop-in for the server, uvicorn's variable in it, and the waits of the app itself."""
    from uvicorn.main import main as command

    from app.services.media_import import STOP_SECONDS as imports
    from app.workers.running_publishes import STOP_WAIT_SECONDS as publishes

    drop_in = (BACKEND / "deploy/personnapress-api.service.d/drain.conf").read_text(encoding="utf-8")
    values = dict(line.split("=", 1) for line in drop_in.splitlines() if "=" in line and not line.startswith("#"))
    name, seconds = values["Environment"].split("=")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(name, seconds)
        # What ``ExecStart`` runs: the uvicorn command reads its options from UVICORN_*.
        context = command.make_context("uvicorn", ["app.main:app"], **command.context_settings)
    requests = context.params["timeout_graceful_shutdown"]
    assert requests == 20
    assert requests + imports + publishes + server.SHUTDOWN_WAIT_SECONDS + 20 <= int(values["TimeoutStopSec"])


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
from app.core import dependencies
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

async def _exists(_user_id):
    return True

dependencies.account_is_open = _exists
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


# ── Media imports (Story 35-3) ───────────────────────────────────────────────


def test_the_scheduler_ends_interrupted_imports_soon_after_the_start():
    """The real scheduler module, with its jobs kept in memory."""
    seen = _python("""
import json
from datetime import datetime, timezone
import apscheduler.jobstores.sqlalchemy as store
from apscheduler.jobstores.memory import MemoryJobStore
store.SQLAlchemyJobStore = lambda url: MemoryJobStore()
from app.scheduler.scheduler import scheduler
job = next(j for j, *_ in scheduler._pending_jobs if j.id == "media_import_recovery")
print(json.dumps({"runs": job.func.__name__, "soon": (job.next_run_time - datetime.now(timezone.utc)).total_seconds() < 5,
                  "every": job.trigger.interval.total_seconds()}))
""")
    assert seen == {"runs": "media_import_recovery", "soon": True, "every": 120.0}


def test_the_scheduler_publishes_due_articles_every_minute():
    """Story 36-1a: also right after a start, so what came due during a deploy goes out."""
    seen = _python("""
import json
from datetime import datetime, timezone
import apscheduler.jobstores.sqlalchemy as store
from apscheduler.jobstores.memory import MemoryJobStore
store.SQLAlchemyJobStore = lambda url: MemoryJobStore()
from app.scheduler.scheduler import scheduler
job = next(j for j, *_ in scheduler._pending_jobs if j.id == "publish_due_articles")
print(json.dumps({"runs": job.func.__name__, "soon": (job.next_run_time - datetime.now(timezone.utc)).total_seconds() < 5,
                  "every": job.trigger.interval.total_seconds()}))
""")
    assert seen == {"runs": "publish_due_articles", "soon": True, "every": 60.0}


def test_the_scheduler_closes_cut_off_jobs_soon_after_the_start_and_again():
    """Story 36-4: again, for when the database could not be reached at the start."""
    seen = _python("""
import json
from datetime import datetime, timezone
import apscheduler.jobstores.sqlalchemy as store
from apscheduler.jobstores.memory import MemoryJobStore
store.SQLAlchemyJobStore = lambda url: MemoryJobStore()
from app.scheduler.scheduler import scheduler
job = next(j for j, *_ in scheduler._pending_jobs if j.id == "cut_off_jobs")
print(json.dumps({"runs": job.func.__name__, "soon": (job.next_run_time - datetime.now(timezone.utc)).total_seconds() < 5,
                  "every": job.trigger.interval.total_seconds()}))
""")
    assert seen == {"runs": "close_cut_off_jobs", "soon": True, "every": 300.0}


def test_the_scheduler_checks_the_linkedin_version_every_day():
    seen = _python("""
import json
import apscheduler.jobstores.sqlalchemy as store
from apscheduler.jobstores.memory import MemoryJobStore
store.SQLAlchemyJobStore = lambda url: MemoryJobStore()
from app.scheduler.scheduler import scheduler
job = next(j for j, *_ in scheduler._pending_jobs if j.id == "linkedin_version_check")
print(json.dumps({"runs": job.func.__name__, "when": str(job.trigger)}))
""")
    assert seen == {"runs": "linkedin_version_check", "when": "cron[hour='8', minute='0']"}


_IMPORT_REPORTS = """
import asyncio, json, uuid
import sentry_sdk
from sentry_sdk.transport import Transport

reports = []

class Kept(Transport):
    def capture_envelope(self, envelope):
        for item in envelope.items:
            reports.append(json.dumps(item.payload.json, default=str) if item.payload.json else str(item.get_bytes()))

real_init = sentry_sdk.init
sentry_sdk.init = lambda **options: real_init(**{**options, "transport": Kept, "traces_sample_rate": 1.0})

import httpx
from app import main
from app.core import dependencies, public_fetch
from app.core.security import create_agent_session_token
from app.db.connection import get_session
from app.core.dependencies import get_current_user
from app.routers import media_imports
from app.services import image_uploads, media_download, media_import

LINK, TOKEN = "SECRET_LINK", "SECRET_TOKEN"

async def serve(reader, writer):
    head = await reader.readuntil(b"\\r\\n\\r\\n")
    body = b"\\x89PNG\\r\\n\\x1a\\n" + b"x" * 2000 if b"/a.png" in head else b"hello"
    writer.write(b"HTTP/1.1 200 OK\\r\\nContent-Length: %d\\r\\n\\r\\n" % len(body) + body)
    await writer.drain()
    writer.close()

async def _no_database():
    yield None

async def _broken_database():
    raise RuntimeError("the session breaks")
    yield

async def _crash(*_, **__):
    raise RuntimeError("the route breaks")

async def _no_sign_in():  # FastAPI reads a dependency's arguments, so it has none
    raise RuntimeError("the sign-in check breaks")

async def _no_mark():
    pass

async def _known(*_, **__):
    return uuid.uuid4()

async def _nothing(*_, **__):
    return True

dependencies.account_is_open = _nothing

def _all(reports):
    sentry_sdk.flush()
    found = list(reports)
    reports.clear()
    return found

async def run():
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    public_fetch._is_public = lambda _a: True
    public_fetch.ALLOWED_PORTS = frozenset({port})
    link = f"http://127.0.0.1:{port}/a.png?key={LINK}"
    seen = {}

    # The worker: what it tells the person, and what it tells us.
    reasons = []
    async def end(job_id, reason, *_, **__):
        reasons.append(reason)
    media_import._OwnJob.save, media_import._end = _nothing, end
    async def work(address):
        target = media_import.Target(user_id=uuid.uuid4(), client_id=uuid.uuid4())
        media_import.start(media_import.run_media_import(uuid.uuid4(), media_import.SecretStr(address), target))
        while media_import._tasks:
            await asyncio.sleep(0.01)
    await work(link.replace("a.png", "text"))
    seen["refused"] = _all(reports)
    usage, media_download.shutil.disk_usage = media_download.shutil.disk_usage, lambda _p: type("U", (), {"free": 5})
    await work(link)
    seen["disk"] = _all(reports)
    media_download.shutil.disk_usage = usage
    receive, media_download._receive = media_download._receive, _crash
    await work(link)
    seen["bug"] = _all(reports)
    media_download._receive = receive

    # Every route here: the session breaks, the sign-in check breaks, the route breaks.
    cookie = {"Cookie": f"session={create_agent_session_token(uuid.uuid4())}"}
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    overrides, codes = main.app.dependency_overrides, []
    media_imports._owner = media_imports._get_owned_campaign = _crash
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        async def post(path, body):
            codes.append((await http.post(f"/api/v1/{path}", json=body, headers=cookie)).status_code)
        for place in ("clients", "campaigns"):
            for name, body in (("media-imports", {"link": link}), ("image-uploads/confirm", {"upload_token": TOKEN})):
                for broken in ("session", "sign-in", "route"):
                    overrides[get_session] = _broken_database if broken == "session" else _no_database
                    overrides.pop(get_current_user, None)
                    if broken == "sign-in":
                        overrides[get_current_user] = _no_sign_in
                    await post(f"{place}/{uuid.uuid4()}/{name}", body)
                    seen[f"{place} {name} {broken}"] = _all(reports)
        overrides.pop(get_current_user, None)
        media_imports._owner, media_import.open_import = _known, _known
        media_imports.run_media_import = _nothing
        await post(f"clients/{uuid.uuid4()}/media-imports", {"link": link})
        seen["started"] = _all(reports)

        # Two checks that a leak would be seen: a plain request to the link, and a route without the mark.
        with sentry_sdk.start_transaction(name="watched"):
            async with httpx.AsyncClient() as plain:
                await plain.get(link)
        watched = _all(reports)
        overrides[media_imports._private] = _no_mark
        overrides[get_session] = _broken_database
        await post(f"clients/{uuid.uuid4()}/image-uploads/confirm", {"upload_token": TOKEN})
        unmarked = _all(reports)
    server.close()
    return seen, reasons, codes, watched, unmarked

def holds(reports, text):
    return any(text in r for r in reports)

seen, reasons, codes, watched, unmarked = asyncio.run(run())
print(json.dumps({
    "reasons": reasons, "codes": sorted(set(codes)), "calls": len(codes),
    "leaks": [name for name, found in seen.items() if holds(found, LINK) or holds(found, TOKEN)],
    "silent": [name for name, found in seen.items() if name.count(" ") and not holds(found, "RuntimeError")],
    "refused": holds(seen["refused"], '"level": "error"'),
    "disk": holds(seen["disk"], "is nearly full"), "bug": holds(seen["bug"], "RuntimeError at"),
    "watched": holds(watched, LINK), "unmarked": holds(unmarked, TOKEN),
}))
"""


def test_error_reports_never_hold_the_link_or_the_token_of_an_agents_media():
    """Checked with the real SDK: the worker and every route, wherever it breaks."""
    seen = _python(_IMPORT_REPORTS, SENTRY_DSN="http://key@127.0.0.1:9/1")
    assert seen["leaks"] == [] and seen["watched"] and seen["unmarked"]
    assert (seen["calls"], seen["codes"], seen["silent"]) == (14, [202, 500], [])
    assert ["PNG" in seen["reasons"][0], "no room" in seen["reasons"][1], "unexpectedly" in seen["reasons"][2]] == [True] * 3
    # A full disk and a bug of ours are reported. A wrong file is not.
    assert (seen["refused"], seen["disk"], seen["bug"]) == (False, True, True)


@pytest.mark.parametrize("way", ["agent", "person"])
@pytest.mark.parametrize("switch", [True, False], ids=["on", "off"])
async def test_a_stop_does_not_wait_for_a_hanging_import(bench, world, monkeypatch, way, switch):
    """A deploy takes no longer for it, however the import was started."""
    if way == "agent" and not switch:
        pytest.skip("There is no /mcp without the switch")
    app = Started(world, monkeypatch, switch)
    bench.web.put("/slow", [reply(PNG)[0], PNG[:2000], None, PNG[2000:]])
    body = {"link": bench.web.link("/slow")}
    async with app.main.lifespan(app.main.app):
        if way == "agent":
            made = await app.rpc(
                bench.token, "tools/call", name="import_media_from_link",
                arguments={**body, "client_id": str(bench.client_id)},
            )
            job_id = json.loads(made.json()["result"]["content"][0]["text"])["job_id"]
        else:
            headers = await world.session(bench.user_id)
            path = f"/api/v1/clients/{bench.client_id}/media-imports"
            job_id = (await app.http.post(path, json=body, headers=headers)).json()["job_id"]
        await bench.web.waiting.wait()
        assert (await bench.job(job_id)).status == "in_progress"
        began = time.monotonic()
    assert time.monotonic() - began < 5 < server.SHUTDOWN_WAIT_SECONDS
    job = await bench.job(job_id)
    assert (job.status, job.error_details) == ("failed", INTERRUPTED)
    assert not any(bench.folder.iterdir()) and app.events[-1] == "scheduler shut down"
