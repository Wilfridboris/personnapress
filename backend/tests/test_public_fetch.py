"""Guarded public-web fetch (Story 35-1): real local servers prove which address is connected to."""

import asyncio
import datetime
import gzip
import ssl
from contextlib import asynccontextmanager

import httpx
import pytest

from app.core import public_fetch
from app.core.public_fetch import (
    BLOCKED_ADDRESS,
    FAILED,
    NOT_ALLOWED,
    NOT_FOUND,
    TOO_LARGE,
    PublicFetchError,
    PublicOnlyTransport,
    check_public_url,
    decode_text,
    iter_capped,
    public_web_client,
    read_capped,
)

TIMEOUT = httpx.Timeout(5.0)
CHECKED, OTHER = "127.0.0.1", "127.0.0.2"


class _Heads(list):
    connections = 0


@asynccontextmanager
async def _server(address, port=0, *, reply=None, context=None):
    """A minimal HTTP server; yields ``(port, raw request heads)``. ``heads.connections`` counts the accepted ones."""
    heads = _Heads()

    async def handle(reader, writer):
        heads.connections += 1
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
                heads.append(head)
                body = f"from {address}".encode()
                extra = reply(head) if reply else None
                writer.write(extra or b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, address, port, ssl=context)
    try:
        yield server.sockets[0].getsockname()[1], heads
    finally:
        server.close()


@pytest.fixture
def local(monkeypatch):
    """Let the guard treat the test servers' loopback addresses and ports as public ones."""

    def allow(answers, *ports, public=(CHECKED, OTHER)):
        lookups = []

        async def resolve(host, port):
            lookups.append(host)
            value = answers[host]
            return list(value.pop(0) if isinstance(value[0], list) else value)

        monkeypatch.setattr(public_fetch, "_resolve", resolve)
        monkeypatch.setattr(public_fetch, "_is_public", lambda a: a in public)
        monkeypatch.setattr(public_fetch, "ALLOWED_PORTS", frozenset(ports))
        return lookups

    return allow


async def _get(url, client=None):
    async with client or public_web_client(timeout=TIMEOUT) as c, c.stream("GET", url) as resp:
        return resp, await read_capped(resp, 1000)


# ── Pinning ──────────────────────────────────────────────────────────────────


async def test_connects_only_to_the_address_that_was_checked(local):
    """The DNS answer changes right after the check: the second answer is never used."""
    async with _server(CHECKED) as (port, checked), _server(OTHER, port) as (_, other):
        lookups = local({"site.example.com": [[CHECKED], [OTHER], [OTHER]]}, port)
        _, body = await _get(f"http://site.example.com:{port}/page?q=1")
    assert body == b"from 127.0.0.1"
    assert lookups == ["site.example.com"] and other == []
    assert checked[0].startswith("GET /page?q=1 HTTP/1.1")
    encodings = [line for line in checked[0].lower().split("\r\n") if line.startswith("accept-encoding:")]
    assert encodings == ["accept-encoding: gzip"]  # all that read_capped can unpack
    assert f"host: site.example.com:{port}\r\n" in checked[0].lower()


async def test_every_redirect_hop_is_checked_and_relative_ones_stay_on_the_host(local):
    def reply(head):
        target = {"/": "/next", "/next": "http://internal.example.com:%d/" % port}[head.split(" ")[1]]
        return f"HTTP/1.1 302 Found\r\nLocation: {target}\r\nContent-Length: 0\r\n\r\n".encode()

    async with _server(CHECKED, reply=reply) as (port, checked), _server(OTHER, port) as (_, internal):
        lookups = local({"site.example.com": [CHECKED], "internal.example.com": [OTHER]}, port, public=(CHECKED,))
        with pytest.raises(PublicFetchError) as exc:
            await _get(f"http://site.example.com:{port}/")
    assert exc.value.kind == BLOCKED_ADDRESS and OTHER not in str(exc.value)
    assert lookups == ["site.example.com", "site.example.com", "internal.example.com"]
    assert len(checked) == 2 and internal == []


