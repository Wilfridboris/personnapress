"""Meta Graph API integration (Instagram, Facebook Page, Threads).

Instagram and Facebook Page use graph.facebook.com/v25.0.
Threads uses graph.threads.com/v1.0 (a separate host per the official Threads API).
"""
import asyncio
import json
import logging
from typing import Literal, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.core.config import settings
from app.core.exceptions import PlatformError
from app.core.sentry import error_place, unrecorded_requests
from app.integrations.public_request import nothing_public_yet

logger = logging.getLogger(__name__)

META_API_VERSION = "v25.0"
META_GRAPH_BASE = f"https://graph.facebook.com/{META_API_VERSION}"
THREADS_GRAPH_BASE = "https://graph.threads.com/v1.0"


def _bearer(access_token: str) -> dict[str, str]:
    """Send a Graph token in the Authorization header, never in the URL (FN-2).

    httpx and error messages print the full request URL; a header stays out
    of both. Graph API reads (graph.facebook.com) accept a Bearer token
    (Instagram Content Publishing docs). Token-exchange calls and the Threads
    host still take the token as a parameter.
    """
    return {"Authorization": f"Bearer {access_token}"}


def _strip_access_token(url: str) -> str:
    """Drop any ``access_token`` from a Graph ``paging.next`` URL before following it."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "access_token"]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))

# Instagram permission names for the Facebook Login for Business flow (Story 28.1,
# resolves OQ-4). Verified 2026-11-30 against
# https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/overview
# and https://developers.facebook.com/docs/instagram-platform/content-publishing .
# PersonPress connects through Facebook Login (config_id on the facebook.com dialog),
# whose permission family is instagram_*. The January 27, 2025 deprecation renamed only the
# Instagram Login scopes (business_basic and friends) to instagram_business_*, see
# https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login .
# These names are therefore current, not deprecated. Do not switch them to
# instagram_business_*: those names belong to Instagram Login and would break this flow.
FACEBOOK_LOGIN_INSTAGRAM_PERMISSIONS: frozenset[str] = frozenset(
    {"instagram_basic", "instagram_content_publish"}
)
# Prefix used only by the Instagram Login (instagram.com) flow. Never valid here.
INSTAGRAM_LOGIN_PERMISSION_PREFIX = "instagram_business_"


def _extract_error(resp: httpx.Response) -> str:
    """Extract a human-readable error message from a Meta API error response."""
    try:
        body = resp.json()
        return body.get("error", {}).get("message", resp.text[:200])
    except Exception:
        return resp.text[:200]


def _graph_code_of(resp: httpx.Response) -> Optional[int]:
    """The Graph ``error.code`` of a failed response, or None."""
    try:
        body = resp.json()
        error = body.get("error") if isinstance(body, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        return int(code) if code is not None and not isinstance(code, bool) else None
    except Exception:
        return None


def _graph_error(platform: str, resp: httpx.Response) -> PlatformError:
    """A ``PlatformError`` carrying the Graph ``error.code`` as ``graph_code`` (Story 34-33).

    Meta reports an expired or revoked token as HTTP 400 with OAuthException
    code 190; keeping the code lets the publisher mark the connection signed out.
    """
    return _with_graph_error(PlatformError(platform, resp.status_code, _extract_error(resp)), resp)


def _with_graph_error(err: PlatformError, resp: httpx.Response) -> PlatformError:
    """Keep on ``err`` what Graph itself said, whatever plain message or status ``err`` has.

    ``graph_code`` (unless the error already has one), ``is_transient`` and
    ``graph_text``: they tell a clear refusal from an answer that leaves open
    whether the post was made (``publish_dispatch.is_outcome_unknown``).
    """
    error = _json_dict(resp).get("error")
    if getattr(err, "graph_code", None) is None:
        err.graph_code = _graph_code_of(resp)
    err.is_transient = isinstance(error, dict) and error.get("is_transient") is True
    err.graph_text = _graph_error_text(resp)
    return err


async def exchange_code_for_short_lived_token(code: str, redirect_uri: str) -> str:
    """Exchange an OAuth authorization code for a short-lived user access token."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/oauth/access_token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": settings.META_APP_ID,
                "client_secret": settings.META_APP_SECRET,
                "redirect_uri": redirect_uri,
            },
        )
    if resp.status_code != 200:
        body = resp.json() if resp.content else {}
        detail = body.get("error", {}).get("message") or "token exchange failed"
        raise PlatformError("Meta", resp.status_code, detail)
    token = resp.json().get("access_token")
    if not token:
        raise PlatformError("Meta", 200, "token exchange returned no access_token")
    return token


async def exchange_short_lived_for_long_lived_token(short_lived_token: str) -> str:
    """Exchange a short-lived user token for a 60-day long-lived token."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        with unrecorded_requests():  # The token is in the address.
            resp = await client.get(
                f"{META_GRAPH_BASE}/oauth/access_token",
                params={
                    "grant_type": "fb_exchange_token",
                    "client_id": settings.META_APP_ID,
                    "client_secret": settings.META_APP_SECRET,
                    "fb_exchange_token": short_lived_token,
                },
            )
    if resp.status_code != 200:
        body = resp.json() if resp.content else {}
        detail = body.get("error", {}).get("message") or "long-lived token exchange failed"
        raise PlatformError("Meta", resp.status_code, detail)
    token = resp.json().get("access_token")
    if not token:
        raise PlatformError("Meta", 200, "long-lived token exchange returned no access_token")
    return token


async def renew_long_lived_user_token(token: str) -> str:
    """Renew an expiring Facebook long-lived user token (valid 60 days).

    Page-level tokens derived from long-lived user tokens do NOT expire,
    so this function is not used in the current publish flow. It is provided
    for future use if user-level token storage is added.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        with unrecorded_requests():  # The token is in the address.
            resp = await client.get(
                f"{META_GRAPH_BASE}/oauth/access_token",
                params={
                    "grant_type": "fb_exchange_token",
                    "client_id": settings.META_APP_ID,
                    "client_secret": settings.META_APP_SECRET,
                    "fb_exchange_token": token,
                },
            )
    if resp.status_code != 200:
        try:
            body = resp.json() if resp.content else {}
            detail = body.get("error", {}).get("message") or "Facebook token renewal failed"
        except Exception:
            detail = resp.text[:200] or "Facebook token renewal failed"
        raise PlatformError("Meta", resp.status_code, detail)
    new_token = resp.json().get("access_token")
    if not new_token:
        raise PlatformError("Meta", 200, "Facebook token renewal returned no access_token")
    return new_token


