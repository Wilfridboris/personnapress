"""SUPABASE_PUBLIC_URL (public links only) and public buckets for public links."""
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

from app.core import html_sanitize, safe_fetch
from app.core.config import Settings, settings
from app.integrations import supabase_storage as storage

API = "http://localhost:54321"
MEDIA = "https://media.example.com"
PATH = "/storage/v1/object/public/generated-images/c/a.png"


@pytest.fixture(autouse=True)
def _storage(monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_URL", API)
    monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key")
    monkeypatch.setattr(settings, "SUPABASE_PUBLIC_URL", "")
    monkeypatch.setattr(settings, "MEDIA_FETCH_EXTRA_HOSTS", "")
    monkeypatch.setattr(storage, "_buckets_known_public", set())


# ── Links ────────────────────────────────────────────────────────────────────


def test_public_links_use_the_storage_address_by_default():
    assert storage.public_object_url("generated-images", "c/a.png") == API + PATH
    assert safe_fetch.allowed_media_hosts() == {"localhost"}


def test_public_links_use_the_public_address_and_api_calls_do_not(monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_PUBLIC_URL", MEDIA)
    assert storage.public_object_url("generated-images", "c/a.png") == MEDIA + PATH
    assert storage.resumable_upload_endpoint().startswith(API)
    assert storage._storage_url("/bucket").startswith(API)


def test_only_own_links_are_accepted(monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_PUBLIC_URL", MEDIA)
    assert html_sanitize.is_allowed_image_src(MEDIA + PATH)
    assert html_sanitize.is_allowed_image_src(API + PATH)  # stored before the setting
    assert safe_fetch.is_allowed_media_url(MEDIA + PATH)
    for other in (
        "https://media.example.com.evil.test" + PATH,
        "http://media.example.com" + PATH,
        "https://media.example.com:8443" + PATH,
        MEDIA + "/storage/v1/object/public/recording-audio/a.ogg",
        MEDIA + "/storage/v1/object/public/generated-images/../recording-audio/a.ogg",
    ):
        assert not html_sanitize.is_allowed_image_src(other), other
    assert not safe_fetch.is_allowed_media_url("https://media.example.com.evil.test" + PATH)
    assert not safe_fetch.is_allowed_media_url("https://user@media.example.com" + PATH)


@pytest.mark.parametrize("value,stored", [
    ("", ""), ("   ", ""), (MEDIA, MEDIA), (MEDIA + "/", MEDIA), ("http://localhost:54321", "http://localhost:54321"),
    ("https://m.example.com", "https://m.example.com"),
])
def test_setting_accepts_an_origin(value, stored):
    assert Settings(_env_file=None, SUPABASE_PUBLIC_URL=value).SUPABASE_PUBLIC_URL == stored


@pytest.mark.parametrize("value", [
    "media.example.com", "ftp://media.example.com", "https://", "https://media.example.com/storage",
    "https://media.example.com?x=1", "https://user:pw@media.example.com", "https://media.example.com:bad",
    "https://media.example.com:8443", "http://media.example.com", "https://m.example.com#", "https://m.example.com?",
    "https://m .example.com", "https://m.exa\tmple.com", "https://media.example.com//", "https://-bad.example.com",
])
def test_setting_refuses_anything_else(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, SUPABASE_PUBLIC_URL=value)


# ── Buckets ──────────────────────────────────────────────────────────────────


class FakeStorage:
    """A Storage API with one bucket: "missing", "private", or "public"."""

    def __init__(self, state, *, refuse_put=False, broken_get=False):
        self.state, self.refuse_put, self.broken_get = state, refuse_put, broken_get
        self.calls = []

    def __call__(self, request):
        path = request.url.path.removeprefix("/storage/v1")
        self.calls.append((request.method, path, request.content if path.startswith("/bucket") else b""))
        if request.method == "GET":
            if self.broken_get:
                raise httpx.ConnectError("down")
            if self.state == "missing":
                return httpx.Response(400, json={"message": "Bucket not found"})
            return httpx.Response(200, json={"public": self.state == "public"})
        if request.method == "PUT":
            if self.refuse_put:
                return httpx.Response(403, json={})
            self.state = "public"
            return httpx.Response(200, json={})
        if path == "/bucket":
            self.state = "public" if b"true" in request.content else "private"
            return httpx.Response(200, json={})
        if self.state == "missing":
            return httpx.Response(400, json={"message": "Bucket not found"})
        return httpx.Response(200, json={})

    def client(self, **_kwargs):
        return _REAL_CLIENT(transport=httpx.MockTransport(self))

    def methods(self):
        return [(m, p) for m, p, _ in self.calls]


_REAL_CLIENT = httpx.AsyncClient


async def _upload(fake, times=1):
    with patch.object(storage.httpx, "AsyncClient", fake.client):
        for _ in range(times):
            url = await storage.upload_image_bytes(b"png", "generated-images/c/a.png")
    return url


async def test_generated_images_bucket_is_created_public():
    fake = FakeStorage("missing")
    assert await _upload(fake) == API + PATH
    assert fake.state == "public"


async def test_a_private_image_bucket_is_made_public_and_keeps_its_other_settings():
    fake = FakeStorage("private")
    await _upload(fake, times=2)
    puts = [body for m, _, body in fake.calls if m == "PUT"]
    assert [b.replace(b" ", b"") for b in puts] == [b'{"public":true}']
    assert fake.state == "public"
    assert [m for m, _ in fake.methods()].count("GET") == 1  # checked once per process


async def test_a_public_bucket_is_left_alone():
    fake = FakeStorage("public")
    await _upload(fake)
    assert "PUT" not in [m for m, _ in fake.methods()]


@pytest.mark.parametrize("fake", [FakeStorage("private", refuse_put=True), FakeStorage("public", broken_get=True)])
async def test_a_failed_check_never_stops_the_upload(fake):
    assert await _upload(fake) == API + PATH
    assert "generated-images" not in storage._buckets_known_public


async def test_images_from_a_url_also_go_to_a_public_bucket():
    fake = FakeStorage("private")

    def handler(request):
        if request.url.host == "replicate.delivery":
            return httpx.Response(200, content=b"png")
        return fake(request)

    with patch.object(storage.httpx, "AsyncClient", lambda **_k: _REAL_CLIENT(transport=httpx.MockTransport(handler))):
        url = await storage.upload_image_from_url("https://replicate.delivery/x.png", "generated-images/c/a.png")
    assert url == API + PATH and fake.state == "public"


@pytest.mark.parametrize("bucket", ["article-images", "campaign-documents"])
async def test_other_public_buckets_are_made_public_too(bucket):
    fake = FakeStorage("private")
    with patch.object(storage.httpx, "AsyncClient", fake.client):
        await storage.upload_file(bucket, "c/a.png", b"x", public=True)
    assert fake.state == "public" and ("PUT", f"/bucket/{bucket}") in fake.methods()


async def test_the_server_can_fetch_its_own_public_link(monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_PUBLIC_URL", MEDIA)
    assert safe_fetch.is_storage_media_url(MEDIA + PATH)
    assert safe_fetch._check_url(MEDIA + PATH) == "media.example.com"


async def test_a_private_upload_never_changes_the_bucket():
    fake = FakeStorage("private")
    with patch.object(storage.httpx, "AsyncClient", fake.client):
        await storage.upload_file("brand-files", "a.txt", b"x")
    assert fake.methods() == [("POST", "/object/brand-files/a.txt")]
    assert fake.state == "private"
