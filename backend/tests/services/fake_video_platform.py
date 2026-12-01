"""Test-only fake video platform for the durable video publish foundation (Story 29.3).

Two registered step sets drive the real engine (``run_resumable_publish``)
end to end with no network and no database:

- PULL (``fakepull``): ``container`` (the platform fetches our URL), a
  ``processing_wait`` status check, and a ``non_idempotent`` ``publish``.
- PUSH (``fakepush``): ``init`` (upload session), a ``chunked_upload`` step
  that calls ``video_publish.push_upload`` over a fake stored file, a
  ``finalize``, a ``processing_wait`` status check, and a ``non_idempotent``
  ``post``.

``LegStore`` patches every repository writer the engine and ``_publish_halted``
call with an in-memory leg whose claim lease honours a fake clock, so crash,
resume, continuation, timeout and concurrency behave as they would against the
real conditional UPDATEs (the SQL itself is not exercised here).
"""

from __future__ import annotations

import copy
import uuid
from contextlib import ExitStack
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock, patch

from app.core.exceptions import PlatformError
from app.db.repositories.models import PostFormat
from app.services import video_publish as vp
from app.services.publish_dispatch import (
    STEP_REGISTRY,
    PublishHalted,
    PublishStepResult,
)

PULL = "fakepull"
PUSH = "fakepush"
FORMAT = PostFormat.video
SECRET_TOKEN = "SECRET-ACCESS-TOKEN-123"
UPLOAD_URL = "https://upload.fake.example/session/abc?signature=SIGNED"


class FakeClock:
    def __init__(self, start: float = 1_800_000_000.0):
        self.now = start
        self.mono = 1000.0
        self.slept: list[float] = []

    def advance(self, seconds: float) -> None:
        self.now += seconds
        self.mono += seconds

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.advance(seconds)

    def patches(self):
        return [
            patch.object(vp, "wall_now", lambda: self.now),
            patch.object(vp, "monotonic", lambda: self.mono),
            patch.object(vp, "sleep", self.sleep),
        ]


@dataclass
class FakeServer:
    """The fake platform's side: what it received and how it answers."""

    processing_polls: int = 2  # pending answers before ready
    processing_forever: bool = False
    processing_fails: bool = False
    chunk_fail_at: Optional[int] = None  # raise once when this chunk index is sent
    chunk_seconds: float = 0.0  # fake time each chunk takes
    post_outcome: str = "ok"  # ok | unknown | refused
    retry_after: Optional[float] = None
    calls: list = field(default_factory=list)
    chunks: dict = field(default_factory=dict)
    polls: int = 0
    posts: int = 0
    clock: Optional[FakeClock] = None


@dataclass
class FakeFile:
    size: int
    etag: str = "etag-1"
    reads: list = field(default_factory=list)

    def data(self) -> bytes:
        return bytes((i * 7) % 251 for i in range(self.size))

    async def read_range(self, bucket: str, path: str, offset: int, length: int):
        self.reads.append((offset, length))
        blob = self.data()[offset: offset + length]
        return SimpleNamespace(data=blob, total_size=self.size, etag=self.etag)


