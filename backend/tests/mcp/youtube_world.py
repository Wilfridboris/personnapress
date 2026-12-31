"""A pretend YouTube that keeps what it got, and a Campaign with a Short that goes out through the real routes and workers.

``PretendYouTube`` follows Google's rules for uploads in pieces, as its documentation gives them. Any single
call can go wrong in every way of ``FAULTS``. What it holds in ``videos`` is the truth the tests compare with.
"""
import asyncio
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Callable, Optional, Union
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import select, text

from app.core.security import encrypt_credential
from app.db.repositories import campaign_posts, platform_connections
from app.db.repositories.models import CampaignPost, Job, MediaItem, PlatformConnection, PostFormat
from app.integrations import supabase_storage, youtube_auth, youtube_video
from app.services import publishing, youtube_publish
from app.services import video_publish as vp
from app.workers import publish_continuation
from app.workers.publish import run_publish
from app.workers.publish_retry import run_publish_retry
from tests.mcp.real_app import router
from tests.services.test_media_staging import FACTS

UNIT = 10
#: Two whole pieces and a rest: every kind of step takes part.
VIDEO = b"0123456789abcdefghijKLMNO"
OTHER_VIDEO = b"9876543210jihgfedcbaONMLK"
SECRET = "SESSION-SECRET"

#: What can go wrong with one call. ``late``: it arrives long after we gave up. ``twice``: it arrives two times.
FAULTS = ("lost", "hang", "late", "500", "500_after", "garbage", "twice", "404", "401", "killed")


class Killed(BaseException):
    """The process ends here. Nothing after it runs, no clean-up either."""


class Session:
    def __init__(self, metadata: dict, total: int):
        self.metadata, self.total, self.data = metadata, total, b""
        self.video_id: Optional[str] = None


