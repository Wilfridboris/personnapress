"""Story 29.2: signed upload token and bounded range reads against Storage (mocked transport)."""

from unittest.mock import patch

import httpx
import pytest

from app.integrations import supabase_storage

_RealClient = httpx.AsyncClient


def _client_factory(handler):
    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return _RealClient(*args, **kwargs)

    return factory


@pytest.fixture(autouse=True)
def _configured():
    with patch.object(supabase_storage.settings, "SUPABASE_URL", "https://proj.supabase.co"), patch.object(
        supabase_storage.settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key"
    ):
        yield


@pytest.mark.asyncio
async def test_signed_upload_token_is_read_from_the_returned_url():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["method"] = request.method
        return httpx.Response(200, json={"url": "/object/upload/sign/campaign-videos/c/i.mp4?token=abc.def"})

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        token = await supabase_storage.create_signed_upload("campaign-videos", "c/i.mp4")
    assert token == "abc.def"
    assert seen["method"] == "POST"
    assert seen["url"] == "https://proj.supabase.co/storage/v1/object/upload/sign/campaign-videos/c/i.mp4"


@pytest.mark.asyncio
async def test_range_read_sends_range_and_reads_total_size():
    body = bytes(range(256)) * 10

    def handler(request):
        assert request.headers["range"] == "bytes=100-149"
        return httpx.Response(
            206, content=body[100:150], headers={"content-range": f"bytes 100-149/{len(body)}", "etag": '"e1"'}
        )

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        got = await supabase_storage.read_range("campaign-videos", "c/i.mp4", 100, 50)
    assert got.data == body[100:150]
    assert got.total_size == len(body)
    assert got.etag == "e1"


@pytest.mark.asyncio
async def test_range_read_stops_at_length_when_range_is_ignored_at_offset_zero():
    body = b"x" * 100_000

    def handler(request):
        return httpx.Response(200, content=body, headers={"content-length": str(len(body))})

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        got = await supabase_storage.read_range("campaign-videos", "c/i.mp4", 0, 1000)
    assert len(got.data) == 1000
    assert got.total_size == len(body)


@pytest.mark.asyncio
async def test_range_read_refuses_an_ignored_range_past_offset_zero():
    def handler(request):
        return httpx.Response(200, content=b"x" * 10, headers={"content-length": "10"})

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        with pytest.raises(httpx.HTTPStatusError):
            await supabase_storage.read_range("campaign-videos", "c/i.mp4", 5, 2)


@pytest.mark.parametrize(
    "status,body",
    [(400, '{"statusCode":"404","error":"not_found","message":"Object not found"}'), (404, ""), (416, "")],
)
@pytest.mark.asyncio
async def test_range_read_reports_a_missing_object(status, body):
    with patch.object(
        supabase_storage.httpx, "AsyncClient", _client_factory(lambda r: httpx.Response(status, text=body))
    ):
        with pytest.raises(supabase_storage.StorageObjectMissing):
            await supabase_storage.read_range("campaign-videos", "c/i.mp4", 0, 10)


@pytest.mark.asyncio
async def test_range_read_other_400_is_not_a_missing_object():
    def handler(request):
        return httpx.Response(400, text='{"error":"InvalidJWT","message":"jwt malformed"}')

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        with pytest.raises(httpx.HTTPStatusError):
            await supabase_storage.read_range("campaign-videos", "c/i.mp4", 0, 10)


@pytest.mark.asyncio
async def test_range_read_refuses_a_range_that_starts_elsewhere():
    def handler(request):
        return httpx.Response(206, content=b"abcd", headers={"content-range": "bytes 0-3/100"})

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        with pytest.raises(httpx.HTTPStatusError):
            await supabase_storage.read_range("campaign-videos", "c/i.mp4", 50, 4)


@pytest.mark.asyncio
async def test_bucket_setup_network_error_is_only_logged():
    def handler(request):
        raise httpx.ConnectError("down")

    supabase_storage._bucket_settings_applied.clear()
    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        await supabase_storage.ensure_public_bucket(
            "campaign-videos", file_size_limit=1, allowed_mime_types=["video/mp4"]
        )
    assert "campaign-videos" not in supabase_storage._bucket_settings_applied


