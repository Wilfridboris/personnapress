"""``import_media_from_link`` from the tool call to the stored file (Story 35-3).

The real endpoint, the real worker and the real guarded fetch, against a small
web server on this computer. Only Storage is a stand-in.
"""
import asyncio
import errno
import gzip
import json
import logging
import tempfile
import time
import tracemalloc
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError

from app.core import public_fetch
from app.core.config import settings
from app.db.repositories.models import Campaign, CampaignPost, Job, MediaItem, PostFormat, Roadmap, utcnow
from app.integrations import supabase_storage
from app.mcp.tools.jobs import _failure_text
from app.services import image_uploads, media_download, media_import, media_staging, video_assets
from app.services.media_import import Target
from tests.mcp.import_bench import bench, until  # noqa: F401  (bench is a fixture)
from tests.mcp.media_world import (
    IMAGES,
    INTERNAL,
    JPG,
    PNG,
    chunked,
    redirect,
    refusal,
    reply,
    running_part_store,
    share_certificates,
    video,
)
from tests.mcp.real_app import app
from tests.services.test_media_staging import FACTS
from tests.test_mp4_probe import audio_trak, box, ftyp, moov

SECRET = "SIGNATURE_7f3a"
_real_upload_from_file = supabase_storage.upload_from_file


# ── A new Campaign ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("brand, ext, mime", [("isom", "mp4", "video/mp4"), ("qt  ", "mov", "video/quicktime")])
async def test_a_video_for_a_new_campaign(bench, brand, ext, mime):
    data = video(2_500_000, brand)
    # Named and typed as something else: only the content counts.
    link = bench.web.put("/holiday.png", reply(data, "Content-Type: image/png"))
    job = await bench.bring(link)
    assert job["status"] == "complete" and "plan_media_campaign" in job["next"]
    assert (job["kind"], job["byte_size"], job["width"], job["height"]) == ("video", len(data), 1080, 1920)
    assert job["duration_seconds"] == pytest.approx(30.03) and job["expires_at"]
    staged = media_staging.read_token(job["media_token"], client_id=bench.client_id, user_id=bench.user_id)
    assert staged.state == "ready" and staged.path.endswith(f".{ext}")
    assert bench.store.files == {(staged.bucket, staged.path): data}
    assert bench.store.sent_types[staged.bucket, staged.path] == mime
    assert list(bench.folder.iterdir()) == []


@pytest.mark.parametrize("ext", list(IMAGES))
async def test_an_image_for_a_new_campaign(bench, ext):
    link = bench.web.put("/download", reply(IMAGES[ext], "Content-Type: application/octet-stream"))
    job = await bench.bring(link)
    assert (job["status"], job["kind"], job["byte_size"]) == ("complete", "image", len(IMAGES[ext]))
    staged = media_staging.read_token(job["media_token"], client_id=bench.client_id, user_id=bench.user_id)
    assert staged.is_image and staged.path.endswith(ext)
    assert bench.store.files == {(staged.bucket, staged.path): IMAGES[ext]}


async def test_from_a_public_link_to_a_reel_without_sending_a_file(bench, world, workers, monkeypatch):
    """The whole way of an agent that cannot send files."""
    if not world.is_postgres:
        monkeypatch.setattr("app.services.media_campaign.find_existing_media_campaign", AsyncMock(return_value=None))
    client_id = await world.client(bench.user_id, "instagram")
    job = await bench.bring(bench.web.put("/oven.mp4", reply(video())), client_id=client_id)
    tokens = [job["media_token"]]
    plan = (await world.call("plan_media_campaign", bench.token, client_id=client_id, media_tokens=tokens)).data
    assert "reel" in next(p for p in plan["platforms"] if p["platform"] == "instagram")["formats"]
    made = (await world.call(
        "create_media_campaign", bench.token, client_id=client_id, media_tokens=tokens, note="Our new oven.",
        platforms=[{"platform": "instagram", "post_format": "reel"}],
    )).data
    items = await bench.media(made["campaign_id"] and uuid.UUID(made["campaign_id"]))
    async with world.sessions() as s:
        post = (await s.execute(
            select(CampaignPost).where(CampaignPost.campaign_id == uuid.UUID(made["campaign_id"]))
        )).scalar_one()
    assert post.post_format == PostFormat.reel and post.media_refs == [str(items[0].id)]
    assert bench.store.files["campaign-videos", items[0].meta["storage_path"]] == video()


# ── A Campaign that exists ───────────────────────────────────────────────────


@pytest.mark.parametrize("kind, data", [("video", video()), ("image", JPG)], ids=["video", "image"])
async def test_media_for_an_existing_campaign_is_in_no_post(bench, kind, data):
    campaign_id = await bench.campaign()
    job = await bench.bring(bench.web.put("/f", reply(data)), campaign_id=campaign_id)
    assert (job["status"], job["kind"], job["campaign_id"]) == ("complete", kind, str(campaign_id))
    assert "media_token" not in job and "set_post_media" in job["next"]
    [item] = await bench.media(campaign_id)
    assert (str(item.id), item.media_type) == (job["media_id"], kind)
    assert kind == "image" or (item.meta["status"], item.meta["duration_seconds"]) == ("ready", pytest.approx(30.03))
    assert list(bench.store.files.values()) == [data]
    [(bucket, path)] = bench.store.files
    assert item.url.endswith(f"{bucket}/{path}")
    async with bench.world.sessions() as s:
        posts = (await s.execute(select(CampaignPost).where(CampaignPost.campaign_id == campaign_id))).scalars().all()
        row = await s.get(Campaign, campaign_id)
    assert not any(p.media_refs for p in posts) and not row.image_url


