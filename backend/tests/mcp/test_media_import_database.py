"""Media imports when the database hangs, goes away for a while, or is used by a delete at the same moment (Story 35-3)."""
import asyncio
import uuid

import asyncpg
import pytest
import sqlalchemy as sa
from sqlalchemy import exc as sa_exc

from app.db.repositories.models import Client, Job, User
from app.integrations import supabase_storage
from app.services import media_download, media_import, video_assets
from app.services.account_service import wipe_user
from app.services.media_import import INTERRUPTED, NOT_STORED, UNEXPECTED, Target, fail_interrupted_imports
from tests.mcp.import_bench import bench, until  # noqa: F401  (bench is a fixture)
from tests.mcp.media_world import PNG, reply, video

FILES = {"video": video(), "image": PNG}
KINDS = pytest.mark.parametrize("kind", ["video", "image"])
PLACES = pytest.mark.parametrize("where", ["client", "campaign"])


async def _target(bench, where) -> dict:
    return {"campaign_id": await bench.campaign()} if where == "campaign" else {"client_id": bench.client_id}


async def _count(bench, target) -> int:
    return len(await bench.media(target["campaign_id"])) if "campaign_id" in target else 0


def _no_task() -> bool:
    return not media_import._tasks


async def _silent_job(bench, **notes) -> uuid.UUID:
    row = await bench.world.add(Job(
        user_id=bench.user_id, client_id=bench.client_id, job_type="media_import", status="in_progress",
        result={"_alive": 5.0, **notes},
    ))
    return row.id


# ── It hangs ─────────────────────────────────────────────────────────────────


@pytest.fixture
def hang():
    """Makes one call of a function hang. ``stubborn``: it does not stop when it is cancelled either."""
    released = asyncio.Event()

    def once(monkeypatch, place, name, stubborn=True):
        real, calls = getattr(place, name), []

        async def call(*args, **kwargs):
            calls.append(name)
            while len(calls) == 1 and not released.is_set():
                try:
                    await released.wait()
                except asyncio.CancelledError:
                    if not stubborn:
                        raise
            return await real(*args, **kwargs)

        monkeypatch.setattr(place, name, call)
        return calls

    yield once
    released.set()


def _short(monkeypatch, **limits) -> None:
    # Opening a connection to a local Postgres alone can take half a second on a busy machine.
    for name, value in {"DB_SECONDS": 3.0, "DB_AND_STORAGE_SECONDS": 3.0, "LET_GO_SECONDS": 0.1, **limits}.items():
        monkeypatch.setattr(media_import, name, value)


def test_the_limits_fit_together():
    assert (media_import.DB_SECONDS, media_import.RETRY_SECONDS) == (20.0, 45.0)
    step = media_import.DB_SECONDS + media_import.LET_GO_SECONDS
    patient = media_import.RETRY_SECONDS + step
    parts = (
        2 * patient + step + media_download.DOWNLOAD_SECONDS + media_import.STORE_SECONDS
        + 2 * media_import.DB_AND_STORAGE_SECONDS + media_import.RETRY_SECONDS + patient
    )
    assert parts < media_import.TURN_SECONDS


@pytest.mark.parametrize("place, name, kind", [
    (media_import, "_change", "image"),  # the first save
    (media_import, "get_campaign", "image"),  # the look at the Campaign during the download
    (video_assets, "sign_video_upload", "video"),
    (video_assets, "confirm_video_upload", "video"),
    (media_import, "append_campaign_image", "image"),  # inside ``complete``
])
async def test_a_step_that_hangs_is_given_up(bench, monkeypatch, hang, place, name, kind):
    """And the next import has its turn and its slot."""
    _short(monkeypatch, RETRY_SECONDS=0.0)
    monkeypatch.setattr(media_import, "_slots", asyncio.Semaphore(1))
    target = await _target(bench, "campaign")
    # The last two hold the job's row by then, and only a session that closes gives that back.
    hang(monkeypatch, place, name, stubborn=name not in ("confirm_video_upload", "append_campaign_image"))
    first = await bench.start(bench.web.put("/1", reply(FILES[kind])), **target)
    second = await bench.start(bench.web.put("/2", reply(PNG)), **target)
    job = await bench.ended(first)
    assert (job["status"], job["failure"]) == ("failed", UNEXPECTED)
    assert (await bench.closed(second)).status == "complete"
    await until(_no_task)
    assert await _count(bench, target) == 1 and list(bench.store.files.values()) == [PNG]


