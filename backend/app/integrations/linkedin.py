import math
from urllib.parse import quote, urlparse

import httpx

from app.core.config import settings
from app.core.exceptions import PlatformError, refusal_words
from app.integrations.linkedin_version import LINKEDIN_API_VERSION
from app.integrations.public_request import nothing_public_yet


async def exchange_code_for_token(code: str, redirect_uri: str) -> dict:
    """Exchange OAuth code for access token.

    Returns {"access_token": str, "scope": str, "expires_in": int | None}; ``expires_in``
    is the token lifetime in seconds when LinkedIn reports it.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            "https://www.linkedin.com/oauth/v2/accessToken",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": settings.LINKEDIN_CLIENT_ID,
                "client_secret": settings.LINKEDIN_CLIENT_SECRET,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if resp.status_code != 200:
        body = resp.json() if resp.content else {}
        detail = body.get("error_description") or body.get("error") or "token exchange failed"
        raise PlatformError("LinkedIn", resp.status_code, detail)
    data = resp.json()
    token = data.get("access_token")
    if not token:
        raise PlatformError("LinkedIn", 200, "token exchange returned no access_token")
    return {"access_token": token, "scope": data.get("scope") or "", "expires_in": data.get("expires_in")}


async def _get_linkedin_author_urn(access_token: str, client: httpx.AsyncClient) -> str:
    """Fetch the authenticated user's person ID from /v2/me (r_basicprofile)."""
    resp = await client.get(
        "https://api.linkedin.com/v2/me",
        headers={"Authorization": f"Bearer {access_token}", "LinkedIn-Version": LINKEDIN_API_VERSION},
    )
    if resp.status_code == 401:
        raise PlatformError("LinkedIn", 401, "LinkedIn connection expired - reconnect your LinkedIn account in Connections")
    if resp.status_code != 200:
        raise PlatformError("LinkedIn", resp.status_code, "failed to get user profile")
    person_id = resp.json().get("id", "")
    if not person_id:
        raise PlatformError("LinkedIn", 422, "LinkedIn profile missing 'id' field, cannot construct author URN")
    return person_id


async def upload_image(
    access_token: str,
    author_urn: str,
    image_bytes: bytes,
    org_id: str | None = None,
    content_type: str = "image/png",
) -> str:
    """Upload an image to LinkedIn via initializeUpload + PUT. Returns image URN.

    ``content_type`` is the binary PUT's Content-Type; it defaults to the PNG
    the feed path has always sent. Multi-image (Story 28.5) passes the type it
    detected from the image bytes.
    """
    owner = f"urn:li:organization:{org_id}" if org_id is not None else f"urn:li:person:{author_urn}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        # Initialize upload
        init_resp = await client.post(
            "https://api.linkedin.com/rest/images?action=initializeUpload",
            headers={
                "Authorization": f"Bearer {access_token}",
                "LinkedIn-Version": LINKEDIN_API_VERSION,
                "X-Restli-Protocol-Version": "2.0.0",
                "Content-Type": "application/json",
            },
            json={"initializeUploadRequest": {"owner": owner}},
        )
        if init_resp.status_code == 401:
            raise PlatformError("LinkedIn", 401, "LinkedIn connection expired - reconnect your LinkedIn account in Connections")
        if init_resp.status_code not in (200, 201):
            raise PlatformError("LinkedIn", init_resp.status_code, f"image initializeUpload failed: {init_resp.text[:200]}")

        value = init_resp.json().get("value", {})
        upload_url: str = value.get("uploadUrl", "")
        image_urn: str = value.get("image", "")

        if not upload_url or not image_urn:
            raise PlatformError("LinkedIn", 200, "initializeUpload response missing uploadUrl or image URN")

        # Upload binary — pre-signed URL, no Authorization header
        put_resp = await client.put(
            upload_url,
            content=image_bytes,
            headers={"Content-Type": content_type},
        )
        if put_resp.status_code not in (200, 201):
            raise PlatformError("LinkedIn", put_resp.status_code, f"image binary PUT failed: {put_resp.text[:200]}")

    return image_urn


