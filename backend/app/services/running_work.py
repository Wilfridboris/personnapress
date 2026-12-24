"""Work that is running in this process now, by Campaign.

Two things about a Campaign are in no REST answer: a GitHub publish that is
running, and the job id of the run that writes it. The routes that start them
note them here, and the workers cross them out. The API is one process, so a
restart that forgets a note has also ended the work.
"""
import functools
import time
import uuid
from typing import Awaitable, Callable, Optional, Union

GITHUB_PUBLISH = "github_publish"
GENERATION = "generation"

#: A note is dropped after this long, in case a worker never started.
MAX_AGE_SECONDS = 30 * 60

_Id = Union[uuid.UUID, str]
_notes: dict[tuple[str, str], tuple[str, float]] = {}


def note_started(kind: str, campaign_id: _Id, job_id: _Id) -> None:
    _notes[(kind, str(campaign_id))] = (str(job_id), time.monotonic())


def ends(kind: str) -> Callable:
    """For a worker whose first argument is the job id: cross the job out when it ends, however it ends."""

    def wrap(worker: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
        @functools.wraps(worker)
        async def run(job_id: _Id, *args, **kwargs) -> None:
            try:
                await worker(job_id, *args, **kwargs)
            finally:
                for key in [k for k, (noted, _) in _notes.items() if k[0] == kind and noted == str(job_id)]:
                    del _notes[key]

        return run

    return wrap


def running_job_id(kind: str, campaign_id: _Id) -> Optional[str]:
    """The job of this kind that runs for the Campaign now, or None."""
    job_id, started = _notes.get((kind, str(campaign_id)), (None, 0.0))
    return job_id if job_id and time.monotonic() - started < MAX_AGE_SECONDS else None
