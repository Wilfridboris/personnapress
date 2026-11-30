import httpx

from app.core.config import settings
from app.core.exceptions import PlatformError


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
        raise PlatformError("X", resp.status_code, resp.json().get("detail", "tweet creation failed"))
    tweet_id = resp.json().get("data", {}).get("id", "")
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
        raise PlatformError("X", resp.status_code, resp.json().get("detail", "poll creation failed"))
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
        raise PlatformError("X", resp.status_code, resp.json().get("detail", "tweet with media creation failed"))
    tweet_id = resp.json().get("data", {}).get("id", "")
    if not tweet_id:
        raise PlatformError("X", 201, "tweet created but response missing data.id")
    return tweet_id


async def create_tweet_with_media_ids(access_token: str, text: str, media_ids: list[str]) -> str:
    """Post one tweet attaching several uploaded images (Story 28.4). Returns the tweet ID.

    One X v2 call: ``POST /2/tweets`` with ``media.media_ids``. X attaches the
    media "in the order given" (Create Post reference, checked 2026-11-30), so
    the caller passes the ids in ``media_refs`` order. X allows up to 4 photos
    per post; the count is validated before this call. Mirrors ``create_tweet``'s
    status handling and ``data.id`` extraction.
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
                "media": {"media_ids": list(media_ids)},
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
        raise PlatformError("X", resp.status_code, str(detail))
    data = body.get("data")
    tweet_id = data.get("id", "") if isinstance(data, dict) else ""
    if not tweet_id:
        raise PlatformError("X", 201, "multi-image post created but response missing data.id")
    return tweet_id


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