async def create_post_with_image(access_token: str, author_urn: str, text: str, image_urn: str, org_id: str | None = None) -> str:
    """Create a LinkedIn post with an attached image. Returns post URN."""
    author = f"urn:li:organization:{org_id}" if org_id is not None else f"urn:li:person:{author_urn}"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.linkedin.com/rest/posts",
            headers={
                "Authorization": f"Bearer {access_token}",
                "LinkedIn-Version": LINKEDIN_API_VERSION,
                "X-Restli-Protocol-Version": "2.0.0",
                "Content-Type": "application/json",
            },
            json={
                "author": author,
                "commentary": text or "",
                "visibility": "PUBLIC",
                "distribution": {
                    "feedDistribution": "MAIN_FEED",
                    "targetEntities": [],
                    "thirdPartyDistributionChannels": [],
                },
                "content": {"media": {"altText": "Featured image", "id": image_urn}},
                "lifecycleState": "PUBLISHED",
                "isReshareDisabledByAuthor": False,
            },
        )
        if resp.status_code == 401:
            raise PlatformError("LinkedIn", 401, "LinkedIn connection expired - reconnect your LinkedIn account in Connections")
        if resp.status_code != 201:
            raise PlatformError(
                "LinkedIn", resp.status_code, _error_message(resp, "post creation failed"), _error_words(resp, text)
            )
        return resp.headers.get("x-restli-id", "")


def _error_words(resp: httpx.Response, text: str) -> str:
    """LinkedIn's ``message`` and ``code``, the ones of each refused field too. Never raises."""
    try:
        body = resp.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    details = body.get("errorDetails")
    fields = details.get("inputErrors") if isinstance(details, dict) else None
    reasons = [body, *(f for f in (fields if isinstance(fields, list) else []) if isinstance(f, dict))]
    return refusal_words((reason.get(key) for reason in reasons for key in ("message", "description", "code")), text)


def _error_message(resp: httpx.Response, fallback: str) -> str:
    """Read LinkedIn's ``message`` from an error body, else ``fallback``. Never raises."""
    try:
        body = resp.json()
    except ValueError:
        return fallback
    if isinstance(body, dict):
        message = body.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()[:300]
    return fallback


_REST_POSTS_URL = "https://api.linkedin.com/rest/posts"
_EXPIRED_MESSAGE = "LinkedIn connection expired. Reconnect your LinkedIn account in Connections."


def _rest_post_headers(access_token: str) -> dict:
    return {
        "Authorization": f"Bearer {access_token}",
        "LinkedIn-Version": LINKEDIN_API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }


