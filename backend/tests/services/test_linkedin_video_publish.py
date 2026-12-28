"""Tests for Story 29.9: publish LinkedIn native video (the second PUSH format).

Covers the thin Videos API calls (initializeUpload, one part PUT with its
ETag, finalizeUpload, status read, the video post) against a fake HTTP client,
the sealed upload session, the registered ``(linkedin, video)`` step, the plan,
the full plan through the real engine on the 29.3 fake clock and in-memory leg
(interrupted and resumed part upload without re-sending confirmed parts, ETags
carried to finalize, upload URL expiry forcing a rebuild, the upload time
budget, processing success after rescheduled polls, PROCESSING_FAILED,
timeout, definite and unknown post outcomes, an upload URL outside LinkedIn
refused before anything is sent), the publisher (member and organization
authors, organization 403, scope 403), routing in both dispatcher chains,
selection, validation and the format switch seed. No live API calls.
"""
import json
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.integrations.linkedin_version import LINKEDIN_API_VERSION
from app.core.exceptions import PlatformError
from app.db.repositories.models import CampaignPost, CampaignPostStatus, MediaItem, PostFormat
from tests.services.fake_video_platform import FakeClock, FakeFile, LegStore, publish_once

TOKEN = "SECRET-LI-TOKEN-123"
PART_SECRET = "SIGNEDPARTSECRET"
VIDEO_URL = "https://store.example.supabase.co/storage/v1/object/public/campaign-videos/c/v.mp4"
MEMBER = "urn:li:person:abc"
ORG = "urn:li:organization:42"
CREDS = {"access_token": TOKEN}
ORG_CREDS = {"access_token": TOKEN, "target": "organization", "org_id": "42"}

READY_META = {
    "status": "ready",
    "storage_bucket": "campaign-videos",
    "storage_path": "campaign-videos/c/v.mp4",
    "byte_size": 10,
    "duration_seconds": 30.0,
    "width": 1280,
    "height": 720,
    "container": "mp4",
    "video_codec": "h264",
    "audio_codec": "aac",
    "frame_rate": 30.0,
    "has_audio": True,
    "filename": "launch clip.mp4",
}


def _part_url(video: str, index: int) -> str:
    return f"https://www.linkedin.com/dms-uploads/{video}/part{index}?sig={PART_SECRET}"


# ---------------------------------------------------------------------------
# Thin LinkedIn calls against a fake HTTP client
# ---------------------------------------------------------------------------

def _resp(status=200, body=None, method="POST", headers=None):
    return httpx.Response(
        status, json=body if body is not None else {}, headers=headers or {},
        request=httpx.Request(method, "https://api.linkedin.com"),
    )


class _FakeClient:
    calls: list = []
    responses: list = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def _next(self):
        return _FakeClient.responses.pop(0) if len(_FakeClient.responses) > 1 else _FakeClient.responses[0]

    async def post(self, url, headers=None, json=None, **kwargs):
        _FakeClient.calls.append({"method": "POST", "url": url, "headers": headers, "json": json})
        return self._next()

    async def put(self, url, content=None, headers=None, **kwargs):
        _FakeClient.calls.append({"method": "PUT", "url": url, "headers": headers, "content": content})
        return self._next()

    async def get(self, url, headers=None, **kwargs):
        _FakeClient.calls.append({"method": "GET", "url": url, "headers": headers})
        return self._next()


@pytest.fixture
def fake_http():
    _FakeClient.calls = []
    _FakeClient.responses = [_resp(200, {})]
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        yield _FakeClient


def _init_body(video="urn:li:video:V1", parts=((0, 3), (4, 7), (8, 9)), host="www.linkedin.com", expires=1_900_000_000_000):
    return {
        "value": {
            "uploadUrlsExpireAt": expires,
            "video": video,
            "uploadInstructions": [
                {"uploadUrl": f"https://{host}/dms-uploads/x/part{i}?sig={PART_SECRET}", "firstByte": a, "lastByte": b}
                for i, (a, b) in enumerate(parts)
            ],
            "uploadToken": "",
        }
    }


async def test_initialize_sends_owner_and_size_and_reads_the_parts(fake_http):
    from app.integrations.linkedin import initialize_video_upload

    fake_http.responses = [_resp(200, _init_body())]
    started = await initialize_video_upload(TOKEN, ORG, 10)
    call = fake_http.calls[0]
    assert call["url"] == "https://api.linkedin.com/rest/videos?action=initializeUpload"
    assert call["json"] == {
        "initializeUploadRequest": {"owner": ORG, "fileSizeBytes": 10, "uploadCaptions": False, "uploadThumbnail": False}
    }
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert call["headers"]["LinkedIn-Version"] == LINKEDIN_API_VERSION
    assert started["video"] == "urn:li:video:V1"
    assert [(a, b) for a, b, _ in started["parts"]] == [(0, 3), (4, 7), (8, 9)]
    assert started["expires_at_ms"] == 1_900_000_000_000


@pytest.mark.parametrize("host", ["evil.example.com", "linkedin.com.evil.net"])
async def test_initialize_refuses_an_upload_url_outside_linkedin(fake_http, host):
    from app.integrations.linkedin import initialize_video_upload

    fake_http.responses = [_resp(200, _init_body(host=host))]
    with pytest.raises(PlatformError) as caught:
        await initialize_video_upload(TOKEN, MEMBER, 10)
    assert "outside LinkedIn" in caught.value.message
    assert len(fake_http.calls) == 1  # nothing was sent to the foreign host


async def test_part_put_sends_no_token_and_returns_the_etag(fake_http):
    from app.integrations.linkedin import upload_video_part

    fake_http.responses = [_resp(200, headers={"etag": '"abc123"'}, method="PUT")]
    etag = await upload_video_part(_part_url("V1", 0), b"data")
    call = fake_http.calls[0]
    assert call["method"] == "PUT" and call["content"] == b"data"
    assert "Authorization" not in call["headers"]
    assert call["headers"]["Content-Type"] == "application/octet-stream"
    assert etag == "abc123"


async def test_part_put_refuses_a_foreign_host_before_any_request(fake_http):
    from app.integrations.linkedin import upload_video_part

    with pytest.raises(PlatformError) as caught:
        await upload_video_part("http://www.linkedin.com/dms-uploads/x", b"data")
    assert "outside LinkedIn" in caught.value.message
    assert fake_http.calls == []


async def test_part_put_401_means_the_urls_expired(fake_http):
    from app.integrations.linkedin import LinkedInUploadUrlExpiredError, upload_video_part

    fake_http.responses = [_resp(401, method="PUT")]
    with pytest.raises(LinkedInUploadUrlExpiredError):
        await upload_video_part(_part_url("V1", 0), b"data")


async def test_part_without_etag_fails(fake_http):
    from app.integrations.linkedin import upload_video_part

    fake_http.responses = [_resp(200, method="PUT")]
    with pytest.raises(PlatformError) as caught:
        await upload_video_part(_part_url("V1", 0), b"data")
    assert "ETag" in caught.value.message


