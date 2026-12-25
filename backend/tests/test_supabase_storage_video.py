"""Story 29.2: signed upload token and bounded range reads against Storage (mocked transport)."""

import io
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


# ── Sending a file from disk (Story 35-3) ────────────────────────────────────


@pytest.mark.asyncio
async def test_a_file_is_sent_in_pieces_with_its_exact_size():
    data = bytes(range(256)) * 10_000  # more than two pieces
    seen = {}

    def handler(request):
        seen.update(headers=request.headers, url=str(request.url), method=request.method, body=request.content)
        return httpx.Response(200, json={})

    class Watched(io.BytesIO):
        asked = []

        def read(self, size=-1):
            self.asked.append(size)
            return super().read(size)

    file = Watched(data)
    file.seek(100)  # wherever it stands, it is sent from its start
    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        await supabase_storage.upload_from_file("campaign-videos", "c/i.mp4", file, len(data), "video/mp4")
    assert (seen["method"], seen["url"]) == ("POST", "https://proj.supabase.co/storage/v1/object/campaign-videos/c/i.mp4")
    assert seen["headers"]["content-length"] == str(len(data)) and "transfer-encoding" not in seen["headers"]
    assert seen["headers"]["content-type"] == "video/mp4" and "x-upsert" not in seen["headers"]
    assert seen["body"] == data and len(file.asked) == 10 and all(0 < size <= 256 * 1024 for size in file.asked)


@pytest.mark.asyncio
async def test_a_file_storage_refuses_raises():
    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(lambda _r: httpx.Response(413))):
        with pytest.raises(httpx.HTTPStatusError):
            await supabase_storage.upload_from_file("campaign-videos", "c/i.mp4", io.BytesIO(b"abc"), 3, "video/mp4")


class _Parts:
    """The resumable endpoint. ``trouble`` maps the number of a PATCH to what goes wrong with it."""

    def __init__(self, **trouble):
        self.trouble, self.kept, self.asked, self.creates = trouble, b"", [], [201]
        self.ended = False

    def __call__(self, request):
        assert request.headers["authorization"] == "Bearer service-key" and request.url.host == "proj.supabase.co"
        self.asked.append(request.method)
        if request.method == "POST":
            self.about = request.headers["upload-metadata"]
            self.length = int(request.headers["upload-length"])
            status = self.creates.pop(0)
            return httpx.Response(status, headers={"location": "https://other.example/storage/v1/upload/resumable/u1"})
        assert request.url.path == "/storage/v1/upload/resumable/u1"
        if request.method == "HEAD":
            if self.ended:
                return httpx.Response(404)
            return httpx.Response(200, headers={"upload-offset": str(len(self.kept))})
        if request.method == "DELETE":
            return httpx.Response(204)
        what = self.trouble.get(f"part{self.asked.count('PATCH')}")
        assert int(request.headers["upload-offset"]) == len(self.kept)
        assert int(request.headers["content-length"]) == len(request.content) <= supabase_storage.TUS_CHUNK_SIZE
        if isinstance(what, int):
            return httpx.Response(what)
        if what == "half":
            self.kept += request.content[: len(request.content) // 2]
            raise httpx.ReadError("broken")
        self.kept += request.content
        if what == "no answer":
            self.ended = len(self.kept) == self.length
            raise httpx.ReadTimeout("no answer")
        return httpx.Response(204, headers={"upload-offset": str(len(self.kept))})


async def _send_in_parts(parts, size=15_000_000):
    data = bytes(range(251)) * (size // 251 + 1)
    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(parts)), \
         patch.object(supabase_storage, "_PART_PAUSES", (0.0, 0.0, 0.0)):
        await supabase_storage.upload_from_file("campaign-videos", "c/i.mp4", io.BytesIO(data), size, "video/mp4")
    return data[:size]


@pytest.mark.asyncio
@pytest.mark.parametrize("trouble", [
    {}, {"part2": "half"}, {"part2": 500}, {"part1": 409, "part2": "no answer"}, {"part3": "no answer"},
    {"part1": "half", "part2": "half", "part3": "half", "part4": "half"},
], ids=["none", "broken", "500", "conflict", "last answer lost", "again and again"])
async def test_a_large_file_goes_in_parts_and_a_broken_one_is_sent_again(trouble):
    parts = _Parts(**trouble)
    assert await _send_in_parts(parts) == parts.kept
    assert ("HEAD" in parts.asked) == bool(trouble) and "DELETE" not in parts.asked
    names = [pair.split(" ")[0] for pair in parts.about.split(",")]
    assert names == ["bucketName", "objectName", "contentType", "cacheControl"] and "dmlkZW8vbXA0" in parts.about


@pytest.mark.asyncio
@pytest.mark.parametrize("creates, trouble, asked", [
    ([413], {}, ["POST"]),
    ([415], {}, ["POST"]),
    ([201], {"part1": 413}, ["POST", "PATCH", "DELETE"]),
    ([201], {f"part{n}": 503 for n in range(1, 9)}, ["POST", "PATCH", *["HEAD", "PATCH"] * 3, "DELETE"]),
], ids=["too large", "type", "refused part", "never better"])
async def test_a_large_file_storage_does_not_take(creates, trouble, asked):
    parts = _Parts(**trouble)
    parts.creates = creates
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await _send_in_parts(parts)
    assert parts.asked == asked
    lasting = supabase_storage.lasting_refusal(refused.value)
    assert lasting == (refused.value.response.status_code if refused.value.response.status_code != 503 else None)


@pytest.mark.asyncio
async def test_the_start_of_a_large_upload_is_tried_again():
    parts = _Parts()
    parts.creates = [503, 429, 201]
    assert await _send_in_parts(parts) == parts.kept and parts.asked[:4] == ["POST", "POST", "POST", "PATCH"]


@pytest.mark.asyncio
@pytest.mark.parametrize("answer, gone", [
    (httpx.Response(200, json={}), True),
    (httpx.Response(404), True),
    (httpx.Response(400, json={"statusCode": "404", "error": "not_found", "message": "Object not found"}), True),
    (httpx.Response(400, json={"statusCode": "403"}), False),
    (httpx.Response(400, text="no json"), False),
    (httpx.Response(500), False),
    (None, False),
])
async def test_an_object_is_gone_only_when_storage_says_so(answer, gone):
    def handler(_request):
        if answer is None:
            raise httpx.ConnectError("away")
        return answer

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        assert await supabase_storage.remove_object("campaign-videos", "c/i.mp4") is gone


@pytest.mark.asyncio
async def test_a_folder_can_be_listed_from_its_oldest_file():
    seen = []

    def handler(request):
        import json

        seen.append(json.loads(request.content)["sortBy"])
        return httpx.Response(200, json=[])

    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(handler)):
        await supabase_storage.list_objects_page("b", "p")
        await supabase_storage.list_objects_page("b", "p", oldest_first=True)
    assert seen == [{"column": "name", "order": "asc"}, {"column": "created_at", "order": "asc"}]


@pytest.mark.asyncio
async def test_the_first_sweep_before_the_bucket_exists_is_quiet(caplog):
    from app.services.image_uploads import sweep_image_uploads

    missing = {"statusCode": "404", "error": "Bucket not found", "message": "Bucket not found"}
    with patch.object(supabase_storage.httpx, "AsyncClient", _client_factory(lambda _r: httpx.Response(400, json=missing))):
        assert await sweep_image_uploads() == 0
    assert not [r for r in caplog.records if r.name.startswith("app.")]
