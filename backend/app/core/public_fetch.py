"""Guarded fetch of a public web page the user points at (Epic 35, Story 35-1).

``safe_fetch`` reads our own media from an allow-list of hosts. This module is
for the other case: any public website (brand voice scraping, link imports).
The rules hold for the first request and for every redirect hop, because they
live in the transport and not in the caller:

- http or https, no credentials in the URL, port 80 or 443 only;
- the host is resolved once, and every answer must be a public address;
- the connection goes to one of those checked addresses, never to a second DNS
  lookup, so an answer that changes in between cannot help;
- the ``Host`` header and the TLS server name (so also the certificate check)
  stay on the original host name;
- a connection serves one request: two host names on one address never share
  a connection whose certificate was checked for the other name;
- the body of a redirect is never read, and ``read_capped`` bounds the rest.

A refusal raises ``PublicFetchError`` whose ``kind`` lets the caller pick a
plain message; the address is never part of the error.

There is no limit on the whole request here: httpx bounds each connect and
each read, so a server that sends one byte at a time can hold a caller for
hours. Every caller must add its own total limit, for example
``async with asyncio.timeout(seconds)`` around the request and the body read.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import zlib
from itertools import zip_longest
from typing import AsyncIterator, Optional

import httpx

from app.core.safe_fetch import BLOCKED_ADDRESS, FAILED, NOT_ALLOWED, TOO_LARGE, is_public_address

__all__ = [
    "BLOCKED_ADDRESS", "FAILED", "NOT_ALLOWED", "NOT_FOUND", "TOO_LARGE",
    "PublicFetchError", "PublicOnlyTransport", "check_public_url", "decode_text", "iter_capped", "public_web_client",
    "read_capped",
]

NOT_FOUND = "not_found"  # the host name has no address; FAILED is content that cannot be read

ALLOWED_PORTS = frozenset({80, 443})
_DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_REDIRECTS = 5
# A host may list many addresses; a dead one must not use up the whole budget.
MAX_CONNECT_ATTEMPTS = 4
# Some servers send one gzip member per block; past this it is not a real page.
MAX_GZIP_MEMBERS = 1000
# Text codecs of Python that are no charset of a page: slow or always failing.
_NOT_A_CHARSET = frozenset({"idna", "punycode", "undefined"})


class PublicFetchError(Exception):
    """A URL that may not be fetched, or a body that may not be read; see ``kind``."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


def _check_url(url: httpx.URL) -> tuple[str, int]:
    """Return ``(host, port)`` of an allowed URL, else raise ``PublicFetchError(NOT_ALLOWED)``."""
    if url.scheme not in _DEFAULT_PORTS:
        raise PublicFetchError(NOT_ALLOWED, "scheme")
    if url.userinfo:
        raise PublicFetchError(NOT_ALLOWED, "credentials in URL")
    port = _DEFAULT_PORTS[url.scheme] if url.port is None else url.port
    if port not in ALLOWED_PORTS:
        raise PublicFetchError(NOT_ALLOWED, "port")
    # The ASCII (punycode) form: what DNS and the certificate use.
    host = url.raw_host.decode("ascii")
    if not host:
        raise PublicFetchError(NOT_ALLOWED, "host")
    return host, port


def _is_public(address: str) -> bool:
    if not is_public_address(address):
        return False
    # Deprecated site-local IPv6 (fec0::/10) is internal, but Python calls it global.
    return not getattr(ipaddress.ip_address(address.split("%", 1)[0]), "is_site_local", False)


def check_public_url(url: str) -> None:
    """Refuse a URL that ``public_web_client`` would refuse without any DNS lookup.

    For the moment an address is saved: scheme, credentials, port, and a host
    that is itself a non-public address. Raises ``PublicFetchError``. A host
    name is only resolved, and checked, when the page is read.
    """
    try:
        host, _port = _check_url(httpx.URL(url))
    except httpx.InvalidURL as exc:
        raise PublicFetchError(NOT_ALLOWED, "malformed URL") from exc
    name = host.rstrip(".").lower()
    if name == "localhost" or name.endswith(".localhost"):
        raise PublicFetchError(BLOCKED_ADDRESS)
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return
    if not _is_public(name):
        raise PublicFetchError(BLOCKED_ADDRESS)


