"""For tests with a mocked database: which scheduled publishes of a Campaign wait (Story 36-6a)."""
from contextlib import ExitStack, contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

_READERS = (
    "app.services.campaign_schedule",
    "app.services.campaign_review",
    "app.routers.publishing",
    "app.routers.campaigns",
    "app.routers.campaign_destinations",
)


@contextmanager
def waiting(*jobs, finished=(), triggers=None, made=None, open_job=None):
    """These runs wait (a None is left out), those publishes ended before, ``open_job`` is being sent.
    Yields the scheduler.

    ``made``: a list that the test's ``create_job`` fills. Its jobs wait too, each for its own Campaign.
    """
    blog_out = {"blog_is_live": False, "blog_was_committed": False}

    async def waits(db, campaign_id):
        deleted = [call.args[0] for call in getattr(getattr(db, "delete", None), "await_args_list", ())]
        found = [job for job in jobs if job is not None] + [j for j in made or () if j.campaign_id == campaign_id]
        return [job for job in found if job not in deleted]

    with ExitStack() as stack:
        for module in _READERS:
            stack.enter_context(patch(f"{module}.waiting_runs", AsyncMock(side_effect=waits)))
        stack.enter_context(
            patch("app.services.campaign_schedule.finished_publish_jobs", AsyncMock(return_value=list(finished))))
        for module in ("campaign_schedule", "campaign_review"):
            stack.enter_context(patch(f"app.services.{module}.open_publish", AsyncMock(return_value=open_job)))
        stack.enter_context(
            patch("app.services.campaign_review.get_published_platforms_for_campaign", AsyncMock(return_value=set())))
        for name, value in blog_out.items():
            stack.enter_context(patch(f"app.services.publishing.{name}", AsyncMock(return_value=value)))
        yield stack.enter_context(patch("app.scheduler.scheduler.scheduler", triggers or MagicMock()))


@contextmanager
def ending(campaign, job, *, earlier=(), waits=(), out=()):
    """A run that ends: ``close_run`` finds this Campaign and this job. Yields the mocked session.

    ``earlier``: the finished jobs of the Campaign. ``waits``: its other waiting runs.
    ``out``: the platforms where a post of it is known to be out.
    """
    found = MagicMock()
    found.scalar_one_or_none.return_value = job
    found.scalars.return_value.first.return_value = None
    found.scalars.return_value.all.return_value = []
    db = AsyncMock()
    db.add = MagicMock()
    db.__aenter__.return_value = db
    db.__aexit__.return_value = False
    db.execute.return_value = found
    db.get.return_value = job
    with waiting(*waits, finished=earlier), ExitStack() as stack:
        for name, value in {
            "app.services.campaign_schedule.lock_campaign": campaign,
            "app.services.publishing.get_published_platforms_for_campaign": set(out),
        }.items():
            stack.enter_context(patch(name, AsyncMock(return_value=value)))
        yield db
