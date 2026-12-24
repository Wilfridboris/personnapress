"""Unit tests for routers/files.py."""
import json
import re
import uuid
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import quote, unquote

import httpx
import pytest
from fastapi import FastAPI, HTTPException


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_client(user_id: uuid.UUID | None = None):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.user_id = user_id or uuid.uuid4()
    c.name = "Acme"
    c.website_url = "https://acme.com"
    return c


def _make_upload_file(filename: str, content: bytes) -> MagicMock:
    uf = AsyncMock()
    uf.filename = filename
    uf.read = AsyncMock(return_value=content)
    return uf


# ── upload_files ──────────────────────────────────────────────────────────────

@patch("app.routers.files.supabase_storage.upload_file", new_callable=AsyncMock)
@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_valid_txt_file(mock_get_client, mock_list, mock_upload):
    from app.routers.files import upload_files

    client_id = uuid.uuid4()
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    mock_get_client.return_value = client
    mock_list.return_value = []  # no existing files
    mock_upload.return_value = None

    uf = _make_upload_file("post.txt", b"Hello there!")
    result = await upload_files(
        client_id=client_id,
        files=[uf],
        current_user={"user_id": str(user_id)},
        db=AsyncMock(),
    )

    assert len(result.uploaded) == 1
    assert result.uploaded[0].filename == "post.txt"
    assert len(result.errors) == 0
    mock_upload.assert_called_once()


@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_rejects_invalid_extension(mock_get_client):
    from app.routers.files import upload_files

    mock_get_client.return_value = _make_client()
    uf = _make_upload_file("image.png", b"data")

    with patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock, return_value=[]):
        result = await upload_files(
            client_id=uuid.uuid4(),
            files=[uf],
            current_user={"user_id": str(uuid.uuid4())},
            db=AsyncMock(),
        )

    assert len(result.uploaded) == 0
    assert len(result.errors) == 1
    assert "supported" in result.errors[0].error.lower()


@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_rejects_oversized_file(mock_get_client):
    from app.routers.files import upload_files, MAX_FILE_SIZE

    mock_get_client.return_value = _make_client()
    big_content = b"x" * (MAX_FILE_SIZE + 1)
    uf = _make_upload_file("big.txt", big_content)

    with patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock, return_value=[]):
        result = await upload_files(
            client_id=uuid.uuid4(),
            files=[uf],
            current_user={"user_id": str(uuid.uuid4())},
            db=AsyncMock(),
        )

    assert len(result.uploaded) == 0
    assert len(result.errors) == 1
    assert "5 MB" in result.errors[0].error


@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_rejects_when_limit_reached(mock_get_client):
    from app.routers.files import upload_files, FILE_LIMIT

    mock_get_client.return_value = _make_client()
    uf = _make_upload_file("new.txt", b"content")

    # Simulate existing files at limit
    existing = [{"name": f"file{i}.txt", "metadata": {"size": 100}} for i in range(FILE_LIMIT)]

    with patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock, return_value=existing):
        result = await upload_files(
            client_id=uuid.uuid4(),
            files=[uf],
            current_user={"user_id": str(uuid.uuid4())},
            db=AsyncMock(),
        )

    assert len(result.uploaded) == 0
    assert len(result.errors) == 1
    assert "10-file limit" in result.errors[0].error


# ── list_client_files ─────────────────────────────────────────────────────────