@pytest.mark.asyncio
async def test_public_bucket_is_updated_when_it_exists():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == "POST":
            return httpx.Response(409, json={"error": "Duplicate"})
        return httpx.Response(200, json={"message": "ok"})

    supabase_storage._bucket_settings_applied.clear()
    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        await supabase_storage.ensure_public_bucket(
            "campaign-videos", file_size_limit=1000, allowed_mime_types=["video/mp4"]
        )
        await supabase_storage.ensure_public_bucket(
            "campaign-videos", file_size_limit=1000, allowed_mime_types=["video/mp4"]
        )
    assert calls == [("POST", "/storage/v1/bucket"), ("PUT", "/storage/v1/bucket/campaign-videos")]
    supabase_storage._bucket_settings_applied.clear()


# ── copy_object (Story 31.9, for 31.10) ──────────────────────────────────────


@pytest.mark.asyncio
async def test_copy_object_posts_the_storage_js_body():
    import json as _json

    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["method"] = request.method
        seen["body"] = _json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"Key": "campaign-videos/camp/item.mp4"})

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        key = await supabase_storage.copy_object(
            "campaign-videos", "clip-exports/c/r/x-export-1.mp4", "campaign-videos", "camp/item.mp4"
        )
    assert key == "campaign-videos/camp/item.mp4"
    assert seen["method"] == "POST"
    assert seen["url"] == "https://proj.supabase.co/storage/v1/object/copy"
    assert seen["body"] == {
        "bucketId": "campaign-videos",
        "sourceKey": "clip-exports/c/r/x-export-1.mp4",
        "destinationKey": "camp/item.mp4",
        "destinationBucket": "campaign-videos",
    }
    assert seen["auth"] == "Bearer service-key"


@pytest.mark.asyncio
async def test_copy_object_without_key_in_reply_returns_the_destination():
    with patch.object(
        supabase_storage.httpx, "AsyncClient", _client_factory(lambda r: httpx.Response(200, json={}))
    ):
        assert await supabase_storage.copy_object("a", "x.mp4", "b", "y.mp4") == "b/y.mp4"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, json={"error": "not_found"}),
        httpx.Response(400, json={"statusCode": "404", "error": "not_found", "message": "Object not found"}),
    ],
)
async def test_copy_object_missing_source_raises_missing(response):
    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(lambda r: response)):
        with pytest.raises(supabase_storage.StorageObjectMissing):
            await supabase_storage.copy_object("a", "x.mp4", "b", "y.mp4")


@pytest.mark.asyncio
async def test_copy_object_other_failures_raise_http_error():
    with patch.object(
        supabase_storage.httpx, "AsyncClient", _client_factory(lambda r: httpx.Response(500, text="boom"))
    ):
        with pytest.raises(httpx.HTTPStatusError):
            await supabase_storage.copy_object("a", "x.mp4", "b", "y.mp4")


@pytest.mark.asyncio
async def test_copy_object_requires_configuration():
    with patch.object(supabase_storage.settings, "SUPABASE_URL", ""):
        with pytest.raises(supabase_storage.StorageNotConfigured):
            await supabase_storage.copy_object("a", "x.mp4", "b", "y.mp4")


@pytest.mark.asyncio
async def test_copy_object_missing_bucket_is_not_a_missing_source():
    response = httpx.Response(400, json={"statusCode": "404", "error": "Bucket not found", "message": "Bucket not found"})
    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(lambda r: response)):
        with pytest.raises(httpx.HTTPStatusError):
            await supabase_storage.copy_object("a", "x.mp4", "nope", "y.mp4")


@pytest.mark.asyncio
async def test_list_files_passes_search():
    import json as _json

    seen = {}

    def handler(request):
        seen["body"] = _json.loads(request.content)
        return httpx.Response(200, json=[])

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        await supabase_storage.list_files("b", "p", search="c1-export-")
    assert seen["body"] == {"prefix": "p", "limit": 100, "offset": 0, "search": "c1-export-"}
