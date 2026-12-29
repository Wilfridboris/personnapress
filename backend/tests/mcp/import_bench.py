"""What the tests of ``import_media_from_link`` share: the real endpoint, worker and guarded fetch. Only Storage is a stand-in."""
import asyncio
import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest_asyncio
from sqlalchemy import delete, event, select, update

from app.core.config import settings
from app.db.repositories.models import Article, Campaign, Job, MediaItem, utcnow
from app.services import media_import
from tests.mcp.media_world import MemoryStorage, running_web, share_certificates
from tests.mcp.real_app import router


async def until(ready, seconds: float = 20) -> None:
    async with asyncio.timeout(seconds):
        while not ready():
            await asyncio.sleep(0.01)


@contextmanager
def connections(world):
    """The database connections in use, whoever took them."""
    engine = world.sessions.kw["bind"].sync_engine
    in_use = set()

    def taken(connection, _record, _proxy):
        in_use.add(id(connection))

    def given_back(connection, _record):
        in_use.discard(id(connection))

    event.listen(engine, "checkout", taken)
    event.listen(engine, "checkin", given_back)
    try:
        yield in_use
    finally:
        event.remove(engine, "checkout", taken)
        event.remove(engine, "checkin", given_back)


class Bench:
    def __init__(self, world, web, store, folder, user_id, client_id, token):
        self.world, self.web, self.store, self.folder = world, web, store, folder
        self.user_id, self.client_id, self.token = user_id, client_id, token

    async def start(self, link: str, **target) -> str:
        reply_ = await self.world.call(
            "import_media_from_link", self.token, link=link, **(target or {"client_id": self.client_id})
        )
        assert reply_.data["next"]
        return reply_.data["job_id"]

    async def job(self, job_id) -> Job:
        return await self.world.load(Job, job_id)

    async def closed(self, job_id) -> Job:
        async with asyncio.timeout(20):
            while (job := await self.job(job_id)).status in ("pending", "in_progress"):
                await asyncio.sleep(0.02)
        return job

    async def ended(self, job_id, token=None) -> dict:
        """What ``get_job`` says once the job has ended."""
        await self.closed(job_id)
        return (await self.world.call("get_job", token or self.token, job_id=job_id)).data

    async def bring(self, link: str, **target) -> dict:
        return await self.ended(await self.start(link, **target))

    async def campaign(self, **fields) -> uuid.UUID:
        return await self.world.campaign(self.client_id, **fields)

    async def media(self, campaign_id) -> list[MediaItem]:
        async with self.world.sessions() as s:
            return list((await s.execute(select(MediaItem).where(MediaItem.campaign_id == campaign_id))).scalars())

    async def change(self, campaign_id, **fields) -> None:
        async with self.world.sessions() as s:
            await s.execute(update(Campaign).where(Campaign.id == campaign_id).values(**fields))
            await s.commit()

    async def schedule_blog(self, campaign_id) -> None:
        await self.world.add(Article(
            client_id=self.client_id, campaign_id=campaign_id, slug=f"blog-{campaign_id}", title="Blog", html="<p>Blog</p>",
            status="hidden", scheduled_at=utcnow() + timedelta(days=2),
        ))

    async def change_job(self, job_id, notes=None, **fields) -> None:
        """``notes`` are laid over the job's result."""
        async with self.world.sessions() as s:
            job = await s.get(Job, uuid.UUID(str(job_id)))
            job.result = {**(job.result or {}), **(notes or {})}
            for name, value in fields.items():
                setattr(job, name, value)
            await s.commit()

    async def silent(self, job_id, seconds: float = media_import.LOST_SECONDS + 20) -> None:
        """The job as if its worker wrote its last sign of life that long ago."""
        await self.change_job(job_id, {"_alive": await self.now() - seconds})

    async def recover(self) -> int:
        """What two runs of the clean-up end: the first only notes who is silent."""
        media_import._silent = {}
        return await media_import.fail_interrupted_imports() + await media_import.fail_interrupted_imports()

    async def now(self) -> float:
        async with self.world.sessions() as s:
            return await media_import._now(s)

    async def erase(self, campaign_id) -> None:
        async with self.world.sessions() as s:
            await s.execute(delete(MediaItem).where(MediaItem.campaign_id == campaign_id))
            await s.execute(delete(Campaign).where(Campaign.id == campaign_id))
            await s.commit()

    async def nothing_is_left(self, *campaigns) -> None:
        # The job says why a moment before its file is deleted.
        await until(lambda: not self.store.files and not any(self.folder.iterdir()), 5)
        for campaign_id in campaigns:
            assert await self.media(campaign_id) == []

    async def refused(self, link: str, reason: str) -> None:
        """The import fails with this reason for both targets, and leaves nothing."""
        campaign_id = await self.campaign()
        for target in ({"client_id": self.client_id}, {"campaign_id": campaign_id}):
            job = await self.bring(link, **target)
            assert (job["status"], job["failure"]) == ("failed", reason)
            assert "media_token" not in job and "media_id" not in job and "import_media_from_link" in job["next"]
            await self.nothing_is_left(campaign_id)

    def connections(self):
        return connections(self.world)


@pytest_asyncio.fixture
async def bench(world, setup, monkeypatch, tmp_path):
    monkeypatch.setattr(router("media_imports"), "run_media_import", media_import.run_media_import)
    monkeypatch.setattr(media_import, "_slots", asyncio.Semaphore(media_import.MAX_AT_ONCE))
    monkeypatch.setattr(media_import, "_CHECK_PAUSES", (0.0, 0.0))
    monkeypatch.setattr(media_import, "_RETRY_PAUSES", (0.01,))
    monkeypatch.setattr(media_import, "_silent", {})
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(settings, "MEDIA_IMPORT_DIR", str(folder))
    share_certificates(monkeypatch)
    user_id, client_id, draft, _ = setup
    async with running_web(monkeypatch) as web:
        yield Bench(world, web, MemoryStorage(monkeypatch), folder, user_id, client_id, draft)
        await media_import.stop_imports()