def register_fake_platforms(server: FakeServer, file: FakeFile, *, chunk_size: int = 4,
                            protocol: vp.ChunkProtocol = vp.ChunkProtocol.INDEX,
                            server_offset=None):
    """Register the PULL and PUSH step sets; returns an undo callable."""

    async def pull_step(action: str, access_token: str, video_url: str = "", creation_id: str = "") -> PublishStepResult:
        server.calls.append(("pull", action))
        if action == "container":
            return PublishStepResult(ref="container-1")
        if action == "status":
            return _status(creation_id)
        if action == "publish":
            return _post()
        raise ValueError(action)

    def _status(ref: str) -> PublishStepResult:
        server.polls += 1
        if server.processing_fails:
            raise vp.ProcessingFailedError(PULL)
        if server.processing_forever or server.polls <= server.processing_polls:
            return vp.processing_pending(ref, retry_after_seconds=server.retry_after)
        return vp.processing_ready(ref)

    def _post() -> PublishStepResult:
        server.posts += 1
        if server.post_outcome == "unknown":
            server.post_outcome = "ok"
            raise PlatformError(PULL, 503, "upstream timeout")
        if server.post_outcome == "refused":
            raise PlatformError(PULL, 400, "refused")
        return PublishStepResult(ref=f"post-{server.posts}")

    async def push_step(
        action: str, access_token: str, upload_url: str = "", media_id: str = "",
        bucket: str = "campaign-videos", path: str = "", total_bytes: int = 0,
    ) -> PublishStepResult:
        server.calls.append(("push", action))
        if action == "init":
            return PublishStepResult(ref="media-1")
        if action == "upload":
            async def send_chunk(*, index, offset, data, is_last, state):
                if server.chunk_fail_at == index:
                    server.chunk_fail_at = None
                    raise ConnectionError("dropped")
                if server.clock is not None and server.chunk_seconds:
                    server.clock.advance(server.chunk_seconds)
                server.chunks[index] = bytes(data)
                etags = list(state.get("etags", []))
                etags.append(f"etag-{index}")
                return {"etags": etags}

            outcome = await vp.push_upload(
                platform=PUSH, bucket=bucket, path=path, total_bytes=total_bytes,
                chunk_size=chunk_size, send_chunk=send_chunk, protocol=protocol,
                server_offset=server_offset, upload_ref=media_id, read_range=file.read_range,
            )
            return PublishStepResult(ref=media_id, extra={"chunks": outcome["chunks"]})
        if action == "finalize":
            return PublishStepResult(ref=media_id)
        if action == "status":
            return _status(media_id)
        if action == "post":
            return _post()
        raise ValueError(action)

    keys = [(PULL, FORMAT), (PUSH, FORMAT)]
    for key in keys:
        STEP_REGISTRY.pop(key, None)
    STEP_REGISTRY[(PULL, FORMAT)] = pull_step
    STEP_REGISTRY[(PUSH, FORMAT)] = push_step

    def undo():
        for key in keys:
            STEP_REGISTRY.pop(key, None)

    return undo


def pull_plan() -> list[dict]:
    common = {"access_token": SECRET_TOKEN}
    return [
        {"name": "container", "kwargs": {**common, "action": "container", "video_url": UPLOAD_URL}},
        {"name": "await_ready", "kwargs": {**common, "action": "status"},
         "refs_from": {"creation_id": "container"}, "processing_wait": True},
        {"name": "publish", "kwargs": {**common, "action": "publish"},
         "refs_from": {"creation_id": "container"}, "non_idempotent": True},
    ]


def push_plan(total_bytes: int) -> list[dict]:
    common = {"access_token": SECRET_TOKEN}
    return [
        {"name": "init", "kwargs": {**common, "action": "init", "upload_url": UPLOAD_URL}},
        {"name": "upload", "kwargs": {**common, "action": "upload", "path": "c/1.mp4", "total_bytes": total_bytes},
         "refs_from": {"media_id": "init"}, "chunked_upload": True},
        {"name": "finalize", "kwargs": {**common, "action": "finalize"}, "refs_from": {"media_id": "init"}},
        {"name": "await_ready", "kwargs": {**common, "action": "status"},
         "refs_from": {"media_id": "init"}, "processing_wait": True},
        {"name": "post", "kwargs": {**common, "action": "post"},
         "refs_from": {"media_id": "init"}, "non_idempotent": True},
    ]


