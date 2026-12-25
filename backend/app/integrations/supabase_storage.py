"""Supabase Storage integration via REST API.

Uses httpx to call the Supabase Storage REST API directly.
Requires SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in config.
"""

import asyncio
import logging
import re
from base64 import b64encode
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, BinaryIO, Callable, Optional
from urllib.parse import quote

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

def _content_type_for_path(path: str) -> str:
    """Return the correct MIME type for a storage path based on its extension."""
    lower = path.lower()
    if lower.endswith(".txt"):
        return "text/plain"
    if lower.endswith(".md"):
        return "text/markdown"
    if lower.endswith(".docx"):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith(".jpg") or lower.endswith(".jpeg"):
        return "image/jpeg"
    if lower.endswith(".webp"):
        return "image/webp"
    if lower.endswith(".pdf"):
        return "application/pdf"
    return "application/octet-stream"


class UnsafeObjectPathError(ValueError):
    """An object path with an empty, ``.`` or ``..`` segment."""


def _checked_segments(path: str) -> list[str]:
    segments = path.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        raise UnsafeObjectPathError("object path has an empty or relative segment")
    return segments


def _checked_bucket(bucket: str) -> str:
    """``bucket`` for a URL: one non-relative segment, percent-encoded."""
    if len(_checked_segments(bucket)) != 1:
        raise UnsafeObjectPathError("bucket name has a slash")
    return quote(bucket, safe="")


def _checked_prefix(prefix: str) -> str:
    """A folder to list, with or without a trailing slash, or "" for the whole bucket."""
    if prefix:
        _checked_segments(prefix.removesuffix("/"))
    return prefix


def _object_ref(bucket: str, object_path: str) -> str:
    """``{bucket}/{object_path}`` ready for a URL: the one way an object gets into a URL.

    Every segment is percent-encoded, so a name with ``%``, ``#`` or ``?`` stays
    that name, and a path that could point outside its folder is refused with
    ``UnsafeObjectPathError``. Letters (accented ones too), digits and
    ``_ . - ~`` stay as they are, so the public links stored for generated
    paths do not change; httpx encodes accented letters when it sends them.

    Encoding does not make a key valid: Storage itself answers 400 for a key
    with accented letters or one of ``% # ~ " < > [ ] { } | ^ ` ``. Names a
    user chose go through ``app.services.content_files`` first.
    ``copy_object`` and the listings send paths in the body: they are checked
    the same way, not encoded.
    """
    return "/".join(
        [_checked_bucket(bucket)]
        + [
            re.sub(r"[^\w.~-]", lambda m: quote(m.group(), safe=""), segment)
            for segment in _checked_segments(object_path)
        ]
    )


def public_object_url(bucket: str, object_path: str) -> str:
    """Return the public CDN URL for a stored object."""
    return f"{settings.public_storage_url}/storage/v1/object/public/{_object_ref(bucket, object_path)}"


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
    }


def _storage_url(path: str) -> str:
    base = settings.SUPABASE_URL.rstrip("/")
    return f"{base}/storage/v1{path}"


async def _ensure_bucket(client: httpx.AsyncClient, bucket: str, public: bool = False) -> None:
    """Create bucket if it does not already exist (409 = already exists, ignored)."""
    url = _storage_url("/bucket")
    resp = await client.post(
        url,
        json={"id": bucket, "name": bucket, "public": public},
        headers=_headers(),
    )
    if resp.status_code not in (200, 201, 409):
        logger.warning("_ensure_bucket: %s → %d %s", bucket, resp.status_code, resp.text)


_buckets_known_public: set[str] = set()
#: The check is a courtesy before the upload and must not hold it up.
_BUCKET_CHECK_TIMEOUT_SECONDS = 5.0