async def test_a_dead_address_falls_back_to_the_next_checked_one(local):
    async with _server(OTHER) as (port, heads):  # nothing listens on CHECKED at this port
        local({"site.example.com": [CHECKED, OTHER]}, port)
        _, body = await _get(f"http://site.example.com:{port}/")
    assert body == b"from 127.0.0.2" and len(heads) == 1


async def test_a_connection_is_never_reused(local):
    async with _server(CHECKED) as (port, heads):
        lookups = local({"a.example.com": [CHECKED], "b.example.com": [CHECKED]}, port)
        async with public_web_client(timeout=TIMEOUT) as client:
            for host in ("a", "b", "a"):
                async with client.stream("GET", f"http://{host}.example.com:{port}/") as resp:
                    await read_capped(resp, 1000)
    assert len(lookups) == 3
    # The server keeps a connection open for more requests, so reuse would show here.
    assert heads.connections == len(heads) == 3
    assert all("connection: close" in head.lower() for head in heads)


async def test_proxy_settings_in_the_environment_are_ignored(local, monkeypatch):
    async with _server(CHECKED) as (port, _), _server(OTHER) as (proxy_port, proxied):
        monkeypatch.setenv("HTTP_PROXY", f"http://{OTHER}:{proxy_port}")
        monkeypatch.setenv("ALL_PROXY", f"http://{OTHER}:{proxy_port}")
        local({"site.example.com": [CHECKED]}, port)
        _, body = await _get(f"http://site.example.com:{port}/")
    assert body == b"from 127.0.0.1" and proxied == []


# ── Certificates ─────────────────────────────────────────────────────────────


def _certificate(tmp_path, name):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = tmp_path / "cert.pem"
    path.write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return str(path)


async def test_the_certificate_is_checked_against_the_original_host_name(local, tmp_path):
    pem = _certificate(tmp_path, "site.example.com")
    names = []
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(pem)
    server_context.sni_callback = lambda _sock, name, _ctx: names.append(name)
    trusting = ssl.create_default_context(cafile=pem)

    def client():
        inner = httpx.AsyncHTTPTransport(verify=trusting, trust_env=False)
        return httpx.AsyncClient(transport=PublicOnlyTransport(inner), trust_env=False)

    async with _server(CHECKED, context=server_context) as (port, heads):
        local({"site.example.com": [CHECKED], "other.example.com": [CHECKED]}, port)
        _, body = await _get(f"https://site.example.com:{port}/", client())
        assert body == b"from 127.0.0.1" and names == ["site.example.com"]
        with pytest.raises(httpx.ConnectError):  # the certificate is for another name
            await _get(f"https://other.example.com:{port}/", client())
        with pytest.raises(httpx.ConnectError):  # the real client does not trust this certificate
            await _get(f"https://site.example.com:{port}/")
    assert len(heads) == 1


# ── Address and URL rules ────────────────────────────────────────────────────


def _offline(monkeypatch, answers):
    """The real rules over a mock network; returns the hosts that were connected to."""
    reached = []

    async def resolve(host, port):
        if isinstance(answers, Exception):
            raise answers
        return list(answers)

    def handler(request):
        reached.append(request.url.host)
        return httpx.Response(200, stream=httpx.ByteStream(b"ok"))

    monkeypatch.setattr(public_fetch, "_resolve", resolve)
    monkeypatch.setattr(public_fetch.httpx, "AsyncHTTPTransport", lambda **_kw: httpx.MockTransport(handler))
    return reached


@pytest.mark.parametrize("answers", [
    ["127.0.0.1"], ["10.0.0.1"], ["172.16.0.1"], ["192.168.0.1"], ["169.254.169.254"], ["100.64.0.1"], ["0.0.0.0"],
    ["224.0.0.1"], ["::1"], ["fe80::1%eth0"], ["fd00::1"], ["fec0::1"], ["::ffff:10.0.0.1"], ["64:ff9b::a9fe:a9fe"],
    ["8.8.8.8", "10.0.0.1"], ["2606:4700::1111", "::1"],
])
async def test_any_non_public_answer_refuses_the_host(monkeypatch, answers):
    reached = _offline(monkeypatch, answers)
    with pytest.raises(PublicFetchError) as exc:
        await _get("https://site.example.com/")
    assert exc.value.kind == BLOCKED_ADDRESS and reached == []