class PretendYouTube:
    def __init__(self):
        self.sessions: dict[str, Session] = {}
        self.videos: dict[str, dict] = {}
        self.calls: list[str] = []
        #: The number of the call that goes wrong, and how.
        self.fault: Optional[tuple[int, str]] = None
        #: What Google answers when it is asked about the session with this number, for as long as it is here.
        self.about: dict[int, Union[httpx.Response, Exception, Callable]] = {}
        #: Per kind of call: an answer that Google gives instead, for as long as it is here.
        self.refuse: dict[str, httpx.Response] = {}
        self.upload_status = {"uploadStatus": "processed"}
        self.killed = False
        self._late: list[tuple[int, httpx.Request, str]] = []

    def client(self, **options) -> httpx.AsyncClient:
        assert not options.get("follow_redirects"), "the address of a session must not be followed elsewhere"
        return httpx.AsyncClient(transport=httpx.MockTransport(self._answer), timeout=options.get("timeout"))

    def titles(self) -> list[str]:
        return [video["metadata"]["snippet"]["title"] for video in self.videos.values()]

    def _kind(self, request: httpx.Request) -> str:
        if request.url.host == "oauth2.googleapis.com":
            return "token"
        if request.method == "POST":
            return "start"
        if request.method == "GET":
            return "status"
        if request.headers["Content-Range"].startswith("bytes */"):
            return "ask"
        first, last, total = map(int, re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", request.headers["Content-Range"]).groups())
        return "last" if last == total - 1 else "piece"

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        kind = self._kind(request)
        number = len(self.calls)
        self.calls.append(kind)
        for due in [item for item in self._late if item[0] <= number]:
            self._late.remove(due)
            self._do(due[1], due[2])
        await asyncio.sleep(0)
        if kind == "ask" and self.about:
            said = self.about.get(int(parse_qs(urlsplit(str(request.url)).query)["upload_id"][0].rpartition("-")[2]))
            said = await said() if callable(said) else said
            if isinstance(said, Exception):
                raise said
            if said is not None:
                return said
        if kind in self.refuse:
            return self.refuse[kind]
        how = self.fault[1] if self.fault and self.fault[0] == number else None
        if how == "lost":
            raise httpx.ConnectError(f"no route to {request.url}")
        if how == "late":
            self._late.append((number + 3, request, kind))
            raise httpx.ReadTimeout(f"no answer from {request.url}")
        if how == "500":
            return httpx.Response(500, text="backend error")
        if how in ("404", "401"):
            reason = {"404": "notFound", "401": "authError"}[how]
            return httpx.Response(int(how), json={"error": {"errors": [{"reason": reason, "message": "their words"}]}})
        reply = self._do(request, kind)
        if how == "twice":
            return self._do(request, kind)
        if how == "hang":
            raise httpx.ReadTimeout(f"no answer from {request.url}")
        if how == "500_after":
            return httpx.Response(500, text="backend error")
        if how == "garbage":
            return httpx.Response(200, text="<html>")
        if how == "killed":
            self.killed = True
            raise Killed()
        return reply

    def _do(self, request: httpx.Request, kind: str) -> httpx.Response:
        if kind == "token":
            return httpx.Response(200, json={"access_token": "fresh-token", "expires_in": 3599})
        if kind == "status":
            video_id = parse_qs(request.url.query.decode())["id"][0]
            items = [{"id": video_id, "status": self.upload_status}] if video_id in self.videos else []
            return httpx.Response(200, json={"items": items})
        if kind == "start":
            key = f"{SECRET}-{len(self.sessions) + 1}"
            self.sessions[key] = Session(json.loads(request.content), int(request.headers["X-Upload-Content-Length"]))
            return httpx.Response(200, headers={
                "Location": f"https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id={key}"
            })
        session = self.sessions.get(parse_qs(urlsplit(str(request.url)).query)["upload_id"][0])
        if session is None:
            return httpx.Response(404, text="not found")
        if session.video_id is None and kind != "ask":
            first, last, total = map(int, re.findall(r"\d+", request.headers["Content-Range"]))
            assert total == session.total and len(request.content) == last - first + 1
            if kind == "piece":
                assert len(request.content) % UNIT == 0, "a piece that Google does not take"
            if first <= len(session.data):
                session.data = session.data[:first] + request.content
            if len(session.data) == session.total:
                session.video_id = f"video-{len(self.videos) + 1}"
                self.videos[session.video_id] = {"metadata": session.metadata, "data": session.data}
        if session.video_id:
            return httpx.Response(200, json={"id": session.video_id})
        have = {"Range": f"bytes=0-{len(session.data) - 1}"} if session.data else {}
        return httpx.Response(308, headers=have)


def google_says(status: int, reason: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"errors": [{"reason": reason, "message": "Google's own words"}]}})