async def discover_accounts(long_lived_user_token: str) -> list[dict]:
    """Discover Facebook Pages and linked Instagram Business Accounts.

    Returns the raw list of pages from /me/accounts with nested instagram_business_account fields.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"{META_GRAPH_BASE}/me/accounts",
            params={
                "fields": "instagram_business_account{id,username},name,id,access_token",
            },
            headers=_bearer(long_lived_user_token),
        )
    if resp.status_code != 200:
        body = resp.json() if resp.content else {}
        detail = body.get("error", {}).get("message") or "account discovery failed"
        raise PlatformError("Meta", resp.status_code, detail)
    return resp.json().get("data", [])


async def _ready_instagram_feed_container(
    instagram_user_id: str,
    page_access_token: str,
    image_url: str,
    caption: str,
) -> str:
    """Create the container of a feed image post and wait until it is ready. Returns its id."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{instagram_user_id}/media",
            data={
                "image_url": image_url,
                "caption": caption or "",
                "access_token": page_access_token,
            },
        )
    if resp.status_code != 200:
        raise _graph_error("instagram", resp)
    container_id = resp.json().get("id", "")
    if not container_id:
        raise PlatformError("instagram", 200, "media container creation returned no id")

    for attempt in range(6):
        if attempt > 0:
            await asyncio.sleep(10)
        async with httpx.AsyncClient(timeout=15.0) as client:
            status_resp = await client.get(
                f"{META_GRAPH_BASE}/{container_id}",
                params={"fields": "status_code"},
                headers=_bearer(page_access_token),
            )
        if status_resp.status_code != 200:
            raise _graph_error("instagram", status_resp)
        status_code = status_resp.json().get("status_code", "")
        if status_code == "FINISHED":
            break
        if status_code in ("ERROR", "EXPIRED"):
            raise PlatformError("instagram", 422, f"container processing failed: {status_code}")
    else:
        raise PlatformError("instagram", 408, "instagram container processing timed out after 50s")
    return container_id


async def publish_instagram_feed_post(
    instagram_user_id: str,
    page_access_token: str,
    image_url: str,
    caption: str,
) -> str:
    """Create and publish an Instagram feed image post. Returns the published media_id."""
    with nothing_public_yet():
        container_id = await _ready_instagram_feed_container(
            instagram_user_id, page_access_token, image_url, caption
        )

    async with httpx.AsyncClient(timeout=15.0) as client:
        pub_resp = await client.post(
            f"{META_GRAPH_BASE}/{instagram_user_id}/media_publish",
            data={"creation_id": container_id, "access_token": page_access_token},
        )
    if pub_resp.status_code != 200:
        raise _graph_error("instagram", pub_resp)
    media_id = _json_dict(pub_resp).get("id", "")
    if not media_id:
        raise PlatformError("instagram", 200, "media_publish returned no id")
    return media_id


# Instagram Carousel (Story 28.3). Verified 2026-11-30 against
# https://developers.facebook.com/docs/instagram-platform/content-publishing and
# https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media :
# children are image containers with is_carousel_item=true (no caption; alt_text
# up to 1,000 characters is supported on carousel images); the parent takes
# media_type=CAROUSEL, children (comma-separated ids; the app caps a carousel at
# 10, INSTAGRAM_CAROUSEL_RANGE) and the caption;
# the parent is published with media_publish(creation_id). Each function below is
# a thin step: ONE external call, no polling, no retries, no state.

async def create_instagram_carousel_item(
    instagram_user_id: str,
    page_access_token: str,
    image_url: str,
    alt_text: Optional[str] = None,
) -> str:
    """Create one carousel child image container. Returns the container id."""
    data = {
        "image_url": image_url,
        "is_carousel_item": "true",
        "access_token": page_access_token,
    }
    if alt_text and alt_text.strip():
        data["alt_text"] = alt_text
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(f"{META_GRAPH_BASE}/{instagram_user_id}/media", data=data)
    if resp.status_code != 200:
        raise _graph_error("instagram", resp)
    container_id = resp.json().get("id", "")
    if not container_id:
        raise PlatformError("instagram", 200, "carousel item container creation returned no id")
    return container_id


async def create_instagram_carousel_container(
    instagram_user_id: str,
    page_access_token: str,
    children: list[str],
    caption: str,
) -> str:
    """Create the parent CAROUSEL container from ordered child ids. Returns its id."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{instagram_user_id}/media",
            data={
                "media_type": "CAROUSEL",
                "children": ",".join(children),
                "caption": caption or "",
                "access_token": page_access_token,
            },
        )
    if resp.status_code != 200:
        raise _graph_error("instagram", resp)
    container_id = resp.json().get("id", "")
    if not container_id:
        raise PlatformError("instagram", 200, "carousel container creation returned no id")
    return container_id


async def create_instagram_story_container(
    instagram_user_id: str,
    page_access_token: str,
    image_url: str,
) -> str:
    """Create an image Story container (``media_type=STORIES``). Returns its id.

    Story 28.6. Per the IG User Media reference (checked 2026-11-30) an image
    Story takes ``image_url`` and ``media_type`` only: no ``caption`` and no
    ``alt_text``, so neither is sent. Publish it with
    ``publish_instagram_container`` once its status is FINISHED.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{instagram_user_id}/media",
            data={
                "media_type": "STORIES",
                "image_url": image_url,
                "access_token": page_access_token,
            },
        )
    if resp.status_code != 200:
        raise _graph_error("instagram", resp)
    container_id = resp.json().get("id", "")
    if not container_id:
        raise PlatformError("instagram", 200, "story container creation returned no id")
    return container_id


# Instagram video containers (Story 29.4 Reel, Story 29.5 video Story). Verified
# 2026-11-30 against the IG User Media reference
# (https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media,
# no page date, API v27.0) and the content publishing guide
# (https://developers.facebook.com/docs/instagram-platform/content-publishing, no page date):
# a Reel container is ``media_type=REELS`` with a public ``video_url`` (Meta
# pulls it), optional ``caption`` (2,200 characters), ``share_to_feed`` (true:
# Feed and Reels tabs; false: Reels tab only), ``thumb_offset`` (cover frame in
# milliseconds, default 0) or ``cover_url``, and ``audio_name``. The status is
# read with ``get_instagram_container_status`` and published with
# ``publish_instagram_container``. Error subcodes from the Graph error-code
# reference (https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/error-codes):
# 2207026 unsupported video format, 2207042 daily publishing limit reached,
# 2207020 media expired, 2207003 download timed out. The token goes in the
# Authorization header, never the URL or the logged body (FN-2).
INSTAGRAM_VIDEO_SUBCODE_MESSAGES: dict[int, str] = {
    2207026: (
        "Instagram does not accept this video file. Upload an MP4 or MOV video "
        "with H.264 or HEVC video and AAC sound, then publish again."
    ),
    2207042: (
        "This Instagram account reached its daily publishing limit. Try publishing "
        "again tomorrow."
    ),
    2207020: "The Instagram video expired before it was published. Publish it again.",
    2207003: "Instagram could not download the video in time. Try publishing again.",
}