async def test_an_imported_image_goes_into_a_post(bench):
    client_id = await bench.world.client(bench.user_id, "instagram")
    campaign_id = await bench.world.campaign(client_id, instagram_caption="Two loaves")
    ids = [
        (await bench.bring(bench.web.put(f"/{i}", reply(data)), campaign_id=campaign_id))["media_id"]
        for i, data in enumerate((JPG, PNG))
    ]
    calls = [
        ("set_post_format", {"platform": "instagram", "post_format": "carousel"}),
        ("set_post_media", {"platform": "instagram", "media": [{"media_id": i} for i in ids], "caption": "Two loaves"}),
    ]
    for tool, arguments in calls:
        assert (await bench.world.call(tool, bench.token, campaign_id=campaign_id, **arguments)).data
    async with bench.world.sessions() as s:
        post = (await s.execute(select(CampaignPost).where(
            CampaignPost.campaign_id == campaign_id, CampaignPost.platform == "instagram"
        ))).scalar_one()
    assert post.media_refs == ids


@pytest.mark.parametrize("targets", ["both", "neither"])
async def test_exactly_one_target(bench, targets):
    arguments = {"client_id": bench.client_id, "campaign_id": await bench.campaign()} if targets == "both" else {}
    for tool, more in (
        ("import_media_from_link", {"link": bench.web.link("/f")}),
        ("start_image_upload", {"filename": "a.png", "content_type": "image/png"}),
        ("confirm_image_upload", {"upload_token": "x"}),
    ):
        reply_ = await bench.world.call(tool, bench.token, **more, **arguments)
        assert reply_.error["code"] == "INVALID_INPUT"
        assert bench.world.inner == []
    async with bench.world.sessions() as s:
        assert (await s.execute(select(Job).where(Job.user_id == bench.user_id))).first() is None


async def test_only_the_persons_own_clients_and_campaigns(bench):
    other = await bench.world.client(await bench.world.user())
    link = bench.web.link("/f")
    for target in ({"client_id": other}, {"campaign_id": await bench.world.campaign(other)}):
        reply_ = await bench.world.call("import_media_from_link", bench.token, link=link, **target)
        assert reply_.error["code"] in ("FORBIDDEN", "CAMPAIGN_NOT_FOUND")
    assert bench.web.asked == []


@pytest.mark.parametrize("status, scope, starts", [
    ("published", "full", False), ("rejected", "full", False), ("approved", "draft", False), ("approved", "full", True),
])
async def test_the_same_campaign_rules_as_a_video_upload(bench, status, scope, starts):
    campaign_id = await bench.campaign(status=status)
    token = await bench.world.token(bench.user_id, scope)
    link = bench.web.put("/f", reply(PNG))
    ours = await bench.world.call("import_media_from_link", token, link=link, campaign_id=campaign_id)
    image = await bench.world.call(
        "start_image_upload", token, filename="a.png", content_type="image/png", campaign_id=campaign_id
    )
    theirs = await bench.world.call(
        "start_video_upload", token, filename="a.mp4", content_type="video/mp4", byte_size=5000, campaign_id=campaign_id
    )
    assert not ours.result.get("isError") == starts
    if starts:
        assert (await bench.ended(ours.data["job_id"]))["status"] == "complete"
    else:
        assert ours.error["code"] == image.error["code"] == theirs.error["code"]
        assert bench.web.asked == []


# ── What the server sends ────────────────────────────────────────────────────


@pytest.mark.parametrize("data", [video(1_500_000), *IMAGES.values()], ids=["video", *IMAGES])
async def test_a_size_that_is_not_told_does_not_matter(bench, data):
    for path, answer in (
        ("/closed", reply(data, length=None)), ("/chunked", chunked(data[:1000], data[1000:])),
    ):
        job = await bench.bring(bench.web.put(path, answer))
        assert (job["status"], job["byte_size"]) == ("complete", len(data)), (path, job)


async def test_a_wrong_size_never_gives_half_a_file(bench):
    """The bytes that arrive decide. Too few for the size that was told is a cut transfer."""
    data = video()
    await bench.refused(bench.web.put("/more", reply(data, length=len(data) + 500)), media_download.UNFINISHED)
    # The part that was told is all a client may read, and the video in it is not whole.
    await bench.refused(bench.web.put("/less", reply(data, length=len(data) - 500)), media_download.UNFINISHED)


@pytest.mark.parametrize("data", [video(1_500_000), *IMAGES.values()], ids=["video", *IMAGES])
async def test_a_transfer_that_is_cut_fails(bench, data):
    for path, answer in (
        ("/told", reply(data[:-300], length=len(data))),
        ("/chunked", chunked(data[:1000], data[1000:-300], whole=False)),
        ("/closed", reply(data[:-300], length=None)),
    ):
        await bench.refused(bench.web.put(path, answer), "The download did not finish.")


async def test_a_file_that_is_told_to_be_too_large_stops_at_once(bench, monkeypatch):
    def endless(head):
        def body():
            yield head
            while True:
                yield b"\x07" * 65536
        return body()

    limit = video_assets.max_upload_bytes()
    for head, told in ((PNG[:2000], 6_000_000), (video()[:2000], limit + 1)):
        bench.web.pages["/big"] = [reply(b"", length=told)[0], endless(head)]
        bench.web.sent = 0
        job = await bench.bring(bench.web.link("/big"))
        assert job["failure"] == media_download.too_large()
        assert bench.web.sent < 3_000_000  # what fits in the buffers of two sockets
        await bench.nothing_is_left()
    assert "5 MB" in media_download.too_large() and "1 GB" in media_download.too_large()