async def test_finalize_sends_the_etags_in_order(fake_http):
    from app.integrations.linkedin import finalize_video_upload

    await finalize_video_upload(TOKEN, "urn:li:video:V1", "", ["e0", "e1"])
    assert fake_http.calls[0]["json"] == {
        "finalizeUploadRequest": {"video": "urn:li:video:V1", "uploadToken": "", "uploadedPartIds": ["e0", "e1"]}
    }


async def test_finalize_expired_upload_url_is_recognised(fake_http):
    from app.integrations.linkedin import LinkedInUploadUrlExpiredError, finalize_video_upload

    fake_http.responses = [_resp(400, {"message": "EXPIRED_UPLOAD_URL", "status": 400})]
    with pytest.raises(LinkedInUploadUrlExpiredError):
        await finalize_video_upload(TOKEN, "urn:li:video:V1", "", ["e0"])


async def test_status_reads_status_and_failure_reason(fake_http):
    from app.integrations.linkedin import get_video_status

    fake_http.responses = [_resp(200, {"status": "PROCESSING_FAILED", "processingFailureReason": "Bad codec"}, method="GET")]
    assert await get_video_status(TOKEN, "urn:li:video:V1") == ("PROCESSING_FAILED", "Bad codec")
    assert fake_http.calls[0]["url"].endswith("/rest/videos/urn%3Ali%3Avideo%3AV1")


@pytest.mark.parametrize(
    "message, scope",
    [
        ("Accessing this video resource is forbidden. Please check your permissions for this resource", True),
        ("Not enough permissions to access: partnerApiVideos", True),
        ("Forbidden", False),
    ],
)
async def test_video_403_naming_a_permission_is_the_scope_error(fake_http, message, scope):
    from app.integrations.linkedin import LinkedInVideoScopeError, initialize_video_upload

    fake_http.responses = [_resp(403, {"message": message, "status": 403})]
    with pytest.raises(PlatformError) as caught:
        await initialize_video_upload(TOKEN, MEMBER, 10)
    assert isinstance(caught.value, LinkedInVideoScopeError) is scope
    assert caught.value.status_code == 403


async def test_video_post_shape_escapes_commentary(fake_http):
    from app.integrations.linkedin import create_video_post

    fake_http.responses = [_resp(201, headers={"x-restli-id": "urn:li:share:1"})]
    urn = await create_video_post(TOKEN, MEMBER, "Launch", "urn:li:video:V1", "Ready (now)")
    body = fake_http.calls[0]["json"]
    assert urn == "urn:li:share:1"
    assert body["content"] == {"media": {"title": "Launch", "id": "urn:li:video:V1"}}
    assert body["commentary"] == "Ready \\(now\\)"
    assert body["author"] == MEMBER and body["lifecycleState"] == "PUBLISHED"


# ---------------------------------------------------------------------------
# Session, classification, step, plan
# ---------------------------------------------------------------------------

def test_session_is_sealed_and_round_trips():
    from app.services.publish_dispatch import open_linkedin_video_session, seal_linkedin_video_session

    urls = [_part_url("V1", i) for i in range(3)]
    ref = seal_linkedin_video_session("urn:li:video:V1", "tok", 123, urls)
    assert ref.startswith("urn:li:video:V1|")
    assert PART_SECRET not in ref and "linkedin.com" not in ref
    opened = open_linkedin_video_session(ref)
    assert opened.video == "urn:li:video:V1" and opened.upload_token == "tok"
    assert list(opened.urls) == urls and opened.expires_at_ms == 123
    assert open_linkedin_video_session("urn:li:video:V1|garbage") is None
    assert open_linkedin_video_session("") is None


def test_part_layout_matches_the_documented_ranges():
    from app.services.publish_dispatch import linkedin_video_part_layout
    from app.services.video_constraints import LINKEDIN_VIDEO_PART_BYTES

    assert LINKEDIN_VIDEO_PART_BYTES == 4_194_304
    assert linkedin_video_part_layout(10_000_000, LINKEDIN_VIDEO_PART_BYTES) == [
        (0, 4194303), (4194304, 8388607), (8388608, 9999999),
    ]
    assert linkedin_video_part_layout(10, 4) == [(0, 3), (4, 7), (8, 9)]


def test_classification_maps_linkedin_statuses():
    from app.services import video_publish as vp
    from app.services.publish_dispatch import LinkedInVideoProcessingError, classify_linkedin_video_status

    assert not vp.is_processing_pending(classify_linkedin_video_status("v", "AVAILABLE"))
    for status in ("PROCESSING", "WAITING_UPLOAD", "", "SOMETHING_NEW"):
        assert vp.is_processing_pending(classify_linkedin_video_status("v", status))
    with pytest.raises(LinkedInVideoProcessingError) as caught:
        classify_linkedin_video_status("v", "PROCESSING_FAILED", "Unsupported codec")
    assert "Unsupported codec" in caught.value.message and caught.value.discard_upload


@pytest.mark.parametrize("error", [PlatformError("LinkedIn", 503, "x"), PlatformError("LinkedIn", 429, "x"), httpx.ConnectError("x")])
async def test_temporary_status_failure_keeps_waiting(error):
    from app.services import video_publish as vp
    from app.services.publish_dispatch import linkedin_video_status

    with patch("app.integrations.linkedin.get_video_status", AsyncMock(side_effect=error)):
        assert vp.is_processing_pending(await linkedin_video_status("v", TOKEN))


async def test_status_404_means_the_video_is_gone():
    from app.services.publish_dispatch import LINKEDIN_VIDEO_GONE, LinkedInVideoProcessingError, linkedin_video_status

    with patch("app.integrations.linkedin.get_video_status", AsyncMock(side_effect=PlatformError("LinkedIn", 404, "nf"))):
        with pytest.raises(LinkedInVideoProcessingError) as caught:
            await linkedin_video_status("v", TOKEN)
    assert caught.value.message == LINKEDIN_VIDEO_GONE


def test_step_is_registered():
    from app.services.publish_dispatch import linkedin_video_step, resolve_step

    assert resolve_step("linkedin", PostFormat.video) is linkedin_video_step


async def test_init_refuses_an_unexpected_part_layout():
    from app.services.publish_dispatch import LINKEDIN_VIDEO_LAYOUT_CHANGED, LinkedInVideoError, linkedin_video_step

    started = {"video": "v", "upload_token": "", "expires_at_ms": None, "parts": [(0, 5, _part_url("v", 0)), (6, 9, _part_url("v", 1))]}
    with patch("app.integrations.linkedin.initialize_video_upload", AsyncMock(return_value=started)):
        with pytest.raises(LinkedInVideoError) as caught:
            await linkedin_video_step("init", TOKEN, owner=MEMBER, total_bytes=10, part_bytes=4)
    assert caught.value.message == LINKEDIN_VIDEO_LAYOUT_CHANGED