@pytest.mark.parametrize("url", [
    "ftp://site.example.com/", "https://user@site.example.com/", "https://u:p@site.example.com/",
    "https://site.example.com:8443/", "http://site.example.com:0/", "/relative",
])
async def test_odd_urls_are_refused(monkeypatch, url):
    reached = _offline(monkeypatch, ["8.8.8.8"])
    with pytest.raises(PublicFetchError) as exc:
        await _get(url)
    assert exc.value.kind == NOT_ALLOWED and reached == []


@pytest.mark.parametrize("url,kind", [
    ("https://example.com", None), ("http://example.com:443/a?b=1", None), ("https://8.8.8.8/", None),
    ("https://[2606:4700::1111]/", None), ("https://b\u00fccher.example/", None),
    ("https://user@example.com/", NOT_ALLOWED), ("https://u:p@example.com/", NOT_ALLOWED),
    ("https://example.com:8443/", NOT_ALLOWED), ("ftp://example.com/", NOT_ALLOWED), ("http://[::1", NOT_ALLOWED),
    ("http://127.0.0.1/", BLOCKED_ADDRESS), ("http://10.0.0.1/", BLOCKED_ADDRESS), ("http://[::1]/", BLOCKED_ADDRESS),
    ("http://169.254.169.254/latest", BLOCKED_ADDRESS), ("http://localhost/", BLOCKED_ADDRESS),
    ("http://app.localhost./", BLOCKED_ADDRESS),
])
def test_an_address_is_checked_before_it_is_saved_without_a_lookup(monkeypatch, url, kind):
    monkeypatch.setattr(public_fetch, "_resolve", None)
    if kind is None:
        return check_public_url(url)
    with pytest.raises(PublicFetchError) as exc:
        check_public_url(url)
    assert exc.value.kind == kind


async def test_public_ipv6_and_both_ports_are_reached(monkeypatch):
    reached = _offline(monkeypatch, ["2606:4700::1111", "8.8.8.8"])
    for url in ("https://site.example.com/", "http://site.example.com:443/", "https://site.example.com:80/"):
        await _get(url)
    assert reached == ["2606:4700::1111"] * 3


@pytest.mark.parametrize("answers", [OSError("no such host"), []])
async def test_a_failed_lookup_has_its_own_kind(monkeypatch, answers):
    _offline(monkeypatch, answers)
    with pytest.raises(PublicFetchError) as exc:
        await _get("https://site.example.com/")
    assert exc.value.kind == NOT_FOUND


