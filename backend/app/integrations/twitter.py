from typing import Optional

import httpx

from app.core.config import settings
from app.core.exceptions import PlatformError, refusal_words


async def refresh_access_token(refresh_token: str) -> dict:
    """Use the stored refresh token to obtain a new access + refresh token pair."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            "https://api.twitter.com/2/oauth2/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": settings.X_CLIENT_ID,
            },
            auth=(settings.X_CLIENT_ID, settings.X_CLIENT_SECRET),
        )
    if resp.status_code != 200:
        try:
            detail = resp.json().get("error_description", "token refresh failed")
        except ValueError:
            detail = "token refresh failed"
        raise PlatformError("X", resp.status_code, detail)
    try:
        tokens = resp.json()
    except ValueError:
        raise PlatformError("X", 200, "token refresh returned non-JSON response")
    if "access_token" not in tokens:
        raise PlatformError("X", 200, "token refresh returned no access_token")
    return tokens


async def exchange_code_for_tokens(
    code: str,
    code_verifier: str,
    redirect_uri: str,
) -> dict:
    """Exchange PKCE code for access + refresh tokens."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            "https://api.twitter.com/2/oauth2/token",
            data={
                "code": code,
                "grant_type": "authorization_code",
                "client_id": settings.X_CLIENT_ID,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            },
            auth=(settings.X_CLIENT_ID, settings.X_CLIENT_SECRET),
        )
    if resp.status_code != 200:
        raise PlatformError("X", resp.status_code, resp.json().get("error_description", "token exchange failed"))
    return resp.json()


def _created_tweet_id(resp: httpx.Response) -> str:
    """The id of the tweet X just made, or "" when its answer does not say."""
    try:
        data = resp.json().get("data") or {}
        return data.get("id") or ""
    except (ValueError, AttributeError):
        return ""


async def create_tweet(
    access_token: str,
    text: str,
    in_reply_to_tweet_id: str | None = None,
) -> str:
    """Post a tweet. Returns the tweet ID.

    When ``in_reply_to_tweet_id`` is given, the tweet is posted as a reply to that
    tweet via the X v2 ``reply`` object, which is how a thread is chained (each
    post replies to the prior one). The kwarg is optional so the positional feed
    callers are unaffected and the body is byte-for-byte unchanged when it is None.
    """
    body: dict = {"text": text or ""}
    if in_reply_to_tweet_id:
        body["reply"] = {"in_reply_to_tweet_id": in_reply_to_tweet_id}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.twitter.com/2/tweets",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=body,
        )
    if resp.status_code == 429:
        raise PlatformError("X", 429, "rate limit exceeded, please retry later")
    if resp.status_code == 401:
        raise PlatformError("X", 401, "X connection expired - reconnect your X account in Connections")
    if resp.status_code != 201:
        raise _tweet_refused(resp, text)
    tweet_id = _created_tweet_id(resp)
    if not tweet_id:
        raise PlatformError("X", 201, "tweet created but response missing data.id")
    return tweet_id