def _plan(**overrides):
    from app.services.publishing import build_linkedin_video_step_calls

    kwargs = dict(
        access_token=TOKEN, author=MEMBER, media_item_id="item-1", bucket="campaign-videos",
        path="campaign-videos/c/v.mp4", total_bytes=10, title="Launch", text="Watch this",
    )
    kwargs.update(overrides)
    return build_linkedin_video_step_calls(**kwargs)


def test_plan_follows_the_push_recipe():
    plan = _plan()
    names = [step["name"] for step in plan]
    assert [n.rsplit("_", 1)[0] for n in names] == [
        "li_video_init", "li_video_upload", "li_video_finalize", "li_video_ready", "li_video_post",
    ]
    assert plan[1]["chunked_upload"] and plan[1]["refs_from"] == {"session": names[0]}
    assert plan[2]["refs_from"] == {"session": names[0], "etags": names[1]}
    assert plan[3]["processing_wait"] and plan[3]["refs_from"] == {"video": names[2]}
    assert plan[4]["non_idempotent"] and plan[4]["refs_from"] == {"video": names[2]}
    assert sum(1 for step in plan if step.get("non_idempotent")) == 1
    assert plan[0]["kwargs"]["owner"] == MEMBER
    assert TOKEN not in json.dumps(names)


def test_a_text_or_title_edit_keeps_the_upload_steps():
    base, edited, titled = _plan(), _plan(text="Edited"), _plan(title="Other")
    assert [s["name"] for s in base[:4]] == [s["name"] for s in edited[:4]] == [s["name"] for s in titled[:4]]
    assert base[4]["name"] != edited[4]["name"] != titled[4]["name"]
    assert _plan(author=ORG)[0]["name"] != base[0]["name"]


def test_wait_policy_is_the_linkedin_override():
    from app.services.video_publish import processing_wait_policy

    policy = processing_wait_policy("linkedin", "video")
    assert policy.poll_interval_seconds == 15 and policy.max_wait_seconds == 30 * 60


def test_title_defaults_to_the_campaign_then_the_file_name():
    from app.services.publishing import linkedin_video_title

    item = SimpleNamespace(meta={"filename": "launch clip.mp4"})
    assert linkedin_video_title(SimpleNamespace(title="  Spring   launch "), item) == "Spring launch"
    assert linkedin_video_title(SimpleNamespace(title=""), item) == "launch clip"
    assert len(linkedin_video_title(SimpleNamespace(title="a" * 500), item)) == 200


# ---------------------------------------------------------------------------
# Full plan through the real engine (29.3 fake clock and in-memory leg)
# ---------------------------------------------------------------------------

class FakeLinkedIn:
    """LinkedIn's side: sessions, parts received, status answers, posts."""

    def __init__(self, clock, *, statuses=None, put_fail_at=None, put_seconds=0.0, put_expired_at=None,
                 post_errors=None, init_error=None, url_lifetime=30 * 86400, foreign_host=False):
        self.clock = clock
        self.statuses = list(statuses or ["AVAILABLE"])
        self.put_fail_at = put_fail_at
        self.put_expired_at = put_expired_at
        self.put_seconds = put_seconds
        self.post_errors = list(post_errors or [])
        self.init_error = init_error
        self.url_lifetime = url_lifetime
        self.foreign_host = foreign_host
        self.inits: list[tuple[str, int]] = []
        self.puts: list[tuple[str, int, bytes]] = []
        self.finalized: list[tuple[str, list]] = []
        self.status_times: list[float] = []
        self.posts: list[tuple[str, str, str, str]] = []

    async def initialize(self, token, owner, size):
        assert token == TOKEN
        if self.init_error is not None:
            raise self.init_error
        self.inits.append((owner, size))
        video = f"urn:li:video:V{len(self.inits)}"
        from app.services.publish_dispatch import linkedin_video_part_layout

        parts = linkedin_video_part_layout(size, 4)
        host = "evil.example.com" if self.foreign_host else None
        urls = [_part_url(video, i) if host is None else f"https://{host}/p{i}" for i in range(len(parts))]
        if host is not None:
            # What the real call does with such an answer.
            raise PlatformError("LinkedIn", 502, "initializeUpload returned an upload URL outside LinkedIn")
        return {
            "video": video, "upload_token": "",
            "expires_at_ms": int((self.clock.now + self.url_lifetime) * 1000),
            "parts": [(a, b, u) for (a, b), u in zip(parts, urls)],
        }

    async def put(self, url, data):
        from app.integrations.linkedin import LinkedInUploadUrlExpiredError

        index = int(url.split("/part")[1].split("?")[0])
        if self.put_fail_at == index:
            self.put_fail_at = None
            raise httpx.ConnectError("dropped")
        if self.put_expired_at == index:
            self.put_expired_at = None
            raise LinkedInUploadUrlExpiredError()
        self.clock.advance(self.put_seconds)
        video = url.split("/dms-uploads/")[1].split("/part")[0]
        self.puts.append((video, index, bytes(data)))
        return f"etag-{video}-{index}"

    async def finalize(self, token, video, upload_token, part_ids):
        self.finalized.append((video, list(part_ids)))

    async def status(self, token, video):
        self.status_times.append(self.clock.now)
        if len(self.statuses) > 1:
            return self.statuses.pop(0), ""
        status = self.statuses[0]
        return (status, "Unsupported codec") if status == "PROCESSING_FAILED" else (status, "")

    async def post(self, token, author, title, video, text):
        if self.post_errors:
            raise self.post_errors.pop(0)
        self.posts.append((author, title, video, text))
        return f"urn:li:share:{len(self.posts)}"

    def patches(self, file):
        li = "app.integrations.linkedin"
        return [
            patch(f"{li}.initialize_video_upload", AsyncMock(side_effect=self.initialize)),
            patch(f"{li}.upload_video_part", AsyncMock(side_effect=self.put)),
            patch(f"{li}.finalize_video_upload", AsyncMock(side_effect=self.finalize)),
            patch(f"{li}.get_video_status", AsyncMock(side_effect=self.status)),
            patch(f"{li}.create_video_post", AsyncMock(side_effect=self.post)),
            patch("app.services.video_publish._default_read_range", lambda: file.read_range),
            patch("app.services.video_constraints.LINKEDIN_VIDEO_PART_BYTES", 4),
        ]


class Engine:
    def __init__(self, **li):
        self.clock = FakeClock()
        self.store = LegStore(self.clock, "linkedin")
        self.file = FakeFile(size=10)
        self.li = FakeLinkedIn(self.clock, **li)
        self._stack = ExitStack()

    def __enter__(self):
        for p in self.clock.patches() + self.store.patches() + self.li.patches(self.file):
            self._stack.enter_context(p)
        self.plan = _plan()
        return self

    def __exit__(self, *exc):
        self._stack.close()
        return False

    async def run(self):
        return await publish_once(self.store, self.plan)

    async def run_until_settled(self, max_runs=200):
        results = []
        for _ in range(max_runs):
            result = await self.run()
            results.append(result)
            if result != "processing":
                return results
            cont = self.store.meta["publish_continuation"]
            self.clock.advance(max(0.0, cont["next_run_at"] - self.clock.now))
        raise AssertionError("did not settle")

    def parts(self):
        return [(video, index) for video, index, _ in self.li.puts]