class InstagramMediaRefusedError(PlatformError):
    """Instagram refused a video container with a known error subcode.

    ``message`` is already plain language (from
    ``INSTAGRAM_VIDEO_SUBCODE_MESSAGES``), so publishers show it as is.
    """

    def __init__(self, status_code: int, message: str, subcode: int):
        super().__init__("instagram", status_code, message)
        self.subcode = subcode


def _graph_error_subcode(resp: httpx.Response) -> Optional[int]:
    try:
        body = resp.json()
    except Exception:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    subcode = error.get("error_subcode") if isinstance(error, dict) else None
    return subcode if isinstance(subcode, int) and not isinstance(subcode, bool) else None


def _graph_error_text(resp: httpx.Response) -> str:
    """Every sentence of a Graph error: ``message``, ``error_user_title`` and ``error_user_msg``."""
    try:
        body = resp.json()
    except Exception:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return ""
    parts = (error.get(key) for key in ("message", "error_user_title", "error_user_msg"))
    return " ".join(part for part in parts if isinstance(part, str))


def _instagram_video_error(resp: httpx.Response) -> PlatformError:
    subcode = _graph_error_subcode(resp)
    if subcode in INSTAGRAM_VIDEO_SUBCODE_MESSAGES:
        refused = InstagramMediaRefusedError(resp.status_code, INSTAGRAM_VIDEO_SUBCODE_MESSAGES[subcode], subcode)
        return _with_graph_error(refused, resp)
    err = _graph_error("instagram", resp)
    # Story 36-8a: the publisher reads the subcode (a refused cover) and
    # ``graph_text`` (a refused Trial Reel, which has no documented code).
    err.subcode = subcode
    return err


# Story 36-8a. Subcodes that can name the cover, from the Graph error-code
# reference (checked 2026-12-28; each is an HTTP 400 and nothing is created):
# 2207004 image too large, 2207005 image format not supported, 2207009 image
# aspect ratio, 2207052 the media could not be fetched, 2207057 thumbnail
# offset outside the video, 2207003 the download took too long (video or cover).
INSTAGRAM_COVER_SUBCODES: frozenset[int] = frozenset({2207003, 2207004, 2207005, 2207009, 2207052, 2207057})
_INSTAGRAM_DAILY_LIMIT_SUBCODE = 2207042
_GRAPH_SIGN_IN_CODES = frozenset({102, 190})


def is_definite_media_refusal(exc: PlatformError) -> bool:
    """True when Instagram clearly refused a container for what is in it (Story 36-8a).

    Not for a sign-in error, a rate or daily limit, a 408 or a 5xx: those say
    nothing about the video or its cover.
    """
    code = getattr(exc, "graph_code", None)
    return (
        400 <= (exc.status_code or 0) < 500
        and exc.status_code not in (401, 408, 429)
        and code not in _GRAPH_SIGN_IN_CODES
        and code not in _GRAPH_RATE_LIMIT_ERROR_CODES
        and not (isinstance(code, int) and 80000 <= code < 80100)  # the per-product limits
        and getattr(exc, "subcode", None) != _INSTAGRAM_DAILY_LIMIT_SUBCODE
    )
# ``trial_params`` (IG User Media reference, checked 2026-12-28): REELS only,
# ``graduation_strategy`` MANUAL (the person shares it to followers in the
# Instagram app) or SS_PERFORMANCE (Instagram shares it when it does well).
INSTAGRAM_TRIAL_STRATEGIES: dict[str, str] = {"manual": "MANUAL", "auto": "SS_PERFORMANCE"}


async def create_instagram_reel_container(
    instagram_user_id: str,
    page_access_token: str,
    video_url: str,
    caption: str,
    share_to_feed: bool = True,
    *,
    cover_url: Optional[str] = None,
    thumb_offset: Optional[int] = None,
    trial: Optional[str] = None,
) -> str:
    """Create a Reel container (``media_type=REELS``) from a public video URL.

    Story 29.4. ONE call; Instagram pulls ``video_url`` itself and processes it
    asynchronously, so the container is published only after its status reads
    FINISHED. Returns the container id.

    Story 36-8a: ``cover_url`` is a public JPEG, ``thumb_offset`` a frame in
    milliseconds (sent only without a cover image, which wins at Instagram
    anyway), and ``trial`` (``manual`` or ``auto``) makes it a Trial Reel.
    Without them nothing is sent and Instagram uses the first frame.
    """
    data = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption or "",
        "share_to_feed": "true" if share_to_feed else "false",
    }
    if cover_url:
        data["cover_url"] = cover_url
    elif thumb_offset is not None:
        data["thumb_offset"] = str(int(thumb_offset))
    if trial:
        # An object inside a form body goes as JSON text.
        data["trial_params"] = json.dumps({"graduation_strategy": INSTAGRAM_TRIAL_STRATEGIES[trial]})
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{instagram_user_id}/media",
            data=data,
            headers=_bearer(page_access_token),
        )
    if resp.status_code != 200:
        raise _instagram_video_error(resp)
    try:
        body = resp.json()
    except ValueError:
        body = None
    container_id = body.get("id", "") if isinstance(body, dict) else ""
    if not container_id:
        raise PlatformError("instagram", 200, "reel container creation returned no id")
    return container_id


async def create_instagram_video_story_container(
    instagram_user_id: str,
    page_access_token: str,
    video_url: str,
) -> str:
    """Create a video Story container (``media_type=STORIES``) from a public video URL.

    Story 29.5. ONE call, verified 2026-11-30 against the IG User Media
    reference (no page date, API v27.0): a video Story takes ``media_type=STORIES``
    and ``video_url`` (optional ``user_tags``, not sent); Stories take no
    ``caption``, so none is sent. Instagram pulls the video and processes it
    asynchronously, so the container is published only after its status reads
    FINISHED. The token goes in the Authorization header (FN-2). Returns the
    container id.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{instagram_user_id}/media",
            data={"media_type": "STORIES", "video_url": video_url},
            headers=_bearer(page_access_token),
        )
    if resp.status_code != 200:
        raise _instagram_video_error(resp)
    try:
        body = resp.json()
    except ValueError:
        body = None
    container_id = body.get("id", "") if isinstance(body, dict) else ""
    if not container_id:
        raise PlatformError("instagram", 200, "video story container creation returned no id")
    return container_id


async def get_instagram_container_status(container_id: str, page_access_token: str) -> str:
    """Return a container's ``status_code`` (FINISHED, IN_PROGRESS, ERROR, EXPIRED, PUBLISHED)."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{META_GRAPH_BASE}/{container_id}",
            params={"fields": "status_code"},
            headers=_bearer(page_access_token),
        )
    if resp.status_code != 200:
        raise _graph_error("instagram", resp)
    return resp.json().get("status_code", "") or ""