async def create_poll_tweet(
    access_token: str,
    text: str,
    options: list[str],
    duration_minutes: int,
) -> str:
    """Post a poll tweet (question + options + duration). Returns the tweet ID.

    One X v2 API call: POST /2/tweets with a ``poll`` object carrying the option
    strings and the duration in minutes. The question is the tweet ``text``.
    Mirrors ``create_tweet``'s status handling and data.id extraction. X owns the
    per-option and duration-range rules; a rejection surfaces as a PlatformError.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.twitter.com/2/tweets",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json={
                "text": text or "",
                "poll": {
                    "options": options,
                    "duration_minutes": duration_minutes,
                },
            },
        )
    if resp.status_code == 429:
        raise PlatformError("X", 429, "rate limit exceeded, please retry later")
    if resp.status_code == 401:
        raise PlatformError("X", 401, "X connection expired - reconnect your X account in Connections")
    if resp.status_code != 201:
        raise PlatformError("X", resp.status_code, _x_error_detail(resp, "poll creation failed"))
    tweet_id = resp.json().get("data", {}).get("id", "")
    if not tweet_id:
        raise PlatformError("X", 201, "poll created but response missing data.id")
    return tweet_id


async def upload_media(access_token: str, image_bytes: bytes, mime_type: str = "image/jpeg") -> str:
    """Upload image to X via v2 INIT/APPEND/FINALIZE chunked upload. Returns media_id string."""
    chunk_size = 1_048_576  # 1 MB
    headers = {"Authorization": f"Bearer {access_token}"}

    async with httpx.AsyncClient(timeout=30.0) as client:
        # INIT — separate v2 endpoint, JSON body
        init_resp = await client.post(
            "https://api.x.com/2/media/upload/initialize",
            headers=headers,
            json={
                "media_type": mime_type,
                "total_bytes": len(image_bytes),
                "media_category": "tweet_image",
            },
        )
        if init_resp.status_code not in (200, 201):
            raise PlatformError("X", init_resp.status_code, f"media upload INIT failed: {init_resp.text[:200]}")
        media_id = init_resp.json().get("data", {}).get("id", "")
        if not media_id:
            raise PlatformError("X", init_resp.status_code, f"media upload INIT response missing data.id: {init_resp.text[:200]}")

        # APPEND — media_id now in the path, segment_index as integer
        for segment_index, offset in enumerate(range(0, len(image_bytes), chunk_size)):
            chunk = image_bytes[offset : offset + chunk_size]
            append_resp = await client.post(
                f"https://api.x.com/2/media/upload/{media_id}/append",
                headers=headers,
                data={"segment_index": segment_index},
                files={"media": chunk},
            )
            if append_resp.status_code not in (200, 204):
                raise PlatformError("X", append_resp.status_code, f"media upload APPEND segment {segment_index} failed")

        # FINALIZE — media_id in the path, no body needed
        finalize_resp = await client.post(
            f"https://api.x.com/2/media/upload/{media_id}/finalize",
            headers=headers,
        )
        if finalize_resp.status_code not in (200, 201):
            raise PlatformError("X", finalize_resp.status_code, f"media upload FINALIZE failed: {finalize_resp.text[:200]}")

    return media_id


async def create_tweet_with_media(access_token: str, text: str, media_id: str) -> str:
    """Post a tweet with an attached image. Returns the tweet ID."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.twitter.com/2/tweets",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json={
                "text": text or "",
                "media": {"media_ids": [media_id]},
            },
        )
    if resp.status_code == 429:
        raise PlatformError("X", 429, "rate limit exceeded, please retry later")
    if resp.status_code != 201:
        raise _tweet_refused(resp, text)
    tweet_id = _created_tweet_id(resp)
    if not tweet_id:
        raise PlatformError("X", 201, "tweet created but response missing data.id")
    return tweet_id


class XPreviewRefusedError(PlatformError):
    """X refused a post in a way its video cover can explain (``media.preview_media_id``, Story 36-8a).

    Raised only for a definite 4xx, so nothing was posted.
    """


def _names_the_cover(status: int, body: dict, text: str) -> bool:
    """True when X's own words name the cover, or a 400 is about the media of a post that has one.

    Only ``detail``, ``title`` and ``errors[].message`` are read, without the
    post text X may repeat in them. Expired media is the video, not the cover.
    408 is an unknown outcome, never a refusal.
    """
    if not 400 <= status < 500 or status == 408:
        return False
    errors = body.get("errors")
    errors = [error for error in errors if isinstance(error, dict)] if isinstance(errors, list) else []
    said = " ".join(
        part for part in (body.get("detail"), body.get("title"), *(error.get("message") for error in errors))
        if isinstance(part, str)
    )
    if text and text.strip():
        said = said.replace(text, " ").replace(text.strip(), " ")
    said = said.lower()
    return "preview" in said or (status == 400 and "media" in said and "expired" not in said)