async def test_engine_happy_path_uploads_parts_and_carries_etags_to_finalize():
    with Engine() as e:
        assert await e.run() == "success"
    assert e.li.inits == [(MEMBER, 10)]
    assert e.parts() == [("urn:li:video:V1", 0), ("urn:li:video:V1", 1), ("urn:li:video:V1", 2)]
    assert b"".join(data for _, _, data in e.li.puts) == e.file.data()
    assert e.li.finalized == [("urn:li:video:V1", [f"etag-urn:li:video:V1-{i}" for i in range(3)])]
    assert e.li.posts == [(MEMBER, "Launch", "urn:li:video:V1", "Watch this")]
    assert e.store.leg["status"] == "published" and e.store.leg["platform_post_id"] == "urn:li:share:1"
    assert "publish_checkpoint" not in e.store.meta and "publish_continuation" not in e.store.meta
    assert all(length <= 4 for _, length in e.file.reads)  # one part in memory at a time
    dumped = json.dumps(e.store.meta)
    assert TOKEN not in dumped and PART_SECRET not in dumped and "dms-uploads" not in dumped


async def test_interrupted_upload_resumes_without_resending_confirmed_parts():
    with Engine(put_fail_at=1) as e:
        first = await e.run()
        assert first != "success" and e.store.leg["status"] == "failed"
        checkpoint = e.store.meta["publish_checkpoint"]
        assert checkpoint["next_index"] == 1 and checkpoint["upload_ref"] == "urn:li:video:V1"
        assert checkpoint["state"] == {"etags": ["etag-urn:li:video:V1-0"]}
        assert PART_SECRET not in json.dumps(checkpoint)
        assert await e.run() == "success"
    assert len(e.li.inits) == 1
    assert [i for _, i in e.parts()] == [0, 1, 2]  # part 0 was never sent again
    assert e.li.finalized[0][1] == [f"etag-urn:li:video:V1-{i}" for i in range(3)]
    assert len(e.li.posts) == 1


async def test_upload_past_the_time_budget_continues_in_a_later_run():
    from app.services import video_publish as vp

    with Engine(put_seconds=vp.UPLOAD_STEP_BUDGET_SECONDS / 2 + 1) as e:
        assert await e.run() == "processing"
        assert e.store.meta["publish_continuation"]["kind"] == "uploading"
        assert [i for _, i in e.parts()] == [0, 1]
        results = await e.run_until_settled()
    assert results[-1] == "success"
    assert [i for _, i in e.parts()] == [0, 1, 2]
    assert e.li.finalized[0][1] == [f"etag-urn:li:video:V1-{i}" for i in range(3)]


async def test_expired_upload_urls_force_a_rebuild_from_zero():
    from app.services.publish_dispatch import LINKEDIN_VIDEO_UPLOAD_EXPIRED
    from app.services.publishing import prune_linkedin_video_progress

    with Engine(put_fail_at=2, url_lifetime=3600) as e:
        await e.run()
        assert e.store.meta["publish_checkpoint"]["next_index"] == 2
        e.clock.advance(2 * 3600)  # the upload URLs expired meanwhile
        assert await e.run() == LINKEDIN_VIDEO_UPLOAD_EXPIRED
        # The publisher's prune applies the rebuild rule before the next run.
        names = {s["name"] for s in e.plan}
        now = datetime.fromtimestamp(e.clock.now, tz=timezone.utc).replace(tzinfo=None)
        progress = e.store.leg["meta"]["publish_progress"]
        with patch("app.services.publish_dispatch.video_publish.wall_now", lambda: e.clock.now):
            e.store.leg["meta"]["publish_progress"] = prune_linkedin_video_progress(progress, names, now)
        assert e.store.leg["meta"]["publish_progress"] == []
        assert await e.run() == "success"
    assert [v for v, _ in e.li.inits] == [MEMBER, MEMBER]
    assert e.parts() == [("urn:li:video:V1", 0), ("urn:li:video:V1", 1)] + [("urn:li:video:V2", i) for i in range(3)]
    assert e.li.posts[0][2] == "urn:li:video:V2"


async def test_part_refused_as_expired_fails_plainly_and_asks_for_a_rebuild():
    from app.services.publish_dispatch import LINKEDIN_VIDEO_UPLOAD_EXPIRED

    with Engine(put_expired_at=1) as e:
        assert await e.run() == LINKEDIN_VIDEO_UPLOAD_EXPIRED
    assert e.li.finalized == [] and e.li.posts == []


async def test_processing_succeeds_after_rescheduled_polls():
    with Engine(statuses=["WAITING_UPLOAD", "PROCESSING", "PROCESSING", "PROCESSING", "AVAILABLE"]) as e:
        results = await e.run_until_settled()
    assert results[0] == "processing" and results[-1] == "success"
    assert len(e.li.status_times) == 5
    assert len(e.li.posts) == 1


async def test_processing_failed_shows_linkedin_reason_plainly():
    with Engine(statuses=["PROCESSING_FAILED"]) as e:
        result = await e.run()
    assert result.startswith("LinkedIn could not process this video, so it was not posted.")
    assert "Unsupported codec" in result
    assert e.store.leg["status"] == "failed" and e.li.posts == []
    assert "publish_continuation" not in e.store.meta


async def test_processing_that_never_ends_times_out_plainly():
    with Engine(statuses=["PROCESSING"]) as e:
        results = await e.run_until_settled()
    assert results[-1] == "LinkedIn did not finish processing the video in time, so it was not posted. Try publishing again."
    assert e.store.meta.get("publish_timeout") and e.li.posts == []


async def test_definite_post_failure_retries_the_post_only():
    with Engine(post_errors=[PlatformError("LinkedIn", 400, "FIELD_LENGTH_TOO_LONG")]) as e:
        assert await e.run() == "FIELD_LENGTH_TOO_LONG"
        assert "publish_attempt" not in e.store.meta
        assert await e.run() == "success"
    assert len(e.li.inits) == 1 and len(e.li.puts) == 3 and len(e.li.finalized) == 1
    assert len(e.li.posts) == 1


async def test_unknown_post_outcome_is_never_posted_again():
    with Engine(post_errors=[PlatformError("LinkedIn", 503, "upstream timeout")]) as e:
        assert await e.run() == "outcome_unknown"
        assert e.store.meta["publish_attempt"]["step"].startswith("li_video_post_")
        assert await e.run() == "outcome_unknown"
    assert e.li.posts == []


async def test_upload_url_outside_linkedin_sends_nothing():
    with Engine(foreign_host=True) as e:
        result = await e.run()
    assert "outside LinkedIn" in result
    assert e.li.puts == [] and e.li.posts == []