@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_list_files_returns_file_items(mock_get_client, mock_list):
    from app.routers.files import list_client_files

    mock_get_client.return_value = _make_client()
    mock_list.return_value = [
        {"name": "post.txt", "metadata": {"size": 1024}},
        {"name": "readme.md", "metadata": {"size": 512}},
    ]

    result = await list_client_files(
        client_id=uuid.uuid4(),
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    assert result.count == 2
    assert result.limit == 10
    filenames = {f.filename for f in result.files}
    assert "post.txt" in filenames
    assert "readme.md" in filenames


@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_list_files_handles_storage_error(mock_get_client, mock_list):
    from app.routers.files import list_client_files

    mock_get_client.return_value = _make_client()
    mock_list.side_effect = Exception("Storage unavailable")

    result = await list_client_files(
        client_id=uuid.uuid4(),
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    # Should gracefully return empty list instead of crashing
    assert result.count == 0
    assert result.files == []


# ── delete_client_file ────────────────────────────────────────────────────────

@patch("app.routers.files.supabase_storage.delete_file", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_delete_file_returns_204(mock_get_client, mock_delete):
    from app.routers.files import delete_client_file

    mock_get_client.return_value = _make_client()
    mock_delete.return_value = None

    response = await delete_client_file(
        client_id=uuid.uuid4(),
        filename="post.txt",
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    assert response.status_code == 204
    mock_delete.assert_called_once()


@patch("app.routers.files.supabase_storage.delete_file", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_delete_file_storage_error_returns_500(mock_get_client, mock_delete):
    from app.routers.files import delete_client_file

    mock_get_client.return_value = _make_client()
    mock_delete.side_effect = Exception("Storage error")

    with pytest.raises(HTTPException) as exc_info:
        await delete_client_file(
            client_id=uuid.uuid4(),
            filename="post.txt",
            current_user={"user_id": str(uuid.uuid4())},
            db=AsyncMock(),
        )

    assert exc_info.value.status_code == 500


# ── _get_owned_client ─────────────────────────────────────────────────────────

async def test_get_owned_client_raises_401_on_bad_session():
    from app.routers.files import _get_owned_client

    with pytest.raises(HTTPException) as exc_info:
        await _get_owned_client(uuid.uuid4(), {}, AsyncMock())

    assert exc_info.value.status_code == 401


async def test_get_owned_client_raises_404_when_not_found():
    from app.routers.files import _get_owned_client

    db = AsyncMock()
    result_mock = MagicMock()
    result_mock.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=result_mock)

    user_id = uuid.uuid4()
    with pytest.raises(HTTPException) as exc_info:
        await _get_owned_client(uuid.uuid4(), {"user_id": str(user_id)}, db)

    assert exc_info.value.status_code == 404


async def test_get_owned_client_raises_403_wrong_owner():
    from app.routers.files import _get_owned_client

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)

    db = AsyncMock()
    result_mock = MagicMock()
    result_mock.scalar_one_or_none.return_value = client
    db.execute = AsyncMock(return_value=result_mock)

    with pytest.raises(HTTPException) as exc_info:
        await _get_owned_client(client.id, {"user_id": str(requester_id)}, db)

    assert exc_info.value.status_code == 403


# ── upload_files: valid .md and .docx extensions ─────────────────────────────

@patch("app.routers.files.supabase_storage.upload_file", new_callable=AsyncMock)
@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_valid_md_file(mock_get_client, mock_list, mock_upload):
    from app.routers.files import upload_files

    mock_get_client.return_value = _make_client()
    mock_list.return_value = []
    mock_upload.return_value = None

    uf = _make_upload_file("notes.md", b"# My Notes\n\nSome text.")
    result = await upload_files(
        client_id=uuid.uuid4(),
        files=[uf],
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    assert len(result.uploaded) == 1
    assert result.uploaded[0].filename == "notes.md"
    assert len(result.errors) == 0


@patch("app.routers.files.supabase_storage.upload_file", new_callable=AsyncMock)
@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_valid_docx_file(mock_get_client, mock_list, mock_upload):
    from app.routers.files import upload_files

    mock_get_client.return_value = _make_client()
    mock_list.return_value = []
    mock_upload.return_value = None

    uf = _make_upload_file("brand.docx", b"PK\x03\x04fake-docx-bytes")
    result = await upload_files(
        client_id=uuid.uuid4(),
        files=[uf],
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    assert len(result.uploaded) == 1
    assert result.uploaded[0].filename == "brand.docx"
    assert len(result.errors) == 0


# ── upload_files: partial success (mix valid + invalid in one request) ────────

@patch("app.routers.files.supabase_storage.upload_file", new_callable=AsyncMock)
@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_partial_success_mixed_files(mock_get_client, mock_list, mock_upload):
    from app.routers.files import upload_files

    mock_get_client.return_value = _make_client()
    mock_list.return_value = []
    mock_upload.return_value = None

    valid_file = _make_upload_file("good.txt", b"valid content")
    invalid_file = _make_upload_file("bad.png", b"image data")

    result = await upload_files(
        client_id=uuid.uuid4(),
        files=[valid_file, invalid_file],
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    assert len(result.uploaded) == 1
    assert result.uploaded[0].filename == "good.txt"
    assert len(result.errors) == 1
    assert result.errors[0].filename == "bad.png"


# ── upload_files: storage exception per-file → error returned, continues ──────

@patch("app.routers.files.supabase_storage.upload_file", new_callable=AsyncMock)
@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_storage_exception_returns_error_entry(mock_get_client, mock_list, mock_upload):
    from app.routers.files import upload_files

    mock_get_client.return_value = _make_client()
    mock_list.return_value = []
    mock_upload.side_effect = Exception("Storage unavailable")

    uf = _make_upload_file("post.txt", b"content")
    result = await upload_files(
        client_id=uuid.uuid4(),
        files=[uf],
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    assert len(result.uploaded) == 0
    assert len(result.errors) == 1
    assert "upload failed" in result.errors[0].error.lower()


# ── list_client_files: file entry with None metadata defaults size to 0 ───────

@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_list_files_none_metadata_defaults_size_zero(mock_get_client, mock_list):
    from app.routers.files import list_client_files

    mock_get_client.return_value = _make_client()
    # Supabase may return entries with null metadata
    mock_list.return_value = [
        {"name": "nosize.txt", "metadata": None},
    ]

    result = await list_client_files(
        client_id=uuid.uuid4(),
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    assert result.count == 1
    assert result.files[0].size == 0


# ── upload_files: response includes correct path format ───────────────────────

@patch("app.routers.files.supabase_storage.upload_file", new_callable=AsyncMock)
@patch("app.routers.files.supabase_storage.list_files", new_callable=AsyncMock)
@patch("app.routers.files._get_owned_client", new_callable=AsyncMock)
async def test_upload_response_contains_correct_path(mock_get_client, mock_list, mock_upload):
    from app.routers.files import upload_files

    client_id = uuid.uuid4()
    mock_get_client.return_value = _make_client()
    mock_list.return_value = []
    mock_upload.return_value = None

    uf = _make_upload_file("article.txt", b"text content")
    result = await upload_files(
        client_id=client_id,
        files=[uf],
        current_user={"user_id": str(uuid.uuid4())},
        db=AsyncMock(),
    )

    assert len(result.uploaded) == 1
    # Path must follow convention: {client_id}/{filename}
    assert result.uploaded[0].path == f"{client_id}/article.txt"
    assert result.uploaded[0].size == len(b"text content")


# ── File names and storage keys (Story 35-1), through the ASGI app ─────────────


class FakeStorage:
    """Supabase Storage over HTTP: decodes the path, and answers 400 for a key its own rule refuses."""

    # isValidKey in supabase/storage, src/storage/limits.ts
    VALID_KEY = re.compile(r"[A-Za-z0-9_/!.*'() &$=@;:+,?-]*")

    def __init__(self):
        self.objects = {}

    def __call__(self, request):
        path = unquote(request.url.raw_path.decode("ascii")).removeprefix("/storage/v1/object/")
        assert not request.url.query and not request.url.fragment
        if path == "list/brand-content":
            prefix = "brand-content/" + json.loads(request.content)["prefix"]
            return httpx.Response(200, json=[
                {"name": k.removeprefix(prefix), "id": "1", "metadata": {"size": len(v)}}
                for k, v in self.objects.items() if k.startswith(prefix)
            ])
        if not self.VALID_KEY.fullmatch(path):
            return httpx.Response(400, json={"error": "InvalidKey", "message": f"Invalid key: {path}"})
        if request.method == "POST":
            self.objects[path] = request.content
        elif path not in self.objects:
            return httpx.Response(400, json={"error": "not_found", "message": "Object not found"})
        elif request.method == "GET":
            return httpx.Response(200, content=self.objects[path])
        else:
            del self.objects[path]
        return httpx.Response(200, json={})


class FilesApi:
    """The files routes for one client, over a ``FakeStorage``."""

    def __init__(self, storage, http):
        self.client_id, self.storage, self._http = uuid.uuid4(), storage, http

    def keys(self):
        return sorted(k.removeprefix(f"brand-content/{self.client_id}/") for k in self.storage.objects)

    def store(self, key, data=b"old"):
        self.storage.objects[f"brand-content/{self.client_id}/{key}"] = data

    async def upload(self, *names, data=b"text"):
        resp = await self._http.post(f"/clients/{self.client_id}/files", files=[("files", (n, data)) for n in names])
        assert resp.status_code == 200
        return resp.json()

    async def names(self):
        return [f["filename"] for f in (await self._http.get(f"/clients/{self.client_id}/files")).json()["files"]]

    async def delete(self, name, encoded=None):
        return await self._http.delete(f"/clients/{self.client_id}/files/{encoded or quote(name, safe='')}")


@pytest.fixture
async def api(monkeypatch):
    from app.core.dependencies import get_current_user
    from app.db.connection import get_session
    from app.integrations import supabase_storage
    from app.routers import files

    storage, real = FakeStorage(), httpx.AsyncClient
    monkeypatch.setattr(supabase_storage.settings, "SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setattr(supabase_storage.settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key")
    monkeypatch.setattr(files, "_get_owned_client", AsyncMock())
    app = FastAPI()
    app.include_router(files.router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": str(uuid.uuid4())}
    app.dependency_overrides[get_session] = lambda: AsyncMock()
    async with real(transport=httpx.ASGITransport(app=app), base_url="http://api") as http:
        monkeypatch.setattr(supabase_storage.httpx, "AsyncClient",
                            lambda **kw: real(transport=httpx.MockTransport(storage), **kw))
        yield FilesApi(storage, http)


SPECIAL = ["50% plan #2?.md", "100%25.txt", "a b+c&d.txt", "caf\u00e9.txt", "a=b.txt", "a=3D.txt", "~[x]{y}|^`.md",
           "\u65e5\u672c\u8a9e.docx", "r\u00e9sum\u00e9 (final).docx", "...notes.md", "\U0001f600.txt"]


@pytest.mark.parametrize("name", SPECIAL)
async def test_any_file_name_can_be_stored_listed_read_and_deleted(api, name):
    from app.workers import ingest

    result = await api.upload(name)
    assert result["errors"] == [] and [u["filename"] for u in result["uploaded"]] == [name]
    assert result["uploaded"][0]["path"] == f"{api.client_id}/{api.keys()[0]}"
    assert await api.names() == [name]
    await api.upload(name)  # the same name again replaces the file
    assert len(api.keys()) == 1

    job, client = MagicMock(client_id=api.client_id), MagicMock(website_url=None, brand_voice_profile=None)
    db = AsyncMock()
    db.execute.side_effect = [MagicMock(scalar_one_or_none=MagicMock(return_value=v)) for v in (job, client)]
    session = MagicMock(__aenter__=AsyncMock(return_value=db), __aexit__=AsyncMock(return_value=False))
    with patch.object(ingest, "AsyncSessionLocal", return_value=session), \
         patch.object(ingest, "extract_file_text", return_value="") as extract:
        await ingest.ingest_worker(job_id=uuid.uuid4(), client_id=api.client_id)
    extract.assert_called_once_with(b"text", name)

    assert (await api.delete(name)).status_code == 204
    assert api.keys() == []


async def test_plain_names_keep_their_key_and_names_are_composed_and_trimmed(api):
    await api.upload("plain name.txt", " cafe\u0301.txt ")
    assert api.keys() == ["caf=C3=A9.txt", "plain name.txt"]
    assert await api.names() == ["plain name.txt", "caf\u00e9.txt"]
    assert (await api.delete("cafe\u0301.txt")).status_code == 204
    assert api.keys() == ["plain name.txt"]


@pytest.mark.parametrize("key", ["a=b.txt", "report=2024.txt", "x=ZZ.md", "a=00.txt", "a=FF.txt", "=.txt", " a=b.txt", " a.txt"])
async def test_files_stored_earlier_keep_working(api, key):
    api.store(key)
    api.store("a=3Db2.txt")  # a new file, "a=b2.txt"
    assert await api.names() == [key, "a=b2.txt"]
    if not key.startswith(" "):
        await api.upload(key, data=b"new")  # replaces the old file where it is
        assert api.keys() == sorted([key, "a=3Db2.txt"])
    assert (await api.delete(key)).status_code == 204
    assert api.keys() == ["a=3Db2.txt"]


async def test_deleting_a_name_does_not_touch_a_file_whose_key_looks_like_it(api):
    await api.upload("a=.txt", "a=3D.txt")
    assert (await api.delete("a=3D.txt")).status_code == 204
    assert await api.names() == ["a=.txt"]
    assert (await api.delete("missing=1.txt")).status_code == 404


@pytest.mark.parametrize("name,reason,shown", [
    ("..", "no usable name", ".."), ("a/b.txt", "slash", "a/b.txt"), ("..\\x.md", "slash", "..\\x.md"),
    ("a\u200b.txt", "hidden character", "a.txt"), ("x\u202etxt.md", "hidden character", "xtxt.md"),
    ("a\u2028b.txt", "hidden character", "ab.txt"), ("a\x7f.txt", "hidden character", "a.txt"),
    ("n" * 197 + ".txt", "too long", "n" * 197 + ".tx"), ("\u65e5" * 150 + ".txt", "too long", "\u65e5" * 150 + ".txt"),
])
async def test_an_unusable_name_is_refused_with_its_reason_and_the_others_are_kept(api, name, reason, shown):
    result = await api.upload(name, "good.txt")
    assert [e["filename"] for e in result["errors"]] == [shown]
    message = result["errors"][0]["error"]
    assert reason in message and "--" not in message and "\u2014" not in message
    assert api.keys() == ["good.txt"]


def test_control_characters_are_refused_and_never_echoed():
    from app.services import content_files

    for char in "\x00\n\r\x1b\x85\ud800":
        assert "hidden character" in content_files.refusal_reason(f"a{char}.txt")
        assert content_files.printable_name(f"a{char}.txt") == "a.txt"
    assert content_files.refusal_reason("n" * 196 + ".txt") is None


@pytest.mark.parametrize("encoded", ["..%2F{other}%2Fx.txt", "a%2Fx.txt", "..%5Cx.txt", "%2e%2e", "%2E", "a%00.txt", "a%0A.txt"])
async def test_an_unsafe_delete_path_is_a_404_and_reaches_no_file(api, encoded):
    other = uuid.uuid4()
    api.storage.objects[f"brand-content/{other}/x.txt"] = b"theirs"
    api.store("a.txt")
    before = dict(api.storage.objects)
    assert (await api.delete("", encoded.format(other=other))).status_code == 404
    assert api.storage.objects == before
