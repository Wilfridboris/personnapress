"""Safe server-side fetch of media URLs (Epic 28 retro FN-1).

Every server-side read of a media URL (pool images for X and LinkedIn, the
campaign image on feed posts and WordPress, a Document PDF by its public URL)
goes through ``fetch_media``. The rules:

- https only, no credentials in the URL, default port only;
- the host must be on the media allow-list: the hosts of ``SUPABASE_URL`` (where
  uploaded and generated images are stored) and ``SUPABASE_PUBLIC_URL`` (their
  public address, when it differs) plus ``MEDIA_FETCH_EXTRA_HOSTS``;
- the host must resolve only to public addresses (private, loopback,
  link-local, multicast, reserved and unspecified ranges are refused, IPv4 and
  IPv6, including IPv4-mapped IPv6);
- redirects are never followed;
- the body is streamed and the byte cap is enforced during the read;
- connect and read timeouts are bounded.

A refusal raises ``MediaFetchError`` whose ``kind`` lets the caller pick a plain
message; the URL is never part of the message.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

# Default byte cap for an image read for publishing (uploads are capped at 5 MB;
# generated images stay well under this).
MEDIA_FETCH_MAX_IMAGE_BYTES = 20 * 1024 * 1024

# kinds of refusal
NOT_ALLOWED = "not_allowed"  # scheme, host, port or userinfo refused
BLOCKED_ADDRESS = "blocked_address"  # the host resolves to a non-public address
TOO_LARGE = "too_large"  # the body is over the cap
FAILED = "failed"  # network error, non-2xx, redirect, DNS failure


class MediaFetchError(Exception):
    """A media URL that could not be fetched safely; ``kind`` is one of the constants above."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


@dataclass(frozen=True)
class FetchedMedia:
    data: bytes
    content_type: str


def allowed_media_hosts() -> frozenset[str]:
    """Hosts whose media the server may fetch: the storage host plus configured extras."""
    hosts: set[str] = set()
    for origin in (settings.SUPABASE_URL, settings.SUPABASE_PUBLIC_URL):
        base = urlsplit(origin or "")
        if base.hostname:
            hosts.add(base.hostname.lower())
    for raw in (settings.MEDIA_FETCH_EXTRA_HOSTS or "").split(","):
        host = raw.strip().lower()
        if host:
            hosts.add(host)
    return frozenset(hosts)


def _check_url(url: str) -> str:
    """Return the host of an allowed URL, else raise ``MediaFetchError(NOT_ALLOWED)``."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise MediaFetchError(NOT_ALLOWED, "malformed URL") from exc
    if parts.scheme != "https":
        raise MediaFetchError(NOT_ALLOWED, "scheme")
    if parts.username is not None or parts.password is not None:
        raise MediaFetchError(NOT_ALLOWED, "credentials in URL")
    if port not in (None, 443):
        raise MediaFetchError(NOT_ALLOWED, "port")
    host = (parts.hostname or "").lower()
    if not host or host not in allowed_media_hosts():
        raise MediaFetchError(NOT_ALLOWED, "host")
    return host


def is_allowed_media_url(url: str) -> bool:
    """True when ``url`` passes the scheme and host rules (no DNS lookup)."""
    try:
        _check_url(url)
    except MediaFetchError:
        return False
    return True


def is_storage_media_url(url: str) -> bool:
    """True for a URL a user may set as campaign or pool media.

    A public object in our own storage buckets (the same rule as article
    images, ``is_allowed_image_src``), or an https URL on a configured extra
    media host. Used at input, so platforms that fetch the URL themselves
    (Instagram ``image_url``, Facebook ``url``) only ever get our own media.
    """
    from app.core.html_sanitize import is_allowed_image_src

    if is_allowed_image_src(url):
        return True
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    extra = {h.strip().lower() for h in (settings.MEDIA_FETCH_EXTRA_HOSTS or "").split(",") if h.strip()}
    return parts.scheme == "https" and (parts.hostname or "").lower() in extra


def is_public_address(address: str) -> bool:
    """True only for a globally routable unicast address (IPv4 or IPv6)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return ip.is_global


async def _resolve(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def _check_addresses(host: str) -> None:
    try:
        addresses = await _resolve(host)
    except (OSError, UnicodeError) as exc:
        raise MediaFetchError(FAILED, "DNS lookup failed") from exc
    if not addresses:
        raise MediaFetchError(FAILED, "DNS lookup returned nothing")
    if not all(is_public_address(a) for a in addresses):
        raise MediaFetchError(BLOCKED_ADDRESS, host)


async def fetch_media(url: str, *, max_bytes: int, timeout: float = 15.0) -> FetchedMedia:
    """Fetch ``url`` under the rules in the module docstring; raise ``MediaFetchError`` on refusal."""
    host = _check_url(url)
    await _check_addresses(host)
    limits = httpx.Timeout(timeout, connect=min(timeout, 10.0))
    try:
        async with httpx.AsyncClient(timeout=limits, follow_redirects=False) as client:
            async with client.stream("GET", url) as resp:
                if resp.status_code < 200 or resp.status_code >= 300:
                    # A 3xx is refused too: redirects are never followed.
                    raise MediaFetchError(FAILED, f"status {resp.status_code}")
                declared = resp.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise MediaFetchError(TOO_LARGE, "declared length")
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise MediaFetchError(TOO_LARGE, "body")
                    chunks.append(chunk)
                content_type = resp.headers.get("content-type", "") or ""
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise MediaFetchError(FAILED, type(exc).__name__) from exc
    return FetchedMedia(data=b"".join(chunks), content_type=content_type)