async def test_engine_logs_never_carry_the_token_or_upload_urls(caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    with Engine(statuses=["PROCESSING", "AVAILABLE"]) as e:
        await e.run_until_settled()
    assert TOKEN not in caplog.text and PART_SECRET not in caplog.text


# ---------------------------------------------------------------------------
# Publisher (repository writers mocked)
# ---------------------------------------------------------------------------

def _video(item_id, meta=None, media_type="video"):
    item = MediaItem(campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=VIDEO_URL, media_type=media_type, position=0)
    item.id = item_id
    item.meta = dict(READY_META if meta is None else meta)
    return item


def _video_leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="linkedin", post_format=PostFormat.video,
        media_refs=list(refs),
        content=dict(content if content is not None else {"caption": "Watch this", "share_to_feed": True}),
        status=status, meta=dict(meta or {}),
    )


def _one(**kwargs):
    item_id = uuid.uuid4()
    return _video_leg([str(item_id)], **kwargs), [_video(item_id)]


def _campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.title = "Spring launch"
    c.linkedin_post = "LinkedIn text"
    c.image_url = None
    return c


class _Repo:
    def __init__(self, leg):
        self.leg = leg
        self.upserts = []
        self.failures = []

    async def get_campaign_post(self, db, campaign_id, platform, post_format, for_update=False):
        fmt = self.leg.post_format.value if hasattr(self.leg.post_format, "value") else self.leg.post_format
        return self.leg if (platform, post_format) == ("linkedin", fmt) else None

    async def set_publish_progress(self, db, **kwargs):
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _li_mocks(clock_now=1_800_000_000.0, **over):
    async def init(token, owner, size):
        from app.services.publish_dispatch import linkedin_video_part_layout

        parts = linkedin_video_part_layout(size, 4)
        video = init.videos.pop(0) if init.videos else "urn:li:video:V1"
        return {
            "video": video, "upload_token": "",
            "expires_at_ms": int((clock_now + 86400 * 30) * 1000),
            "parts": [(a, b, _part_url(video, i)) for i, (a, b) in enumerate(parts)],
        }

    init.videos = []
    mocks = {
        "initialize_video_upload": AsyncMock(side_effect=init),
        "upload_video_part": AsyncMock(side_effect=lambda url, data: f"etag-{url[-30:-20]}"),
        "finalize_video_upload": AsyncMock(return_value=None),
        "get_video_status": AsyncMock(return_value=("AVAILABLE", "")),
        "create_video_post": AsyncMock(return_value="urn:li:share:9"),
        "_get_linkedin_author_urn": AsyncMock(return_value="abc"),
    }
    mocks["_init"] = init
    mocks.update(over)
    return mocks


