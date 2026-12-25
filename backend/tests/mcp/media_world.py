"""What the media import and image upload tests share: a storage in memory, small real files, and a web to download from."""
import asyncio
import base64
import functools
import ssl
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator, Callable, Optional

import httpx

from app.core import public_fetch
from app.core.config import settings
from app.integrations import supabase_storage
from tests.test_mp4_probe import audio_trak, ftyp, mdat_header, moov, video_trak


def _part(mark: int, body: bytes) -> bytes:
    return bytes((0xFF, mark)) + (len(body) + 2).to_bytes(2, "big") + body


def _chunk(kind: bytes, body: bytes) -> bytes:
    return len(body).to_bytes(4, "big") + kind + body + b"crc!"


PNG = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", b"h" * 13) + _chunk(b"IDAT", b"p" * 3000) + _chunk(b"IEND", b"")
#: One part of a JPG holds a small preview, which is a whole JPG with an end mark of its own.
PREVIEW = b"\xff\xd8" + _part(0xDA, b"s" * 10) + b"tiny" * 100 + b"\xff\xd9"
JPG = (
    b"\xff\xd8" + _part(0xE0, b"JFIF" + b"j" * 1200) + _part(0xE1, b"Exif" + PREVIEW) + _part(0xDA, b"s" * 10)
    + b"scan\xff\x00\xff\xd0" * 200 + b"\xff\xd9"
)
_RIFF = b"WEBPVP8 " + b"w" * 3000
WEBP = b"RIFF" + len(_RIFF).to_bytes(4, "little") + _RIFF
IMAGES = {".png": PNG, ".jpg": JPG, ".webp": WEBP}


def video(size: int = 100_000, brand: str = "isom") -> bytes:
    """A video the real check accepts, of exactly ``size`` bytes."""
    head = ftyp(brand, (brand,)) + moov(video_trak(), audio_trak())
    media = size - len(head) - 8
    return head + mdat_header(media) + b"\x07" * media


def refusal(status: int, text: str) -> httpx.HTTPStatusError:
    """How Storage says no: with 400, and the status it means in the body."""
    answer = httpx.Response(400, json={"statusCode": str(status), "error": text, "message": text})
    return httpx.HTTPStatusError(text, request=httpx.Request("POST", "https://store.example/x"), response=answer)