async def create_tweet_with_media_ids(
    access_token: str, text: str, media_ids: list[str], *, preview_media_id: Optional[str] = None
) -> str:
    """Post one tweet attaching several uploaded images (Story 28.4). Returns the tweet ID.

    One X v2 call: ``POST /2/tweets`` with ``media.media_ids``. X attaches the
    media "in the order given" (Create Post reference, checked 2026-11-30), so
    the caller passes the ids in ``media_refs`` order. X allows up to 4 photos
    per post; the count is validated before this call. Mirrors ``create_tweet``'s
    status handling and ``data.id`` extraction.

    ``preview_media_id`` (Story 36-8a) is an uploaded image shown as the
    video's cover (Create Post reference, checked 2026-12-28). It is sent only
    when given.
    """
    media: dict = {"media_ids": list(media_ids)}
    if preview_media_id:
        media["preview_media_id"] = preview_media_id
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.twitter.com/2/tweets",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json={
                "text": text or "",
                "media": media,
            },
        )
    if resp.status_code == 429:
        raise PlatformError("X", 429, "rate limit exceeded, please retry later")
    if resp.status_code == 401:
        raise PlatformError("X", 401, "X connection expired - reconnect your X account in Connections")
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        body = {}
    if resp.status_code != 201:
        errors = body.get("errors")
        first_error = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
        detail = (
            body.get("detail")
            or body.get("title")
            or first_error.get("message")
            or "multi-image post creation failed"
        )
        if preview_media_id and _names_the_cover(resp.status_code, body, text or ""):
            raise XPreviewRefusedError("X", resp.status_code, str(detail))
        raise PlatformError("X", resp.status_code, str(detail))
    data = body.get("data")
    tweet_id = data.get("id", "") if isinstance(data, dict) else ""
    if not tweet_id:
        raise PlatformError("X", 201, "multi-image post created but response missing data.id")
    return tweet_id


# ---------------------------------------------------------------------------
# X video (Story 29.8): thin, single-call functions for the chunked v2 upload.
# Verified 2026-11-30 against docs.x.com (chunked upload guide; initialize,
# append, finalize and status references, spec 2.175; no page dates shown):
#   POST /2/media/upload/initialize   JSON {media_type, total_bytes, media_category}
#   POST /2/media/upload/{id}/append  multipart segment_index (0 to 9999) + media
#   POST /2/media/upload/{id}/finalize
#   GET  /2/media/upload?command=STATUS&media_id={id}
# Every call needs the OAuth 2.0 user scope ``media.write`` (already requested
# by the X connection). The token is sent in the Authorization header only.
# ---------------------------------------------------------------------------

X_MEDIA_UPLOAD_BASE = "https://api.x.com/2/media/upload"
X_VIDEO_MEDIA_CATEGORY = "tweet_video"

X_MEDIA_SCOPE_MESSAGE = (
    "X did not allow PersonPress to upload this video. Reconnect X in Connections "
    "so PersonPress can upload media for you, then publish again."
)


# Words in a 403 body that point at the token's permissions rather than at the
# media or the account (live verification: X's exact wording is not documented).
_SCOPE_WORDS = ("scope", "media.write", "permission", "not permitted", "unsupported-authentication", "client-forbidden")


def _is_scope_refusal(resp: httpx.Response, detail: str) -> bool:
    """True when a 403 reads as a missing permission (scope), not a media or account refusal."""
    text = detail.lower()
    try:
        body = resp.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        text = f"{text} {str(body.get('type') or '').lower()} {str(body.get('title') or '').lower()}"
    return any(word in text for word in _SCOPE_WORDS)


class XMediaScopeError(PlatformError):
    """A media upload call refused with 403 for a missing permission (``media.write``).

    The message is plain ("reconnect X"); the X detail is kept in ``detail`` for
    the logs only.
    """

    code = "x_media_scope"

    def __init__(self, detail: str = ""):
        super().__init__("X", 403, X_MEDIA_SCOPE_MESSAGE)
        self.detail = detail


def _x_error_detail(resp: httpx.Response, fallback: str) -> str:
    """Read X's error text from either body shape (Problem ``detail``/``title`` or ``errors[0]``)."""
    try:
        body = resp.json()
    except ValueError:
        return fallback
    if not isinstance(body, dict):
        return fallback
    errors = body.get("errors")
    first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    detail = (
        body.get("detail")
        or body.get("title")
        or first.get("detail")
        or first.get("message")
        or body.get("message")
        or fallback
    )
    return str(detail)[:300]