async def _run(leg, pool, mocks, repo=None, creds=None, campaign=None):
    from app.services.publishing import _publish_linkedin_video

    repo = repo or _Repo(leg)
    file = FakeFile(size=10)
    with ExitStack() as stack:
        for target, mock in [
            ("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
            ("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
            ("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
            ("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
            ("app.services.publishing.clear_publish_failure", AsyncMock()),
            ("app.services.publishing.set_publish_meta", AsyncMock()),
            ("app.services.publishing.clear_publish_meta", AsyncMock()),
            ("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=pool)),
            ("app.services.video_publish._default_read_range", lambda: file.read_range),
            ("app.services.video_publish.wall_now", lambda: 1_800_000_000.0),
            ("app.services.video_constraints.LINKEDIN_VIDEO_PART_BYTES", 4),
        ]:
            stack.enter_context(patch(target, mock))
        for name, mock in mocks.items():
            if not name.startswith("_init"):
                stack.enter_context(patch(f"app.integrations.linkedin.{name}", mock))
        result = await _publish_linkedin_video(AsyncMock(), campaign or _campaign(), dict(creds or CREDS), leg)
    return result, repo


async def test_publisher_member_happy_path_captures_urn_and_permalink():
    leg, pool = _one()
    mocks = _li_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    assert mocks["initialize_video_upload"].await_args.args == (TOKEN, MEMBER, 10)
    assert mocks["upload_video_part"].await_count == 3
    mocks["create_video_post"].assert_awaited_once_with(TOKEN, MEMBER, "Spring launch", "urn:li:video:V1", "Watch this")
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["platform_post_id"] == "urn:li:share:9"
    assert stamp["permalink"] == "https://www.linkedin.com/feed/update/urn:li:share:9"
    assert stamp["post_format"] == "video"
    dumped = json.dumps(leg.meta)
    assert TOKEN not in dumped and PART_SECRET not in dumped


async def test_publisher_organization_author_skips_the_member_lookup():
    leg, pool = _one()
    mocks = _li_mocks()
    assert (await _run(leg, pool, mocks, creds=ORG_CREDS))[0] == "success"
    assert mocks["initialize_video_upload"].await_args.args[1] == ORG
    assert mocks["create_video_post"].await_args.args[1] == ORG
    mocks["_get_linkedin_author_urn"].assert_not_awaited()


async def test_organization_without_page_fails_before_any_call():
    from app.services.publishing import LINKEDIN_ORG_MISSING

    leg, pool = _one()
    mocks = _li_mocks()
    result, _ = await _run(leg, pool, mocks, creds={"access_token": TOKEN, "target": "organization"})
    assert result == LINKEDIN_ORG_MISSING
    mocks["initialize_video_upload"].assert_not_awaited()


async def test_organization_403_shows_community_management_message_and_fallback():
    from app.integrations.linkedin import LinkedInVideoScopeError
    from app.services.publishing import LINKEDIN_ORG_FORBIDDEN

    leg, pool = _one()
    for error in (LinkedInVideoScopeError("check your permissions"), PlatformError("LinkedIn", 403, "Forbidden")):
        result, _ = await _run(leg, pool, _li_mocks(initialize_video_upload=AsyncMock(side_effect=error)), creds=ORG_CREDS)
        assert result == LINKEDIN_ORG_FORBIDDEN
    assert "personal profile" in LINKEDIN_ORG_FORBIDDEN and "Community Management" in LINKEDIN_ORG_FORBIDDEN


async def test_member_403_scope_is_separate_from_other_refusals():
    from app.integrations.linkedin import LINKEDIN_VIDEO_SCOPE_MESSAGE, LinkedInVideoScopeError

    leg, pool = _one()
    scope = _li_mocks(initialize_video_upload=AsyncMock(side_effect=LinkedInVideoScopeError("permissions")))
    assert (await _run(leg, pool, scope))[0] == LINKEDIN_VIDEO_SCOPE_MESSAGE
    other = _li_mocks(create_video_post=AsyncMock(side_effect=PlatformError("LinkedIn", 403, "Forbidden")))
    assert (await _run(leg, pool, other))[0].startswith("LinkedIn refused this video post.")


@pytest.mark.parametrize(
    "status, start",
    [(401, "Your LinkedIn connection has expired"), (429, "LinkedIn is limiting posts"), (400, "LinkedIn returned 400")],
)
async def test_post_errors_read_plainly(status, start):
    leg, pool = _one()
    result, _ = await _run(leg, pool, _li_mocks(create_video_post=AsyncMock(side_effect=PlatformError("LinkedIn", status, "x"))))
    assert result.startswith(start)
    assert "—" not in result and "--" not in result


async def test_processing_failure_drops_the_upload_and_retry_uploads_again():
    leg, pool = _one()
    failing = _li_mocks(get_video_status=AsyncMock(return_value=("PROCESSING_FAILED", "")))
    result, repo = await _run(leg, pool, failing)
    assert result.startswith("LinkedIn could not process this video")
    assert leg.meta["publish_progress"] == []
    retry = _li_mocks()
    retry["_init"].videos = ["urn:li:video:V2"]
    assert (await _run(leg, pool, retry, repo=repo))[0] == "success"
    assert retry["create_video_post"].await_args.args[3] == "urn:li:video:V2"


async def test_expired_session_on_retry_is_rebuilt_by_the_publisher():
    from app.services.publish_dispatch import seal_linkedin_video_session
    from app.services.publishing import build_linkedin_video_step_calls

    leg, pool = _one()
    plan = build_linkedin_video_step_calls(
        access_token=TOKEN, author=MEMBER, media_item_id=str(pool[0].id), bucket="campaign-videos",
        path="campaign-videos/c/v.mp4", total_bytes=10, title="Spring launch", text="Watch this",
    )
    expired = seal_linkedin_video_session("urn:li:video:OLD", "", 1_000, [_part_url("OLD", i) for i in range(3)])
    leg.meta = {"publish_progress": [{"step": plan[0]["name"], "ref": expired, "done_at": datetime.utcnow().isoformat()}]}
    mocks = _li_mocks()
    with patch("app.services.publishing.utcnow", lambda: datetime.utcnow()):
        assert (await _run(leg, pool, mocks))[0] == "success"
    mocks["initialize_video_upload"].assert_awaited_once()
    assert mocks["create_video_post"].await_args.args[3] == "urn:li:video:V1"


async def test_recorded_post_is_stamped_never_reposted():
    leg, pool = _one(meta={"publish_progress": [{"step": "li_video_post_old", "ref": "urn:li:share:0", "done_at": "2026-11-29T00:00:00"}]})
    mocks = _li_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["initialize_video_upload"].assert_not_awaited()
    mocks["_get_linkedin_author_urn"].assert_not_awaited()
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "urn:li:share:0"


async def test_published_leg_is_never_reposted():
    leg = _video_leg([], status=CampaignPostStatus.published)
    mocks = _li_mocks()
    assert (await _run(leg, [], mocks))[0] == "already_published"
    mocks["initialize_video_upload"].assert_not_awaited()


@pytest.mark.parametrize("count", [0, 2])
async def test_wrong_video_count_fails_before_any_call(count):
    ids = [uuid.uuid4() for _ in range(count)]
    mocks = _li_mocks()
    result, _ = await _run(_video_leg([str(i) for i in ids]), [_video(i) for i in ids], mocks)
    assert result == "A LinkedIn Video post needs exactly one video."
    mocks["initialize_video_upload"].assert_not_awaited()


async def test_text_over_the_linkedin_limit_blocks_publish():
    leg, pool = _one(content={"caption": "a" * 3001})
    mocks = _li_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "3,000" in result or "3000" in result
    mocks["initialize_video_upload"].assert_not_awaited()


async def test_mov_and_missing_file_details_fail_plainly():
    leg, pool = _one()
    pool[0].meta = {**READY_META, "container": "mov"}
    assert (await _run(leg, pool, _li_mocks()))[0] == "LinkedIn Video posts take an MP4 file. Choose another video, then publish again."
    pool[0].meta = {**READY_META, "storage_path": None}
    assert (await _run(leg, pool, _li_mocks()))[0].startswith("The video for this LinkedIn Video post is missing")


async def test_missing_or_unready_video_fails_plainly():
    leg, pool = _one()
    assert (await _run(leg, [], _li_mocks()))[0].startswith("The video in this LinkedIn Video post is no longer available")
    pool[0].meta = {"status": "pending"}
    assert (await _run(leg, pool, _li_mocks()))[0].startswith("The video for this LinkedIn Video post is not ready yet")


async def test_unreachable_linkedin_reports_plain_reason():
    leg, pool = _one()
    result, _ = await _run(leg, pool, _li_mocks(upload_video_part=AsyncMock(side_effect=httpx.ConnectError("no route"))))
    assert result == "PersonPress could not reach LinkedIn to publish this video. Try publishing again."


async def test_unexpected_error_reports_plain_reason():
    leg, pool = _one()
    result, _ = await _run(leg, pool, _li_mocks(initialize_video_upload=AsyncMock(side_effect=RuntimeError("boom"))))
    assert result == "LinkedIn Video publishing failed unexpectedly. Try publishing again."


# ---------------------------------------------------------------------------
# Dispatcher routing (both chains)
# ---------------------------------------------------------------------------

def _conn():
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "linkedin"
    conn.encrypted_credentials = encrypt_credential(json.dumps(CREDS))
    return conn


def _rows_getter(rows):
    async def _get(db, campaign_id, platform, post_format, for_update=False):
        for row in rows:
            fmt = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
            if (row.platform, fmt) == (platform, post_format):
                return row
        return None
    return _get


async def test_dispatch_publish_routes_active_video_first():
    from app.services.publishing import dispatch_publish

    leg, _ = _one()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_linkedin_video", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing._publish_linkedin_document", AsyncMock()) as doc,
        patch("app.services.publishing._publish_linkedin_multi_image", AsyncMock()) as multi,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"linkedin": "success"}
    assert pub.await_args.args[3] is leg
    doc.assert_not_awaited()
    multi.assert_not_awaited()
    feed.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_video():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _ = _one()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_linkedin_video", AsyncMock(return_value="processing")) as pub,
        patch("app.services.publishing._publish_linkedin_poll", AsyncMock()) as poll,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "linkedin")
    assert results == {"linkedin": "processing"}
    pub.assert_awaited_once()
    poll.assert_not_awaited()
    feed.assert_not_awaited()


async def test_a_stray_video_row_never_hijacks_an_active_poll():
    from app.services.publishing import dispatch_publish_for_platform

    poll_leg = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="linkedin", post_format=PostFormat.poll,
        content={"question": "Q", "options": ["a", "b"], "duration": "THREE_DAYS"}, status=CampaignPostStatus.pending,
    )
    stray, _ = _one()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([poll_leg, stray]))),
        patch("app.services.publishing.pick_active_campaign_post", side_effect=lambda rows: poll_leg if rows else None),
        patch("app.services.publishing._publish_linkedin_video", AsyncMock()) as video,
        patch("app.services.publishing._publish_linkedin_poll", AsyncMock(return_value="success")) as poll,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "linkedin")
    assert results == {"linkedin": "success"}
    video.assert_not_awaited()
    poll.assert_awaited_once()


# ---------------------------------------------------------------------------
# Formats, validation, selection, state, format switch
# ---------------------------------------------------------------------------