async def publish_instagram_container(
    instagram_user_id: str,
    page_access_token: str,
    creation_id: str,
) -> str:
    """Publish a finished container. Returns the published Instagram media id."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{instagram_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": page_access_token},
        )
    if resp.status_code != 200:
        # Known subcodes (daily limit, expired media) read as plain messages
        # (Story 29.4); any other error keeps Meta's text.
        raise _instagram_video_error(resp)
    media_id = resp.json().get("id", "")
    if not media_id:
        raise PlatformError("instagram", 200, "media_publish returned no id")
    return media_id


async def publish_facebook_page_post(
    page_id: str,
    page_access_token: str,
    message: str,
    image_url: Optional[str] = None,
) -> str:
    """Post to a Facebook Page. Returns post ID.

    With image: POST /{page_id}/photos (url + caption + published=true).
    Text only: POST /{page_id}/feed (message only, no link field).
    """
    if image_url:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{META_GRAPH_BASE}/{page_id}/photos",
                data={
                    "url": image_url,
                    "caption": (message or ""),
                    "published": "true",
                    "access_token": page_access_token,
                },
            )
    else:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{META_GRAPH_BASE}/{page_id}/feed",
                data={
                    "message": (message or ""),
                    "access_token": page_access_token,
                },
            )
    if resp.status_code == 429:
        raise PlatformError("facebook_page", 429, "Facebook Page rate limit reached")
    if resp.status_code == 401:
        raise PlatformError("facebook_page", 401, "Facebook connection expired. Reconnect it in Connections.")
    if resp.status_code != 200:
        raise _graph_error("facebook_page", resp)
    body = _json_dict(resp)
    # Photo posts return both "id" (photo object) and "post_id" (Page feed story).
    # Insights API keys on the feed post_id, so prefer it for photo posts.
    post_id = body.get("post_id") or body.get("id", "")
    if not post_id:
        raise PlatformError("facebook_page", 200, "post returned no id")
    return post_id


# Graph API error codes (``error.code``) that Meta usually returns with HTTP 400
# rather than 401, 403, or 429. Normalized below so callers can map them to
# plain messages by status: 190 is an expired or invalid token; 10, 200, and
# 368 are permission or policy refusals; 4, 17, 32, and 613 are rate limits.
_GRAPH_TOKEN_ERROR_CODES = frozenset({190})
_GRAPH_PERMISSION_ERROR_CODES = frozenset({10, 200, 368})
_GRAPH_RATE_LIMIT_ERROR_CODES = frozenset({4, 17, 32, 613})


def _graph_error_code(resp: httpx.Response) -> Optional[int]:
    try:
        body = resp.json()
        code = body.get("error", {}).get("code") if isinstance(body, dict) else None
        return int(code) if code is not None else None
    except Exception:
        return None


def _facebook_page_error(resp: httpx.Response) -> PlatformError:
    """Map a failed Facebook Page Story response to a ``PlatformError`` (Story 28.7).

    The status is normalized from the Graph ``error.code`` when present: a
    token error becomes 401, a permission refusal 403, a rate limit 429, so
    the publisher can show a plain reason whatever HTTP status Meta used.
    """
    code = _graph_error_code(resp)
    status, message = resp.status_code, _extract_error(resp)
    if status == 401 or code in _GRAPH_TOKEN_ERROR_CODES:
        status, message = 401, "Facebook connection expired. Reconnect it in Connections."
    elif status == 429 or code in _GRAPH_RATE_LIMIT_ERROR_CODES:
        status, message = 429, "Facebook Page rate limit reached"
    elif status == 403 or code in _GRAPH_PERMISSION_ERROR_CODES:
        status = 403
    return _with_graph_error(PlatformError("facebook_page", status, message), resp)


def _json_dict(resp: httpx.Response) -> dict:
    """Return a response body as a dict, or {} when it is not a JSON object."""
    try:
        body = resp.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


async def upload_facebook_unpublished_photo(
    page_id: str,
    page_access_token: str,
    image_url: str,
) -> str:
    """Upload a photo to a Page WITHOUT publishing it. Returns the photo id.

    Story 28.7, step one of a Page photo Story per Meta's Page Stories API
    guide (checked 2026-11-30): ``POST /{page-id}/photos`` with ``url`` and
    ``published=false``. No caption is sent (a Story shows none). Needs
    ``pages_manage_posts``, already granted by the Facebook Login config.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{page_id}/photos",
            data={
                "url": image_url,
                "published": "false",
                "access_token": page_access_token,
            },
        )
    if resp.status_code != 200:
        raise _facebook_page_error(resp)
    photo_id = str(_json_dict(resp).get("id", "") or "")
    if not photo_id:
        raise PlatformError("facebook_page", 200, "photo upload returned no id")
    return photo_id


