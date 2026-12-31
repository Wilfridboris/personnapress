"""YouTube uploads: one function per call to Google (story 32-5).

The address of an upload session needs no sign-in: whoever has it can finish the upload. So it is
kept out of logs, error reports and messages, and an error never quotes it, nor an answer of Google.
"""
import json
import re
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

from app.core.sentry import unrecorded_requests
from app.integrations.youtube_auth import _ODD_ANSWER, GoogleError, _refusal, _safe_name

SESSIONS_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
#: Google takes pieces in multiples of this, except the last one.
PIECE_UNIT = 256 * 1024

_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
#: A piece can be 16 MB. Google answers the last one after it has stored the whole video.
_PIECE_TIMEOUT = httpx.Timeout(120.0, connect=10.0)


class SessionGone(GoogleError):
    """Google does not know the upload session (any more)."""


@dataclass(frozen=True)
class Upload:
    """How far a session is. ``video_id`` is set once YouTube has the whole video."""

    received: int
    video_id: Optional[str] = None


@dataclass(frozen=True)
class VideoStatus:
    upload_status: str
    failure: str = ""
    rejection: str = ""


def _reason(body: Any) -> str:
    """Google's short name for a refusal, or ""."""
    error = body.get("error") if isinstance(body, dict) else None
    errors = error.get("errors") if isinstance(error, dict) else None
    first = errors[0] if isinstance(errors, list) and errors else None
    return _safe_name(first.get("reason")) if isinstance(first, dict) else ""


_RATE_NAMES = frozenset({"", "rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED"})


def _limit_name(status: int, name: str, body: Any) -> str:
    """Uploads have a limit a day and one a minute, and Google may give both one name. What it was is then in the
    name of the quota (``ErrorInfo`` of google.rpc) or in the text, which is only looked at here."""
    if name not in _RATE_NAMES or (status != 429 and not name):
        return name
    error = body.get("error") if isinstance(body, dict) else None
    said = json.dumps([error.get("details"), error.get("message")] if isinstance(error, dict) else None)
    return "dailyLimitExceeded" if re.search(r"per ?day|1/d\b", said, re.IGNORECASE) else "rateLimitExceeded"


def _refused(what: str, resp: httpx.Response) -> GoogleError:
    try:
        body = resp.json()
        name = _limit_name(resp.status_code, _reason(body), body)
    except _ODD_ANSWER:
        name = "rateLimitExceeded" if resp.status_code == 429 else ""
    return _refusal(what, resp.status_code, name)


def _is_session_address(address: Any) -> bool:
    """Only Google may get the video, whatever an answer says."""
    if not isinstance(address, str):
        return False
    parts = urlsplit(address)
    return parts.scheme == "https" and (parts.hostname or "").endswith(".googleapis.com") and parts.port in (None, 443)


async def start_session(
    access_token: str, *, title: str, description: str, visibility: str, made_for_kids: bool, altered_content: bool,
    total_bytes: int, media_type: str,
) -> str:
    """Open an upload with everything that YouTube must know about the video. Returns the session's address."""
    problem: Optional[GoogleError] = None
    try:
        with unrecorded_requests():
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                resp = await client.post(
                    SESSIONS_URL,
                    params={"uploadType": "resumable", "part": "snippet,status"},
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "X-Upload-Content-Length": str(total_bytes),
                        "X-Upload-Content-Type": media_type,
                    },
                    json={
                        "snippet": {"title": title, "description": description},
                        "status": {
                            "privacyStatus": visibility,
                            "selfDeclaredMadeForKids": made_for_kids,
                            "containsSyntheticMedia": altered_content,
                        },
                    },
                )
        if resp.status_code != 200:
            problem = _refused("start the upload", resp)
        elif not _is_session_address(upload_address := resp.headers.get("Location")):
            problem = GoogleError(0, "Google did not start the upload: no address in its answer")
    except _ODD_ANSWER as e:
        problem = GoogleError(0, f"Google did not start the upload: {type(e).__name__}")
    if problem is not None:
        raise problem  # outside the except, so that the error carries no request
    return upload_address


async def ask_session(upload_address: str, access_token: str, total_bytes: int) -> Upload:
    """What YouTube has of this upload. Changes nothing."""
    return await _put(
        "say how far the upload is", upload_address, access_token, b"", f"bytes */{total_bytes}", _TIMEOUT
    )


async def send_piece(upload_address: str, access_token: str, data: bytes, first_byte: int, total_bytes: int) -> Upload:
    """Send one piece. The piece that completes the file creates the video."""
    return await _put(
        "take a piece of the video", upload_address, access_token, data,
        f"bytes {first_byte}-{first_byte + len(data) - 1}/{total_bytes}", _PIECE_TIMEOUT,
    )


async def _put(
    what: str, upload_address: str, access_token: str, data: bytes, content_range: str, timeout: httpx.Timeout,
) -> Upload:
    problem: Optional[GoogleError] = None
    try:
        with unrecorded_requests():
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.put(upload_address, content=data, headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Length": str(len(data)),
                    "Content-Range": content_range,
                })
        if resp.status_code == 308:
            return Upload(received=_received(resp.headers.get("Range")))
        if resp.status_code in (200, 201):
            return Upload(received=int(content_range.rpartition("/")[2]), video_id=_video_id(resp.json()["id"]))
        if resp.status_code in (404, 410):
            problem = SessionGone(resp.status_code, "Google does not know this upload any more")
        else:
            problem = _refused(what, resp)
    except _ODD_ANSWER as e:
        problem = GoogleError(0, f"Google did not {what}: {type(e).__name__}")
    raise problem


def _received(header: Optional[str]) -> int:
    """``Range: bytes=0-N`` names the last byte Google has. No header: it has none."""
    if header is None:
        return 0
    found = re.fullmatch(r"bytes=0-(\d+)", header.strip())
    if found is None:
        raise ValueError("a range nobody can read")
    return int(found.group(1)) + 1


def _video_id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("no video id")
    return value


async def read_status(access_token: str, video_id: str) -> Optional[VideoStatus]:
    """How the processing of a video goes, or None when YouTube names no such video."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                VIDEOS_URL, params={"part": "status", "id": video_id},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        if resp.status_code == 200:
            items = resp.json().get("items") or []
            if not items:
                return None
            status = items[0]["status"]
            return VideoStatus(
                upload_status=_safe_name(status.get("uploadStatus")),
                failure=_safe_name(status.get("failureReason")),
                rejection=_safe_name(status.get("rejectionReason")),
            )
        problem = _refused("read the video", resp)
    except _ODD_ANSWER as e:
        problem = GoogleError(0, f"YouTube did not answer about the video: {type(e).__name__}")
    raise problem
