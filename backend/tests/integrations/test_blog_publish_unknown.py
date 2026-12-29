"""When a blog site does not answer, or refuses: is the article surely not live, or does nobody know (Story 36-6a)?"""
from types import SimpleNamespace

import httpx
import pytest

from app.core.exceptions import PlatformError
from app.integrations import webflow, wordpress, wordpress_com
from app.services.publish_dispatch import is_outcome_unknown

CAMPAIGN = SimpleNamespace(blog_html="<h1>Hello</h1><p>Text</p>", image_url=None)
SITES = {
    "wordpress": (wordpress, {"site_url": "https://a.example", "username": "me", "credential": "pw"}),
    "wordpress-com": (wordpress_com, {"access_token": "t", "blog_id": "7"}),
    "webflow": (webflow, {"token": "t", "collection_id": "c"}),
}
LOST = httpx.ReadTimeout("no answer")


@pytest.fixture
def site(monkeypatch):
    """The site gives these answers, one to each request: a status, (status, body) or an error."""
    real, sent = httpx.AsyncClient, []

    def _use(*answers):
        waiting = list(answers)

        def handler(request):
            sent.append(request.method)
            answer = waiting.pop(0)
            if isinstance(answer, Exception):
                raise answer
            status, body = answer if isinstance(answer, tuple) else (answer, {})
            return httpx.Response(status, **({"json": body} if isinstance(body, dict) else {"text": body}))

        monkeypatch.setattr(httpx, "AsyncClient", lambda **_: real(transport=httpx.MockTransport(handler)))
        return sent

    return _use


MADE = (201, {"id": 5})


@pytest.mark.parametrize("platform, answers, unknown", [
    # The request that makes the article public.
    ("wordpress", [MADE, LOST], True),
    ("wordpress-com", [LOST], True),
    ("webflow", [MADE, LOST], True),
    ("wordpress-com", [502], True),
    ("webflow", [MADE, 502, 204], True),
    # A clear refusal of it.
    ("wordpress", [MADE, 403, 200], False),
    ("wordpress-com", [403], False),
    ("webflow", [MADE, 400, 204], False),
    # The site went wrong, and the article was deleted again, or not.
    ("wordpress", [MADE, 502, 200], False),
    ("wordpress", [MADE, 502, 502], True),
    ("wordpress", [MADE, 502, LOST], True),
    # Everything before it: there is only a draft.
    ("wordpress", [LOST], False),
    ("wordpress", [500], False),
    ("wordpress", [(201, "not json")], False),
    ("webflow", [LOST], False),
    ("webflow", [500], False),
])
async def test_what_a_failed_blog_publish_leaves_behind(site, platform, answers, unknown):
    module, creds = SITES[platform]
    site(*answers)
    with pytest.raises(Exception) as caught:
        await module.publish_post(creds, CAMPAIGN)
    assert is_outcome_unknown(caught.value) is unknown


@pytest.mark.parametrize("platform", SITES)
async def test_credentials_that_miss_something_send_nothing(site, platform):
    sent = site()
    with pytest.raises((KeyError, PlatformError)) as caught:
        await SITES[platform][0].publish_post({}, CAMPAIGN)
    assert sent == [] and not is_outcome_unknown(caught.value)


@pytest.mark.parametrize("platform, answers, link", [
    ("wordpress", [MADE, (200, {"link": "https://a.example/hello"})], "https://a.example/hello"),
    ("wordpress", [MADE, (200, "<html>")], ""),
    ("wordpress", [MADE, (200, "[]")], ""),
    ("wordpress-com", [(200, {"URL": "https://b.example/hello"})], "https://b.example/hello"),
    ("wordpress-com", [(200, "<html>")], ""),
])
async def test_an_article_that_is_live_stays_live_whatever_the_answer_holds(site, platform, answers, link):
    module, creds = SITES[platform]
    site(*answers)
    assert await module.publish_post(creds, CAMPAIGN) == link