async def publish_facebook_photo_story(
    page_id: str,
    page_access_token: str,
    photo_id: str,
) -> str:
    """Publish an unpublished Page photo as a Page Story. Returns the Story post id.

    Story 28.7, step two: ``POST /{page-id}/photo_stories`` with ``photo_id``.
    Meta answers ``{"success": true, "post_id": ...}``.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{page_id}/photo_stories",
            data={"photo_id": photo_id, "access_token": page_access_token},
        )
    if resp.status_code != 200:
        raise _facebook_page_error(resp)
    body = _json_dict(resp)
    post_id = body.get("post_id", "") or ""
    if body.get("success") is False or not post_id:
        raise PlatformError("facebook_page", 200, "photo_stories returned no post id")
    return str(post_id)


# Pages of ``/{page-id}/stories`` read when looking for a just-published Story.
_FACEBOOK_STORY_READBACK_MAX_PAGES = 3


async def fetch_facebook_story_url(
    page_id: str, page_access_token: str, post_id: str, *, match_media_id: bool = False
) -> Optional[str]:
    """Best-effort read of a published Page Story's link. Returns None on any failure.

    Story 28.7. Meta's guide reads Stories back with ``GET /{page-id}/stories``;
    each entry carries ``post_id`` and ``url`` (there is no ``permalink``
    field), so the entry whose ``post_id`` matches gives the link. Follows
    ``paging.next`` for at most ``_FACEBOOK_STORY_READBACK_MAX_PAGES`` pages
    (a fresh Story is normally on the first one).

    ``match_media_id`` (Story 29.7, video Stories): an entry whose ``media_id``
    equals the given id also matches, so a video Story recorded by its video
    id (a finish answer without ``post_id``, or a reconciled finish) still
    finds its link.
    """
    if not str(post_id or "").strip():
        # An empty id would match the first entry without one.
        return None
    fields = "post_id,url,media_id" if match_media_id else "post_id,url"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{META_GRAPH_BASE}/{page_id}/stories",
                params={"fields": fields},
                headers=_bearer(page_access_token),
            )
            for page_number in range(_FACEBOOK_STORY_READBACK_MAX_PAGES):
                if resp.status_code != 200:
                    logger.warning(
                        "fetch_facebook_story_url non-200 status=%s post_id=%s", resp.status_code, post_id
                    )
                    return None
                body = _json_dict(resp)
                for entry in body.get("data", []) or []:
                    if not isinstance(entry, dict):
                        continue
                    if str(entry.get("post_id", "")) == str(post_id) or (
                        match_media_id and str(entry.get("media_id", "") or "") == str(post_id)
                    ):
                        return entry.get("url") or None
                paging = body.get("paging")
                next_url = paging.get("next") if isinstance(paging, dict) else None
                if not next_url or page_number == _FACEBOOK_STORY_READBACK_MAX_PAGES - 1:
                    break
                if urlsplit(next_url).hostname != "graph.facebook.com":
                    # The Bearer header only ever goes to the Graph host.
                    break
                resp = await client.get(_strip_access_token(next_url), headers=_bearer(page_access_token))
        logger.warning("fetch_facebook_story_url story not listed post_id=%s", post_id)
    except Exception:
        logger.warning("fetch_facebook_story_url failed for post_id=%s", post_id, exc_info=True)
    return None


# Facebook Page Reels (Story 29.6). Verified 2026-11-30 against Meta's Reels
# Publishing guide (https://developers.facebook.com/docs/video-api/guides/reels-publishing,
# no page date, examples on v27.0) and the Page ``video_reels`` reference
# (https://developers.facebook.com/docs/graph-api/reference/page/video_reels/,
# no page date, v27.0). The flow is an upload session:
#   1. ``POST /{page-id}/video_reels`` with ``upload_phase=start``: returns
#      ``video_id`` and ``upload_url`` (``https://rupload.facebook.com/video-upload/...``).
#   2. ``POST https://rupload.facebook.com/video-upload/{version}/{video-id}``
#      with ``Authorization: OAuth {page token}`` and either the file bytes
#      (``offset``, ``file_size``) or a ``file_url`` header naming a public
#      http(s) file (no authentication; the host must allow facebookexternalhit;
#      fbcdn URLs are refused). PersonPress sends ``file_url``: the video
#      already sits at a public URL on our Storage host, so the API host never
#      relays video bytes. Answers ``{"success": true}``.
#   3. ``GET /{video-id}?fields=status``: ``video_status`` (uploading,
#      upload_complete, upload_failed, processing, ready, expired, error) and
#      ``uploading_phase``, ``processing_phase``, ``publishing_phase`` each with
#      a ``status`` (not_started, in_progress, complete or completed, error).
#   4. ``POST /{page-id}/video_reels`` with ``upload_phase=finish``, ``video_id``,
#      ``video_state=PUBLISHED`` and ``description``: answers ``{"success": true}``
#      (the reference also lists ``post_id``). ``video_state=SCHEDULED`` and
#      ``scheduled_publish_time`` are never sent (AD-10).
# Permissions: ``pages_show_list``, ``pages_read_engagement``, ``pages_manage_posts``
# plus the CREATE_CONTENT task on the Page, the same set the Page Story (28.7)
# already uses, so no new scope. Rate limit: 30 API-published Reels per Page in
# a moving 24 hours, enforced on ``/video_reels`` (rate-limit error codes map to
# 429 through ``_facebook_page_error``). Graph stays v25.0 (Epic 30 owns the bump).
# Which Facebook video post a shared upload-session call serves (Stories 29.6, 29.7).
FacebookVideoKind = Literal["reel", "story"]

RUPLOAD_VIDEO_BASE = f"https://rupload.facebook.com/video-upload/{META_API_VERSION}"

# Graph error codes the Reels guide lists for a video Facebook will not take
# (read from ``error.code`` or ``error.error_subcode``), as plain messages.
FACEBOOK_REEL_REFUSAL_MESSAGES: dict[int, str] = {
    1363040: (
        "Facebook does not accept the shape of this video. Facebook Reels need a "
        "vertical 9:16 video. Choose another video, then publish again."
    ),
    1363127: (
        "Facebook does not accept the resolution of this video. Choose a sharper "
        "vertical video, then publish again."
    ),
    1363128: (
        "Facebook does not accept the length of this video for a Reel. Choose "
        "another video, then publish again."
    ),
    1363129: (
        "Facebook does not accept the frame rate of this video. Choose another "
        "video, then publish again."
    ),
}


class FacebookVideoRefusedError(PlatformError):
    """Facebook refused a Reel with a known error code (Story 29.6).

    ``message`` is already plain language, so publishers show it as is.
    """

    def __init__(self, status_code: int, message: str, graph_code: int):
        super().__init__("facebook_page", status_code, message)
        self.graph_code = graph_code


# The same video refusal codes worded for a Page video Story (Story 29.7). The
# Page Stories guide lists no error codes of its own; the video checks are the
# Reels ones (same rupload service, same 9:16, 540x960, 24 to 60 fps rules).
FACEBOOK_VIDEO_STORY_REFUSAL_MESSAGES: dict[int, str] = {
    1363040: (
        "Facebook does not accept the shape of this video. Facebook Stories need a "
        "vertical 9:16 video. Choose another video, then publish again."
    ),
    1363127: (
        "Facebook does not accept the resolution of this video. Choose a sharper "
        "vertical video, then publish again."
    ),
    1363128: (
        "Facebook does not accept the length of this video for a Story. Choose "
        "another video, then publish again."
    ),
    1363129: (
        "Facebook does not accept the frame rate of this video. Choose another "
        "video, then publish again."
    ),
}


def _facebook_reel_error(resp: httpx.Response, kind: FacebookVideoKind = "reel") -> PlatformError:
    """Map a failed Reel or video Story call: known video refusals first, then ``_facebook_page_error``."""
    messages = FACEBOOK_VIDEO_STORY_REFUSAL_MESSAGES if kind == "story" else FACEBOOK_REEL_REFUSAL_MESSAGES
    for code in (_graph_error_subcode(resp), _graph_error_code(resp)):
        if code in messages:
            return _with_graph_error(FacebookVideoRefusedError(resp.status_code, messages[code], code), resp)
    return _facebook_page_error(resp)


async def start_facebook_reel_upload(page_id: str, page_access_token: str) -> str:
    """Open a Reel upload session (``upload_phase=start``). Returns the ``video_id``.

    Story 29.6, ONE call. The token goes in the Authorization header (FN-2).
    The ``upload_url`` Meta returns is not kept: the upload is addressed by
    ``video_id`` on ``RUPLOAD_VIDEO_BASE``.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{page_id}/video_reels",
            data={"upload_phase": "start"},
            headers=_bearer(page_access_token),
        )
    if resp.status_code != 200:
        raise _facebook_reel_error(resp)
    video_id = str(_json_dict(resp).get("video_id", "") or "")
    if not video_id:
        raise PlatformError("facebook_page", 200, "reel upload start returned no video id")
    return video_id