async def _create_rest_post(access_token: str, author: str, commentary: str, content: dict, fallback: str) -> str:
    """Create ONE non-sponsored ``/rest/posts`` post with ``content``. Returns the post URN.

    Shared by Multi-image (Story 28.5) and Poll (Story 28.8); Document
    (Story 28.10) can reuse it. ``author`` is the full author URN. A 401 raises
    the plain reconnect message; any other non-201 carries LinkedIn's
    ``message`` (else ``fallback``). The URN comes from ``x-restli-id`` and may
    be empty when LinkedIn omits the header.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            _REST_POSTS_URL,
            headers=_rest_post_headers(access_token),
            json={
                "author": author,
                "commentary": commentary or "",
                "visibility": "PUBLIC",
                "distribution": {
                    "feedDistribution": "MAIN_FEED",
                    "targetEntities": [],
                    "thirdPartyDistributionChannels": [],
                },
                "lifecycleState": "PUBLISHED",
                "isReshareDisabledByAuthor": False,
                "content": content,
            },
        )
    if resp.status_code == 401:
        raise PlatformError("LinkedIn", 401, _EXPIRED_MESSAGE)
    if resp.status_code != 201:
        raise PlatformError("LinkedIn", resp.status_code, _error_message(resp, fallback))
    return resp.headers.get("x-restli-id", "")


async def create_multi_image_post(
    access_token: str,
    author: str,
    text: str,
    images: list[tuple[str, str | None]],
) -> str:
    """Create ONE non-sponsored LinkedIn MultiImage post (Story 28.5). Returns the post URN.

    ``author`` is the full author URN (``urn:li:person:{id}`` or
    ``urn:li:organization:{id}``). ``images`` is ``[(image_urn, alt_text), ...]``
    in display order; an empty alt text is omitted. Shape verified 2026-11-30
    against the MultiImage API docs: ``POST /rest/posts`` with
    ``content.multiImage.images[{id, altText}]``, 201 with the post id in the
    ``x-restli-id`` header.
    """
    entries = []
    for image_urn, alt_text in images:
        entry = {"id": image_urn}
        if alt_text and alt_text.strip():
            entry["altText"] = alt_text.strip()
        entries.append(entry)
    return await _create_rest_post(
        access_token, author, text, {"multiImage": {"images": entries}}, "multi-image post creation failed"
    )


# Characters LinkedIn's "little" text format reserves in ``commentary``; each is
# escaped with a backslash so a question like "Which tool (if any)?" posts as typed.
_LITTLE_TEXT_RESERVED = frozenset("\\|{}@[]()<>#*_~")


def escape_little_text(text: str) -> str:
    """Escape LinkedIn little text reserved characters in post commentary."""
    return "".join(f"\\{ch}" if ch in _LITTLE_TEXT_RESERVED else ch for ch in (text or ""))


async def create_poll_post(
    access_token: str,
    author: str,
    question: str,
    options: list[str],
    duration: str,
    commentary: str,
) -> str:
    """Create ONE non-sponsored LinkedIn Poll post (Story 28.8). Returns the post URN.

    Shape verified 2026-11-30 against the Poll API docs: ``POST /rest/posts``
    with ``content.poll {question, options[{text}], settings{duration}}``,
    where ``duration`` is ONE_DAY, THREE_DAYS, SEVEN_DAYS, or FOURTEEN_DAYS;
    201 with the post id in ``x-restli-id``. Vote selection stays LinkedIn's
    default (single vote); poll content cannot be updated after creation.
    """
    poll = {
        "question": question,
        "options": [{"text": option} for option in options],
        "settings": {"duration": duration},
    }
    # The commentary is little text; the poll question and options are plain.
    return await _create_rest_post(
        access_token, author, escape_little_text(commentary), {"poll": poll}, "poll post creation failed"
    )


_REST_DOCUMENTS_URL = "https://api.linkedin.com/rest/documents"
# The PUT carries the whole PDF; give it more time than a JSON call.
_DOCUMENT_UPLOAD_TIMEOUT = httpx.Timeout(30.0, write=180.0, read=60.0)


async def upload_document(access_token: str, owner: str, pdf_bytes: bytes) -> str:
    """Upload a PDF to LinkedIn's Documents API (Story 28.10). Returns the document URN.

    Shape verified 2026-11-30 against the Documents API page (li-lms-2026-01 to
    2026-11): ``POST /rest/documents?action=initializeUpload`` with
    ``{"initializeUploadRequest": {"owner": <person or organization URN>}}``
    answers ``{value: {uploadUrl, document}}``; the file then goes to
    ``uploadUrl`` with a PUT (the docs' sample sends the bearer token; no
    SYNCHRONOUS_UPLOAD). Like ``upload_image``, the two calls are one unit:
    an initialized upload that never receives bytes is never posted, so a
    retry simply initializes again. A 401 raises the plain reconnect message;
    other failures carry LinkedIn's ``message`` (403 DOCUMENT_FORBIDDEN for a
    page the member cannot post documents to).
    """
    try:
        async with httpx.AsyncClient(timeout=_DOCUMENT_UPLOAD_TIMEOUT) as client:
            init_resp = await client.post(
                f"{_REST_DOCUMENTS_URL}?action=initializeUpload",
                headers=_rest_post_headers(access_token),
                json={"initializeUploadRequest": {"owner": owner}},
            )
            if init_resp.status_code == 401:
                raise PlatformError("LinkedIn", 401, _EXPIRED_MESSAGE)
            if init_resp.status_code not in (200, 201):
                raise PlatformError(
                    "LinkedIn", init_resp.status_code, _error_message(init_resp, "document initializeUpload failed")
                )
            try:
                body = init_resp.json()
            except ValueError:
                body = None
            value = body.get("value") if isinstance(body, dict) else None
            upload_url = value.get("uploadUrl") if isinstance(value, dict) else None
            document_urn = value.get("document") if isinstance(value, dict) else None
            if not isinstance(upload_url, str) or not upload_url or not isinstance(document_urn, str) or not document_urn:
                raise PlatformError("LinkedIn", 502, "initializeUpload response missing uploadUrl or document URN")
            # The bearer token goes only to a LinkedIn https host.
            if not _is_linkedin_upload_url(upload_url):
                raise PlatformError("LinkedIn", 502, "initializeUpload returned an upload URL outside LinkedIn")

            put_resp = await client.put(
                upload_url,
                content=pdf_bytes,
                headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/pdf"},
            )
            if put_resp.status_code == 401:
                raise PlatformError("LinkedIn", 401, _EXPIRED_MESSAGE)
            if put_resp.status_code not in (200, 201):
                raise PlatformError("LinkedIn", put_resp.status_code, _error_message(put_resp, "document upload failed"))
    except httpx.HTTPError as exc:
        raise PlatformError("LinkedIn", 503, "LinkedIn could not be reached to upload the document") from exc
    return document_urn


def _is_linkedin_upload_url(url: str) -> bool:
    """True for an https URL on linkedin.com or one of its subdomains."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host == "linkedin.com" or host.endswith(".linkedin.com"))


