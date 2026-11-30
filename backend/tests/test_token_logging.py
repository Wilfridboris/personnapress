"""Tokens stay out of logs and URLs (Epic 28 retro FN-2)."""

import logging
from unittest.mock import patch

import httpx

TOKEN = "SECRET-PAGE-TOKEN"


def test_app_startup_quiets_http_client_loggers():
    import app.main  # noqa: F401  (module import runs the logging setup)

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING


def _recording_client(seen: list[httpx.Request], body: dict):
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    def factory(*args, **kwargs):
        kwargs.pop("transport", None)
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    return factory


async def test_meta_graph_reads_send_the_token_in_the_header_not_the_url():
    from app.integrations import meta

    seen: list[httpx.Request] = []
    body = {"status_code": "FINISHED", "permalink": "p", "permalink_url": "p", "data": []}
    with patch.object(meta.httpx, "AsyncClient", _recording_client(seen, body)):
        await meta.get_instagram_container_status("c-1", TOKEN)
        await meta.fetch_instagram_permalink("m-1", TOKEN)
        await meta.fetch_instagram_media_details("m-1", TOKEN)
        await meta.fetch_facebook_permalink("p-1", TOKEN)
        await meta.fetch_facebook_story_url("page-1", TOKEN, "s-1")
        await meta.discover_accounts(TOKEN)
        await meta.discover_threads_user_id("ig-1", TOKEN)

    assert len(seen) == 7
    for request in seen:
        assert TOKEN not in str(request.url)
        assert request.headers["authorization"] == f"Bearer {TOKEN}"


async def test_meta_metrics_reads_send_the_token_in_the_header_not_the_url():
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.integrations import meta_metrics

    seen: list[httpx.Request] = []
    post = SimpleNamespace(id="pp-1", client_id="c-1", platform_post_id="123_456")
    async with _recording_client(seen, {"data": []})() as client:
        now = datetime.now(timezone.utc)
        await meta_metrics._fetch_facebook(client, post, {"page_access_token": TOKEN}, now)
        await meta_metrics._fetch_instagram(client, post, {"page_access_token": TOKEN}, now)

    assert len(seen) >= 3
    for request in seen:
        assert TOKEN not in str(request.url)
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