async def upload_facebook_reel_hosted_file(
    video_id: str, page_access_token: str, file_url: str, *, kind: FacebookVideoKind = "reel"
) -> None:
    """Hand Facebook the public ``file_url`` of a Reel or video Story (Stories 29.6, 29.7; ONE call).

    ``rupload.facebook.com`` takes ``Authorization: OAuth {token}`` and a
    ``file_url`` header; Facebook fetches the file itself, so no video byte
    passes through the API host. The Page Stories guide's rupload example
    shows only the ``file_url`` header; the OAuth header is the one the Reels
    guide documents for the same host. Raises ``PlatformError`` unless Meta
    answers ``{"success": true}``. ``kind="story"`` words a refusal for a Story.
    """
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{RUPLOAD_VIDEO_BASE}/{video_id}",
            headers={"Authorization": f"OAuth {page_access_token}", "file_url": file_url},
        )
    if resp.status_code != 200:
        raise _facebook_reel_error(resp, kind)
    if _json_dict(resp).get("success") is not True:
        raise PlatformError("facebook_page", 200, f"{kind} hosted file upload was not accepted")


async def get_facebook_video_status(video_id: str, page_access_token: str, *, kind: FacebookVideoKind = "reel") -> dict:
    """Read a Page video's ``status`` object (``GET /{video-id}?fields=status``). ONE call.

    Returns the ``status`` dict (``video_status`` and the three phases), or
    ``{}`` when the answer carries none. Shared by Reels and video Stories.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{META_GRAPH_BASE}/{video_id}",
            params={"fields": "status"},
            headers=_bearer(page_access_token),
        )
    if resp.status_code != 200:
        raise _facebook_reel_error(resp, kind)
    status = _json_dict(resp).get("status")
    return status if isinstance(status, dict) else {}


async def finish_facebook_reel(
    page_id: str,
    page_access_token: str,
    video_id: str,
    description: str,
) -> dict:
    """Publish the uploaded Reel (``upload_phase=finish``, ``video_state=PUBLISHED``). ONE call.

    This is the call that makes the Reel visible. No ``title`` is sent (the
    content has none) and never ``SCHEDULED`` (AD-10). Returns Meta's body
    (``success`` and, when present, ``post_id``); raises unless ``success``.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{page_id}/video_reels",
            data={
                "upload_phase": "finish",
                "video_id": video_id,
                "video_state": "PUBLISHED",
                "description": description or "",
            },
            headers=_bearer(page_access_token),
        )
    if resp.status_code != 200:
        raise _facebook_reel_error(resp)
    body = _json_dict(resp)
    if body.get("success") is not True:
        raise PlatformError("facebook_page", 200, "reel finish was not accepted")
    return body


# Facebook Page video Stories (Story 29.7). Verified 2026-11-30 against Meta's
# Page Stories API guide (https://developers.facebook.com/docs/page-stories-api,
# no page date, examples on v27.0). The same upload session shape as Reels:
#   1. ``POST /{page-id}/video_stories`` with ``upload_phase=start``: returns
#      ``video_id`` and ``upload_url`` (rupload host).
#   2. Upload on rupload: a ``file_url`` header (hosted file, used here) or the
#      bytes with ``offset`` and ``file_size``; answers ``{"success": true}``
#      (``upload_facebook_reel_hosted_file(kind="story")``).
#   3. Optional ``GET /{video-id}?fields=status`` (``get_facebook_video_status``).
#   4. ``POST /{page-id}/video_stories`` with ``upload_phase=finish`` and
#      ``video_id``: answers ``{"success": true, "post_id": ...}``. The optional
#      ``is_ai_generated`` flag (default false) is not sent.
# Permissions: ``pages_manage_posts``, ``pages_read_engagement``, ``pages_show_list``
# plus CREATE_CONTENT on the Page (the 28.7 and 29.6 set, no new scope). A video
# Story can be at most 60 seconds, and a video already used in a published post
# cannot be used again. Read back: ``GET /{page-id}/stories`` lists ``post_id``,
# ``media_id`` (the video id) and ``url`` (``fetch_facebook_story_url``).


async def start_facebook_video_story_upload(page_id: str, page_access_token: str) -> str:
    """Open a Page video Story upload session (``upload_phase=start``). Returns the ``video_id``.

    Story 29.7, ONE call, token in the Authorization header. The returned
    ``upload_url`` is not kept: the upload is addressed by ``video_id`` on
    ``RUPLOAD_VIDEO_BASE``, exactly as for Reels.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{page_id}/video_stories",
            data={"upload_phase": "start"},
            headers=_bearer(page_access_token),
        )
    if resp.status_code != 200:
        raise _facebook_reel_error(resp, "story")
    video_id = str(_json_dict(resp).get("video_id", "") or "")
    if not video_id:
        raise PlatformError("facebook_page", 200, "video story upload start returned no video id")
    return video_id


async def finish_facebook_video_story(page_id: str, page_access_token: str, video_id: str) -> dict:
    """Publish the uploaded video as a Page Story (``upload_phase=finish``). ONE call.

    This is the call that makes the Story visible. No caption or text is
    sent (a Story shows none). Returns Meta's body (``success`` and
    ``post_id``); raises unless ``success`` is true.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{META_GRAPH_BASE}/{page_id}/video_stories",
            data={"upload_phase": "finish", "video_id": video_id},
            headers=_bearer(page_access_token),
        )
    if resp.status_code != 200:
        raise _facebook_reel_error(resp, "story")
    body = _json_dict(resp)
    if body.get("success") is not True:
        raise PlatformError("facebook_page", 200, "video story finish was not accepted")
    return body