@pytest.mark.parametrize("head", [PNG[:2000], video()[:2000]], ids=["image", "video"])
async def test_a_file_that_grows_too_large_stops_there(bench, monkeypatch, head):
    monkeypatch.setattr(video_assets, "max_upload_bytes", lambda: 8_000_000)

    def body():
        yield head
        while True:
            yield b"\x07" * 65536

    limit = 5 * 1024**2 if head.startswith(b"\x89PNG") else 8_000_000
    bench.web.pages["/big"] = [reply(b"", length=None)[0], body()]
    job = await bench.bring(bench.web.link("/big"))
    assert job["failure"] == media_download.too_large() and "5 MB" in job["failure"]
    assert limit < bench.web.sent < limit + 3_000_000
    await bench.nothing_is_left()


async def test_a_web_page_is_not_a_file(bench):
    page = b"\n<!DOCTYPE html><html><body>Sign in to see this file</body></html>"
    link = bench.web.put("/view.mp4", reply(page, "Content-Type: video/mp4"))
    await bench.refused(link, "That link opens a web page, not the file. Use a link that downloads the file directly.")


@pytest.mark.parametrize("data, reason", [
    (b"", media_download.EMPTY),
    (b"%PDF-1.7 " + b"x" * 2000, media_download.NOT_ACCEPTED),
    (b"GIF89a" + b"x" * 2000, media_download.NOT_ACCEPTED),
    (b"\x00\x00\x00\x18ftypheic" + b"\x00" * 2000, media_download.NOT_ACCEPTED),
    (b"\x1aE\xdf\xa3" + b"webm" * 500, media_download.NOT_ACCEPTED),
    (b"plain words", media_download.NOT_ACCEPTED),
], ids=["empty", "pdf", "gif", "heic", "webm", "text"])
async def test_only_the_accepted_types(bench, data, reason):
    await bench.refused(bench.web.put("/photo.png", reply(data, "Content-Type: image/png")), reason)


@pytest.mark.parametrize("encoding", ["gzip", "br", "GZIP, identity"])
async def test_a_compressed_answer_is_not_unpacked(bench, encoding):
    """A few bytes could unpack to very many. We ask for the file as it is."""
    body = gzip.compress(PNG + b"\x00" * 4_000_000)
    link = bench.web.put("/f", reply(body, f"Content-Encoding: {encoding}"))
    await bench.refused(link, media_download.COMPRESSED)
    link = bench.web.put("/f", reply(PNG, "Content-Encoding: identity"))
    assert (await bench.bring(link))["status"] == "complete"


async def test_a_server_that_drips_is_stopped(bench, monkeypatch):
    """It always sends something, so no read ever times out."""
    monkeypatch.setattr(media_download, "SPEED_SECONDS", 0.4)
    data = video(3_000_000)

    async def drip():
        yield data[:5000]
        while True:
            await asyncio.sleep(0.05)
            yield b"\x07" * 10

    bench.web.pages["/drip"] = [reply(b"", length=len(data))[0], drip()]
    began = time.monotonic()
    job = await bench.bring(bench.web.link("/drip"))
    assert job["failure"] == media_download.TOO_SLOW and time.monotonic() - began < 10
    await bench.nothing_is_left()
    # A slow start is allowed, and so is a small file.
    assert (media_download.SLOWEST_BYTES, bench.web.sent) < (1_000_001, 100_000)
    assert (await bench.bring(bench.web.put("/f", reply(PNG))))["status"] == "complete"


async def test_a_video_of_too_many_parts(bench, monkeypatch):
    monkeypatch.setattr(media_download, "MAX_FILE_PARTS", 50)
    many = video() + box("free") * 60
    await bench.refused(bench.web.put("/f", reply(many)), media_download.TOO_COMPLEX)
    few = video() + box("free") * 40
    assert (await bench.bring(bench.web.put("/f", reply(few))))["status"] == "complete"


@pytest.mark.parametrize("data, reason", [
    (ftyp() + box("mdat", b"\x07" * 5000), media_download.NOT_READABLE),
    (ftyp() + moov(audio_trak()) + box("mdat", b"\x07" * 5000), media_download.NO_PICTURE),
], ids=["no index", "sound only"])
async def test_a_video_file_without_a_usable_video(bench, data, reason):
    await bench.refused(bench.web.put("/f", reply(data)), reason)
    assert "upload" not in reason


async def test_our_own_mistakes_are_not_called_a_bad_link(bench, monkeypatch, caplog):
    for name in ("_receive", "_what_is", "read_image"):
        with monkeypatch.context() as broken:
            broken.setattr(media_import if name == "read_image" else media_download, name,
                           Mock(side_effect=ValueError("our bug")))
            job = await bench.bring(bench.web.put("/f", reply(PNG)))
        assert job["failure"] == media_import.UNEXPECTED, name
    assert len([r for r in caplog.records if r.levelname == "ERROR" and "ValueError" in r.message]) == 3


def test_a_reason_is_always_given(caplog, monkeypatch):
    monkeypatch.setattr(media_import.supabase_storage, "storage_configured", lambda: True)
    class Odd(Exception):
        def __str__(self):
            raise RuntimeError("no text")

    for exc in (Odd(), HTTPException(status_code=500, detail="plain"), HTTPException(status_code=500, detail={}),
                video_assets.VideoUploadRefused("NEW_CODE", "new"), KeyError("x")):
        assert media_import._reason(uuid.uuid4(), exc) in (media_import.UNEXPECTED, media_import.NOT_STORED)


# ── Links that do not open ───────────────────────────────────────────────────