class MemoryStorage:
    """Stands in for the Storage calls of ``supabase_storage``: the files are in a dict, the rules are Storage's own."""

    def __init__(self, monkeypatch):
        self.files: dict[tuple[str, str], bytes] = {}
        self.private: set[str] = set()
        self.public: set[str] = set()
        #: What each bucket was told to accept.
        self.limits: dict[str, dict] = {}
        self.sent_types: dict[tuple[str, str], Optional[str]] = {}
        self.stored_at: dict[tuple[str, str], datetime] = {}
        self.deleted: list[tuple[str, str]] = []
        #: Called with (bucket, path) once a file is stored.
        self.on_store: Optional[Callable] = None
        for name in (
            "upload_file", "upload_from_file", "delete_file", "read_range", "object_info", "copy_object",
            "ensure_private_bucket", "ensure_public_bucket", "create_signed_upload", "create_signed_upload_url",
            "list_objects_page",
        ):
            monkeypatch.setattr(supabase_storage, name, getattr(self, name))
        monkeypatch.setattr(supabase_storage, "resumable_upload_endpoint", lambda: "https://store.example/resumable")
        monkeypatch.setattr(supabase_storage, "storage_configured", lambda: True)

    async def store(self, bucket, path, data, content_type):
        """A file that arrives, whoever sends it."""
        if bucket not in self.private | self.public:
            raise refusal(404, "Bucket not found")
        limit = self.limits.get(bucket, {})
        if len(data) > limit.get("file_size_limit", len(data)):
            raise refusal(413, "The object exceeded the maximum allowed size")
        if content_type not in limit.get("allowed_mime_types", [content_type]):
            raise refusal(415, f"mime type {content_type} is not supported")
        self.files[bucket, path] = data
        self.sent_types[bucket, path] = content_type
        self.stored_at[bucket, path] = datetime.now(timezone.utc)
        if self.on_store:
            await self.on_store(bucket, path)

    async def upload_file(self, bucket, path, file_bytes, public=False):
        (self.public if public else self.private).add(bucket)
        await self.store(bucket, path, file_bytes, supabase_storage._content_type_for_path(path))

    async def upload_from_file(self, bucket, path, file, size, content_type):
        file.seek(0)
        data = file.read(size)
        assert len(data) == size
        if (bucket, path) in self.files:
            raise refusal(409, "The resource already exists")
        await self.store(bucket, path, data, content_type)

    async def delete_file(self, bucket, path):
        self.deleted.append((bucket, path))
        if self.files.pop((bucket, path), None) is None:
            raise refusal(404, "Object not found")

    async def read_range(self, bucket, path, offset, length):
        data = self.files.get((bucket, path))
        if not data:
            raise supabase_storage.StorageObjectMissing(path)
        return supabase_storage.RangeRead(data=data[offset:offset + length], total_size=len(data), etag="e1")

    async def object_info(self, bucket, path):
        data = self.files.get((bucket, path))
        return None if data is None else {"size": len(data), "content_type": None}

    async def copy_object(self, bucket, from_path, to_bucket, to_path, *, timeout=60.0):
        self.files[to_bucket, to_path] = self.files[bucket, from_path]
        return to_path

    async def ensure_private_bucket(self, bucket, **limits):
        self.private.add(bucket)
        self.limits[bucket] = limits

    async def ensure_public_bucket(self, bucket, **limits):
        self.public.add(bucket)
        self.limits[bucket] = limits

    async def create_signed_upload(self, bucket, path):
        return "signed-token"

    async def create_signed_upload_url(self, bucket, path, *, upsert=True):
        return f"https://store.example/{bucket}/{path}?token=t&upsert={upsert}"

    async def list_objects_page(self, bucket, prefix, *, limit=100, offset=0, oldest_first=False):
        """One level of the folder tree, at most 100 names. A folder has no id and no time."""
        entries: dict[str, dict] = {}
        for name_of, stored in ((key[1], key) for key in self.files if key[0] == bucket):
            if name_of.startswith(f"{prefix}/"):
                name, _, below = name_of.removeprefix(f"{prefix}/").partition("/")
                at = self.stored_at.get(stored, datetime.now(timezone.utc)).isoformat()
                entries[name] = {"name": name, "id": None if below else name, "created_at": None if below else at}
        order = (lambda e: e["created_at"] or "") if oldest_first else (lambda e: e["name"])
        return sorted(entries.values(), key=order)[offset:offset + min(limit, 100)]


# ── A web to download from ───────────────────────────────────────────────────

SITE, INTERNAL = "files.example.com", "internal.example.com"
_PUBLIC_ADDRESS, _PRIVATE_ADDRESS = "127.0.0.1", "127.0.0.2"

#: ``None`` in an answer: wait there until the test lets it go on.
Answer = list


def reply(body: bytes, *headers: str, status: str = "200 OK", length: Optional[int] = -1) -> Answer:
    """An HTTP answer. ``length`` replaces the true Content-Length, None leaves it out."""
    lines = [f"HTTP/1.1 {status}", *headers]
    if length is not None:
        lines.append(f"Content-Length: {len(body) if length == -1 else length}")
    return [("\r\n".join(lines) + "\r\n\r\n").encode(), body]


