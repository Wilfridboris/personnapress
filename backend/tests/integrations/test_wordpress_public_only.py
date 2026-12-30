"""The address of a WordPress site is typed by a person, so our server may only call public websites with it."""
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.core import public_fetch
from app.core.exceptions import PlatformError
from app.integrations import wordpress
from app.integrations.public_request import was_nothing_public
from app.routers import publishing

INSIDE = [
    "http://127.0.0.1:8000", "http://127.0.0.1", "http://localhost", "http://[::1]", "http://169.254.169.254",
    "http://10.0.0.5", "http://192.168.1.1", "http://[::ffff:127.0.0.1]", "http://2130706433",
]
NOT_A_SITE = [
    "https://wp.example.com:8443", "ftp://wp.example.com", "file:///etc/passwd", "https://user:pw@wp.example.com",
    "https://wp.example.com/?x=", "https://wp.example.com/#", "wp.example.com", "", "https://",
]


class Network:
    """What would leave the server: which addresses were called, after which lookups."""

    def __init__(self, monkeypatch, lookups=None, status=200, error=None):
        self.called = []

        async def resolve(host, port):
            found = (lookups or {}).get(host, "93.184.216.34" if host.endswith("example.com") else host)
            return [found.strip("[]")]

        async def send(_transport, request):
            self.called.append((request.method, request.url.host, request.headers["host"]))
            if error:
                raise error
            return httpx.Response(status, json={"id": 1, "link": "https://wp.example.com/p"})

        monkeypatch.setattr(public_fetch, "_resolve", resolve)
        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)


@pytest.mark.parametrize("address", INSIDE + NOT_A_SITE)
async def test_connecting_never_calls_an_address_that_is_no_public_site(monkeypatch, address):
    net = Network(monkeypatch)
    with pytest.raises(wordpress.SiteNotReached):
        await wordpress.validate_credentials(address, "admin", "pw")
    assert net.called == []


@pytest.mark.parametrize("inside", ["127.0.0.1", "169.254.169.254", "10.1.2.3", "::1"])
async def test_a_public_name_that_leads_inside_is_not_called(monkeypatch, inside):
    net = Network(monkeypatch, lookups={"wp.example.com": inside})
    with pytest.raises(wordpress.SiteNotReached):
        await wordpress.validate_credentials("https://wp.example.com", "admin", "pw")
    assert net.called == []


async def test_a_public_site_is_checked_at_the_address_that_was_looked_up(monkeypatch):
    net = Network(monkeypatch)
    assert await wordpress.validate_credentials("https://wp.example.com/blog/", "admin", "pw") == "https://wp.example.com/blog/"
    assert net.called == [("GET", "93.184.216.34", "wp.example.com")]


@pytest.mark.parametrize("status", [301, 403, 404, 500])
async def test_another_answer_of_the_site_is_no_connection(monkeypatch, status):
    net = Network(monkeypatch, status=status)
    with pytest.raises(PlatformError) as refused:
        await wordpress.validate_credentials("https://wp.example.com", "admin", "pw")
    assert refused.value.status_code == status and len(net.called) == 1


@pytest.mark.parametrize("error", [httpx.ConnectError("closed"), httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("odd")])
async def test_no_answer_and_a_forbidden_address_read_the_same(monkeypatch, error):
    Network(monkeypatch, error=error)
    client = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    answers = []
    for address in ("https://wp.example.com", "http://127.0.0.1:8000", "http://169.254.169.254"):
        body = publishing.ConnectionCreate(platform="wordpress", site_url=address, credential="pw")
        with patch.object(publishing, "get_client", AsyncMock(return_value=client)), pytest.raises(HTTPException) as refused:
            await publishing.create_platform_connection(client.id, body, {"user_id": str(client.user_id)}, MagicMock())
        answers.append((refused.value.status_code, refused.value.detail))
    assert answers[0][0] == 400 and answers[0][1]["error"]["code"] == "SITE_NOT_REACHED"
    assert answers[0] == answers[1] == answers[2]


@pytest.mark.parametrize("address", ["http://127.0.0.1:8000", "http://169.254.169.254", "https://wp.example.com"])
async def test_publishing_to_a_stored_address_that_leads_inside_sends_nothing(monkeypatch, address):
    net = Network(monkeypatch, lookups={"wp.example.com": "127.0.0.1"})
    campaign = SimpleNamespace(blog_html="<h1>T</h1><p>x</p>", image_url=None)
    with pytest.raises(public_fetch.PublicFetchError) as refused:
        await wordpress.publish_post({"site_url": address, "username": "a", "credential": "b"}, campaign)
    assert net.called == []
    assert was_nothing_public(refused.value)


def test_connecting_is_limited_per_account():
    limits = publishing.limiter._route_limits["app.routers.publishing.create_platform_connection_route"]
    assert [str(limit.limit) for limit in limits] == ["10 per 1 minute"]
