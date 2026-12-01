"""Safe media fetch (Epic 28 retro FN-1): every refusal class plus the happy path."""

from unittest.mock import patch

import httpx
import pytest

from app.core import safe_fetch
from app.core.config import settings

STORAGE = "https://proj.supabase.co"
GOOD_URL = f"{STORAGE}/storage/v1/object/public/generated-images/c/featured.png"


@pytest.fixture(autouse=True)
def _storage_settings(monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_URL", STORAGE)
    monkeypatch.setattr(settings, "SUPABASE_PUBLIC_URL", "")
    monkeypatch.setattr(settings, "MEDIA_FETCH_EXTRA_HOSTS", "legacy.example-cdn.com")


def _client_with(handler, seen=None):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        if seen is not None:
            seen.update(kwargs)
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    return factory


async def _fetch(url, handler, addresses=("104.18.1.1",), max_bytes=1000, seen=None):
    async def resolve(host):
        return list(addresses)

    with (
        patch.object(safe_fetch, "_resolve", resolve),
        patch.object(safe_fetch.httpx, "AsyncClient", _client_with(handler, seen)),
    ):
        return await safe_fetch.fetch_media(url, max_bytes=max_bytes)


def _ok(request):
    return httpx.Response(200, content=b"png-bytes", headers={"content-type": "image/png"})


async def test_fetches_allowed_url_without_following_redirects():
    seen: dict = {}
    fetched = await _fetch(GOOD_URL, _ok, seen=seen)
    assert fetched.data == b"png-bytes"
    assert fetched.content_type == "image/png"
    assert seen["follow_redirects"] is False


async def test_extra_host_is_allowed():
    fetched = await _fetch("https://legacy.example-cdn.com/a.png", _ok)
    assert fetched.data == b"png-bytes"


@pytest.mark.parametrize(
    "url",
    [
        "http://proj.supabase.co/storage/v1/object/public/generated-images/a.png",
        "https://evil.example.com/a.png",
        "https://user:pw@proj.supabase.co/a.png",
        "https://proj.supabase.co:8443/a.png",
        "ftp://proj.supabase.co/a.png",
        "https://[invalid/a.png",
        "https://169.254.169.254/latest/meta-data/",
    ],
    ids=["http", "other-host", "credentials", "port", "ftp", "malformed", "metadata-ip"],
)
async def test_refuses_scheme_host_port_and_credentials(url):
    with pytest.raises(safe_fetch.MediaFetchError) as exc:
        await _fetch(url, _ok)
    assert exc.value.kind == safe_fetch.NOT_ALLOWED


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.5",
        "172.16.3.4",
        "192.168.1.1",
        "127.0.0.1",
        "169.254.169.254",
        "224.0.0.1",
        "240.0.0.1",
        "0.0.0.0",
        "100.64.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::",
    ],
)
async def test_refuses_non_public_resolved_addresses(address):
    with pytest.raises(safe_fetch.MediaFetchError) as exc:
        await _fetch(GOOD_URL, _ok, addresses=("104.18.1.1", address))
    assert exc.value.kind == safe_fetch.BLOCKED_ADDRESS


async def test_refuses_redirect():
    def redirect(request):
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    with pytest.raises(safe_fetch.MediaFetchError) as exc:
        await _fetch(GOOD_URL, redirect)
    assert exc.value.kind == safe_fetch.FAILED


async def test_refuses_error_status():
    with pytest.raises(safe_fetch.MediaFetchError) as exc:
        await _fetch(GOOD_URL, lambda r: httpx.Response(404))
    assert exc.value.kind == safe_fetch.FAILED


async def test_refuses_oversize_declared_length():
    def big(request):
        return httpx.Response(200, content=b"x" * 10, headers={"content-length": "5000"})

    with pytest.raises(safe_fetch.MediaFetchError) as exc:
        await _fetch(GOOD_URL, big, max_bytes=1000)
    assert exc.value.kind == safe_fetch.TOO_LARGE


async def test_cap_is_enforced_during_the_read():
    chunks_sent = []

    async def body():
        for _ in range(100):
            chunks_sent.append(1)
            yield b"x" * 100

    def streamed(request):
        return httpx.Response(200, content=body())

    with pytest.raises(safe_fetch.MediaFetchError) as exc:
        await _fetch(GOOD_URL, streamed, max_bytes=250)
    assert exc.value.kind == safe_fetch.TOO_LARGE
    assert len(chunks_sent) < 100


async def test_network_error_is_failed():
    def boom(request):
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(safe_fetch.MediaFetchError) as exc:
        await _fetch(GOOD_URL, boom)
    assert exc.value.kind == safe_fetch.FAILED


async def test_dns_failure_is_failed():
    async def resolve(host):
        raise OSError("no such host")

    with patch.object(safe_fetch, "_resolve", resolve):
        with pytest.raises(safe_fetch.MediaFetchError) as exc:
            await safe_fetch.fetch_media(GOOD_URL, max_bytes=10)
    assert exc.value.kind == safe_fetch.FAILED


def test_no_storage_configured_allows_nothing(monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_URL", "")
    monkeypatch.setattr(settings, "MEDIA_FETCH_EXTRA_HOSTS", "")
    assert safe_fetch.allowed_media_hosts() == frozenset()
    assert not safe_fetch.is_allowed_media_url(GOOD_URL)


@pytest.mark.parametrize(
    "url,allowed",
    [
        (GOOD_URL, True),
        (f"{STORAGE}/storage/v1/object/public/article-images/c/a.png", True),
        (f"{STORAGE}/storage/v1/object/public/campaign-documents/c/a.pdf", False),
        (f"{STORAGE}/storage/v1/object/public/article-images/../secret/a.png", False),
        ("https://legacy.example-cdn.com/a.png", True),
        ("http://legacy.example-cdn.com/a.png", False),
        ("https://replicate.delivery/abc/out.png", False),
        ("http://169.254.169.254/latest/meta-data/", False),
    ],
)
def test_storage_media_url_rule(url, allowed):
    assert safe_fetch.is_storage_media_url(url) is allowed