async def _resolve(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def _checked_addresses(host: str, port: int) -> list[str]:
    """Resolve ``host`` once and return its addresses in the order to try them."""
    try:
        addresses = list(dict.fromkeys(await _resolve(host, port)))
    except (OSError, UnicodeError) as exc:
        raise PublicFetchError(NOT_FOUND, "DNS lookup failed") from exc
    if not addresses:
        raise PublicFetchError(NOT_FOUND, "DNS lookup returned nothing")
    if not all(_is_public(address) for address in addresses):
        raise PublicFetchError(BLOCKED_ADDRESS)
    # Alternate the families, the resolver's first choice first, so a server
    # without a working IPv6 (or IPv4) route still reaches the other family.
    first_is_v6 = ":" in addresses[0]
    preferred = [a for a in addresses if (":" in a) == first_is_v6]
    others = [a for a in addresses if (":" in a) != first_is_v6]
    mixed = [a for pair in zip_longest(preferred, others) for a in pair if a is not None]
    return mixed[:MAX_CONNECT_ATTEMPTS]


class PublicOnlyTransport(httpx.AsyncBaseTransport):
    """Sends each request to an address that was checked to be public (see the module docstring)."""

    def __init__(self, inner: Optional[httpx.AsyncBaseTransport] = None):
        self._inner = inner or httpx.AsyncHTTPTransport(
            trust_env=False, limits=httpx.Limits(max_keepalive_connections=0)
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host, port = _check_url(request.url)
        addresses = await _checked_addresses(host, port)
        headers = request.headers.copy()
        headers["Connection"] = "close"
        for attempt, address in enumerate(addresses, start=1):
            pinned = httpx.Request(
                request.method,
                request.url.copy_with(host=address),
                headers=headers,  # carries the original Host
                stream=request.stream,
                extensions={**request.extensions, "sni_hostname": host},
            )
            try:
                response = await self._inner.handle_async_request(pinned)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout):
                # Nothing was sent yet, so the next checked address may be tried.
                if attempt == len(addresses):
                    raise
        if response.has_redirect_location:
            # httpx reads a redirect's body in full before it follows it.
            await response.aclose()
            kept = [(k, v) for k, v in response.headers.multi_items()
                    if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")]
            return httpx.Response(
                response.status_code, headers=kept, stream=httpx.ByteStream(b""), extensions=response.extensions
            )
        # httpx binds the response to the original request, so a relative
        # redirect resolves on the original host and is checked again here.
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


def public_web_client(*, timeout: httpx.Timeout, headers: Optional[dict[str, str]] = None) -> httpx.AsyncClient:
    """An ``AsyncClient`` that only reaches public websites.

    Follows at most ``MAX_REDIRECTS`` redirects, each one checked. Proxy
    settings in the environment are ignored: a proxy would do its own lookup.
    Read bodies with ``client.stream`` and ``read_capped`` (or ``iter_capped``
    for a body too large for memory); ``client.get`` has no size limit. ``timeout`` bounds each connect and each read, not the whole
    request: put ``asyncio.timeout`` around it (see the module docstring).
    """
    return httpx.AsyncClient(
        transport=PublicOnlyTransport(),
        trust_env=False,
        timeout=timeout,
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        # Only what ``read_capped`` can unpack within a limit.
        headers={"Accept-Encoding": "gzip", **(headers or {})},
    )


class _Gunzip:
    """Unpacks a gzip body of one or more members, at most ``max_bytes`` + 1 bytes of output."""

    def __init__(self, max_bytes: int):
        self.room = max_bytes + 1
        self.members = 0
        self.member = None  # the member being read

    def feed(self, data: bytes) -> bytes:
        out = bytearray()
        while data and self.room > 0:
            if self.member is None:
                if self.members and not data.startswith(b"\x1f"):
                    break  # padding after the last member
                self.members += 1
                if self.members > MAX_GZIP_MEMBERS:
                    raise PublicFetchError(FAILED, "gzip members")
                self.member = zlib.decompressobj(16 + zlib.MAX_WBITS)
            try:
                part = self.member.decompress(data, self.room)
            except zlib.error as exc:
                raise PublicFetchError(FAILED, "gzip") from exc
            out += part
            self.room -= len(part)
            data = b""
            if self.member.eof:
                data, self.member = self.member.unused_data, None
        return bytes(out)


async def iter_capped(response: httpx.Response, max_bytes: int) -> AsyncIterator[bytes]:
    """The unpacked body in pieces, raising TOO_LARGE as soon as it passes ``max_bytes``.

    The limit counts both the bytes received and the bytes after unpacking,
    and gzip is unpacked with a bounded output, so a small file that unpacks
    to gigabytes never reaches memory. A gzip body that ends early is FAILED.
    """
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise PublicFetchError(TOO_LARGE, "declared length")
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding in ("", "identity"):
        gunzip = None
    elif encoding in ("gzip", "x-gzip"):
        gunzip = _Gunzip(max_bytes)
    else:
        raise PublicFetchError(FAILED, "content encoding")

    received = unpacked = 0
    async for chunk in response.aiter_raw():
        received += len(chunk)
        piece = gunzip.feed(chunk) if gunzip else chunk
        unpacked += len(piece)
        if received > max_bytes or unpacked > max_bytes:
            raise PublicFetchError(TOO_LARGE, "body")
        yield piece
    if gunzip and gunzip.member is not None:
        raise PublicFetchError(FAILED, "gzip ends early")


async def read_capped(response: httpx.Response, max_bytes: int) -> bytes:
    """The whole body in memory, under the rules of ``iter_capped``."""
    body = bytearray()
    async for piece in iter_capped(response, max_bytes):
        body += piece
    return bytes(body)


def decode_text(response: httpx.Response, body: bytes) -> str:
    """The text of ``body`` in the charset ``response`` declares, else (or when that is unusable) UTF-8."""
    charset = (response.charset_encoding or "utf-8").lower()
    if charset not in _NOT_A_CHARSET:
        try:
            # Refuses codecs that are not text (hex, zlib) before they run.
            return body.decode(charset, "replace")
        except (LookupError, ValueError):
            pass
    return body.decode("utf-8", "replace")