class Clock:
    """Waiting costs nothing. It starts at the real time, as the claims on a post use that."""

    def __init__(self):
        self.now = datetime.now(timezone.utc).timestamp()

    def time(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


class ShortWorld:
    """One person, a Client with a channel, and an approved Campaign with a Short."""

    def __init__(self, world, youtube: PretendYouTube, clock: Clock, started: list, files: dict):
        self.world, self.youtube, self.clock, self.started, self.files = world, youtube, clock, started, files

    async def make(self, *others: str, content: Optional[dict] = None, answer: Optional[bool] = False,
                   token_minutes: int = 50, timezone_name: Optional[str] = None, facts: Optional[dict] = None):
        self.user_id = await self.world.user()
        self.headers = await self.world.session(self.user_id)
        self.client_id = await self.world.client(self.user_id, *others)
        if timezone_name:
            await self.sql("UPDATE clients SET roadmap_config = jsonb_build_object('timezone', cast(:v as text)) "
                           "WHERE id = :c", v=timezone_name, c=self.client_id)
        await self.world.add(PlatformConnection(
            client_id=self.client_id, platform="youtube", encrypted_credentials=self._credential("UC1", answer, token_minutes),
        ))
        self.campaign_id = await self.world.campaign(self.client_id, status="approved")
        self.media_id = await self.video(VIDEO, **(facts or {}))
        await self.world.add(CampaignPost(
            campaign_id=self.campaign_id, client_id=self.client_id, platform="youtube", post_format=PostFormat.short,
            media_refs=[str(self.media_id)],
            content={"caption": "Two days\nin every loaf.", "title": "Why it takes two days", **(content or {})},
        ))
        return self

    def _credential(self, channel_id: str, answer: Optional[bool], token_minutes: int) -> str:
        return encrypt_credential(json.dumps({
            "refresh_token": "refresh" if channel_id == "UC1" else f"refresh-{channel_id}",
            "access_token": "old-token", "channel_id": channel_id, "channel_title": "Bakery",
            "access_token_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=token_minutes)).isoformat(),
            "channel_read_at": "2026-12-29T00:00:00+00:00", "made_for_kids": answer,
        }))

    async def connect_another_channel(self) -> str:
        """The person connects channel UC2 in place of UC1. Returns what is stored for it."""
        stored = self._credential("UC2", True, 50)
        await self.sql("UPDATE platform_connections SET encrypted_credentials = :v WHERE client_id = :c "
                       "AND platform = 'youtube'", v=stored, c=self.client_id)
        return stored

    async def credential(self) -> str:
        return (await self.sql("SELECT encrypted_credentials FROM platform_connections WHERE client_id = :c "
                               "AND platform = 'youtube'", c=self.client_id)).scalar_one()

    async def video(self, data: bytes, **facts) -> uuid.UUID:
        item_id = uuid.uuid4()
        path = f"campaigns/{self.campaign_id}/{item_id}.mp4"
        self.files[path] = data
        await self.world.add(MediaItem(
            id=item_id, campaign_id=self.campaign_id, client_id=self.client_id, media_type="video",
            url=f"https://store.example/{path}",
            meta={**FACTS, "byte_size": len(data), "storage_bucket": "videos", "storage_path": path, **facts},
        ))
        return item_id

    async def sql(self, statement: str, **values):
        async with self.world.sessions() as s:
            result = await s.execute(text(statement), values)
            await s.commit()
            return result

    async def leg(self) -> CampaignPost:
        async with self.world.sessions() as s:
            return (await s.execute(select(CampaignPost).where(
                CampaignPost.campaign_id == self.campaign_id, CampaignPost.platform == "youtube",
            ))).scalar_one()

    async def job(self) -> Job:
        """The publish that counts: the newest."""
        async with self.world.sessions() as s:
            return (await s.execute(
                select(Job).where(Job.campaign_id == self.campaign_id).order_by(Job.created_at.desc()).limit(1)
            )).scalar_one()

    async def ask(self, method: str, path: str, body: Optional[dict] = None) -> tuple[int, dict]:
        reply = await self.world.http.request(
            method, f"/api/v1/campaigns/{self.campaign_id}{path}", headers=self.headers, json=body
        )
        return reply.status_code, reply.json()

    async def publish(self, platforms=("youtube",)) -> Optional[str]:
        status, answer = await self.ask("POST", "/publish", {"platforms": list(platforms), "with_blog": False})
        assert status == 202, answer
        await self.work()
        return await self.result()

    async def first_run(self) -> Optional[str]:
        """A publish without its continuations."""
        status, answer = await self.ask("POST", "/publish", {"platforms": ["youtube"], "with_blog": False})
        assert status == 202, answer
        for _ in range(20):
            await asyncio.sleep(0)
        worker, args = self.started.pop()
        await worker(*args)
        return await self.result()

    async def retry(self, again: bool = False) -> tuple[int, dict]:
        status, answer = await self.ask("POST", "/publish/retry", {"platform": "youtube", "post_again_anyway": again})
        if status == 202:
            await self.work()
        return status, answer

    async def result(self, platform: str = "youtube") -> Optional[str]:
        return json.loads((await self.job()).error_details or "{}").get(platform)

    async def work(self) -> None:
        """What the server does by itself: the run that a route started, and every continuation until it is settled."""
        for _ in range(20):  # a route starts its worker in a task
            await asyncio.sleep(0)
        assert self.started, "no worker was started"
        while self.started:
            worker, args = self.started.pop(0)
            await self._until_killed(worker(*args))
        await self.go_on()

    async def go_on(self) -> None:
        for _ in range(200):
            leg, job = await self.leg(), await self.job()
            waits = (leg.meta or {}).get("publish_continuation")
            if job.status in ("complete", "failed"):
                return
            if waits:
                self.clock.now = max(self.clock.now, waits["next_run_at"])
                await self._until_killed(publish_continuation.run_publish_continuation(str(job.id), str(self.campaign_id)))
            else:
                self.clock.now += 3600
                await publish_continuation.recover_publish_continuations()
        raise AssertionError("the publish never ended")

    async def _until_killed(self, work) -> None:
        try:
            await work
        except Killed:
            # The next process finds what was written down, and a claim that has run out.
            self.youtube.killed = False
            vp._ACTIVE_PUBLISH_JOBS.clear()
            publish_continuation._RUNNING.clear()
            await self.sql(
                "UPDATE campaign_posts SET meta = jsonb_set(meta, '{publish_claim,expires_at}', '0') "
                "WHERE campaign_id = :c AND meta ? 'publish_claim'", c=self.campaign_id,
            )

    async def edit(self, media: Optional[list[str]] = None, **content) -> None:
        """Change the post, and approve it again, as a person does after a failure."""
        leg = await self.leg()
        status, answer = await self.ask("PUT", "/post-formats/youtube/media", {
            "items": [{"media_item_id": ref} for ref in media or leg.media_refs], **content,
        })
        assert status == 200, answer
        await self.sql("UPDATE campaigns SET status = 'approved' WHERE id = :c", c=self.campaign_id)


def pretend(monkeypatch, world) -> ShortWorld:
    youtube, clock, started, files = PretendYouTube(), Clock(), [], {}
    for module in (youtube_auth, youtube_video):
        monkeypatch.setattr(module, "httpx", SimpleNamespace(**{**vars(httpx), "AsyncClient": youtube.client}))

    async def read_range(_bucket, path, offset, length):
        data = files[path]
        return supabase_storage.RangeRead(data=data[offset:offset + length], total_size=len(data), etag="e1")

    monkeypatch.setattr(supabase_storage, "read_range", read_range)
    monkeypatch.setattr(youtube_publish, "PIECE_BYTES", UNIT)
    monkeypatch.setattr(youtube_publish, "_FINISH_MAX_BYTES", 2 * UNIT)
    monkeypatch.setattr(vp, "sleep", clock.sleep)
    monkeypatch.setattr(vp, "wall_now", clock.time)
    monkeypatch.setattr(vp, "monotonic", clock.time)

    # A process that was killed does not give its claim back.
    release = campaign_posts.release_publish_claim

    async def release_if_alive(*args, **kwargs):
        if not youtube.killed:
            await release(*args, **kwargs)

    monkeypatch.setattr(publishing, "release_publish_claim", release_if_alive)
    # ``publish_continuation`` looks for a live trigger; here a test is the scheduler.
    from app.scheduler import scheduler as scheduler_module

    monkeypatch.setattr(scheduler_module.scheduler, "get_job", lambda *_: None)

    # Whether a connection must be renewed is written in a session of its own.
    monkeypatch.setattr(platform_connections, "_health_session_factory", world.sessions)

    def noted(worker):
        async def start(*args):
            started.append((worker, args))
        return start

    monkeypatch.setattr(router("publishing"), "run_publish", noted(run_publish))
    monkeypatch.setattr(router("publishing"), "run_publish_retry", noted(run_publish_retry))
    return ShortWorld(world, youtube, clock, started, files)
