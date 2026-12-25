"""``start_image_upload`` and ``confirm_image_upload`` through the real endpoint (Story 35-3). Only Storage is a stand-in."""
import json
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from jose import jwt
from sqlalchemy import select

from app.core.config import settings
from app.db.repositories.models import CampaignPost, MediaItem
from app.integrations import supabase_storage
from app.services import image_uploads, media_staging
from app.services.image_uploads import is_whole_image
from tests.mcp.import_bench import connections
from tests.mcp.media_world import IMAGES, JPG, PNG, PREVIEW, WEBP, MemoryStorage

BUCKET = image_uploads.UPLOAD_BUCKET


class Bench:
    def __init__(self, world, store, setup):
        self.world, self.store = world, store
        self.user_id, self.client_id, self.token, _ = setup

    async def start(self, **target) -> dict:
        return (await self.world.call(
            "start_image_upload", self.token, filename="Our oven.jpg", content_type="image/jpeg", **target
        )).data

    async def put(self, started: dict, data: bytes) -> tuple[str, str]:
        """What the agent's PUT request does. Storage may refuse it."""
        path = started["upload"]["url"].split(f"/{BUCKET}/")[1].split("?")[0]
        await self.store.store(BUCKET, path, data, started["upload"]["headers"]["Content-Type"])
        return BUCKET, path

    async def put_unlimited(self, started: dict, data: bytes) -> tuple[str, str]:
        """The same into a bucket that lost its limits: our own check is still there."""
        self.store.limits.clear()
        return await self.put(started, data)

    async def confirm(self, started: dict, **target):
        return await self.world.call("confirm_image_upload", self.token, upload_token=started["upload_token"], **target)

    async def media(self, campaign_id) -> list[MediaItem]:
        async with self.world.sessions() as s:
            return list((await s.execute(select(MediaItem).where(MediaItem.campaign_id == campaign_id))).scalars())


@pytest_asyncio.fixture
async def bench(world, setup, monkeypatch):
    return Bench(world, MemoryStorage(monkeypatch), setup)


async def test_the_upload_goes_to_a_private_place(bench):
    data = await bench.start(client_id=bench.client_id)
    assert data["upload"]["method"] == "PUT" and data["upload"]["headers"] == {"Content-Type": "image/jpeg"}
    assert f"/{BUCKET}/unchecked/" in data["upload"]["url"] and "upsert=False" in data["upload"]["url"]
    assert BUCKET in bench.store.private and BUCKET not in bench.store.public
    # A folder of the person's own, and a command that fails when Storage refuses the file.
    assert f"/{BUCKET}/unchecked/{bench.user_id}/" in data["upload"]["url"]
    assert "curl -f -T" in data["next"] and "must answer 200" in data["next"]
    assert "confirm_image_upload" in data["next"] and "client_id" in data["next"]


@pytest.mark.parametrize("ext", list(IMAGES))
async def test_an_image_for_a_new_campaign(bench, ext):
    started = await bench.start(client_id=bench.client_id)
    await bench.put(started, IMAGES[ext])
    data = (await bench.confirm(started, client_id=bench.client_id)).data
    staged = media_staging.read_token(data["media_token"], client_id=bench.client_id, user_id=bench.user_id)
    # The type comes from the content, whatever was said at the start.
    assert staged.is_image and staged.path.endswith(ext) and data["name"].endswith(ext)
    assert bench.store.files == {(staged.bucket, staged.path): IMAGES[ext]}
    assert "plan_media_campaign" in data["next"]
    again = await bench.confirm(started, client_id=bench.client_id)
    assert again.error["code"] == "IMAGE_NOT_UPLOADED"
    assert "use the media_token you got then, or start the image upload again" in again.error["message"]
    assert "already added" not in again.error["message"]