class LegStore:
    """In-memory campaign_posts leg with lease semantics on a fake clock."""

    def __init__(self, clock: FakeClock, platform: str):
        self.clock = clock
        self.platform = platform
        self.campaign_id = uuid.uuid4()
        self.client_id = uuid.uuid4()
        self.leg: Optional[dict] = None
        self.claim_writes = 0

    # repository fakes -----------------------------------------------------
    async def get_campaign_post(self, _db, campaign_id, platform, post_format, for_update=False):
        if self.leg is None:
            return None
        return SimpleNamespace(**copy.deepcopy(self.leg))

    async def upsert(self, _db, **kw):
        if self.leg is None:
            self.leg = {"meta": {}, "status": "pending", "published_at": None, "platform_post_id": None}
        self.leg["status"] = kw["status"]
        if kw.get("platform_post_id") is not None:
            self.leg["platform_post_id"] = kw["platform_post_id"]
        if kw.get("published_at") is not None:
            self.leg["published_at"] = kw["published_at"]

    async def set_progress(self, _db, **kw):
        self.leg["meta"]["publish_progress"] = copy.deepcopy(kw["progress"])

    async def set_failure(self, _db, **kw):
        self.leg["status"] = "failed"
        self.leg["meta"]["publish_failure"] = {"reason": kw["reason"]}

    async def clear_failure(self, _db, **kw):
        self.leg["meta"].pop("publish_failure", None)

    async def acquire(self, _db, **kw):
        self.claim_writes += 1
        claim = self.leg["meta"].get("publish_claim")
        if claim and claim["expires_at"] >= self.clock.now and claim["token"] != kw["token"]:
            return False
        self.leg["meta"]["publish_claim"] = {"token": kw["token"], "expires_at": self.clock.now + kw["ttl_seconds"]}
        return True

    async def release(self, _db, **kw):
        claim = self.leg["meta"].get("publish_claim")
        if claim and claim["token"] == kw["token"]:
            self.leg["meta"].pop("publish_claim", None)

    async def set_attempt(self, _db, **kw):
        self.leg["meta"]["publish_attempt"] = {"step": kw["step"]}

    async def clear_attempt(self, _db, **kw):
        return 1 if self.leg["meta"].pop("publish_attempt", None) else 0

    async def set_meta(self, _db, **kw):
        self.leg["meta"][kw["key"]] = copy.deepcopy(kw["value"])

    async def clear_meta(self, _db, **kw):
        for key in kw["keys"]:
            self.leg["meta"].pop(key, None)

    def patches(self):
        target = "app.services.publishing"
        return [
            patch(f"{target}.content_schemas.validate_content", lambda fmt, data: dict(data)),
            patch(f"{target}.get_campaign_post", AsyncMock(side_effect=self.get_campaign_post)),
            patch(f"{target}.upsert_campaign_post", AsyncMock(side_effect=self.upsert)),
            patch(f"{target}.set_publish_progress", AsyncMock(side_effect=self.set_progress)),
            patch(f"{target}.set_publish_failure", AsyncMock(side_effect=self.set_failure)),
            patch(f"{target}.clear_publish_failure", AsyncMock(side_effect=self.clear_failure)),
            patch(f"{target}.acquire_publish_claim", AsyncMock(side_effect=self.acquire)),
            patch(f"{target}.release_publish_claim", AsyncMock(side_effect=self.release)),
            patch(f"{target}.set_publish_attempt", AsyncMock(side_effect=self.set_attempt)),
            patch(f"{target}.clear_publish_attempt", AsyncMock(side_effect=self.clear_attempt)),
            patch(f"{target}.set_publish_meta", AsyncMock(side_effect=self.set_meta)),
            patch(f"{target}.clear_publish_meta", AsyncMock(side_effect=self.clear_meta)),
        ]

    @property
    def meta(self) -> dict:
        return self.leg["meta"] if self.leg else {}


async def publish_once(store: LegStore, plan: list[dict]) -> str:
    """One run of a fake publisher shaped like the real ones (PublishHalted first)."""
    from app.services import publishing

    campaign = SimpleNamespace(id=store.campaign_id, client_id=store.client_id)
    try:
        await publishing.run_resumable_publish(
            AsyncMock(),
            campaign_id=store.campaign_id,
            client_id=store.client_id,
            platform=store.platform,
            post_format=FORMAT,
            content={},
            step_calls=plan,
        )
        return "success"
    except PublishHalted as halt:
        return await publishing._publish_halted(
            AsyncMock(), campaign, platform=store.platform, fmt=FORMAT.value, halt=halt
        )
    except PlatformError as pe:
        await publishing.set_publish_failure(
            AsyncMock(), campaign_id=store.campaign_id, platform=store.platform,
            post_format=FORMAT.value, reason=pe.message,
        )
        return pe.message
    except Exception:
        await publishing.set_publish_failure(
            AsyncMock(), campaign_id=store.campaign_id, platform=store.platform,
            post_format=FORMAT.value, reason="Publishing failed unexpectedly. Try publishing again.",
        )
        return "failed"


class Harness:
    """Clock + store + fake platform registration in one context."""

    def __init__(self, platform: str, *, server: Optional[FakeServer] = None, file: Optional[FakeFile] = None, **register):
        self.clock = FakeClock()
        self.server = server or FakeServer()
        self.server.clock = self.clock
        self.file = file or FakeFile(size=10)
        self.store = LegStore(self.clock, platform)
        self._register = register
        self._stack = ExitStack()

    def __enter__(self):
        undo = register_fake_platforms(self.server, self.file, **self._register)
        self._stack.callback(undo)
        for p in self.clock.patches() + self.store.patches():
            self._stack.enter_context(p)
        return self

    def __exit__(self, *exc):
        self._stack.close()
        return False

    async def run_until_settled(self, plan: list[dict], max_runs: int = 50) -> list[str]:
        """Run like the worker and its APScheduler continuations: fire each continuation at its time."""
        results = []
        for _ in range(max_runs):
            result = await publish_once(self.store, plan)
            results.append(result)
            if result != "processing":
                return results
            cont = self.store.meta["publish_continuation"]
            wait = max(0.0, cont["next_run_at"] - self.clock.now)
            self.clock.advance(wait)
        raise AssertionError("did not settle")