def test_linkedin_video_is_selectable_publishable_and_complete():
    from app.services.post_formats import (
        VALID_FORMATS_BY_PLATFORM, is_format_publishable, is_single_video_format,
        media_post_subject, selection_media_types, unpublishable_formats,
    )
    from app.services.video_constraints import video_format_blocker

    assert PostFormat.video in VALID_FORMATS_BY_PLATFORM["linkedin"]
    assert is_format_publishable("linkedin", "video") and unpublishable_formats("linkedin") == []
    assert video_format_blocker("linkedin", "video") is None
    assert is_single_video_format("linkedin", "video")
    assert selection_media_types("linkedin", "video") == frozenset({"video"})
    assert media_post_subject("linkedin", "video") == "A LinkedIn Video post"


def _gate_db(pool):
    return patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool))


async def test_publish_gate_accepts_a_fitting_video_and_blocks_a_mov():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    leg, pool = _one()
    pool[0].meta = {**READY_META, "byte_size": 100_000}
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        _gate_db(pool),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []
    pool[0].meta = {**READY_META, "container": "mov", "byte_size": 100_000}
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        _gate_db(pool),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["platform"] == "linkedin" and violations[0]["post_format"] == "video"
    message = " ".join(violations[0]["messages"])
    assert "MP4" in message
    assert "—" not in message and "--" not in message


async def test_review_state_shows_a_misfit_video():
    from app.routers.campaigns import post_format_file_messages

    leg, pool = _one()
    pool[0].meta = {**READY_META, "video_codec": "hevc"}
    with _gate_db(pool):
        messages = await post_format_file_messages(AsyncMock(), uuid.uuid4(), "linkedin", leg)
    assert messages and "H.264" in " ".join(messages)


def test_validate_post_counts_one_video_and_the_linkedin_limit():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("linkedin", "video", {"caption": ""}, []) == ["A LinkedIn Video post needs exactly one video."]
    assert validate_post("linkedin", "video", {"caption": "hi"}, ["a"]) == []
    assert validate_post("linkedin", "video", {"caption": "a" * 3001}, ["a"])


def test_post_format_state_for_linkedin_video_carries_video_limits():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    leg, _ = _one()
    state = build_post_format_state("linkedin", available_formats("linkedin"), leg)
    assert state.post_format == "video"
    assert state.media_limits is None
    assert state.video_limits is not None and "LinkedIn" in state.video_limits.label
    assert "video" in state.publishable_formats


async def test_switch_feed_to_video_seeds_the_linkedin_post_text():
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest
    from tests.services.test_media_items_manager import _campaign as _mm_campaign, _cp, _owner

    user_id = uuid.uuid4()
    campaign = _mm_campaign()
    picked_image_id = uuid.uuid4()
    row = _cp("linkedin", "video", [str(picked_image_id)], {})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform="linkedin")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=row)),
        patch("app.routers.campaigns.get_media_items_by_ids", AsyncMock(return_value=[_video(picked_image_id, media_type="image")])),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="linkedin", body=SetPostFormatRequest(post_format="video"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert row.media_refs == []
    assert row.content["caption"] == campaign.linkedin_post
    assert resp.post_format == "video"
    assert resp.validation.messages == ["A LinkedIn Video post needs exactly one video."]
    cj.assert_not_awaited()


# ---------------------------------------------------------------------------
# Review follow-ups (Story 29.9 code review)
# ---------------------------------------------------------------------------

async def test_status_line_reads_the_real_linkedin_part_checkpoint():
    from app.services.video_publish import publish_activity

    with Engine(put_fail_at=2) as e:
        await e.run()
        meta = dict(e.store.meta)
    assert meta["publish_checkpoint"]["next_index"] == 2
    row = SimpleNamespace(
        platform="linkedin", post_format=PostFormat.video, status=CampaignPostStatus.pending, published_at=None,
        meta={**meta, "publish_continuation": {"kind": "uploading", "next_run_at": 1.0, "started_at": 0.0}},
    )
    activity = publish_activity(row)
    assert activity is not None and activity["phase"] == "uploading" and activity["percent"] == 80


async def test_first_run_schedules_a_processing_continuation():
    with Engine(statuses=["PROCESSING"] * 4 + ["AVAILABLE"]) as e:
        assert await e.run() == "processing"
        assert e.store.meta["publish_continuation"]["kind"] == "processing"
        assert e.li.posts == []
        assert (await e.run_until_settled())[-1] == "success"


async def test_part_refused_as_expired_drops_the_upload_and_retry_starts_a_new_one():
    from app.integrations.linkedin import LinkedInUploadUrlExpiredError
    from app.services.publish_dispatch import LINKEDIN_VIDEO_UPLOAD_EXPIRED

    leg, pool = _one()
    failing = _li_mocks(upload_video_part=AsyncMock(side_effect=LinkedInUploadUrlExpiredError()))
    result, repo = await _run(leg, pool, failing)
    assert result == LINKEDIN_VIDEO_UPLOAD_EXPIRED
    assert not [r for r in leg.meta["publish_progress"] if r["step"].startswith("li_video_")]
    retry = _li_mocks()
    retry["_init"].videos = ["urn:li:video:V2"]
    assert (await _run(leg, pool, retry, repo=repo))[0] == "success"
    assert retry["create_video_post"].await_args.args[3] == "urn:li:video:V2"


def test_prune_keeps_a_finalized_upload_after_its_urls_expire():
    from app.services.publish_dispatch import seal_linkedin_video_session
    from app.services.publishing import prune_linkedin_video_progress

    plan = _plan()
    names = {step["name"] for step in plan}
    now = datetime(2026, 11, 30, 12, 0, 0)
    done_at = (now - timedelta(hours=1)).isoformat()
    expired = seal_linkedin_video_session("urn:li:video:V1", "", 1_000, [_part_url("V1", 0)])
    records = [
        {"step": plan[0]["name"], "ref": expired, "done_at": done_at},
        {"step": plan[1]["name"], "ref": '["e0"]', "done_at": done_at},
        {"step": plan[2]["name"], "ref": "urn:li:video:V1", "done_at": done_at},
    ]
    assert prune_linkedin_video_progress(records, names, now) == records
    assert prune_linkedin_video_progress(records[:2], names, now) == []
    unreadable = [{**records[0], "ref": "urn:li:video:V1|damaged"}] + records[1:2]
    assert prune_linkedin_video_progress(unreadable, names, now) == []


async def test_discard_keeps_a_recorded_post_and_clears_the_checkpoint():
    from app.services.publishing import _discard_linkedin_video_upload

    leg, _ = _one(meta={
        "publish_progress": [
            {"step": "li_video_init_x", "ref": "v|s", "done_at": "t"},
            {"step": "li_video_post_y", "ref": "urn:li:share:1", "done_at": "t"},
        ],
        "publish_checkpoint": {"next_index": 1},
    })
    repo = _Repo(leg)
    with (
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)) as get,
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
        patch("app.services.publishing.clear_publish_meta", AsyncMock()) as clear,
    ):
        await _discard_linkedin_video_upload(AsyncMock(), uuid.uuid4())
    assert [r["step"] for r in leg.meta["publish_progress"]] == ["li_video_post_y"]
    assert get.await_args.kwargs.get("for_update") is True
    assert clear.await_args.kwargs["keys"] == ("publish_checkpoint",)