async def test_every_link_that_does_not_open_gives_the_same_text(bench, monkeypatch):
    monkeypatch.setattr(media_download, "DOWNLOAD_SECONDS", 0.5)
    web = bench.web
    for link in (
        web.put("/gone", reply(b"", status="404 Not Found")), web.put("/private", reply(PNG, status="403 Forbidden")),
        web.put("/broken", reply(b"", status="500 Oops")), web.put("/slow", [None]),
        web.link("/", INTERNAL), web.link("/", "unknown.example.com"),
        web.put("/to-internal", redirect(web.link("/admin", INTERNAL))),
        web.put("/to-loopback", redirect("http://127.0.0.2/")), web.put("/to-file", redirect("file:///etc/passwd")),
        web.put("/round", redirect("/round")),
        "ftp://files.example.com/a.png", "file:///etc/passwd", "no link at all", "http://", "http://[bad/",
    ):
        job = await bench.bring(link)
        assert (job["status"], job["failure"]) == ("failed", media_download.NOT_OPENED), link
        assert "made public" in job["failure"]
        web.go_on.clear()
    assert web.internal == []
    await bench.nothing_is_left()


async def test_the_unchanged_guard_is_what_the_worker_uses(bench, monkeypatch):
    """No stand-in for the address check here: this computer's own address is refused, also after a redirect."""
    port = bench.web.port
    monkeypatch.undo()  # the guard as it is, and with it every other stand-in
    share_certificates(monkeypatch)
    monkeypatch.setattr(public_fetch, "ALLOWED_PORTS", frozenset({port, 80}))
    bench.web.pages["/a.png"] = reply(PNG)
    before = list(bench.web.asked)
    for link in (
        f"http://127.0.0.1:{port}/a.png", f"http://localhost:{port}/a.png", f"http://[::1]:{port}/a.png",
        f"http://[::ffff:127.0.0.1]:{port}/a.png", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/a.png",
    ):
        with tempfile.TemporaryFile() as file, pytest.raises(media_download.ImportFailed, match="could not open"):
            await media_download.download(link, file)
    assert bench.web.asked == before

    # The first address passes, the redirect's does not.
    real = public_fetch._is_public
    first = iter([True])
    monkeypatch.setattr(public_fetch, "_is_public", lambda address: next(first, None) or real(address))
    bench.web.pages["/hop"] = redirect(f"http://127.0.0.1:{port}/a.png")
    with tempfile.TemporaryFile() as file, pytest.raises(media_download.ImportFailed, match="could not open"):
        await media_download.download(f"http://127.0.0.1:{port}/hop", file)
    assert bench.web.asked == [*before, "/hop"]


async def test_a_download_that_takes_too_long_is_stopped(bench, monkeypatch):
    monkeypatch.setattr(media_download, "DOWNLOAD_SECONDS", 3.0)
    data = video()
    began = time.monotonic()
    head, body = reply(data)
    job = await bench.bring(bench.web.put("/slow", [head, body[:50_000], None, body[50_000:]]))
    assert job["failure"] == media_download.UNFINISHED and time.monotonic() - began < 10
    await bench.nothing_is_left()


# ── The Campaign changes meanwhile ───────────────────────────────────────────

_CHANGES = {
    "approved": ({"status": "approved"}, "was approved while"),
    "scheduled": ({"scheduled_at": utcnow() + timedelta(days=2)}, "was scheduled while"),
    "blog scheduled": ("blog", "was scheduled while"),
    "published": ({"status": "published"}, "can no longer be changed"),
    "deleted": (None, "was deleted while"),
    "failed": ({"status": "failed"}, "changed while"),
}


async def _make(bench, campaign_id, change) -> None:
    if change is None:
        await bench.erase(campaign_id)
    elif change == "blog":
        await bench.schedule_blog(campaign_id)
    else:
        await bench.change(campaign_id, **change)


@pytest.mark.parametrize("when", ["downloading", "stored"])
@pytest.mark.parametrize("kind", ["video", "image"])
@pytest.mark.parametrize("change", list(_CHANGES))
async def test_nothing_is_added_to_a_campaign_that_changed(bench, when, kind, change):
    fields, reason = _CHANGES[change]
    campaign_id = await bench.campaign()
    changed = []

    async def happens(*_):
        changed.append(when)
        await _make(bench, campaign_id, fields)

    head, body = reply(video() if kind == "video" else PNG)
    if when == "stored":
        bench.store.on_store = happens
    bench.web.pages["/f"] = [head, body[:2000], *([None] if when == "downloading" else []), body[2000:]]
    job_id = await bench.start(bench.web.link("/f"), campaign_id=campaign_id)
    if when == "downloading":
        await bench.web.waiting.wait()
        await happens()
        bench.web.go_on.set()
    job = await bench.ended(job_id)
    assert changed == [when]
    assert job["status"] == "failed" and reason in job["failure"], job
    assert "nothing was added" in job["failure"]
    await bench.nothing_is_left(campaign_id)
    assert when == "downloading" or bench.store.deleted


@pytest.mark.parametrize("change", ["approved", "scheduled", "blog scheduled", "published"])
async def test_a_change_while_the_stored_video_is_checked(bench, monkeypatch, change):
    """The last look at the Campaign is under its lock, after the check."""
    campaign_id = await bench.campaign()
    fields, reason = _CHANGES[change]
    real, reads = supabase_storage.read_range, []

    async def read_range(*args):
        if not reads:
            await _make(bench, campaign_id, fields)
        reads.append(args)
        return await real(*args)

    monkeypatch.setattr(supabase_storage, "read_range", read_range)
    job = await bench.bring(bench.web.put("/f", reply(video())), campaign_id=campaign_id)
    assert reads and job["status"] == "failed" and reason in job["failure"]
    await bench.nothing_is_left(campaign_id)