async def _ensure_existing_bucket_is_public(client: httpx.AsyncClient, bucket: str) -> None:
    """Make an existing private bucket public (once per process; best effort).

    Its objects are stored by public link: in a private bucket every such link
    answers 400. Only the flag is sent, so limits set on the bucket stay. A
    missing bucket is left to the upload, which creates it.
    """
    if bucket in _buckets_known_public:
        return
    try:
        resp = await client.get(
            _storage_url(f"/bucket/{bucket}"), headers=_headers(), timeout=_BUCKET_CHECK_TIMEOUT_SECONDS
        )
        if not resp.is_success:
            return
        info = resp.json()
        if not (isinstance(info, dict) and info.get("public") is True):
            logger.warning("upload_file: bucket %r is private but holds public links, making it public", bucket)
            resp = await client.put(
                _storage_url(f"/bucket/{bucket}"), json={"public": True}, headers=_headers(),
                timeout=_BUCKET_CHECK_TIMEOUT_SECONDS,
            )
            if not resp.is_success:
                logger.warning("upload_file: could not make bucket %r public (%d)", bucket, resp.status_code)
                return
        _buckets_known_public.add(bucket)
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("upload_file: could not check bucket %r (%s)", bucket, type(exc).__name__)


async def upload_file(bucket: str, path: str, file_bytes: bytes, public: bool = False) -> None:
    """Upload file_bytes to Supabase Storage at bucket/path.

    Auto-creates the bucket on first use if it doesn't exist; with ``public``
    the bucket is public, also when it was created private before.
    Raises httpx.HTTPStatusError on failure.
    """
    url = _storage_url(f"/object/{_object_ref(bucket, path)}")
    content_type = _content_type_for_path(path)
    async with httpx.AsyncClient(timeout=60.0) as client:
        if public:
            await _ensure_existing_bucket_is_public(client, bucket)
        resp = await client.post(
            url,
            content=file_bytes,
            headers={
                **_headers(),
                "Content-Type": content_type,
                "x-upsert": "true",  # overwrite if exists
            },
        )
        if resp.status_code == 400 and "Bucket not found" in resp.text:
            logger.info("upload_file: bucket %r not found — creating it (public=%s)", bucket, public)
            await _ensure_bucket(client, bucket, public=public)
            resp = await client.post(
                url,
                content=file_bytes,
                headers={
                    **_headers(),
                    "Content-Type": content_type,
                    "x-upsert": "true",
                },
            )
        if not resp.is_success:
            logger.error(
                "upload_file: Supabase Storage %d for %s/%s — %s",
                resp.status_code,
                bucket,
                path,
                resp.text,
            )
        resp.raise_for_status()


#: How much of a file is in memory at a time while it is sent.
_SEND_CHUNK_BYTES = 256 * 1024


async def upload_from_file(bucket: str, path: str, file: BinaryIO, size: int, content_type: str) -> None:
    """Upload ``size`` bytes of an open file, from its start, without reading it whole into memory.

    A file of more than one part goes through the resumable endpoint, part by
    part, as Supabase advises: a connection that breaks costs one part. The
    bucket must exist and ``path`` must be new. Raises ``httpx.HTTPError`` on
    failure. Each request is bounded, the whole upload is not: the caller adds
    its own limit, and checks what is stored.
    """
    _require_configured()
    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
        if size > TUS_CHUNK_SIZE:
            await _upload_in_parts(client, bucket, path, file, size, content_type)
            return
        resp = await client.post(
            _storage_url(f"/object/{_object_ref(bucket, path)}"),
            content=_pieces(file, 0, size),
            headers={**_headers(), "Content-Type": content_type, "Content-Length": str(size)},
        )
        _raise_unless(resp, resp.is_success)


#: Pauses before a request of a resumable upload is made again. They start anew with each part that arrives.
_PART_PAUSES = (1.0, 3.0, 8.0, 15.0)