async def get_document_status(access_token: str, document_urn: str) -> str:
    """Read one document's processing ``status`` (Story 28.10). ONE call.

    ``GET /rest/documents/{urn}`` (the URN URL-encoded, as Rest.li 2.0 asks for
    URNs in a path) answers ``status``: PROCESSING, PROCESSING_FAILED,
    AVAILABLE, or WAITING_UPLOAD. Returns the status string ("" when absent).
    """
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{_REST_DOCUMENTS_URL}/{quote(document_urn, safe='')}",
                headers=_rest_post_headers(access_token),
            )
    except httpx.HTTPError as exc:
        # Reported as a transient 503 so the bounded wait checks again.
        raise PlatformError("LinkedIn", 503, "LinkedIn could not be reached to check the document") from exc
    if resp.status_code == 401:
        raise PlatformError("LinkedIn", 401, _EXPIRED_MESSAGE)
    if resp.status_code != 200:
        raise PlatformError("LinkedIn", resp.status_code, _error_message(resp, "document status check failed"))
    try:
        body = resp.json()
    except ValueError:
        return ""
    status = body.get("status") if isinstance(body, dict) else None
    return status if isinstance(status, str) else ""


async def create_document_post(
    access_token: str, author: str, title: str, document_urn: str, commentary: str
) -> str:
    """Create ONE non-sponsored LinkedIn Document post (Story 28.10). Returns the post URN.

    Shape verified 2026-11-30 against the Documents API and Posts API pages:
    ``POST /rest/posts`` with ``content.media {title, id: urn:li:document:...}``,
    201 with the post id in ``x-restli-id``. ``commentary`` is little text and
    is escaped here; the media title is plain.
    """
    return await _create_rest_post(
        access_token,
        author,
        escape_little_text(commentary),
        {"media": {"title": title, "id": document_urn}},
        "document post creation failed",
    )


# ---------------------------------------------------------------------------
# Native video (Story 29.9). Verified 2026-11-30 against the Videos API page
# (updated 2026-03-02, li-lms-2026-01 to 2026-11) and the Posts API page
# (updated 2026-05-13). Thin, one call each.
# ---------------------------------------------------------------------------

_REST_VIDEOS_URL = "https://api.linkedin.com/rest/videos"
# One part PUT carries at most one 4 MB part; give it more time than a JSON call.
_VIDEO_PART_TIMEOUT = httpx.Timeout(30.0, write=120.0, read=60.0)
LINKEDIN_VIDEO_SCOPE_MESSAGE = (
    "LinkedIn did not allow this connection to upload videos. Reconnect LinkedIn in "
    "Connections, then publish again."
)


