"""Publishes of a stopping process (Story 36-4): they end, and no new one starts."""
import asyncio

import pytest

from app.workers import running_publishes
from app.workers.running_publishes import detached, stop_starting, tracked, wait_for_running


class Work:
    def __init__(self):
        self.events, self.release = [], asyncio.Event()

    async def publish(self, name="post"):
        self.events.append(f"{name} started")
        await self.release.wait()
        self.events.append(f"{name} recorded")
        return name


async def test_a_publish_ends_when_its_caller_is_cancelled():
    """APScheduler cancels its jobs when it shuts down, and uvicorn its requests."""
    work = Work()
    caller = asyncio.create_task(tracked(work.publish)())
    await asyncio.sleep(0.01)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    work.release.set()
    stop_starting()
    await wait_for_running(1)
    assert work.events == ["post started", "post recorded"]


async def test_nothing_starts_while_the_process_stops():
    work = Work()
    work.release.set()
    stop_starting()
    assert await tracked(work.publish)() is None
    await detached(work.publish)()
    await asyncio.sleep(0.01)
    assert work.events == []
    assert await tracked(also_when_stopping=True)(work.publish)("short") == "short"


async def test_a_publish_inside_another_is_part_of_it():
    """The catch-up runs ``run_publish``: the one it has started goes on in a stopping process."""
    work = Work()

    @tracked
    async def sweep():
        stop_starting()
        return await tracked(work.publish)()

    work.release.set()
    assert await sweep() == "post"


async def test_a_route_does_not_wait_and_its_error_is_logged(caplog):
    work = Work()

    async def broken():
        raise RuntimeError("no database")

    await detached(work.publish)("asked")
    await detached(broken)()
    await asyncio.sleep(0.01)
    assert work.events == ["asked started"]
    assert "a publish ended with an error" in caplog.text
    work.release.set()
    await wait_for_running(1)
    assert work.events[-1] == "asked recorded" and not running_publishes._tasks


async def test_the_wait_ends_at_its_limit(caplog):
    work = Work()
    await detached(work.publish)()
    await asyncio.wait_for(wait_for_running(0.05), 1)
    assert "did not end in 0 seconds" in caplog.text and work.events == ["post started"]
    work.release.set()
    await wait_for_running(1)


def test_every_worker_that_publishes_is_tracked():
    """Persisted triggers and the scheduler name these functions, so the names stay what they are."""
    from app.workers import publish, publish_articles, publish_catchup, publish_continuation, publish_retry

    for module, name in [
        (publish, "run_publish"), (publish, "publish_github_job"), (publish, "run_publish_headless"),
        (publish_retry, "run_publish_retry"), (publish_continuation, "run_publish_continuation"),
        (publish_catchup, "scheduled_publish_catchup"), (publish_articles, "publish_due_articles"),
    ]:
        worker = getattr(module, name)
        assert (worker.__module__, worker.__name__) == (module.__name__, name)
        assert hasattr(worker, "__wrapped__")