async def _upload_in_parts(
    client: httpx.AsyncClient, bucket: str, path: str, file: BinaryIO, size: int, content_type: str
) -> None:
    """The TUS protocol, as the web app's ``lib/videoUpload.ts`` speaks it, with our own key."""
    _object_ref(bucket, path)  # refuses an unsafe path
    endpoint = httpx.URL(_storage_url("/upload/resumable"))
    tus = {**_headers(), "Tus-Resumable": "1.0.0"}
    about = {"bucketName": bucket, "objectName": path, "contentType": content_type, "cacheControl": "3600"}
    created = await _again(lambda: client.post(endpoint, headers={
        **tus, "Upload-Length": str(size),
        "Upload-Metadata": ",".join(f"{k} {b64encode(v.encode()).decode()}" for k, v in about.items()),
    }))
    location = created.headers.get("location", "")
    _raise_unless(created, created.status_code == 201 and bool(location))
    # Only the path of the answer: our key goes to our own Storage address and nowhere else.
    upload = endpoint.copy_with(raw_path=endpoint.join(location).raw_path)
    try:
        offset, pauses = 0, iter(_PART_PAUSES)
        while offset < size:
            part = min(TUS_CHUNK_SIZE, size - offset)
            try:
                resp = await client.patch(upload, content=_pieces(file, offset, part), headers={
                    **tus, "Upload-Offset": str(offset), "Content-Type": "application/offset+octet-stream",
                    "Content-Length": str(part),
                })
                _raise_unless(resp, resp.status_code == 204)
                arrived = _offset_of(resp, size)
                if arrived is not None and arrived > offset:
                    offset, pauses = arrived, iter(_PART_PAUSES)
                    continue
                trouble: httpx.HTTPError = httpx.RemoteProtocolError("Storage took no part of the upload")
            except httpx.HTTPError as exc:
                if not _may_pass(exc):
                    raise
                trouble = exc
            pause = next(pauses, None)
            if pause is None:
                raise trouble
            logger.info("resumable upload: a part is sent again (%s)", type(trouble).__name__)
            await asyncio.sleep(pause)
            seen = await _again(lambda: client.head(upload, headers=tus))
            if seen.status_code in (404, 410) and offset + part == size:
                return  # the last part did arrive, and only the answer was lost
            _raise_unless(seen, seen.is_success)
            arrived = _offset_of(seen, size)
            if arrived is not None:
                if arrived > offset:
                    pauses = iter(_PART_PAUSES)
                offset = arrived
    except Exception:
        # What arrived is of no use. It would also go by itself, after a day.
        try:
            await client.delete(upload, headers=tus)
        except httpx.HTTPError as exc:
            logger.info("resumable upload: could not be ended (%s)", type(exc).__name__)
        raise


async def _again(request: Callable[[], Awaitable[httpx.Response]]) -> httpx.Response:
    """One small request, made again after trouble that may pass. Returns the last answer, good or bad."""
    for pause in (*_PART_PAUSES, None):
        try:
            resp = await request()
            if pause is None or not _passing_status(resp.status_code):
                return resp
        except httpx.TransportError:
            if pause is None:
                raise
        await asyncio.sleep(pause)
    raise AssertionError("not reached")


async def _pieces(file: BinaryIO, offset: int, length: int) -> AsyncIterator[bytes]:
    """A part of a file, a little at a time: whole parts would stay in memory until Python tidies up."""
    await asyncio.to_thread(file.seek, offset)
    while length:
        piece = await asyncio.to_thread(file.read, min(length, _SEND_CHUNK_BYTES))
        if not piece:
            raise RuntimeError("the file is shorter than its size")
        length -= len(piece)
        yield piece


def _offset_of(resp: httpx.Response, size: int) -> Optional[int]:
    value = resp.headers.get("upload-offset", "")
    return int(value) if value.isascii() and value.isdigit() and int(value) <= size else None


def _passing_status(status: int) -> bool:
    return status >= 500 or status in (408, 409, 423, 429)


def _may_pass(exc: httpx.HTTPError) -> bool:
    return _passing_status(exc.response.status_code) if isinstance(exc, httpx.HTTPStatusError) else True


def _raise_unless(resp: httpx.Response, good: bool) -> None:
    if not good:
        raise httpx.HTTPStatusError(f"Storage answered {resp.status_code}", request=resp.request, response=resp)