async def test_an_image_for_an_existing_campaign_is_added_once_and_to_no_post(bench):
    campaign_id = await bench.world.campaign(bench.client_id)
    started = await bench.start(campaign_id=campaign_id)
    await bench.put(started, WEBP)
    first = (await bench.confirm(started, campaign_id=campaign_id)).data
    second = (await bench.confirm(started, campaign_id=campaign_id)).data
    [item] = await bench.media(campaign_id)
    assert first["media_id"] == second["media_id"] == str(item.id) and first["url"] == item.url
    assert item.media_type == "image" and "set_post_media" in first["next"]
    [(bucket, path)] = bench.store.files
    assert bucket == "article-images" and item.url.endswith(path)
    async with bench.world.sessions() as s:
        posts = (await s.execute(select(CampaignPost).where(CampaignPost.campaign_id == campaign_id))).scalars()
        assert not any(p.media_refs for p in posts)


@pytest.mark.parametrize("data, code", [
    (b"<html>not an image</html>", "IMAGE_TYPE_NOT_ALLOWED"),
    (b"GIF89a" + b"x" * 500, "IMAGE_TYPE_NOT_ALLOWED"),
    (JPG + b"x" * (5 * 1024**2), "IMAGE_TOO_LARGE"),
    (b"", "IMAGE_EMPTY"),
], ids=["html", "gif", "large", "empty"])
@pytest.mark.parametrize("where", ["client", "campaign"])
async def test_a_wrong_file_is_refused_and_removed(bench, data, code, where):
    campaign_id = await bench.world.campaign(bench.client_id)
    target = {"client_id": bench.client_id} if where == "client" else {"campaign_id": campaign_id}
    started = await bench.start(**target)
    await bench.put_unlimited(started, data)
    refused = await bench.confirm(started, **target)
    assert refused.error["code"] == code
    assert bench.store.files == {} and await bench.media(campaign_id) == []
    # The status behind it.
    await bench.put(started, data)
    method, path, _, body = bench.world.last
    direct = await bench.world.http.request(
        method, path, json=body, headers=await bench.world.session(bench.user_id)
    )
    assert direct.status_code == 422


async def test_nothing_uploaded_yet(bench):
    started = await bench.start(client_id=bench.client_id)
    refused = await bench.confirm(started, client_id=bench.client_id)
    assert refused.error["code"] == "IMAGE_NOT_UPLOADED" and "Send the file first" in refused.error["message"]
    campaign_id = await bench.world.campaign(bench.client_id)
    started = await bench.start(campaign_id=campaign_id)
    refused = await bench.confirm(started, campaign_id=campaign_id)
    assert "already added to the Campaign" in refused.error["message"] and "media_token" not in refused.error["message"]


async def test_a_file_storage_refused_is_explained_at_the_confirm(bench):
    """An agent may not look at the answer of its PUT request."""
    started = await bench.start(client_id=bench.client_id)
    assert bench.store.limits[BUCKET]["file_size_limit"] == 5 * 1024**2
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await bench.put(started, JPG + b"x" * (5 * 1024**2))
    assert supabase_storage.answered_status(refused.value.response) == 413
    message = (await bench.confirm(started, client_id=bench.client_id)).error["message"]
    assert "over 5 MB" in message and "not a PNG, JPG or WEBP image" in message and "must answer 200" in message


async def test_a_token_works_only_for_its_person_and_target(bench):
    campaign_id = await bench.world.campaign(bench.client_id)
    started = await bench.start(client_id=bench.client_id)
    stored = await bench.put(started, PNG)
    other_client = await bench.world.client(bench.user_id)
    video = await bench.world.call(
        "start_video_upload", bench.token, filename="a.mp4", content_type="video/mp4", byte_size=5000, client_id=bench.client_id,
    )
    claims = jwt.get_unverified_claims(started["upload_token"])
    tokens = [
        (started["upload_token"], {"client_id": other_client}),
        (started["upload_token"], {"campaign_id": campaign_id}),
        (started["upload_token"][:-3] + "abc", {"client_id": bench.client_id}),
        (jwt.encode(claims, "not-the-secret", algorithm="HS256"), {"client_id": bench.client_id}),
        (jwt.encode({**claims, "uid": str(uuid.uuid4())}, settings.JWT_SECRET, algorithm="HS256"),
         {"client_id": bench.client_id}),
        (jwt.encode({**claims, "exp": 1}, settings.JWT_SECRET, algorithm="HS256"), {"client_id": bench.client_id}),
        (video.data["upload_token"], {"client_id": bench.client_id}),
    ]
    for token, target in tokens:
        refused = await bench.world.call("confirm_image_upload", bench.token, upload_token=token, **target)
        assert refused.error["code"] == "IMAGE_UPLOAD_INVALID"
    assert list(bench.store.files) == [stored]