async def test_timeout_drops_the_upload_so_a_retry_sends_it_again():
    from app.services import video_publish as vp

    leg, pool = _one()
    leg.meta = {"publish_progress": [{"step": "li_video_init_old", "ref": "v|s", "done_at": "t"}]}
    with patch("app.services.publishing.run_resumable_publish", AsyncMock(side_effect=vp.ProcessingTimeoutError("linkedin"))):
        result, _ = await _run(leg, pool, _li_mocks())
    assert result.startswith("LinkedIn did not finish processing the video in time")
    assert leg.meta["publish_progress"] == []


async def test_server_errors_read_plainly():
    leg, pool = _one()
    result, _ = await _run(
        leg, pool, _li_mocks(initialize_video_upload=AsyncMock(side_effect=PlatformError("LinkedIn", 503, "LinkedIn could not be reached")))
    )
    assert result == "LinkedIn could not take this video right now. Try publishing again in a few minutes."


async def test_finalize_inside_the_expiry_margin_still_runs():
    from app.services.publish_dispatch import linkedin_video_step, seal_linkedin_video_session

    now = 1_800_000_000.0
    session = seal_linkedin_video_session("urn:li:video:V1", "", int((now + 300) * 1000), [_part_url("V1", 0)])
    finalize = AsyncMock(return_value=None)
    with (
        patch("app.services.video_publish.wall_now", lambda: now),
        patch("app.integrations.linkedin.finalize_video_upload", finalize),
    ):
        result = await linkedin_video_step("finalize", TOKEN, session=session, etags='["e0"]')
    assert result.ref == "urn:li:video:V1"
    finalize.assert_awaited_once()


@pytest.mark.parametrize("status, settles", [("PROCESSING", True), ("AVAILABLE", True), ("WAITING_UPLOAD", False)])
async def test_a_refused_repeat_finalize_is_settled_by_one_status_read(status, settles):
    from app.services.publish_dispatch import linkedin_video_step, seal_linkedin_video_session

    session = seal_linkedin_video_session("urn:li:video:V1", "", None, [_part_url("V1", 0)])
    with (
        patch("app.integrations.linkedin.finalize_video_upload", AsyncMock(side_effect=PlatformError("LinkedIn", 400, "already done"))),
        patch("app.integrations.linkedin.get_video_status", AsyncMock(return_value=(status, ""))),
    ):
        if settles:
            assert (await linkedin_video_step("finalize", TOKEN, session=session, etags='["e0"]')).ref == "urn:li:video:V1"
        else:
            with pytest.raises(PlatformError):
                await linkedin_video_step("finalize", TOKEN, session=session, etags='["e0"]')


async def test_a_broken_etag_list_reads_as_an_incomplete_upload_not_an_expiry():
    from app.services.publish_dispatch import (
        LINKEDIN_VIDEO_UPLOAD_INCOMPLETE, LinkedInVideoError, linkedin_video_step, seal_linkedin_video_session,
    )

    session = seal_linkedin_video_session("urn:li:video:V1", "", None, [_part_url("V1", 0), _part_url("V1", 1)])
    with pytest.raises(LinkedInVideoError) as caught:
        await linkedin_video_step("finalize", TOKEN, session=session, etags='["e0"]')
    assert caught.value.message == LINKEDIN_VIDEO_UPLOAD_INCOMPLETE and caught.value.discard_upload


def test_linkedin_failure_reason_is_made_safe_for_user_copy():
    from app.services.publish_dispatch import LinkedInVideoProcessingError, classify_linkedin_video_status

    with pytest.raises(LinkedInVideoProcessingError) as caught:
        classify_linkedin_video_status("v", "PROCESSING_FAILED", "Bad audio — use AAC -- 48 kHz\n" + "x" * 400)
    message = caught.value.message
    assert "—" not in message and "--" not in message and "\n" not in message
    assert "Bad audio, use AAC, 48 kHz" in message
    assert len(message) < 400


@pytest.mark.parametrize(
    "headers, status, expected",
    [({"etag": 'W/"weak1"'}, 200, "weak1"), ({"etag": "plain"}, 204, "plain")],
)
async def test_part_put_accepts_any_2xx_and_strips_a_weak_etag(fake_http, headers, status, expected):
    from app.integrations.linkedin import upload_video_part

    fake_http.responses = [_resp(status, headers=headers, method="PUT")]
    assert await upload_video_part(_part_url("V1", 0), b"d") == expected


@pytest.mark.parametrize("response", [
    _resp(403, {"message": "Request has expired"}, method="PUT"),
    _resp(400, {"message": "EXPIRED_UPLOAD_URL", "status": 400}, method="PUT"),
])
async def test_part_put_403_or_expired_400_means_the_urls_expired(fake_http, response):
    from app.integrations.linkedin import LinkedInUploadUrlExpiredError, upload_video_part

    fake_http.responses = [response]
    with pytest.raises(LinkedInUploadUrlExpiredError):
        await upload_video_part(_part_url("V1", 0), b"d")


@pytest.mark.parametrize("body", [
    {"value": {"uploadInstructions": [{"uploadUrl": _part_url("V1", 0), "firstByte": 0, "lastByte": 3}]}},
    {"value": {"video": "urn:li:video:V1", "uploadInstructions": ["nope"]}},
    {"value": {"video": "urn:li:video:V1", "uploadInstructions": [{"uploadUrl": _part_url("V1", 0), "firstByte": "0", "lastByte": 3}]}},
    {"value": {"video": "urn:li:video:V1", "uploadInstructions": []}},
])
async def test_initialize_refuses_malformed_answers(fake_http, body):
    from app.integrations.linkedin import initialize_video_upload

    fake_http.responses = [_resp(200, body)]
    with pytest.raises(PlatformError) as caught:
        await initialize_video_upload(TOKEN, MEMBER, 10)
    assert caught.value.status_code == 502


async def test_initialize_401_is_the_reconnect_message_and_infinite_expiry_is_ignored(fake_http):
    from app.integrations.linkedin import initialize_video_upload

    fake_http.responses = [_resp(401, {})]
    with pytest.raises(PlatformError) as caught:
        await initialize_video_upload(TOKEN, MEMBER, 10)
    assert caught.value.status_code == 401 and "Reconnect" in caught.value.message
    body = _init_body()
    body["value"]["uploadUrlsExpireAt"] = float("inf")
    raw = json.dumps(body, allow_nan=True).encode()  # json.loads reads Infinity back
    fake_http.responses = [httpx.Response(200, content=raw, request=httpx.Request("POST", "https://api.linkedin.com"))]
    assert (await initialize_video_upload(TOKEN, MEMBER, 10))["expires_at_ms"] is None