def chunked(*pieces: bytes, whole: bool = True) -> Answer:
    parts = b"".join(b"%x\r\n%s\r\n" % (len(p), p) for p in pieces)
    return [b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n", parts + (b"0\r\n\r\n" if whole else b"")]


def redirect(target: str) -> Answer:
    return reply(b"", f"Location: {target}", status="302 Found")


async def _each(part):
    if hasattr(part, "__aiter__"):
        async for piece in part:
            yield piece
    else:
        for piece in part:
            yield piece


class Web:
    """A real HTTP server on this computer that the real guard takes for a public site.

    ``INTERNAL`` is a second server, at an address the guard takes for private.
    """

    def __init__(self):
        self.pages: dict[str, Answer] = {}
        self.asked: list[str] = []
        self.internal: list[str] = []
        self.waiting, self.go_on = asyncio.Event(), asyncio.Event()
        self.port = 0
        #: Bytes of an endless answer that were really sent.
        self.sent = 0

    def link(self, path: str, host: str = SITE) -> str:
        return f"http://{host}:{self.port}{path}"

    def put(self, path: str, answer: Answer) -> str:
        self.pages[path] = answer
        return self.link(path)

    async def _serve(self, reader, writer):
        try:
            path = (await reader.readuntil(b"\r\n\r\n")).split(b" ")[1].decode()
            self.asked.append(path)
            for part in self.pages.get(path.partition("?")[0], reply(b"nothing here", status="404 Not Found")):
                if part is None:
                    self.waiting.set()
                    await self.go_on.wait()
                elif isinstance(part, bytes):
                    writer.write(part)
                    await writer.drain()
                else:  # an endless body
                    async for piece in _each(part):
                        writer.write(piece)
                        await writer.drain()
                        self.sent += len(piece)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def _serve_internal(self, reader, writer):
        self.internal.append("connected")
        writer.close()


def share_certificates(monkeypatch) -> None:
    """Read the certificates of this computer once: on Windows it takes a second for each client."""
    monkeypatch.setattr("httpx._transports.default.create_ssl_context", lambda *_args, **_kwargs: _certificates())


@functools.cache
def _certificates() -> ssl.SSLContext:
    return ssl.create_default_context()


@asynccontextmanager
async def running_web(monkeypatch) -> AsyncIterator[Web]:
    web = Web()
    server = await asyncio.start_server(web._serve, _PUBLIC_ADDRESS, 0)
    web.port = server.sockets[0].getsockname()[1]
    internal = await asyncio.start_server(web._serve_internal, _PRIVATE_ADDRESS, web.port)
    addresses = {SITE: [_PUBLIC_ADDRESS], INTERNAL: [_PRIVATE_ADDRESS]}

    async def resolve(host, port):
        if host not in addresses:
            raise OSError("no such host")
        return addresses[host]

    monkeypatch.setattr(public_fetch, "_resolve", resolve)
    monkeypatch.setattr(public_fetch, "_is_public", lambda address: address == _PUBLIC_ADDRESS)
    monkeypatch.setattr(public_fetch, "ALLOWED_PORTS", frozenset({web.port}))
    try:
        yield web
    finally:
        web.go_on.set()
        server.close()
        internal.close()


class PartStore:
    """Storage's resumable upload as a real server on this computer. It counts what arrives and keeps nothing."""

    def __init__(self):
        self.size = self.got = self.largest = 0
        self.about: dict[str, str] = {}
        self.asked: list[str] = []
        #: The numbers of the parts whose connection breaks halfway.
        self.breaks: set[int] = set()

    async def serve(self, reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            method, path = head.split(" ")[:2]
            headers = dict(line.lower().split(": ", 1) for line in head.split("\r\n")[1:] if ": " in line)
            assert headers["authorization"].startswith("bearer ") and headers["tus-resumable"] == "1.0.0"
            self.asked.append(method)
            status, more = "204 No Content", ""
            if method == "POST":
                assert path == "/storage/v1/upload/resumable"
                self.size = int(headers["upload-length"])
                raw = head.split("Upload-Metadata: ")[1] if "Upload-Metadata: " in head else head.split("upload-metadata: ")[1]
                pairs = (pair.split(" ") for pair in raw.split("\r\n")[0].split(","))
                self.about = {name: base64.b64decode(value).decode() for name, value in pairs}
                status, more = "201 Created", "Location: http://elsewhere.example/storage/v1/upload/resumable/one\r\n"
            else:
                assert path == "/storage/v1/upload/resumable/one"
            if method == "PATCH":
                told = int(headers["content-length"])
                assert int(headers["upload-offset"]) == self.got
                broken = self.asked.count("PATCH") in self.breaks
                left = told // 2 if broken else told
                self.largest = max(self.largest, told)
                while left and (piece := await reader.read(min(left, 65536))):
                    left -= len(piece)
                    self.got += len(piece)
                if broken:
                    return
            writer.write(
                f"HTTP/1.1 {status}\r\n{more}Upload-Offset: {self.got}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()
            )
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


@asynccontextmanager
async def running_part_store(monkeypatch) -> AsyncIterator[PartStore]:
    store = PartStore()
    server = await asyncio.start_server(store.serve, "127.0.0.1", 0)
    monkeypatch.setattr(settings, "SUPABASE_URL", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
    monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "key")
    monkeypatch.setattr(supabase_storage, "_PART_PAUSES", (0.0, 0.0, 0.0))
    try:
        yield store
    finally:
        server.close()