class LinkedInVideoScopeError(PlatformError):
    """A 403 on a video call whose text names a permission or scope (plain message)."""

    def __init__(self, detail: str = ""):
        super().__init__("LinkedIn", 403, LINKEDIN_VIDEO_SCOPE_MESSAGE)
        self.detail = detail


class LinkedInUploadUrlExpiredError(PlatformError):
    """LinkedIn refused a part because the upload URLs expired (401 on the PUT, or 400 EXPIRED_UPLOAD_URL)."""

    def __init__(self):
        super().__init__("LinkedIn", 410, "the video upload URLs expired")


def _video_call_error(resp: httpx.Response, fallback: str) -> PlatformError:
    """Map a failed ``/rest/videos`` answer: 401 reconnect, 403 naming a permission is the scope error."""
    if resp.status_code == 401:
        return PlatformError("LinkedIn", 401, _EXPIRED_MESSAGE)
    message = _error_message(resp, fallback)
    if resp.status_code == 403:
        lowered = message.lower()
        if "scope" in lowered or "permission" in lowered:
            return LinkedInVideoScopeError(message)
    if resp.status_code == 400 and "EXPIRED_UPLOAD_URL" in (resp.text or "").upper():
        return LinkedInUploadUrlExpiredError()
    return PlatformError("LinkedIn", resp.status_code, message)


async def initialize_video_upload(
    access_token: str, owner: str, file_size_bytes: int, *, thumbnail: bool = False
) -> dict:
    """``POST /rest/videos?action=initializeUpload`` for one feed video. ONE call.

    Sends ``owner`` (person or organization URN), ``fileSizeBytes`` and no
    captions. Returns ``{video, upload_token, expires_at_ms,
    parts: [(first_byte, last_byte, upload_url), ...]}`` in byte order. Every
    upload URL must be https on a ``linkedin.com`` host, else the whole answer
    is refused here, before any byte (or token) goes anywhere.

    ``thumbnail`` (Story 36-8a) asks for a place to upload a cover image; the
    answer then also holds ``thumbnail_url``. It is None when LinkedIn gave
    none, or one outside LinkedIn: the video goes on without a cover.
    """
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{_REST_VIDEOS_URL}?action=initializeUpload",
                headers=_rest_post_headers(access_token),
                json={
                    "initializeUploadRequest": {
                        "owner": owner,
                        "fileSizeBytes": int(file_size_bytes),
                        "uploadCaptions": False,
                        "uploadThumbnail": bool(thumbnail),
                    }
                },
            )
    except httpx.HTTPError as exc:
        raise PlatformError("LinkedIn", 503, "LinkedIn could not be reached to start the video upload") from exc
    if resp.status_code not in (200, 201):
        raise _video_call_error(resp, "video initializeUpload failed")
    try:
        body = resp.json()
    except ValueError:
        body = None
    value = body.get("value") if isinstance(body, dict) else None
    value = value if isinstance(value, dict) else {}
    video = value.get("video")
    instructions = value.get("uploadInstructions")
    if not isinstance(video, str) or not video or not isinstance(instructions, list) or not instructions:
        raise PlatformError("LinkedIn", 502, "initializeUpload response missing the video URN or upload instructions")
    parts: list[tuple[int, int, str]] = []
    for entry in instructions:
        if not isinstance(entry, dict):
            raise PlatformError("LinkedIn", 502, "initializeUpload returned an unreadable upload instruction")
        url = entry.get("uploadUrl")
        first, last = entry.get("firstByte"), entry.get("lastByte")
        if not isinstance(url, str) or not isinstance(first, int) or not isinstance(last, int):
            raise PlatformError("LinkedIn", 502, "initializeUpload returned an unreadable upload instruction")
        if not _is_linkedin_upload_url(url):
            raise PlatformError("LinkedIn", 502, "initializeUpload returned an upload URL outside LinkedIn")
        parts.append((first, last, url))
    parts.sort(key=lambda part: part[0])
    expires = value.get("uploadUrlsExpireAt")
    token = value.get("uploadToken")
    thumbnail_url = value.get("thumbnailUploadUrl")
    usable = isinstance(thumbnail_url, str) and _is_linkedin_upload_url(thumbnail_url)
    return {
        **({"thumbnail_url": thumbnail_url if usable else None} if thumbnail else {}),
        "video": video,
        "upload_token": token if isinstance(token, str) else "",
        "expires_at_ms": (
            int(expires)
            if isinstance(expires, (int, float)) and not isinstance(expires, bool) and math.isfinite(expires)
            else None
        ),
        "parts": parts,
    }