async def test_at_most_five_redirects_and_their_bodies_are_not_read(monkeypatch):
    hops = []

    class Unread(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("a redirect body was read")
            yield b""

    def handler(request):
        hops.append(request.url.path)
        n = int(request.url.path.strip("/"))
        if n == 0:
            return httpx.Response(200, stream=httpx.ByteStream(b"done"))
        return httpx.Response(302, headers={"location": f"/{n - 1}", "content-encoding": "gzip"}, stream=Unread())

    _offline(monkeypatch, ["8.8.8.8"])
    monkeypatch.setattr(public_fetch.httpx, "AsyncHTTPTransport", lambda **_kw: httpx.MockTransport(handler))
    resp, body = await _get("https://site.example.com/5")
    assert body == b"done" and len(hops) == 6 and str(resp.url) == "https://site.example.com/0"
    with pytest.raises(httpx.TooManyRedirects):
        await _get("https://site.example.com/6")


# ── Bodies ───────────────────────────────────────────────────────────────────


def _body(data, **headers):
    return httpx.Response(200, headers={k.replace("_", "-"): v for k, v in headers.items()},
                          stream=httpx.ByteStream(data))


async def test_read_capped_allows_the_limit_and_refuses_one_byte_more():
    assert await read_capped(_body(b"x" * 10), 10) == b"x" * 10
    for response in (_body(b"x" * 11), _body(b"", content_length="11")):
        with pytest.raises(PublicFetchError) as exc:
            await read_capped(response, 10)
        assert exc.value.kind == TOO_LARGE


async def test_gzip_is_unpacked_within_the_limit():
    packed = gzip.compress(b"hello " * 100)
    assert await read_capped(_body(packed, content_encoding="gzip"), 600) == b"hello " * 100
    bomb = gzip.compress(b"\0" * 5_000_000)
    assert len(bomb) < 10_000
    with pytest.raises(PublicFetchError) as exc:
        await read_capped(_body(bomb, content_encoding="gzip"), 10_000)
    assert exc.value.kind == TOO_LARGE


@pytest.mark.parametrize("data,encoding", [(b"not gzip", "gzip"), (b"x", "br"), (b"x", "gzip, gzip")])
async def test_an_unreadable_encoding_is_a_failure(data, encoding):
    with pytest.raises(PublicFetchError) as exc:
        await read_capped(_body(data, content_encoding=encoding), 100)
    assert exc.value.kind == FAILED


async def test_every_gzip_member_is_read_under_one_limit(monkeypatch):
    members = gzip.compress(b"one ") + gzip.compress(b"two ") + gzip.compress(b"three")
    # Split anywhere, also between two members; padding after the last one is ignored.
    for size in (1, 7, 1000):
        chunks = [(members + b"\0" * 8)[i:i + size] for i in range(0, len(members) + 8, size)]

        async def stream():
            for chunk in chunks:
                yield chunk

        response = httpx.Response(200, headers={"content-encoding": "gzip"}, content=stream())
        assert await read_capped(response, 1000) == b"one two three"
    with pytest.raises(PublicFetchError) as exc:
        await read_capped(_body(gzip.compress(b"x" * 60) * 2, content_encoding="gzip"), 100)
    assert exc.value.kind == TOO_LARGE
    monkeypatch.setattr(public_fetch, "MAX_GZIP_MEMBERS", 2)
    with pytest.raises(PublicFetchError) as exc:
        await read_capped(_body(members, content_encoding="gzip"), 1000)
    assert exc.value.kind == FAILED


async def test_a_gzip_body_that_ends_early_is_a_failure():
    packed = gzip.compress(b"hello " * 100)
    for cut in (packed[:-1], packed[:5], packed + packed[:20]):
        with pytest.raises(PublicFetchError) as exc:
            await read_capped(_body(cut, content_encoding="gzip"), 10_000)
        assert exc.value.kind == FAILED
    assert await read_capped(_body(b"", content_encoding="gzip"), 10) == b""


@pytest.mark.parametrize("charset", ["idna", "undefined", "hex", "zlib", "punycode", "no-such-charset", '"a\x00b"'])
def test_an_unusable_charset_falls_back_to_utf8(charset):
    response = httpx.Response(200, headers=[(b"content-type", f"text/html; charset={charset}".encode())])
    assert decode_text(response, "caf\u00e9 \u2192".encode() + b"\xff") == "caf\u00e9 \u2192\ufffd"


def test_utf16_without_a_byte_order_mark_is_read():
    assert decode_text(_body(b"", content_type="text/html; charset=utf-16"), "hello".encode("utf-16-le")) == "hello"


def test_text_is_decoded_like_httpx_does():
    assert decode_text(_body(b"", content_type="text/html; charset=latin-1"), "café".encode("latin-1")) == "café"
    assert decode_text(_body(b""), "café".encode()) == "café"


# ── In pieces ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("packed", [False, True])
async def test_the_pieces_are_the_body_and_stop_at_the_limit(local, packed):
    body = bytes(range(256)) * 2000
    sent = gzip.compress(body) if packed else body

    def reply(head):
        extra = "Content-Encoding: gzip\r\n" if packed else ""
        return f"HTTP/1.1 200 OK\r\n{extra}Content-Length: {len(sent)}\r\n\r\n".encode() + sent

    async with _server(CHECKED, reply=reply) as (port, _):
        local({"site.example.com": [CHECKED]}, port)
        for limit, whole in ((len(body), True), (len(body) - 1, False)):
            got = bytearray()
            async with public_web_client(timeout=TIMEOUT) as c, c.stream("GET", f"http://site.example.com:{port}/") as resp:
                if whole:
                    async for piece in iter_capped(resp, limit):
                        got += piece
                    assert got == body
                else:
                    with pytest.raises(PublicFetchError) as exc:
                        async for piece in iter_capped(resp, limit):
                            got += piece
                    assert exc.value.kind == TOO_LARGE and len(got) <= limit