@pytest.mark.parametrize("where", ["client", "campaign"])
async def test_no_connection_is_held_while_storage_answers(bench, monkeypatch, where):
    target = {"client_id": bench.client_id} if where == "client" else {"campaign_id": await bench.world.campaign(bench.client_id)}
    seen = {}

    def watched(name):
        real = getattr(supabase_storage, name)

        async def call(*args, **kwargs):
            seen[name] = max(seen.get(name, 0), len(in_use))
            return await real(*args, **kwargs)

        monkeypatch.setattr(supabase_storage, name, call)

    names = {"ensure_private_bucket", "create_signed_upload_url", "read_range", "upload_file"}
    for name in names:
        watched(name)
    with connections(bench.world) as in_use:
        started = await bench.start(**target)
        await bench.put(started, PNG)
        assert (await bench.confirm(started, **target)).data
    assert seen == dict.fromkeys(names, 0)


async def test_an_upload_token_is_no_session(bench):
    started = await bench.start(client_id=bench.client_id)
    reply = await bench.world.http.get("/api/v1/clients", headers={"Cookie": f"session={started['upload_token']}"})
    assert reply.status_code == 401


async def test_a_campaign_that_closed_meanwhile_takes_no_image(bench):
    campaign_id = await bench.world.campaign(bench.client_id)
    started = await bench.start(campaign_id=campaign_id)
    await bench.put(started, PNG)
    async with bench.world.sessions() as s:
        from app.db.repositories.models import Campaign

        (await s.get(Campaign, campaign_id)).status = "published"
        await s.commit()
    direct = await bench.world.http.post(
        f"/api/v1/campaigns/{campaign_id}/image-uploads/confirm", json={"upload_token": started["upload_token"]},
        headers=await bench.world.session(bench.user_id),
    )
    assert direct.status_code == 409 and direct.json()["detail"]["error"]["code"] == "CAMPAIGN_NOT_EDITABLE"
    assert bench.store.files == {} and await bench.media(campaign_id) == []


async def test_a_full_campaign_keeps_the_upload_until_there_is_a_place(bench, monkeypatch):
    monkeypatch.setattr(image_uploads, "MEDIA_POOL_MAX_ITEMS", 1)
    campaign_id = await bench.world.campaign(bench.client_id)
    first = await bench.start(campaign_id=campaign_id)
    await bench.put(first, PNG)
    item_id = uuid.UUID((await bench.confirm(first, campaign_id=campaign_id)).data["media_id"])
    second = await bench.start(campaign_id=campaign_id)
    kept = await bench.put(second, WEBP)
    refused = await bench.confirm(second, campaign_id=campaign_id)
    assert refused.error["code"] == "MEDIA_POOL_FULL" and "Remove one" in refused.error["message"]
    assert kept in bench.store.files and len(await bench.media(campaign_id)) == 1
    assert len([f for f in bench.store.files if f[0] == "article-images"]) == 1

    async with bench.world.sessions() as s:
        await s.delete(await s.get(MediaItem, item_id))
        await s.commit()
    assert (await bench.confirm(second, campaign_id=campaign_id)).data["media_id"]
    assert kept not in bench.store.files


async def test_a_storage_error_keeps_the_upload_for_another_try(bench, monkeypatch):
    started = await bench.start(client_id=bench.client_id)
    stored = await bench.put(started, PNG)

    async def broken(*_):
        raise httpx.ConnectError("10.0.0.9 refused")

    real = supabase_storage.read_range
    monkeypatch.setattr(supabase_storage, "read_range", broken)
    refused = await bench.confirm(started, client_id=bench.client_id)
    assert refused.result["isError"] and "10.0.0.9" not in json.dumps(refused.payload)
    assert list(bench.store.files) == [stored]
    monkeypatch.setattr(supabase_storage, "read_range", real)
    assert (await bench.confirm(started, client_id=bench.client_id)).data["media_token"]