async def _ready_threads_container(
    threads_user_id: str,
    user_access_token: str,
    text: str,
    image_url: Optional[str] = None,
) -> str:
    """Create the container of a Threads post and wait until it is ready. Returns its id.

    With image_url: IMAGE container. Without: TEXT container.
    """
    container_data: dict = {
        "text": (text or ""),
        "access_token": user_access_token,
    }
    if image_url:
        container_data["media_type"] = "IMAGE"
        container_data["image_url"] = image_url
    else:
        container_data["media_type"] = "TEXT"

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{THREADS_GRAPH_BASE}/{threads_user_id}/threads",
            data=container_data,
        )
    if resp.status_code != 200:
        raise _graph_error("threads", resp)
    container_id = resp.json().get("id", "")
    if not container_id:
        raise PlatformError("threads", 200, "threads container creation returned no id")

    # Poll for container readiness. TEXT containers are instant; IMAGE containers take 5-60s.
    for _ in range(15):
        await asyncio.sleep(5)
        async with httpx.AsyncClient(timeout=10.0) as status_client:
            with unrecorded_requests():  # The token is in the address.
                status_resp = await status_client.get(
                    f"{THREADS_GRAPH_BASE}/{container_id}",
                    params={"fields": "status,error_message", "access_token": user_access_token},
                )
        if status_resp.status_code != 200:
            raise _graph_error("threads", status_resp)
        status_data = status_resp.json()
        status = status_data.get("status", "")
        if status == "FINISHED":
            break
        if status == "ERROR":
            raise PlatformError(
                "threads", 500,
                f"Threads container processing failed: {status_data.get('error_message', 'unknown error')}",
            )
    else:
        raise PlatformError("threads", 500, "Threads container did not finish processing after 75s")
    return container_id


async def publish_threads_post(
    threads_user_id: str,
    user_access_token: str,
    text: str,
    image_url: Optional[str] = None,
) -> str:
    """Create and publish a Threads post, with an image when given one. Returns Threads post ID."""
    with nothing_public_yet():
        container_id = await _ready_threads_container(threads_user_id, user_access_token, text, image_url)

    async with httpx.AsyncClient(timeout=15.0) as client:
        pub_resp = await client.post(
            f"{THREADS_GRAPH_BASE}/{threads_user_id}/threads_publish",
            data={"creation_id": container_id, "access_token": user_access_token},
        )
    if pub_resp.status_code == 429:
        raise PlatformError("threads", 429, "Threads rate limit reached. Try again later.")
    if pub_resp.status_code == 401:
        raise PlatformError("threads", 401, "Threads connection expired - reconnect in Connections")
    if pub_resp.status_code != 200:
        raise _graph_error("threads", pub_resp)
    post_id = _json_dict(pub_resp).get("id", "")
    if not post_id:
        raise PlatformError("threads", 200, "threads_publish returned no id")
    return post_id


# Threads video and carousel (Story 29.10). Verified 2026-11-30 against
# https://developers.facebook.com/docs/threads/posts (no page date): a video
# container is ``media_type=VIDEO`` with a public ``video_url`` and optional
# ``text``; carousel items add ``is_carousel_item=true``; the carousel is
# ``media_type=CAROUSEL`` with comma-separated ``children`` (2 to 20); publish
# is ``threads_publish`` with ``creation_id``; 250 published posts per profile
# per 24 hours (a carousel counts as one). The docs pass ``access_token`` as a
# parameter and document no Authorization header for graph.threads.com, so the
# token stays a parameter: in the form BODY for every POST (never the URL) and
# in the query of the one status GET, whose URL httpx logs only at DEBUG (the
# app keeps the httpx logger at WARNING). Error messages never include a URL.
THREADS_EXPIRED_MESSAGE = "The Threads connection has expired. Reconnect Threads in Connections, then publish again."
THREADS_REFUSED_MESSAGE = (
    "Threads refused this post. Check that the account can publish through the API, then publish again."
)
THREADS_RATE_LIMIT_MESSAGE = (
    "Threads is limiting requests from this account right now. Threads also allows at most "
    "250 posts a day. Try again later."
)
THREADS_GENERIC_ERROR_MESSAGE = "Threads returned an error it did not explain."
# Words in a Threads 400 answer that name a problem with the media file itself
# (never a bare "url" or "media", which also appear in parameter errors).
_THREADS_MEDIA_PROBLEM_WORDS = (
    "unsupported", "not supported", "could not download", "failed to download", "unable to download",
    "could not fetch", "failed to fetch", "aspect ratio", "resolution", "duration", "file size",
    "too large", "too long", "codec", "frame rate",
)
THREADS_UNSUPPORTED_MEDIA_MESSAGE = (
    "Threads could not use this media. Check that it fits the Threads rules and publish again."
)


class ThreadsRefusedError(PlatformError):
    """Threads refused a call with a known reason; ``message`` is already plain (Story 29.10)."""

    def __init__(self, status_code: int, message: str):
        super().__init__("threads", status_code, message)


def _threads_error(resp: httpx.Response) -> PlatformError:
    """Map a Threads error answer to a plain ``ThreadsRefusedError`` where the reason is clear.

    401 or an OAuth error (Graph code 190): expired connection; 429 or the Graph
    throttling codes (4, 17, 32, 613): rate limit (the HTTP status is kept); 403
    or permission codes (10, 200): refused; a 400 whose message names a media
    file problem (``_THREADS_MEDIA_PROBLEM_WORDS``): unsupported media.
    Anything else keeps Threads' own message, unless it is not plain text or
    carries a URL, which is replaced by a generic line.
    """
    return _with_graph_error(_plain_threads_error(resp), resp)


def _plain_threads_error(resp: httpx.Response) -> PlatformError:
    body = _json_dict(resp)
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    code = error.get("code")
    raw = " ".join(str(error.get("message") or "").split())
    # A non-JSON body (an HTML error page) or a message carrying a URL is never shown.
    message = raw[:200] if raw and "http" not in raw.lower() and "<" not in raw else THREADS_GENERIC_ERROR_MESSAGE
    if resp.status_code == 401 or code == 190:
        return ThreadsRefusedError(resp.status_code, THREADS_EXPIRED_MESSAGE)
    if resp.status_code == 429 or code in (4, 17, 32, 613):
        return ThreadsRefusedError(resp.status_code, THREADS_RATE_LIMIT_MESSAGE)
    if resp.status_code == 403 or code in (10, 200):
        return ThreadsRefusedError(resp.status_code, THREADS_REFUSED_MESSAGE)
    lowered = raw.lower()
    if resp.status_code == 400 and any(word in lowered for word in _THREADS_MEDIA_PROBLEM_WORDS):
        return ThreadsRefusedError(resp.status_code, THREADS_UNSUPPORTED_MEDIA_MESSAGE)
    return PlatformError("threads", resp.status_code, message)


async def _threads_create_container(threads_user_id: str, access_token: str, data: dict) -> str:
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{THREADS_GRAPH_BASE}/{threads_user_id}/threads",
            data={**data, "access_token": access_token},
        )
    if resp.status_code != 200:
        raise _threads_error(resp)
    container_id = str(_json_dict(resp).get("id") or "")
    if not container_id:
        raise PlatformError("threads", 200, "threads container creation returned no id")
    return container_id