@pytest.mark.parametrize("name", ["_change", "append_campaign_image"])
async def test_a_step_that_hangs_once_is_done_again(bench, monkeypatch, hang, name):
    _short(monkeypatch)
    target = await _target(bench, "campaign")
    calls = hang(monkeypatch, media_import, name, stubborn=name == "_change")
    assert (await bench.bring(bench.web.put("/f", reply(PNG)), **target))["status"] == "complete"
    assert len(calls) > 1 and await _count(bench, target) == 1


async def test_a_sign_of_life_that_hangs_does_not_stop_the_next_ones(bench, monkeypatch, hang):
    _short(monkeypatch, ALIVE_SECONDS=0.05)
    bench.web.put("/half", [reply(PNG)[0], PNG[:2000], None, PNG[2000:]])
    job_id = await bench.start(bench.web.link("/half"))
    await bench.web.waiting.wait()
    calls = hang(monkeypatch, media_import, "_change")
    await until(lambda: calls)
    await bench.change_job(job_id, {"_alive": 0.0})
    async with asyncio.timeout(10):
        while not (await bench.job(job_id)).result["_alive"]:
            await asyncio.sleep(0.05)
    assert len(calls) > 1
    bench.web.go_on.set()
    assert (await bench.closed(job_id)).status == "complete"


async def test_everything_in_a_turn_has_one_limit(bench, monkeypatch):
    """Whatever hangs, and although the worker goes on to write signs of life."""
    monkeypatch.setattr(media_import, "TURN_SECONDS", 5.0)
    monkeypatch.setattr(media_import, "ALIVE_SECONDS", 0.05)
    monkeypatch.setattr(media_import, "_slots", asyncio.Semaphore(1))

    async def never(*_):
        bench.store.on_store = None
        await asyncio.Event().wait()

    bench.store.on_store = never
    first = await bench.start(bench.web.put("/1", reply(PNG)))
    second = await bench.start(bench.web.put("/2", reply(PNG)))
    job = await bench.ended(first)
    assert (job["status"], job["failure"]) == ("failed", NOT_STORED)
    assert (await bench.closed(second)).status == "complete"


async def test_a_row_somebody_holds_too_long(bench, monkeypatch):
    """A real lock: the try ends in time, and a later one finishes the import."""
    if not bench.world.is_postgres:
        pytest.skip("SQLite has no row locks: set TEST_POSTGRES_URL")
    _short(monkeypatch, DB_SECONDS=1.5, LET_GO_SECONDS=2.0)
    target = await _target(bench, "campaign")
    tries, real = [], media_import._OwnJob._finish

    async def counted(self, *args):
        tries.append(self.id)
        await real(self, *args)

    monkeypatch.setattr(media_import._OwnJob, "_finish", counted)
    holder = bench.world.sessions()

    async def held(*_):
        await holder.execute(sa.select(Job.id).where(Job.user_id == bench.user_id).with_for_update())

    bench.store.on_store = held
    try:
        job_id = await bench.start(bench.web.put("/f", reply(PNG)), **target)
        await until(lambda: len(tries) >= 3)
    finally:
        await holder.close()
    assert (await bench.closed(job_id)).status == "complete" and await _count(bench, target) == 1


# ── It is away for a while ───────────────────────────────────────────────────


class _Outage:
    """No session can be opened, for a number of tries."""

    def __init__(self, monkeypatch):
        self.left, self.met, real = 0, 0, media_import.get_session_context

        def context():
            if self.left:
                self.left, self.met = self.left - 1, self.met + 1
                raise ConnectionRefusedError("away")
            return real()

        monkeypatch.setattr(media_import, "get_session_context", context)