async def upload_video_part(upload_url: str, data: bytes) -> str:
    """PUT one part to its pre-signed upload URL. ONE call. Returns the part's ETag.

    The Videos API sample sends no Authorization header to the upload URL (it
    is pre-signed), so no token is sent here at all; the host is checked
    again anyway. A 401, or a 400 naming EXPIRED_UPLOAD_URL, means the URLs
    expired (``LinkedInUploadUrlExpiredError``); so does a 403, since a
    pre-signed URL that refuses its own upload can never be used again. Any 2xx
    is accepted. The ETag header is returned
    without surrounding quotes, as ``finalizeUpload`` expects.
    """
    if not _is_linkedin_upload_url(upload_url):
        raise PlatformError("LinkedIn", 502, "refused to send a video part outside LinkedIn")
    try:
        async with httpx.AsyncClient(timeout=_VIDEO_PART_TIMEOUT) as client:
            resp = await client.put(
                upload_url, content=data, headers={"Content-Type": "application/octet-stream"}
            )
    except httpx.TransportError:
        raise
    except httpx.HTTPError as exc:
        raise PlatformError("LinkedIn", 503, "LinkedIn could not be reached to upload the video") from exc
    if resp.status_code in (401, 403):
        raise LinkedInUploadUrlExpiredError()
    if not 200 <= resp.status_code < 300:
        raise _video_call_error(resp, "video part upload failed")
    etag = (resp.headers.get("etag") or "").strip()
    if etag.startswith("W/"):
        etag = etag[2:]
    etag = etag.strip('"')
    if not etag:
        raise PlatformError("LinkedIn", 502, "the video part upload returned no ETag")
    return etag


async def upload_video_thumbnail(upload_url: str, data: bytes) -> None:
    """PUT the cover image to its pre-signed upload URL. ONE call (Story 36-8a).

    Videos API page (checked 2026-12-28): the binary with
    ``media-type-family: STILLIMAGE``, before ``finalizeUpload``. Like a video
    part, it carries no Authorization header and only goes to LinkedIn.
    """
    if not _is_linkedin_upload_url(upload_url):
        raise PlatformError("LinkedIn", 502, "refused to send a video cover outside LinkedIn")
    async with httpx.AsyncClient(timeout=_VIDEO_PART_TIMEOUT) as client:
        resp = await client.put(
            upload_url,
            content=data,
            headers={"Content-Type": "application/octet-stream", "media-type-family": "STILLIMAGE"},
        )
    if not 200 <= resp.status_code < 300:
        raise PlatformError("LinkedIn", resp.status_code, "video cover upload failed")


async def finalize_video_upload(access_token: str, video_urn: str, upload_token: str, part_ids: list[str]) -> None:
    """``POST /rest/videos?action=finalizeUpload`` with the part ETags in upload order. ONE call."""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{_REST_VIDEOS_URL}?action=finalizeUpload",
                headers=_rest_post_headers(access_token),
                json={
                    "finalizeUploadRequest": {
                        "video": video_urn,
                        "uploadToken": upload_token or "",
                        "uploadedPartIds": list(part_ids),
                    }
                },
            )
    except httpx.HTTPError as exc:
        raise PlatformError("LinkedIn", 503, "LinkedIn could not be reached to finish the video upload") from exc
    if resp.status_code not in (200, 201, 204):
        raise _video_call_error(resp, "video finalizeUpload failed")