async def create_threads_video_container(
    threads_user_id: str, access_token: str, video_url: str, text: str
) -> str:
    """Create a Threads ``media_type=VIDEO`` container from a public URL. ONE call.

    Threads pulls ``video_url`` itself. Returns the container id.
    """
    data = {"media_type": "VIDEO", "video_url": video_url}
    if text:
        data["text"] = text
    return await _threads_create_container(threads_user_id, access_token, data)


async def create_threads_carousel_item(
    threads_user_id: str, access_token: str, *, media_type: str, media_url: str
) -> str:
    """Create ONE carousel item container (``is_carousel_item=true``, IMAGE or VIDEO). ONE call."""
    if media_type not in ("IMAGE", "VIDEO"):
        raise ValueError("a Threads carousel item is IMAGE or VIDEO")
    data = {"media_type": media_type, "is_carousel_item": "true"}
    data["image_url" if media_type == "IMAGE" else "video_url"] = media_url
    return await _threads_create_container(threads_user_id, access_token, data)


async def create_threads_carousel_container(
    threads_user_id: str, access_token: str, children: list[str], text: str
) -> str:
    """Create the ``media_type=CAROUSEL`` parent from the item container ids, in order. ONE call."""
    data = {"media_type": "CAROUSEL", "children": ",".join(children)}
    if text:
        data["text"] = text
    return await _threads_create_container(threads_user_id, access_token, data)


async def get_threads_container_status(container_id: str, access_token: str) -> tuple[str, str]:
    """Read a Threads container's ``status`` and ``error_message``. ONE call.

    Returns ``(status, error_message)`` (IN_PROGRESS, FINISHED, PUBLISHED,
    ERROR, EXPIRED; empty strings when absent).
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        with unrecorded_requests():  # The token is in the address.
            resp = await client.get(
                f"{THREADS_GRAPH_BASE}/{container_id}",
                params={"fields": "status,error_message", "access_token": access_token},
            )
    if resp.status_code != 200:
        raise _threads_error(resp)
    body = _json_dict(resp)
    return str(body.get("status") or ""), str(body.get("error_message") or "")


async def publish_threads_container(threads_user_id: str, access_token: str, creation_id: str) -> str:
    """Publish a finished Threads container (``threads_publish``). ONE call; returns the media id."""
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{THREADS_GRAPH_BASE}/{threads_user_id}/threads_publish",
            data={"creation_id": creation_id, "access_token": access_token},
        )
    if resp.status_code != 200:
        raise _threads_error(resp)
    post_id = str(_json_dict(resp).get("id") or "")
    if not post_id:
        raise PlatformError("threads", 200, "threads_publish returned no id")
    return post_id


async def fetch_facebook_permalink(post_id: str, page_access_token: str) -> Optional[str]:
    """Best-effort fetch of the permalink_url for a Facebook Page post. Returns None on any failure."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{META_GRAPH_BASE}/{post_id}",
                params={"fields": "permalink_url"},
                headers=_bearer(page_access_token),
            )
        if resp.status_code == 200:
            return resp.json().get("permalink_url")
        logger.warning("fetch_facebook_permalink non-200 status=%s post_id=%s", resp.status_code, post_id)
    except Exception:
        logger.warning("fetch_facebook_permalink failed for post_id=%s", post_id, exc_info=True)
    return None


async def fetch_instagram_permalink(media_id: str, page_access_token: str) -> Optional[str]:
    """Best-effort fetch of the permalink for an Instagram media object. Returns None on any failure."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{META_GRAPH_BASE}/{media_id}",
                params={"fields": "permalink"},
                headers=_bearer(page_access_token),
            )
        if resp.status_code == 200:
            return resp.json().get("permalink")
        logger.warning("fetch_instagram_permalink non-200 status=%s media_id=%s", resp.status_code, media_id)
    except Exception:
        logger.warning("fetch_instagram_permalink failed for media_id=%s", media_id, exc_info=True)
    return None


async def fetch_instagram_media_details(media_id: str, page_access_token: str) -> dict:
    """Best-effort read of a published media's ``permalink`` and ``media_product_type``.

    Story 28.6. A published Story reads back with ``media_type`` IMAGE or
    VIDEO, so Meta's guide says to request ``media_product_type`` (STORY) to
    tell it apart. Returns ``{"permalink": str | None, "media_product_type":
    str | None}``; both are None on any failure.
    """
    details: dict = {"permalink": None, "media_product_type": None}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{META_GRAPH_BASE}/{media_id}",
                params={"fields": "permalink,media_product_type"},
                headers=_bearer(page_access_token),
            )
        if resp.status_code == 200:
            body = resp.json()
            details["permalink"] = body.get("permalink") or None
            details["media_product_type"] = body.get("media_product_type") or None
        else:
            logger.warning(
                "fetch_instagram_media_details non-200 status=%s media_id=%s", resp.status_code, media_id
            )
    except Exception:
        logger.warning("fetch_instagram_media_details failed for media_id=%s", media_id, exc_info=True)
    return details


async def fetch_threads_permalink(post_id: str, user_access_token: str) -> Optional[str]:
    """Best-effort fetch of the permalink for a Threads post. Returns None on any failure."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            with unrecorded_requests():  # The token is in the address.
                resp = await client.get(
                    f"{THREADS_GRAPH_BASE}/{post_id}",
                    params={"fields": "permalink", "access_token": user_access_token},
                )
        if resp.status_code == 200:
            return resp.json().get("permalink")
        logger.warning("fetch_threads_permalink non-200 status=%s post_id=%s", resp.status_code, post_id)
    except Exception as exc:
        logger.warning("fetch_threads_permalink failed for post_id=%s: %s", post_id, error_place(exc))
    return None


async def discover_threads_user_id(
    instagram_user_id: str,
    long_lived_user_token: str,
) -> Optional[str]:
    """Attempt to fetch the Threads user ID linked to an Instagram user.

    Returns the threads_user_id string if present, or None if the user does not have
    Threads connected or the field is absent. Non-fatal errors are logged as warnings.
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{META_GRAPH_BASE}/{instagram_user_id}",
                params={"fields": "threads_user_id"},
                headers=_bearer(long_lived_user_token),
            )
        if resp.status_code != 200:
            logger.warning(
                "Threads user ID discovery returned %s for instagram_user_id=%s",
                resp.status_code,
                instagram_user_id,
            )
            return None
        return resp.json().get("threads_user_id") or None
    except Exception:
        logger.warning(
            "Threads user ID discovery failed for instagram_user_id=%s",
            instagram_user_id,
            exc_info=True,
        )
        return None
