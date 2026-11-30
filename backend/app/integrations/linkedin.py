import httpx

from app.core.config import settings
from app.core.exceptions import PlatformError


async def exchange_code_for_token(code: str, redirect_uri: str) -> dict:
    """Exchange OAuth code for access token. Returns {"access_token": str, "scope": str}."""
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
    return {"access_token": token, "scope": data.get("scope") or ""}


async def _get_linkedin_author_urn(access_token: str, client: httpx.AsyncClient) -> str:
    """Fetch the authenticated user's person ID from /v2/me (r_basicprofile)."""
    resp = await client.get(
        "https://api.linkedin.com/v2/me",
        headers={"Authorization": f"Bearer {access_token}", "LinkedIn-Version": "202602"},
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
                "LinkedIn-Version": "202602",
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
                "LinkedIn-Version": "202602",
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
            raise PlatformError("LinkedIn", resp.status_code, resp.json().get("message", "image post creation failed"))
        return resp.headers.get("x-restli-id", "")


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
        "LinkedIn-Version": "202602",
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


async def create_ugc_post(access_token: str, blog_html: str, linkedin_text: str, org_id: str | None = None) -> str:
    """Create a LinkedIn UGC post. Returns the post URN.

    When org_id is provided, posts as urn:li:organization:{org_id} and skips the /v2/userinfo call.
    When org_id is None, posts as the authenticated user's personal profile.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        if org_id is not None:
            author = f"urn:li:organization:{org_id}"
        else:
            sub = await _get_linkedin_author_urn(access_token, client)
            author = f"urn:li:person:{sub}"

        post_resp = await client.post(
            "https://api.linkedin.com/v2/ugcPosts",
            headers={
                "Authorization": f"Bearer {access_token}",
                "LinkedIn-Version": "202602",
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
            "LinkedIn", post_resp.status_code, post_resp.json().get("message", "UGC post failed")
        )
    return post_resp.headers.get("x-restli-id", "")


async def get_user_name(access_token: str) -> str:
    """Fetch the authenticated LinkedIn user's display name via /v2/me (r_basicprofile)."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            "https://api.linkedin.com/v2/me",
            headers={"Authorization": f"Bearer {access_token}", "LinkedIn-Version": "202602"},
        )
    if resp.status_code != 200:
        return "unknown"
    data = resp.json()
    first = data.get("localizedFirstName", "")
    last = data.get("localizedLastName", "")
    return f"{first} {last}".strip() or "unknown"