async def test_a_campaign_that_was_approved_before_still_takes_the_file(bench):
    campaign_id = await bench.campaign(status="approved")
    full = await bench.world.token(bench.user_id, "full")
    started = await bench.world.call(
        "import_media_from_link", full, link=bench.web.put("/f", reply(video())), campaign_id=campaign_id
    )
    assert (await bench.ended(started.data["job_id"]))["status"] == "complete"


@pytest.mark.parametrize("kind", ["video", "image"])
@pytest.mark.parametrize("before, after, taken", [
    ("approved", "failed", False),
    ("approved", "partially_published", False),
    ("failed", "approved", False),
    ("approved", "pending_approval", True),
    ("failed", "pending_approval", True),
    ("failed", "failed", True),
])
async def test_the_status_at_the_start_counts(bench, kind, before, after, taken):
    """A publish that failed meanwhile, for example: the person sees other media than what was sent."""
    campaign_id = await bench.campaign(status=before)
    full = await bench.world.token(bench.user_id, "full")

    async def happens(*_):
        await bench.change(campaign_id, status=after)

    bench.store.on_store = happens
    started = await bench.world.call(
        "import_media_from_link", full, link=bench.web.put("/f", reply(video() if kind == "video" else PNG)),
        campaign_id=campaign_id,
    )
    job = await bench.ended(started.data["job_id"])
    assert (job["status"] == "complete") == taken, job
    assert taken or "while the file was being imported" in job["failure"]
    assert len(await bench.media(campaign_id)) == taken
    if not taken:
        await bench.nothing_is_left(campaign_id)


@pytest.mark.parametrize("kind", ["video", "image"])
@pytest.mark.parametrize("when", ["at the start", "downloading", "stored"])
async def test_a_post_of_a_week_plan_that_is_scheduled_takes_nothing(bench, monkeypatch, kind, when):
    """The gate really refuses each time: before the job, once the type is known and at the end."""
    plan = await bench.world.add(Roadmap(
        user_id=bench.user_id, client_id=bench.client_id, brain_dump="A week", status="ready",
    ))
    campaign_id = await bench.campaign(roadmap_id=plan.id)

    async def approved(*_):
        async with bench.world.sessions() as s:
            await s.execute(update(Roadmap).where(Roadmap.id == plan.id).values(status="approved"))
            await s.commit()
        # Not by its own time or status, which are other reasons.
        async with bench.world.sessions() as s:
            s.add(Job(campaign_id=campaign_id, client_id=bench.client_id, job_type="publish", status="pending"))
            await s.commit()

    head, body = reply(video() if kind == "video" else PNG)
    bench.web.pages["/f"] = [head, *([None] if when == "downloading" else []), body]
    link = bench.web.link("/f")
    message = "already scheduled with its week plan"
    if when == "at the start":
        await approved()
        # The route itself: an agent's call is refused before it, because the post is being published.
        direct = await bench.world.http.post(
            f"/api/v1/campaigns/{campaign_id}/media-imports", json={"link": link},
            headers=await bench.world.session(bench.user_id),
        )
        error = direct.json()["detail"]["error"]
        assert (direct.status_code, error["code"]) == (409, "PLAN_NOT_EDITABLE") and message in error["message"]
        assert bench.web.asked == []
        return
    if when == "stored":
        bench.store.on_store = approved
    job_id = await bench.start(link, campaign_id=campaign_id)
    if when == "downloading":
        await bench.web.waiting.wait()
        await approved()
        bench.web.go_on.set()
    job = await bench.ended(job_id)
    assert job["status"] == "failed" and message in job["failure"], job
    if when == "stored":  # the job fails first, and then its file goes
        await until(lambda: bench.store.deleted)
    else:
        assert bench.store.deleted == []
    await bench.nothing_is_left(campaign_id)


async def test_a_plan_cannot_be_approved_during_the_last_step_of_a_video(bench, monkeypatch):
    if not bench.world.is_postgres:
        pytest.skip("SQLite has no row locks: set TEST_POSTGRES_URL")
    plan = await bench.world.add(Roadmap(
        user_id=bench.user_id, client_id=bench.client_id, brain_dump="A week", status="ready",
    ))
    campaign_id = await bench.campaign(roadmap_id=plan.id)
    real, waited = video_assets.confirm_video_upload, []

    async def confirm(*args, **kwargs):
        async with bench.world.sessions() as s:
            await s.execute(text("SET LOCAL lock_timeout = '300ms'"))
            try:
                await s.execute(update(Roadmap).where(Roadmap.id == plan.id).values(status="approved"))
                waited.append(False)
            except DBAPIError:
                waited.append(True)
        return await real(*args, **kwargs)

    monkeypatch.setattr(video_assets, "confirm_video_upload", confirm)
    job = await bench.bring(bench.web.put("/f", reply(video())), campaign_id=campaign_id)
    assert job["status"] == "complete" and waited == [True]


async def test_a_video_the_person_removes_meanwhile(bench):
    campaign_id = await bench.campaign()

    async def removed(*_):
        async with bench.world.sessions() as s:
            await s.execute(delete(MediaItem).where(MediaItem.campaign_id == campaign_id))
            await s.commit()

    bench.store.on_store = removed
    job = await bench.bring(bench.web.put("/f", reply(video())), campaign_id=campaign_id)
    assert job["failure"] == media_import.VIDEO_REMOVED
    await bench.nothing_is_left(campaign_id)