async def test_uploads_nobody_confirmed_are_swept_when_their_token_is_over(bench):
    started = await bench.start(client_id=bench.client_id)
    await bench.put(started, PNG)
    now = media_staging.utc_now()
    assert await image_uploads.sweep_image_uploads(now + timedelta(hours=3, minutes=50)) == 0
    assert len(bench.store.files) == 1
    assert await image_uploads.sweep_image_uploads(now + timedelta(hours=4, minutes=1)) == 1
    assert bench.store.files == {}


async def test_the_sweep_reaches_the_oldest_file_of_everybody(bench, monkeypatch):
    """However many newer files one person sends, by name before or after."""
    monkeypatch.setattr(media_staging, "SWEEP_PAGES_PER_FOLDER", 2)
    now = media_staging.utc_now()
    people = [f"{n:08d}-0000-4000-8000-000000000000" for n in range(130)]
    old = {(BUCKET, f"unchecked/{person}/zz-old") for person in people}
    new = {(BUCKET, f"unchecked/{people[0]}/{n:04d}") for n in range(450)}
    for stored in old | new:
        bench.store.files[stored] = PNG
        bench.store.stored_at[stored] = now - timedelta(hours=5 if stored in old else 1)
    assert await image_uploads.sweep_image_uploads(now) == len(people)
    assert set(bench.store.files) == new


# ── Whole or cut ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("ext", list(IMAGES))
def test_an_image_is_whole_only_up_to_its_own_end(ext):
    data = IMAGES[ext]
    assert is_whole_image(ext, data)
    assert is_whole_image(ext, data + b"notes a phone adds\xff\xd9IEND" * 50)
    for cut in (1, 2, 5, 300, len(data) - 12):
        assert not is_whole_image(ext, data[:-cut]), cut


def test_the_end_mark_of_a_thumbnail_is_not_the_end_of_the_photo():
    inside = JPG.index(PREVIEW) + len(PREVIEW)
    assert JPG[inside - 2:inside] == b"\xff\xd9"
    assert not is_whole_image(".jpg", JPG[:inside]) and not is_whole_image(".jpg", JPG[:inside + 100])
    # The name of the end chunk inside a picture is not the end either.
    middle = PNG.replace(b"p" * 100, b"p" * 40 + b"\0\0\0\0IENDcrc!" + b"p" * 48, 1)
    assert is_whole_image(".png", middle) and not is_whole_image(".png", middle[:200])


# ── The hourly job ───────────────────────────────────────────────────────────

_SWEEPS = ("sweep_expired_video_uploads", "sweep_orphan_video_objects", "sweep_clip_exports", "sweep_media_staging")


@pytest.mark.parametrize("broken", [None, "the database", "sweep_image_uploads", *_SWEEPS])
async def test_the_hourly_job_sweeps_image_uploads_whatever_else_fails(monkeypatch, broken):
    from app.workers import cleanup

    ran = []

    def sweep(name, result):
        async def run(*_):
            ran.append(name)
            if broken == name:
                raise RuntimeError("down")
            return result

        monkeypatch.setattr(cleanup, name, run)

    @asynccontextmanager
    async def session():
        if broken == "the database":
            raise ConnectionError("down")
        yield AsyncMock()

    for name in ("sweep_image_uploads", *_SWEEPS):
        sweep(name, (0, 0) if name == "sweep_clip_exports" else 0)
    monkeypatch.setattr(cleanup, "async_session_factory", session)
    if broken == "the database":
        with pytest.raises(ConnectionError):
            await cleanup.video_upload_cleanup()
        assert ran == ["sweep_image_uploads"]
        return
    await cleanup.video_upload_cleanup()
    skipped = {"sweep_orphan_video_objects"} if broken == "sweep_expired_video_uploads" else set()
    assert set(ran) == {"sweep_image_uploads", *_SWEEPS} - skipped