async def get_video_status(access_token: str, video_urn: str) -> tuple[str, str]:
    """``GET /rest/videos/{urn}``. ONE call. Returns ``(status, processingFailureReason)``.

    Status is PROCESSING, PROCESSING_FAILED, AVAILABLE or WAITING_UPLOAD
    ("" when absent). Transport failures propagate as ``httpx`` errors so the
    caller can keep waiting; any other ``httpx`` failure (a body that cannot
    be decoded, too many redirects) reads as a temporary 503.
    """
    headers = {
        "Authorization": f"Bearer {access_token}",
        "LinkedIn-Version": LINKEDIN_API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{_REST_VIDEOS_URL}/{quote(video_urn, safe='')}", headers=headers)
    except httpx.TransportError:
        raise
    except httpx.HTTPError as exc:
        raise PlatformError("LinkedIn", 503, "video status check failed") from exc
    if resp.status_code != 200:
        raise _video_call_error(resp, "video status check failed")
    try:
        body = resp.json()
    except ValueError:
        return "", ""
    if not isinstance(body, dict):
        return "", ""
    status = body.get("status")
    reason = body.get("processingFailureReason")
    return (status if isinstance(status, str) else ""), (reason if isinstance(reason, str) else "")


async def create_video_post(access_token: str, author: str, title: str, video_urn: str, commentary: str) -> str:
    """Create ONE non-sponsored LinkedIn video post (Story 29.9). Returns the post URN.

    ``POST /rest/posts`` with ``content.media {title, id: urn:li:video:...}``,
    201 with the post id in ``x-restli-id`` (Posts API sample). ``commentary``
    is little text and is escaped here; the media title is plain.
    """
    media: dict = {"id": video_urn}
    if title and title.strip():
        media["title"] = title.strip()
    return await _create_rest_post(
        access_token, author, escape_little_text(commentary), {"media": media}, "video post creation failed"
    )


async def create_ugc_post(access_token: str, blog_html: str, linkedin_text: str, org_id: str | None = None) -> str:
    """Create a LinkedIn UGC post. Returns the post URN.

    When org_id is provided, posts as urn:li:organization:{org_id} and skips the /v2/userinfo call.
    When org_id is None, posts as the authenticated user's personal profile.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        if org_id is not None:
            author = f"urn:li:organization:{org_id}"
        else:
            with nothing_public_yet():
                sub = await _get_linkedin_author_urn(access_token, client)
            author = f"urn:li:person:{sub}"

        post_resp = await client.post(
            "https://api.linkedin.com/v2/ugcPosts",
            headers={
                "Authorization": f"Bearer {access_token}",
                "LinkedIn-Version": LINKEDIN_API_VERSION,
                "Content-Type": "application/json",
                "X-Restli-Protocol-Version": "2.0.0",
            },
            json={
                "author": author,
                "lifecycleState": "PUBLISHED",
                "specificContent": {
                    "com.linkedin.ugc.ShareContent": {
                        "shareCommentary": {"text": linkedin_text or ""},
                        "shareMediaCategory": "NONE",
                    }
                },
                "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
            },
        )
    if post_resp.status_code == 401:
        raise PlatformError("LinkedIn", 401, "LinkedIn connection expired - reconnect your LinkedIn account in Connections")
    if post_resp.status_code not in (200, 201):
        raise PlatformError(
            "LinkedIn", post_resp.status_code, _error_message(post_resp, "UGC post failed")
        )
    return post_resp.headers.get("x-restli-id", "")


async def get_user_name(access_token: str) -> str:
    """Fetch the authenticated LinkedIn user's display name via /v2/me (r_basicprofile)."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            "https://api.linkedin.com/v2/me",
            headers={"Authorization": f"Bearer {access_token}", "LinkedIn-Version": LINKEDIN_API_VERSION},
        )
    if resp.status_code != 200:
        return "unknown"
    data = resp.json()
    first = data.get("localizedFirstName", "")
    last = data.get("localizedLastName", "")
    return f"{first} {last}".strip() or "unknown"