@pytest.mark.parametrize("kind", ["video", "image"])
async def test_a_campaign_without_a_place_for_this_kind(bench, monkeypatch, kind):
    """Known from the first bytes: the rest is not downloaded. The other kind still fits."""
    monkeypatch.setattr(image_uploads, "MEDIA_POOL_MAX_ITEMS", 1)
    monkeypatch.setattr(video_assets, "VIDEO_ASSETS_MAX_PER_CAMPAIGN", 1)
    campaign_id = await bench.campaign()
    files = {"video": video(), "image": PNG}
    assert (await bench.bring(bench.web.put("/1", reply(files[kind])), campaign_id=campaign_id))["status"] == "complete"

    def endless():
        yield files[kind][:2000]
        while True:
            yield b"\x07" * 65536

    bench.web.pages["/big"], bench.web.sent = [reply(b"", length=None)[0], endless()], 0
    job = await bench.bring(bench.web.link("/big"), campaign_id=campaign_id)
    assert job["failure"] == (media_import.VIDEOS_FULL if kind == "video" else media_import.IMAGES_FULL)
    assert bench.web.sent < 3_000_000 and len(bench.store.files) == 1

    other = "image" if kind == "video" else "video"
    assert (await bench.bring(bench.web.put("/2", reply(files[other])), campaign_id=campaign_id))["status"] == "complete"
    asked = len(bench.web.asked)
    full = await bench.world.call("import_media_from_link", bench.token, link=bench.web.link("/1"), campaign_id=campaign_id)
    assert full.error["code"] == "MEDIA_FULL" and len(bench.web.asked) == asked
    # Not a word about waiting: a place must be made first.
    assert "Remove one" in full.error["message"]


async def test_no_lock_and_no_connection_while_the_file_moves(bench, monkeypatch):
    campaign_id = await bench.campaign()
    seen = []

    async def stored(*_):
        seen.append(len(in_use))
        # Another change of the same Campaign goes through at once.
        async with asyncio.timeout(5):
            await bench.change(campaign_id, x_post="Changed meanwhile")

    signed = supabase_storage.create_signed_upload

    async def sign(*args):
        seen.append(len(in_use))
        return await signed(*args)

    bench.store.on_store = stored
    monkeypatch.setattr(supabase_storage, "create_signed_upload", sign)
    head, body = reply(video())
    with bench.connections() as in_use:
        # The counter sees a connection that is held.
        async with bench.world.sessions() as s:
            await s.execute(select(Job.id).limit(1))
            assert len(in_use) == 1
        assert not in_use
        link = bench.web.put("/f", [head, body[:3000], None, body[3000:]])
        job_id = await bench.start(link, campaign_id=campaign_id)
        await bench.web.waiting.wait()
        # The kind of the file is known now and the Campaign is looked at once more. Then nothing holds one.
        quiet = 0
        async with asyncio.timeout(10):
            while quiet < 25:
                await asyncio.sleep(0.02)
                quiet = 0 if in_use else quiet + 1
        bench.web.go_on.set()
        # Not by asking for the job: that takes a connection too.
        await until(lambda: not media_import._tasks)
    assert seen == [0, 0]
    assert (await bench.ended(job_id))["status"] == "complete"


# ── How many ─────────────────────────────────────────────────────────────────


async def test_three_open_imports_are_the_most_and_one_runs_at_a_time(bench):
    link = bench.web.put("/f", [reply(PNG)[0], PNG[:2000], None, PNG[2000:]])
    jobs = [await bench.start(link) for _ in range(3)]
    fourth = await bench.world.call("import_media_from_link", bench.token, link=link, client_id=bench.client_id)
    assert fourth.error["code"] == "TOO_MANY_IMPORTS" and "retry_after" not in fourth.error
    # The reason itself, and not the words for too many calls a minute.
    assert fourth.error["message"].startswith("3 files are already being imported")
    direct = await bench.world.http.post(
        f"/api/v1/clients/{bench.client_id}/media-imports", json={"link": link},
        headers=await bench.world.session(bench.user_id),
    )
    assert direct.status_code == 429 and direct.json()["detail"]["error"]["code"] == "TOO_MANY_IMPORTS"
    async with bench.world.sessions() as s:
        assert len((await s.execute(select(Job).where(Job.user_id == bench.user_id))).all()) == 3
    await asyncio.sleep(0.3)
    assert [(await bench.job(j)).status for j in jobs] == ["in_progress", "pending", "pending"]
    assert len(bench.web.asked) == 1
    bench.web.go_on.set()
    for job_id in jobs:
        assert (await bench.closed(job_id)).status == "complete"
    assert (await bench.bring(bench.web.put("/again", reply(PNG))))["status"] == "complete"


async def test_a_person_whose_servers_drip_does_not_hold_back_another(bench):
    drips = [bench.web.put(f"/{i}", [reply(PNG)[0], PNG[:2000], None, PNG[2000:]]) for i in range(3)]
    slow = [await bench.start(link) for link in drips]
    await bench.web.waiting.wait()
    other = await bench.world.user()
    token, client_id = await bench.world.token(other), await bench.world.client(other)
    link = bench.web.put("/quick", reply(PNG))
    for _ in range(2):
        started = await bench.world.call("import_media_from_link", token, link=link, client_id=client_id)
        assert (await bench.ended(started.data["job_id"], token))["status"] == "complete"
    # All of that while the first person's server still says nothing.
    assert not bench.web.go_on.is_set()
    assert [(await bench.job(j)).status for j in slow] == ["in_progress", "pending", "pending"]


async def test_sixty_imports_a_day(bench):
    async with bench.world.sessions() as s:
        old = [utcnow() - timedelta(hours=25)] * 5 + [utcnow() - timedelta(hours=20)] * 59
        s.add_all(Job(user_id=bench.user_id, client_id=bench.client_id, job_type="media_import", status="failed",
                      created_at=at) for at in old)
        await s.commit()
    link = bench.web.put("/f", reply(PNG))
    assert (await bench.bring(link))["status"] == "complete"
    refused = await bench.world.call("import_media_from_link", bench.token, link=link, client_id=bench.client_id)
    assert refused.error["code"] == "DAILY_IMPORT_LIMIT" and refused.error["message"].startswith("60 files")
    assert "next" not in refused.payload  # not "wait a minute"