def _tweet_refused(resp: httpx.Response, text: str) -> PlatformError:
    """The refusal of a tweet, with every reason X gave.

    The reason is often only in ``errors``, under a ``detail`` that says no more
    than "One or more parameters to your request was invalid."
    """
    message = _x_error_detail(resp, "tweet creation failed")
    try:
        body = resp.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    errors = body.get("errors")
    reasons = [body, *(e for e in (errors if isinstance(errors, list) else []) if isinstance(e, dict))]
    words = refusal_words((reason.get(key) for reason in reasons for key in ("title", "detail", "message")), text)
    if "duplicate" in words.lower() and "duplicate" not in message.lower():
        message = words[:300]  # The card tells the person that the post is there already.
    return PlatformError("X", resp.status_code, message, words)


def _raise_media_error(resp: httpx.Response, fallback: str) -> None:
    """Raise the PlatformError for a refused media upload call (never returns)."""
    if resp.status_code == 403:
        detail = _x_error_detail(resp, fallback)
        if _is_scope_refusal(resp, detail):
            raise XMediaScopeError(detail)
        raise PlatformError("X", 403, detail)
    if resp.status_code == 401:
        raise PlatformError("X", 401, "X connection expired - reconnect your X account in Connections")
    if resp.status_code == 429:
        raise PlatformError("X", 429, "rate limit exceeded, please retry later")
    raise PlatformError("X", resp.status_code, _x_error_detail(resp, fallback))


def _media_data(resp: httpx.Response, what: str) -> dict:
    try:
        body = resp.json()
    except ValueError:
        raise PlatformError("X", resp.status_code, f"{what} returned an unreadable response")
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise PlatformError("X", resp.status_code, f"{what} response missing data")
    return data


async def initialize_video_upload(access_token: str, total_bytes: int, media_type: str) -> dict:
    """INITIALIZE one ``tweet_video`` upload. Returns ``{"media_id", "expires_after_secs"}``."""
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{X_MEDIA_UPLOAD_BASE}/initialize",
            headers={"Authorization": f"Bearer {access_token}"},
            json={
                "media_type": media_type,
                "total_bytes": int(total_bytes),
                "media_category": X_VIDEO_MEDIA_CATEGORY,
            },
        )
    if resp.status_code not in (200, 201):
        _raise_media_error(resp, "video upload initialize failed")
    data = _media_data(resp, "video upload initialize")
    media_id = str(data.get("id") or "")
    if not media_id:
        raise PlatformError("X", resp.status_code, "video upload initialize response missing data.id")
    return {"media_id": media_id, "expires_after_secs": data.get("expires_after_secs")}


async def append_video_segment(access_token: str, media_id: str, segment_index: int, data: bytes) -> None:
    """APPEND one segment (multipart ``segment_index`` + ``media``). Re-sending an index replaces it."""
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            f"{X_MEDIA_UPLOAD_BASE}/{media_id}/append",
            headers={"Authorization": f"Bearer {access_token}"},
            data={"segment_index": str(int(segment_index))},
            files={"media": ("segment", data, "application/octet-stream")},
        )
    if resp.status_code not in (200, 204):
        _raise_media_error(resp, f"video upload append segment {segment_index} failed")


def _processing_info(data: dict) -> Optional[dict]:
    info = data.get("processing_info")
    return dict(info) if isinstance(info, dict) else None


async def finalize_video_upload(access_token: str, media_id: str) -> dict:
    """FINALIZE the upload. Returns ``{"media_id", "processing_info"}`` (None when X needs no processing)."""
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{X_MEDIA_UPLOAD_BASE}/{media_id}/finalize",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resp.status_code not in (200, 201):
        _raise_media_error(resp, "video upload finalize failed")
    data = _media_data(resp, "video upload finalize")
    return {"media_id": str(data.get("id") or media_id), "processing_info": _processing_info(data)}


async def get_video_upload_status(access_token: str, media_id: str) -> Optional[dict]:
    """ONE STATUS read. Returns ``processing_info`` (``state``, ``check_after_secs``,
    ``progress_percent``), or None when X reports none (the media is usable)."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            X_MEDIA_UPLOAD_BASE,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"command": "STATUS", "media_id": media_id},
        )
    if resp.status_code != 200:
        _raise_media_error(resp, "video upload status read failed")
    return _processing_info(_media_data(resp, "video upload status"))


async def get_user_handle(access_token: str) -> str:
    """Fetch the authenticated user's Twitter handle."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            "https://api.twitter.com/2/users/me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resp.status_code != 200:
        return "unknown"
    return resp.json().get("data", {}).get("username", "unknown")