@KINDS
@PLACES
@pytest.mark.parametrize("step", ["will_store", "complete"])
async def test_a_short_outage_loses_no_import(bench, monkeypatch, kind, where, step):
    target, outage = await _target(bench, where), _Outage(monkeypatch)
    real = getattr(media_import._OwnJob, step)

    async def away(self, *args, **kwargs):
        outage.left = 3
        await real(self, *args, **kwargs)

    monkeypatch.setattr(media_import._OwnJob, step, away)
    job = await bench.bring(bench.web.put("/f", reply(FILES[kind])), **target)
    assert job["status"] == "complete" and outage.met == 3
    assert await _count(bench, target) == (where == "campaign") and len(bench.store.files) == 1


async def test_a_short_outage_before_a_video_is_confirmed(bench, monkeypatch):
    target, outage = await _target(bench, "campaign"), _Outage(monkeypatch)
    real = video_assets.verify_stored_video

    async def away(*args, **kwargs):
        facts = await real(*args, **kwargs)
        outage.left = 3
        return facts

    monkeypatch.setattr(video_assets, "verify_stored_video", away)
    assert (await bench.bring(bench.web.put("/f", reply(video())), **target))["status"] == "complete"
    assert outage.met == 3 and await _count(bench, target) == 1


async def test_a_refusal_keeps_its_words_in_an_outage(bench, monkeypatch):
    target, outage = await _target(bench, "campaign"), _Outage(monkeypatch)
    real = media_import._end

    async def away(*args, **kwargs):
        outage.left = 3
        return await real(*args, **kwargs)

    async def published(*_):
        await bench.change(target["campaign_id"], status="published")

    monkeypatch.setattr(media_import, "_end", away)
    bench.store.on_store = published
    job = await bench.bring(bench.web.put("/f", reply(PNG)), **target)
    assert "can no longer be changed" in job["failure"] and outage.met == 3
    await bench.nothing_is_left(target["campaign_id"])


async def test_an_outage_that_lasts_leaves_the_job_to_the_clean_up(bench, monkeypatch):
    monkeypatch.setattr(media_import, "RETRY_SECONDS", 0.3)
    outage, target = _Outage(monkeypatch), await _target(bench, "campaign")

    async def away(*_):
        outage.left = 10**6

    bench.store.on_store = away
    job_id = await bench.start(bench.web.put("/f", reply(PNG)), **target)
    await until(_no_task)
    assert outage.met > 3 and (await bench.job(job_id)).status == "in_progress"
    outage.left = 0
    await bench.silent(job_id)
    assert await bench.recover() == 1
    assert (await bench.job(job_id)).error_details == INTERRUPTED
    await bench.nothing_is_left(target["campaign_id"])


@pytest.mark.parametrize("how", ["import", "upload"])
async def test_a_commit_that_worked_is_not_done_again(bench, monkeypatch, how):
    """Only its answer was lost: the next try reads the job, and nobody has to end it."""
    campaign_id = await bench.campaign()
    tries, added, ends = [], [], []
    finish, append = media_import._OwnJob._finish, media_import.append_campaign_image

    async def answer_lost(self, *args):
        await finish(self, *args)
        tries.append(self.id)
        if len(tries) == 1:
            raise sa_exc.DBAPIError("COMMIT", None, Exception("gone"), connection_invalidated=True)

    async def counted(*args, **kwargs):
        added.append(1)
        return await append(*args, **kwargs)

    async def end(*args, **_kwargs):
        ends.append(args)
        return False

    monkeypatch.setattr(media_import._OwnJob, "_finish", answer_lost)
    monkeypatch.setattr(media_import, "append_campaign_image", counted)
    monkeypatch.setattr(media_import, "_end", end)
    if how == "import":
        assert (await bench.bring(bench.web.put("/f", reply(PNG)), campaign_id=campaign_id))["status"] == "complete"
        await until(_no_task)
        [item] = await bench.media(campaign_id)
    else:
        target = Target(user_id=bench.user_id, client_id=bench.client_id, campaign_id=campaign_id)
        given = await media_import.add_uploaded_image(target, PNG, ".png", "oven.png", str(uuid.uuid4()))
        [item] = await bench.media(campaign_id)
        assert given.id == item.id
    assert (len(tries), len(added), ends) == (2, 1, []) and len(bench.store.files) == 1


