"""Google's OAuth for YouTube: one function per call (story 32-4).

Another OAuth client than Google sign-in, so ending this access never signs anybody out.
Secrets go in the body or a header, never in an address, and no error quotes an answer:
a good answer holds a token.
"""
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

from app.core.config import settings
from app.core.exceptions import PlatformError

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"

#: What a broken or missing answer raises while it is sent for and read.
_ODD_ANSWER = (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, AttributeError, KeyError, IndexError)
#: Google's 403 for "too much right now". It says nothing about the person's access.
_BUSY = frozenset({
    "quotaExceeded", "rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "servingLimitExceeded",
})
_NO_CHANNEL = "youtubeSignupRequired"


class GoogleError(PlatformError):
    """``name`` is Google's short name for a refusal, such as ``invalid_grant``. Safe to log.

    ``status_code`` 0 means no usable answer: network, 429, 5xx, or a limit of ours.
    """

    def __init__(self, status_code: int, message: str, name: str = ""):
        super().__init__("youtube", status_code, message)
        self.name = name

    @property
    def unreachable(self) -> bool:
        return self.status_code == 0


@dataclass(frozen=True)
class GoogleTokens:
    access_token: str = field(repr=False)
    #: Absent on a refresh, and when Google gave no lasting access.
    refresh_token: Optional[str] = field(repr=False)
    expires_in: Any
    #: As Google wrote it, or None when it named none.
    scope: Optional[str]


@dataclass(frozen=True)
class Channel:
    id: str
    title: str
    #: With its @, or None: a channel can have none.
    handle: Optional[str]


def _safe_name(value: Any) -> str:
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z_]{1,60}", value) else ""


def _refusal(what: str, status: int, name: str) -> GoogleError:
    if status == 429 or status >= 500 or name in _BUSY:
        return GoogleError(0, f"Google could not {what} right now: {name or status}", name)
    return GoogleError(status, f"Google refused to {what}: {name or status}", name)


async def _tokens(what: str, data: dict[str, str]) -> GoogleTokens:
    body: Any = None
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(TOKEN_URL, data={
                "client_id": settings.YOUTUBE_CLIENT_ID,
                "client_secret": settings.YOUTUBE_CLIENT_SECRET,
                **data,
            })
        status = resp.status_code
        body = resp.json() if status < 500 else {}
        token, refresh = body.get("access_token"), body.get("refresh_token")
    except _ODD_ANSWER as e:
        raise GoogleError(0, f"Google did not {what}: {type(e).__name__}") from None
    if status != 200 or not isinstance(token, str) or not token:
        if status == 200:
            raise GoogleError(0, f"Google did not {what}: no token in its answer")
        raise _refusal(what, status, _safe_name(body.get("error")))
    scope = body.get("scope")
    return GoogleTokens(
        access_token=token,
        refresh_token=refresh if isinstance(refresh, str) and refresh else None,
        expires_in=body.get("expires_in"),
        scope=scope if isinstance(scope, str) and scope else None,
    )


async def exchange_code(code: str, code_verifier: str, redirect_uri: str) -> GoogleTokens:
    return await _tokens("finish the sign-in", {
        "grant_type": "authorization_code", "code": code, "code_verifier": code_verifier, "redirect_uri": redirect_uri,
    })


async def refresh_access_token(refresh_token: str) -> GoogleTokens:
    """``GoogleError.name`` is ``invalid_grant`` when the person's access is gone."""
    return await _tokens("renew the access", {"grant_type": "refresh_token", "refresh_token": refresh_token})


async def revoke_token(token: str) -> bool:
    """End the whole grant behind ``token``: every token of this Google account for our app.

    Never raises. True when Google confirms that the access is gone, also when it was gone already.
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(REVOKE_URL, data={"token": token})
        if resp.status_code == 200:
            return True
        name = _safe_name(resp.json().get("error"))
        if resp.status_code == 400 and name == "invalid_token":
            return True
        logger.warning("Google did not end a YouTube access: it answered %s %s", resp.status_code, name)
    except Exception as e:
        logger.warning("Google did not end a YouTube access: %s", type(e).__name__)
    return False


async def read_own_channel(access_token: str) -> Optional[Channel]:
    """The channel this access is for, or None when the account has none."""
    body: Any = None
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                CHANNELS_URL, params={"part": "snippet", "mine": "true"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        status = resp.status_code
        body = resp.json() if status < 500 else {}
        if status == 200:
            items = body.get("items") or []
            if not items:
                return None
            channel_id, snippet = items[0]["id"], items[0]["snippet"]
            title, handle = snippet["title"], snippet.get("customUrl")
            if not (isinstance(channel_id, str) and channel_id and isinstance(title, str)):
                raise ValueError("no channel in the answer")
            handle = handle.strip() if isinstance(handle, str) else ""
            return Channel(
                id=channel_id,
                title=title.strip() or handle or channel_id,
                # An old custom address has no @ and is no handle.
                handle=handle if handle.startswith("@") and len(handle) > 1 else None,
            )
        error = body.get("error")
        errors = error.get("errors") if isinstance(error, dict) else None
        name = _safe_name(errors[0].get("reason")) if errors else ""
    except _ODD_ANSWER as e:
        raise GoogleError(0, f"YouTube did not name the channel: {type(e).__name__}") from None
    if name == _NO_CHANNEL:
        return None
    raise _refusal("name the channel", status, name)