async def test_calls_at_the_same_moment_cannot_pass_the_limit(bench):
    if not bench.world.is_postgres:
        pytest.skip("SQLite has no advisory lock: set TEST_POSTGRES_URL")
    target = Target(user_id=bench.user_id, client_id=bench.client_id)

    async def one():
        async with bench.world.sessions() as s:
            return await media_import.open_import(s, target)

    results = await asyncio.gather(*(one() for _ in range(8)), return_exceptions=True)
    assert sum(isinstance(r, uuid.UUID) for r in results) == 3
    assert all(isinstance(r, uuid.UUID) or r.code == "TOO_MANY_IMPORTS" for r in results)


async def test_a_nearly_full_disk_refuses_the_file(bench, monkeypatch, caplog):
    free = SimpleNamespace(free=media_download.LARGE_FILE_MARGIN_BYTES + 50_000)
    monkeypatch.setattr(media_download.shutil, "disk_usage", lambda _path: free)
    job = await bench.bring(bench.web.put("/f", reply(video(100_000))))
    assert job["failure"] == media_download.NO_ROOM
    await bench.nothing_is_left()
    assert [r.levelname for r in caplog.records if "nearly full" in r.message] == ["ERROR"]
    # An image needs less.
    free.free = 200 * 1024**2
    assert (await bench.bring(bench.web.put("/i", reply(PNG))))["status"] == "complete"
    free.free = 50 * 1024**2
    assert (await bench.bring(bench.web.put("/i", reply(PNG))))["failure"] == media_download.NO_ROOM


async def test_a_disk_that_fills_up_with_the_last_bytes(bench, monkeypatch, caplog):
    """The operating system tells it only when the last bytes really go to the disk."""
    real = tempfile.TemporaryFile

    class Full:
        def __init__(self, file):
            self._file = file

        def __getattr__(self, name):
            return getattr(self._file, name)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self._file.close()

        def flush(self):
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(tempfile, "TemporaryFile", lambda **where: Full(real(**where)))
    job = await bench.bring(bench.web.put("/f", reply(PNG)))
    assert job["failure"] == media_download.NO_ROOM and "ENOSPC" in caplog.text


async def test_a_folder_that_is_not_there(bench, monkeypatch, caplog):
    monkeypatch.setattr(settings, "MEDIA_IMPORT_DIR", str(bench.folder / "missing"))
    assert (await bench.bring(bench.web.put("/f", reply(PNG))))["failure"] == media_download.NO_ROOM
    assert "missing (ENOENT)" in caplog.text