async def test_an_uploaded_image_is_the_one_of_the_try_that_counted(bench, monkeypatch):
    campaign_id, failed, real = await bench.campaign(), [], media_import._change

    async def change(*args, **values):
        if values["status"] == "complete" and not failed:
            failed.append(1)
            raise sa_exc.DBAPIError("UPDATE", None, Exception("gone"), connection_invalidated=True)
        return await real(*args, **values)

    monkeypatch.setattr(media_import, "_change", change)
    target = Target(user_id=bench.user_id, client_id=bench.client_id, campaign_id=campaign_id)
    given = await media_import.add_uploaded_image(target, PNG, ".png", "oven.png", str(uuid.uuid4()))
    [item] = await bench.media(campaign_id)
    assert failed and given.id == item.id


@KINDS
async def test_a_connection_the_server_ends_during_the_last_step(bench, monkeypatch, kind):
    """The real error of a database that restarts, with the real driver."""
    if not bench.world.is_postgres:
        pytest.skip("set TEST_POSTGRES_URL")
    target = await _target(bench, "campaign")
    place, name = (
        (media_import, "append_campaign_image") if kind == "image" else (video_assets, "confirm_video_upload")
    )
    real, calls = getattr(place, name), []

    async def ended(db, *args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            pid = (await db.execute(sa.text("SELECT pg_backend_pid()"))).scalar_one()
            async with bench.world.sessions() as s:
                await s.execute(sa.text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        return await real(db, *args, **kwargs)

    monkeypatch.setattr(place, name, ended)
    assert (await bench.bring(bench.web.put("/f", reply(FILES[kind])), **target))["status"] == "complete"
    assert len(calls) == 2 and await _count(bench, target) == 1 and len(bench.store.files) == 1


def _refusal(state):
    error = Exception("x")
    error.sqlstate = state
    return error


@pytest.mark.parametrize("error, again", [
    (ConnectionResetError(), True),
    (media_import._NoAnswer(), True),
    (asyncpg.CannotConnectNowError("starting up"), True),
    (asyncpg.TooManyConnectionsError("full"), True),
    (sa_exc.TimeoutError("no free connection"), True),
    (sa_exc.InterfaceError("SELECT", None, Exception("connection is closed")), True),
    (sa_exc.DBAPIError("COMMIT", None, Exception("x"), connection_invalidated=True), True),
    (sa_exc.DBAPIError("SELECT", None, _refusal("57P01")), True),
    (sa_exc.DBAPIError("SELECT", None, _refusal("40P01")), True),
    (sa_exc.DBAPIError("SELECT", None, Exception("x")), False),
    (sa_exc.IntegrityError("INSERT", None, _refusal("23503")), False),
    (sa_exc.ProgrammingError("SELECT", None, _refusal("42P01")), False),
    (media_import._JobTaken(), False),
    (media_import.ImportFailed("no"), False),
])
def test_only_trouble_that_may_pass_is_tried_again(error, again):
    assert media_import._may_pass(error) == again


# ── A Client or an account is deleted at the same moment ─────────────────────


@KINDS
@pytest.mark.parametrize("what", ["client", "account"])
async def test_a_delete_during_the_last_step_waits_for_it(bench, monkeypatch, caplog, kind, what):
    """The delete takes the jobs, then the media and the Campaigns. So does the last step: its own job comes first."""
    if not bench.world.is_postgres:
        pytest.skip("SQLite has no row locks: set TEST_POSTGRES_URL")
    monkeypatch.setattr(media_import, "LATE_SECONDS", 0.1)
    target = await _target(bench, "campaign")
    session, deletes, calls = await bench.world.session(bench.user_id), [], []

    async def delete_client() -> None:
        reply_ = await bench.world.http.delete(f"/api/v1/clients/{bench.client_id}", headers=session)
        assert reply_.status_code == 204, reply_.text

    async def delete_account() -> None:
        async with bench.world.sessions() as s:
            await s.execute(sa.select(User.id).where(User.id == bench.user_id).with_for_update())
            await wipe_user(s, bench.user_id)
            await s.commit()

    async def waits_for_a_lock() -> bool:
        async with bench.world.sessions() as s:
            return (await s.execute(sa.text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ))).scalar_one() > 0

    place = media_import if kind == "image" else video_assets
    name = "append_campaign_image" if kind == "image" else "lock_status"
    real = getattr(place, name)

    async def then_delete(*args, **kwargs):
        done = await real(*args, **kwargs)  # the Campaign is locked now
        calls.append(1)
        if not deletes:
            deletes.append(asyncio.create_task(delete_client() if what == "client" else delete_account()))
            async with asyncio.timeout(10):
                while not await waits_for_a_lock():
                    await asyncio.sleep(0.02)
        return done

    monkeypatch.setattr(place, name, then_delete)
    job_id = await bench.start(bench.web.put("/f", reply(FILES[kind])), **target)
    await until(lambda: deletes and deletes[0].done())
    await deletes[0]
    await until(_no_task)
    if kind == "video":  # ready, and then its Client went before the job was complete
        await bench.nothing_is_left()
    # Nobody was the victim of a deadlock: neither had to begin again.
    assert calls == [1] and "the database has trouble" not in caplog.text
    assert await bench.job(job_id) is None and await _count(bench, target) == 0
    async with bench.world.sessions() as s:
        assert (await s.execute(sa.select(Client.id).where(Client.user_id == bench.user_id))).first() is None


# ── The clean-up after an outage ─────────────────────────────────────────────


async def test_a_job_is_ended_when_two_runs_saw_the_same_old_sign(bench):
    job_id = await _silent_job(bench)
    never = await bench.world.add(Job(
        user_id=bench.user_id, client_id=bench.client_id, job_type="media_import", status="pending",
    ))
    assert await fail_interrupted_imports() == 0
    # One worker is back: its sign is another one, even if that is old again by the next run.
    await bench.change_job(job_id, {"_alive": 7.0})
    assert await fail_interrupted_imports() == 1
    assert [(await bench.job(j)).status for j in (job_id, never.id)] == ["in_progress", "failed"]
    assert await fail_interrupted_imports() == 1
    assert (await bench.job(job_id)).error_details == INTERRUPTED


async def test_a_run_that_fails_is_none_of_the_two(bench, monkeypatch):
    """The workers could not sign during it either."""
    job_id, outage = await _silent_job(bench), _Outage(monkeypatch)
    assert await fail_interrupted_imports() == 0
    outage.left = 1
    with pytest.raises(ConnectionRefusedError):
        await fail_interrupted_imports()
    assert await fail_interrupted_imports() == 0
    assert (await bench.job(job_id)).status == "in_progress"
    assert await fail_interrupted_imports() == 1


async def test_files_that_cannot_be_deleted_do_not_hold_back_the_open_jobs(bench, monkeypatch):
    monkeypatch.setattr(media_import, "RECOVERY_BATCH", 2)
    order = []

    async def broken(_bucket, path):
        order.append(path)
        return False

    monkeypatch.setattr(supabase_storage, "remove_object", broken)
    for due in (3.0, 2.0, 1.0):  # older than the open one
        await bench.world.add(Job(
            user_id=bench.user_id, client_id=bench.client_id, job_type="media_import", status="failed",
            result={"_stored": {"bucket": "article-images", "path": f"{due}.png"}, "_again": due},
        ))
    job_id = await _silent_job(bench, _stored={"bucket": "article-images", "path": "open.png"})
    assert await fail_interrupted_imports() == 0
    assert order == ["1.0.png", "2.0.png"]  # the one that waits longest first, so none waits for ever
    assert await fail_interrupted_imports() == 1
    assert (await bench.job(job_id)).status == "failed" and order[2:] == ["open.png", "3.0.png"]