def answered_status(resp: httpx.Response) -> int:
    """The status Storage means: it often answers 400 and puts the real one in the body."""
    try:
        status = resp.json().get("statusCode")
        return int(status) if status else resp.status_code
    except (ValueError, TypeError, AttributeError):
        return resp.status_code


def lasting_refusal(exc: Optional[BaseException]) -> Optional[int]:
    """413 or 415 when Storage will never take this file, for its size or its type. None for any other trouble."""
    while exc is not None and not isinstance(exc, httpx.HTTPStatusError):
        exc = exc.__cause__
    status = answered_status(exc.response) if exc is not None else None
    return status if status in (413, 415) else None


async def list_files(bucket: str, prefix: str, *, search: Optional[str] = None) -> list[dict[str, Any]]:
    """List files in bucket under prefix (at most 100; ``search`` filters names by a substring).

    Returns list of dicts with at least {"name": str, "metadata": {"size": int}}.
    Returns empty list if storage is not configured.
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        logger.warning("Supabase storage not configured — returning empty file list")
        return []

    url = _storage_url(f"/object/list/{_checked_bucket(bucket)}")
    payload: dict[str, Any] = {"prefix": _checked_prefix(prefix), "limit": 100, "offset": 0}
    if search:
        payload["search"] = search
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload, headers=_headers())
        resp.raise_for_status()
        return resp.json()  # type: ignore[return-value]


LIST_PAGE_MAX = 100


async def list_objects_page(
    bucket: str, prefix: str, *, limit: int = LIST_PAGE_MAX, offset: int = 0, oldest_first: bool = False
) -> list[dict[str, Any]]:
    """One bounded page of ``POST /object/list/{bucket}`` (Epic 29 retro FN-5).

    Same endpoint and body as ``list_files`` (``prefix``, ``limit``,
    ``offset``, ``sortBy``). Entries are ``{name, id, created_at, metadata}``;
    a folder has ``id`` null. ``limit`` is clamped to ``LIST_PAGE_MAX``.
    By name, or with ``oldest_first`` by the time they were stored.
    Empty when storage is not configured or the bucket or prefix is missing.
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        return []
    url = _storage_url(f"/object/list/{_checked_bucket(bucket)}")
    payload = {
        "prefix": _checked_prefix(prefix),
        "limit": max(1, min(int(limit), LIST_PAGE_MAX)),
        "offset": max(0, int(offset)),
        "sortBy": {"column": "created_at" if oldest_first else "name", "order": "asc"},
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload, headers=_headers())
        if resp.status_code in (400, 404):
            return []
        resp.raise_for_status()
        data = resp.json()
    return [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []


async def download_file(bucket: str, path: str) -> bytes:
    """Download a file from Supabase Storage.

    Returns raw bytes. Raises httpx.HTTPStatusError on failure.
    """
    url = _storage_url(f"/object/{_object_ref(bucket, path)}")
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.get(url, headers=_headers())
        resp.raise_for_status()
        return resp.content


async def upload_image_from_url(replicate_url: str, storage_path: str) -> str:
    """Download an image from a Replicate URL and upload it to Supabase Storage.

    Args:
        replicate_url: Temporary Replicate CDN URL to download from.
        storage_path: Supabase Storage path (e.g. generated-images/{id}/featured.png).

    Returns:
        Public CDN URL of the uploaded image, or the Replicate URL if Supabase is not configured.

    Raises:
        httpx.HTTPStatusError: On download or upload failure.
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        logger.warning(
            "Supabase storage not configured — storing Replicate URL directly (temporary URL, will expire)"
        )
        return replicate_url

    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.get(replicate_url)
        response.raise_for_status()
        image_bytes = response.content

    bucket = "generated-images"
    prefix = f"{bucket}/"
    if not storage_path.startswith(prefix):
        raise ValueError(f"storage_path must start with '{prefix}', got: {storage_path!r}")
    object_path = storage_path[len(prefix):]

    await upload_file(bucket, object_path, image_bytes, public=True)

    return public_object_url(bucket, object_path)


async def upload_image_bytes(image_bytes: bytes, storage_path: str) -> str:
    """Upload raw image bytes to Supabase Storage. Returns public CDN URL.

    Used by the Gemini image provider path (which returns bytes, not a URL).
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError(
            "Supabase storage not configured — cannot upload image bytes directly"
        )

    bucket = "generated-images"
    prefix = f"{bucket}/"
    if not storage_path.startswith(prefix):
        raise ValueError(f"storage_path must start with '{prefix}', got: {storage_path!r}")
    object_path = storage_path[len(prefix):]

    await upload_file(bucket, object_path, image_bytes, public=True)
    return public_object_url(bucket, object_path)


async def upload_public_bytes(bucket: str, object_path: str, data: bytes) -> str:
    """Upload ``data`` to a public bucket and return its public CDN URL.

    The bucket is created public on first use. Used for rendered LinkedIn
    Document PDFs (Story 28.9). Raises when storage is not configured.
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError("Supabase storage not configured, cannot store the file")
    await upload_file(bucket, object_path, data, public=True)
    return public_object_url(bucket, object_path)


async def delete_prefix(bucket: str, prefix: str, *, max_files: int = 500) -> int:
    """Delete every object directly under ``prefix`` (best effort, bounded).

    Returns the number of objects deleted. Re-lists (``list_files`` returns
    up to 100 entries) until nothing is left, a listing repeats (a file could
    not be deleted), or ``max_files`` is reached, so one call never runs
    unbounded. A missing bucket or prefix deletes nothing; one failed delete
    is logged and the rest continue. Folder entries (no ``id``) are skipped.
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        return 0
    deleted = 0
    attempted: set[str] = set()
    # Never "": that is every folder of the bucket.
    prefix = "/".join(_checked_segments(prefix.removesuffix("/")))
    while deleted < max_files:
        try:
            entries = await list_files(bucket, prefix)
        except httpx.HTTPStatusError as exc:
            logger.info("delete_prefix: nothing to list in %s/%s (%s)", bucket, prefix, exc.response.status_code)
            break
        names = [
            e["name"] for e in entries
            if isinstance(e, dict) and e.get("name") and e.get("id") is not None
        ]
        fresh = [n for n in names if n not in attempted]
        if not fresh:
            break
        for name in fresh:
            attempted.add(name)
            try:
                await delete_file(bucket, f"{prefix}/{name}")
                deleted += 1
            except Exception as exc:
                logger.warning("delete_prefix: could not delete %s/%s/%s: %s", bucket, prefix, name, exc)
            if deleted >= max_files:
                break
    return deleted


async def delete_file(bucket: str, path: str) -> None:
    """Delete a file from Supabase Storage."""
    url = _storage_url(f"/object/{_object_ref(bucket, path)}")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.delete(url, headers=_headers())
        resp.raise_for_status()


async def remove_object(bucket: str, path: str) -> bool:
    """Delete an object. True once it is gone, also when it was not there; False when that is not known. Never raises."""
    try:
        await delete_file(bucket, path)
        return True
    except Exception as exc:
        if isinstance(exc, httpx.HTTPStatusError) and answered_status(exc.response) == 404:
            return True
        logger.warning("could not delete an object bucket=%s: %s", bucket, type(exc).__name__)
        return False


# ── Private direct uploads (Story 31.2) ──────────────────────────────────────


class StorageNotConfiguredError(RuntimeError):
    """Raised when SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY is missing."""


def storage_configured() -> bool:
    return bool(settings.SUPABASE_URL and settings.SUPABASE_SERVICE_ROLE_KEY)


_ensured_private_buckets: set[tuple] = set()


async def ensure_private_bucket(
    bucket: str, *, file_size_limit: int, allowed_mime_types: list[str]
) -> None:
    """Create a private bucket with a size and type allow-list (once per process).

    Storage itself then rejects an oversized or wrongly typed upload, so the
    limits hold even for a direct browser upload. An existing bucket is
    updated to the same settings. A refused create or update is logged, not
    raised (uploads are checked again at confirm and complete); a missing
    configuration or a network error raises. Cached per process by bucket and
    settings, so a different limit (plan-aware limits, Story 31.11) updates it.
    """
    key = (bucket, file_size_limit, tuple(sorted(allowed_mime_types)))
    if key in _ensured_private_buckets:
        return
    if not storage_configured():
        raise StorageNotConfiguredError("Supabase storage is not configured")
    body = {
        "id": bucket,
        "name": bucket,
        "public": False,
        "file_size_limit": file_size_limit,
        "allowed_mime_types": allowed_mime_types,
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(_storage_url("/bucket"), json=body, headers=_headers())
        if resp.status_code == 409 or (resp.status_code == 400 and "already exists" in resp.text):
            resp = await client.put(_storage_url(f"/bucket/{bucket}"), json=body, headers=_headers())
        if resp.is_success:
            _ensured_private_buckets.add(key)
        else:
            logger.warning("ensure_private_bucket: %s -> %d", bucket, resp.status_code)


async def create_signed_upload_url(bucket: str, object_path: str, *, upsert: bool = True) -> str:
    """Return an absolute signed URL the browser can PUT one object to.

    The server chooses ``object_path``; the URL is valid for 2 hours (Supabase
    default) and only for that path. The browser sends ``PUT <url>`` with the
    file as the body and its ``Content-Type``.
    """
    if not storage_configured():
        raise StorageNotConfiguredError("Supabase storage is not configured")
    headers = {**_headers()}
    if upsert:
        headers["x-upsert"] = "true"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            _storage_url(f"/object/upload/sign/{_object_ref(bucket, object_path)}"), json={}, headers=headers
        )
        resp.raise_for_status()
        data = resp.json()
    relative = data.get("url") if isinstance(data, dict) else None
    if not isinstance(relative, str) or "token=" not in relative:
        raise RuntimeError("Supabase did not return a signed upload URL")
    if not relative.startswith("/"):
        relative = "/" + relative
    return _storage_url(relative)


async def object_info(bucket: str, object_path: str) -> dict[str, Any] | None:
    """Return ``{"size": int | None, "content_type": str | None}`` or None if missing.

    Reads ``GET /object/info/{bucket}/{path}``; accepts both the top-level
    ``size``/``content_type`` shape and the ``metadata.size``/``metadata.mimetype``
    shape older storage versions return.
    """
    if not storage_configured():
        raise StorageNotConfiguredError("Supabase storage is not configured")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(_storage_url(f"/object/info/{_object_ref(bucket, object_path)}"), headers=_headers())
    if resp.status_code in (400, 404):
        return None
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        return None
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    size = data.get("size", metadata.get("size") if metadata else None)
    content_type = data.get("content_type") or (metadata.get("mimetype") if metadata else None)
    try:
        size = int(size) if size is not None else None
    except (TypeError, ValueError):
        size = None
    return {"size": size, "content_type": content_type if isinstance(content_type, str) else None}


# ── Direct browser uploads and ranged reads (Story 29.2) ─────────────────────
#
# Video bytes never pass through the API: the browser uploads straight to
# Storage with a signed token for ONE object path the server chose, over the
# resumable (TUS) protocol, and the API later reads only small byte ranges of
# the stored object to verify it.

# Supabase's resumable upload endpoint requires 6 MB chunks.
TUS_CHUNK_SIZE = 6 * 1024 * 1024


class StorageObjectMissing(Exception):
    """The object does not exist (or the bucket does not)."""


class StorageNotConfigured(RuntimeError):
    """SUPABASE_URL or the service key is not set."""


def _require_configured() -> None:
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        raise StorageNotConfigured("Supabase storage not configured")


def resumable_upload_endpoint() -> str:
    """The TUS endpoint a browser uploads to with a signed token.

    The plain ``/upload/resumable`` path ignores ``x-signature`` and authorizes
    by the caller's own role, so it answers 403 to a signed upload.
    """
    return _storage_url("/upload/resumable/sign")


_bucket_settings_applied: dict[str, tuple] = {}


async def ensure_public_bucket(bucket: str, *, file_size_limit: int, allowed_mime_types: list[str]) -> None:
    """Create or update a public bucket with a per-file size limit and MIME allow-list.

    The bucket limit makes Storage itself refuse an oversized or wrong-type
    upload. Applied once per process per settings tuple; failures are logged
    (the confirm step still checks the real size and type).
    """
    _require_configured()
    wanted = (file_size_limit, tuple(sorted(allowed_mime_types)))
    if _bucket_settings_applied.get(bucket) == wanted:
        return
    body = {
        "id": bucket,
        "name": bucket,
        "public": True,
        "file_size_limit": file_size_limit,
        "allowed_mime_types": list(wanted[1]),
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(_storage_url("/bucket"), json=body, headers=_headers())
            if resp.status_code == 409 or (resp.status_code == 400 and "already exists" in resp.text.lower()):
                update = {k: v for k, v in body.items() if k not in ("id", "name")}
                resp = await client.put(_storage_url(f"/bucket/{bucket}"), json=update, headers=_headers())
    except httpx.HTTPError as exc:
        logger.warning("ensure_public_bucket: %s failed: %s", bucket, type(exc).__name__)
        return
    if resp.is_success:
        _bucket_settings_applied[bucket] = wanted
    else:
        logger.warning("ensure_public_bucket: %s -> %d", bucket, resp.status_code)


def _token_from_signed_url(value: str) -> Optional[str]:
    from urllib.parse import parse_qs, urlsplit

    query = parse_qs(urlsplit(value).query)
    tokens = query.get("token")
    return tokens[0] if tokens else None


async def create_signed_upload(bucket: str, object_path: str) -> str:
    """Return a signed upload token for exactly ``bucket/object_path`` (no upsert).

    The token is what the browser sends as ``x-signature`` on the resumable
    upload. Raises ``httpx.HTTPStatusError`` on failure.
    """
    _require_configured()
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            _storage_url(f"/object/upload/sign/{_object_ref(bucket, object_path)}"),
            headers=_headers(),
        )
        resp.raise_for_status()
        data = resp.json()
    token = data.get("token") if isinstance(data, dict) else None
    if not token and isinstance(data, dict) and isinstance(data.get("url"), str):
        token = _token_from_signed_url(data["url"])
    if not token:
        raise RuntimeError("Storage returned no upload token")
    return token


@dataclass(frozen=True)
class RangeRead:
    data: bytes
    total_size: int
    etag: Optional[str]


def _range_start(resp: httpx.Response) -> Optional[int]:
    value = resp.headers.get("content-range", "")
    try:
        unit_and_range = value.split("/", 1)[0].strip()
        start = unit_and_range.split(" ", 1)[1].split("-", 1)[0]
        return int(start)
    except (IndexError, ValueError):
        return None


def _total_from_headers(resp: httpx.Response) -> Optional[int]:
    content_range = resp.headers.get("content-range", "")
    if "/" in content_range:
        total = content_range.rsplit("/", 1)[1].strip()
        if total.isdigit():
            return int(total)
    if resp.status_code == 200:
        length = resp.headers.get("content-length", "")
        if length.isdigit():
            return int(length)
    return None


async def read_range(bucket: str, object_path: str, offset: int, length: int) -> RangeRead:
    """Read at most ``length`` bytes from ``offset`` of a stored object.

    Uses an HTTP Range request against our own Storage host (the server-chosen
    bucket and path, never a URL from a user). The body is streamed and the
    read stops at ``length`` bytes even when the server ignores the Range
    header, so a whole video is never read. Raises ``StorageObjectMissing``
    for a missing object and ``httpx.HTTPError`` for other failures.
    """
    _require_configured()
    if length <= 0:
        raise ValueError("length must be positive")
    headers = {**_headers(), "Range": f"bytes={offset}-{offset + length - 1}"}
    timeout = httpx.Timeout(30.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        async with client.stream("GET", _storage_url(f"/object/{_object_ref(bucket, object_path)}"), headers=headers) as resp:
            if resp.status_code == 404 or resp.status_code == 416:
                raise StorageObjectMissing(f"{bucket}/{object_path}")
            if resp.status_code == 400:
                # Storage answers 400 for a missing object AND for other errors
                # (bad token, bad request); only the first means "gone".
                body = (await resp.aread())[:2000].decode("utf-8", "replace").lower()
                if "not found" in body or "not_found" in body:
                    raise StorageObjectMissing(f"{bucket}/{object_path}")
                raise httpx.HTTPStatusError("storage 400", request=resp.request, response=resp)
            if resp.status_code not in (200, 206):
                raise httpx.HTTPStatusError(
                    f"range read {resp.status_code}", request=resp.request, response=resp
                )
            if resp.status_code == 206 and _range_start(resp) != offset:
                raise httpx.HTTPStatusError("range mismatch", request=resp.request, response=resp)
            total = _total_from_headers(resp)
            if total is None:
                raise httpx.HTTPStatusError("no object size", request=resp.request, response=resp)
            if resp.status_code == 200 and offset > 0:
                # The Range header was ignored: never stream a video up to the
                # offset. Refuse instead.
                raise httpx.HTTPStatusError("range not honoured", request=resp.request, response=resp)
            chunks: list[bytes] = []
            got = 0
            async for chunk in resp.aiter_bytes():
                chunks.append(chunk)
                got += len(chunk)
                if got >= length:
                    break
            etag = resp.headers.get("etag")
    data = b"".join(chunks)[:length]
    return RangeRead(data=data, total_size=total, etag=etag.strip('"') if etag else None)


# ── Server-side copy (Story 31.9, used by 31.10) ─────────────────────────────


async def copy_object(
    bucket: str, from_path: str, to_bucket: str, to_path: str, *, timeout: float = 60.0
) -> str:
    """Copy a stored object on the Storage server (no bytes pass through the API).

    ``POST /object/copy`` with ``{bucketId, sourceKey, destinationKey,
    destinationBucket}``, the call the official storage-js client makes for
    ``from(bucket).copy(from, to, {destinationBucket})``. The copy is an
    independent object: deleting the source later leaves it in place. Returns
    the new key Storage reports (``"{to_bucket}/{to_path}"``). Raises
    ``StorageObjectMissing`` when the source is gone, ``StorageNotConfigured``
    without credentials and ``httpx.HTTPStatusError`` for other failures.
    ``timeout`` is the read timeout in seconds (a large video copy takes longer).
    """
    _require_configured()
    # Sent in the body, so checked but not encoded.
    for name, path in ((bucket, from_path), (to_bucket, to_path)):
        _checked_bucket(name)
        _checked_segments(path)
    body = {
        "bucketId": bucket,
        "sourceKey": from_path,
        "destinationKey": to_path,
        "destinationBucket": to_bucket,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
        resp = await client.post(_storage_url("/object/copy"), json=body, headers=_headers())
    text = resp.text.lower() if resp.status_code in (400, 404) else ""
    if "bucket not found" in text:
        # A missing bucket is a configuration problem, never a missing source.
        raise httpx.HTTPStatusError("bucket not found", request=resp.request, response=resp)
    if resp.status_code == 404 or (resp.status_code == 400 and "not found" in text):
        raise StorageObjectMissing(f"{bucket}/{from_path}")
    resp.raise_for_status()
    data = resp.json() if resp.content else {}
    key = data.get("Key") if isinstance(data, dict) else None
    return key if isinstance(key, str) and key else f"{to_bucket}/{to_path}"