def test_temporary_files_go_to_a_real_disk(monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_IMPORT_DIR", "")
    monkeypatch.setattr(media_download.os.path, "isdir", lambda path: path == "/var/tmp")
    assert media_download.work_folder() == "/var/tmp"
    monkeypatch.setattr(settings, "MEDIA_IMPORT_DIR", "/srv/imports")
    assert media_download.work_folder() == "/srv/imports"


async def test_a_large_video_never_sits_in_memory(bench, monkeypatch):
    """150 MB from one server to another: the process holds a few pieces at a time."""
    size = 150_000_000
    head = video()[:-90_000]
    whole = head[: head.index(b"mdat") - 4] + (size - head.index(b"mdat") + 4).to_bytes(4, "big") + b"mdat"

    def body():
        yield whole
        left = size - len(whole)
        while left:
            piece = b"\x07" * min(left, 65536)
            left -= len(piece)
            yield piece

    monkeypatch.setattr(supabase_storage, "upload_from_file", _real_upload_from_file)
    monkeypatch.setattr(video_assets, "verify_stored_video", AsyncMock(return_value=dict(FACTS)))
    bench.web.pages["/big"] = [reply(b"", length=size)[0], body()]
    async with running_part_store(monkeypatch) as parts:
        parts.breaks = {7}
        tracemalloc.start()
        try:
            job_id = await bench.start(bench.web.link("/big"))
            tracemalloc.reset_peak()
            base = tracemalloc.get_traced_memory()[0]
            async with asyncio.timeout(100):
                while (await bench.job(job_id)).status in ("pending", "in_progress"):
                    await asyncio.sleep(0.2)
            peak = tracemalloc.get_traced_memory()[1] - base
        finally:
            tracemalloc.stop()
    assert (await bench.job(job_id)).status == "complete"
    assert (parts.size, parts.got, parts.about["contentType"]) == (size, size, "video/mp4")
    assert parts.largest == 6 * 1024**2 and "HEAD" in parts.asked
    assert peak < 20_000_000, peak


# ── Storage has trouble ──────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["video", "image"])
@pytest.mark.parametrize("where", ["client", "campaign"])
async def test_a_file_that_cannot_be_stored(bench, monkeypatch, kind, where):
    campaign_id = await bench.campaign()
    target = {"campaign_id": campaign_id} if where == "campaign" else {"client_id": bench.client_id}

    async def broken(*_args, **_kwargs):
        raise httpx.ConnectError("storage at 10.0.0.9 refused")

    # Trouble with a file that is not there is no trouble.
    bench.store.public.update(("campaign-videos", "article-images"))

    for name in ("upload_file", "upload_from_file"):
        monkeypatch.setattr(supabase_storage, name, broken)
    job = await bench.bring(bench.web.put("/f", reply(video() if kind == "video" else PNG)), **target)
    assert job["status"] == "failed" and "10.0.0.9" not in json.dumps(job)
    assert "again" in job["failure"]
    await bench.nothing_is_left(campaign_id)


@pytest.mark.parametrize("status", [413, 415])
@pytest.mark.parametrize("kind", ["video", "image"])
@pytest.mark.parametrize("where", ["client", "campaign"])
async def test_a_file_storage_never_takes(bench, monkeypatch, caplog, kind, where, status):
    """Its limits are lower than ours, for example. Trying again would not help, and we must hear of it."""
    campaign_id = await bench.campaign()
    target = {"campaign_id": campaign_id} if where == "campaign" else {"client_id": bench.client_id}
    ensure = supabase_storage.ensure_public_bucket

    async def ensure_less(bucket, **limits):
        await ensure(bucket, **{**limits, **({"file_size_limit": 500} if status == 413 else {"allowed_mime_types": []})})

    monkeypatch.setattr(supabase_storage, "ensure_public_bucket", ensure_less)
    await ensure_less("article-images")
    job = await bench.bring(bench.web.put("/f", reply(video() if kind == "video" else PNG)), **target)
    assert job["failure"] == media_import.REFUSED
    assert [r.levelname for r in caplog.records if f"for good with {status}" in r.message] == ["ERROR"]
    await bench.nothing_is_left(campaign_id)


@pytest.mark.parametrize("kind", ["video", "image"])
async def test_storage_that_is_not_set_up(bench, monkeypatch, caplog, kind):
    async def missing(*_args, **_kwargs):
        raise supabase_storage.StorageNotConfigured("Supabase storage is not configured")

    for name in ("ensure_public_bucket", "upload_file"):
        monkeypatch.setattr(supabase_storage, name, missing)
    monkeypatch.setattr(supabase_storage, "storage_configured", lambda: False)
    job = await bench.bring(bench.web.put("/f", reply(video() if kind == "video" else PNG)))
    assert job["failure"] == media_import.NOT_SET_UP
    assert "Storage is not configured (SUPABASE_URL" in caplog.text


@pytest.mark.parametrize("where", ["client", "campaign"])
async def test_a_short_storage_error_is_tried_again(bench, monkeypatch, where):
    real, calls = supabase_storage.read_range, []

    async def flaky(*args):
        calls.append(args)
        if len(calls) < 3:
            raise httpx.ReadTimeout("slow")
        return await real(*args)

    monkeypatch.setattr(supabase_storage, "read_range", flaky)
    campaign_id = await bench.campaign()
    target = {"campaign_id": campaign_id} if where == "campaign" else {"client_id": bench.client_id}
    job = await bench.bring(bench.web.put("/f", reply(video())), **target)
    assert job["status"] == "complete" and len(calls) >= 3
    assert len(await bench.media(campaign_id)) == (where == "campaign")


# ── The link stays secret ────────────────────────────────────────────────────


async def test_the_link_is_in_no_log_line_and_not_on_the_job(bench, caplog, monkeypatch):
    # The level production runs at, for every logger (``quiet_http_client_loggers`` holds two of them higher).
    caplog.set_level(logging.INFO)
    campaign_id = await bench.campaign()
    web = bench.web
    web.pages.update({
        "/ok": reply(PNG), "/video": reply(video()), "/gone": reply(b"", status="404 Not Found"),
        "/hop": redirect(web.link(f"/ok?key={SECRET}")), "/page": reply(b"<html>"),
        "/in": redirect(web.link(f"/?key={SECRET}", INTERNAL)),
    })
    links = [web.link(f"{path}?key={SECRET}") for path in web.pages] + [f"ftp://u:{SECRET}@files.example.com/a.png"]
    for target in ({"client_id": bench.client_id}, {"campaign_id": campaign_id}):
        for link in links:
            job_id = await bench.start(link, **target)
            seen = await bench.ended(job_id)
            row = (await bench.job(job_id)).model_dump_json()
            assert SECRET not in row + json.dumps(seen) and "files.example.com" not in row
    # Also when something breaks inside, where a traceback could show it.
    monkeypatch.setattr(media_download, "_receive", AsyncMock(side_effect=RuntimeError(f"bad {links[0]}")))
    assert (await bench.bring(links[0]))["failure"] == media_import.UNEXPECTED
    # A body the route refuses is not quoted in the log either.
    too_long = await bench.world.call(
        "import_media_from_link", bench.token, link=f"http://x/{SECRET}" + "a" * 9000, client_id=bench.client_id
    )
    assert too_long.result["isError"]
    assert "tool=import_media_from_link" in caplog.text and "media import complete" in caplog.text
    assert SECRET not in caplog.text and "files.example.com" not in caplog.text
    assert not any(record.exc_info for record in caplog.records)


def test_every_failure_text_reaches_the_agent_and_reads_well():
    texts = [
        value for name, value in {**vars(media_import), **vars(media_download)}.items()
        if name.isupper() and isinstance(value, str) and " " in value
    ] + [media_download.too_large()]
    assert len(texts) >= 22
    for text in texts:
        assert _failure_text(text) == text
        assert "—" not in text and "–" not in text and "--" not in text and text.endswith(".")


def test_the_routes_are_limited_per_person():
    limits = app.state.limiter._route_limits
    for name in ("import_media_for_client", "import_media_for_campaign", "start_client_image_upload",
                 "confirm_client_image_upload", "start_campaign_image_upload", "confirm_campaign_image_upload"):
        found = next(v for k, v in limits.items() if k.endswith(f".{name}"))
        assert {limit.key_func.__name__ for limit in found} == {"session_rate_limit_key"}, name
        hourly = [str(limit.limit) for limit in found if "hour" in str(limit.limit)]
        assert hourly == (["120 per 1 hour"] if name.startswith("start_") else []), name
