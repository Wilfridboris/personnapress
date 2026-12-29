"""Publishes that run now, so that a stopping process lets them finish (Story 36-4).

A publish runs in a task of its own. APScheduler cancels its jobs when it
shuts down, and uvicorn its requests: both only wait for that task, so the
publish goes on. When the process stops (``app.main``), nothing new starts and
the running ones get ``STOP_WAIT_SECONDS``. One that takes longer is cut off
with the process, and ``publish_continuation`` closes its job after the start.

What is refused here is not lost. A scheduled publish keeps its job and its
time for the catch-up, a continuation its record on the post, and a publish
somebody just asked for is closed as not sent.
"""
import asyncio
import functools
import logging
from typing import Any, Awaitable, Callable, Coroutine, Optional

logger = logging.getLogger(__name__)

STOP_WAIT_SECONDS = 90.0
#: Scheduled publishes at once: each holds a database connection until it ends, and after an outage all start together.
SCHEDULED_AT_ONCE = 5

Worker = Callable[..., Awaitable[Any]]

_tasks: set[asyncio.Task] = set()
_stopping = False
_scheduled = asyncio.Semaphore(SCHEDULED_AT_ONCE)


def allow_starting() -> None:
    global _stopping, _scheduled
    _stopping = False
    _scheduled = asyncio.Semaphore(SCHEDULED_AT_ONCE)  # it belongs to the event loop that waits on it


def a_place_for_a_scheduled_one() -> asyncio.Semaphore:
    """To wait for with ``async with``, before opening a session. Check ``stopping()`` once you have it."""
    return _scheduled


def stop_starting() -> None:
    global _stopping
    _stopping = True


def stopping() -> bool:
    """For loops over several publishes: end between two of them."""
    return _stopping


def _run(work: Coroutine[Any, Any, Any]) -> asyncio.Task:
    task = asyncio.get_running_loop().create_task(work)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def tracked(worker: Optional[Worker] = None, *, also_when_stopping: bool = False) -> Any:
    """For a worker that publishes: it ends even when its caller is cancelled, and does not start in a stopping process.

    ``also_when_stopping`` is for short work that nothing would do later.
    """
    if worker is None:
        return functools.partial(tracked, also_when_stopping=also_when_stopping)

    @functools.wraps(worker)
    async def run(*args, **kwargs):
        if asyncio.current_task() in _tasks:
            return await worker(*args, **kwargs)  # part of a publish that is tracked already
        if _stopping and not also_when_stopping:
            logger.info("%s not started: the process is stopping", worker.__name__)
            return None
        return await asyncio.shield(_run(worker(*args, **kwargs)))

    return run


def detached(worker: Worker) -> Worker:
    """For a route's background task: start the worker and return, so that uvicorn does not wait for it."""

    async def end(work: Awaitable[Any]) -> None:
        try:
            await work
        except Exception:
            logger.error("a publish ended with an error", exc_info=True)

    @functools.wraps(worker, updated=())
    async def start(*args, **kwargs) -> None:
        if _stopping:
            logger.warning("a publish was not started: the process is stopping")
            return
        _run(end(worker(*args, **kwargs)))

    return start


async def wait_for_running(timeout: float) -> None:
    """Let the running publishes end. Call ``stop_starting`` first."""
    loop = asyncio.get_running_loop()
    until = loop.time() + timeout
    await asyncio.sleep(0)  # a job submitted just before gets to its first line
    if _tasks:
        logger.info("Waiting for %d publish(es) to end", len(_tasks))
    while _tasks and (left := until - loop.time()) > 0:
        await asyncio.wait(set(_tasks), timeout=left)
    if _tasks:
        logger.warning("%d publish(es) did not end in %.0f seconds and will be cut off", len(_tasks), timeout)
