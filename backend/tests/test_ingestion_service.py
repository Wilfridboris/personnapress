"""Unit tests for services/ingestion.py."""
import asyncio
import io
import sys
from contextlib import ExitStack
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

# ── Stub heavy optional dependencies not installed in test env ────────────────
# docx is tested separately below


# ── extract_clean_text ────────────────────────────────────────────────────────

def test_extract_clean_text_removes_nav_and_footer():
    from app.services.ingestion import extract_clean_text

    html = """
    <html><body>
      <nav>menu items</nav>
      <main><p>Good content here</p></main>
      <footer>Footer text</footer>
    </body></html>
    """
    result = extract_clean_text(html)
    assert "Good content here" in result
    assert "menu items" not in result
    assert "Footer text" not in result


def test_extract_clean_text_strips_class_patterns():
    from app.services.ingestion import extract_clean_text

    html = """
    <html><body>
      <div class="cookie-banner">Accept cookies</div>
      <div class="sidebar ad-block">Buy stuff</div>
      <article><p>Real content</p></article>
    </body></html>
    """
    result = extract_clean_text(html)
    assert "Real content" in result
    assert "Accept cookies" not in result
    assert "Buy stuff" not in result


def test_extract_clean_text_handles_empty_body():
    from app.services.ingestion import extract_clean_text

    result = extract_clean_text("<html><body></body></html>")
    assert isinstance(result, str)


def test_extract_clean_text_collapses_blank_lines():
    from app.services.ingestion import extract_clean_text

    # Three or more consecutive newlines should be collapsed to at most two
    html = "<main><p>Paragraph one</p><p></p><p></p><p></p><p>Paragraph two</p></main>"
    result = extract_clean_text(html)
    # Should not have three+ consecutive newlines
    assert "\n\n\n" not in result
    assert "Paragraph one" in result
    assert "Paragraph two" in result


# ── extract_file_text ─────────────────────────────────────────────────────────

def test_extract_file_text_txt():
    from app.services.ingestion import extract_file_text

    text = extract_file_text(b"Hello world", "test.txt")
    assert text == "Hello world"


def test_extract_file_text_md():
    from app.services.ingestion import extract_file_text

    md_bytes = b"# Heading\n\nParagraph text."
    text = extract_file_text(md_bytes, "readme.md")
    assert "Heading" in text
    assert "Paragraph text" in text


def test_extract_file_text_txt_with_encoding_errors():
    from app.services.ingestion import extract_file_text

    # Bytes that are not valid UTF-8; should not raise
    bad_bytes = b"\xff\xfe Hello"
    text = extract_file_text(bad_bytes, "doc.txt")
    assert isinstance(text, str)


def test_extract_file_text_unknown_extension_returns_empty():
    from app.services.ingestion import extract_file_text

    text = extract_file_text(b"some binary", "file.pdf")
    assert text == ""


def test_extract_file_text_docx(tmp_path):
    """Test .docx extraction using a real in-memory docx document."""
    pytest.importorskip("docx")
    from docx import Document
    from app.services.ingestion import extract_file_text

    doc = Document()
    doc.add_paragraph("Brand voice paragraph one.")
    doc.add_paragraph("Brand voice paragraph two.")
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)

    text = extract_file_text(buf.read(), "brand.docx")
    assert "Brand voice paragraph one." in text
    assert "Brand voice paragraph two." in text


# ── ScrapingError ─────────────────────────────────────────────────────────────

def test_scraping_error_is_exception():
    from app.services.ingestion import ScrapingError

    err = ScrapingError("test error")
    assert isinstance(err, Exception)
    assert str(err) == "test error"


# ── scrape_website (guarded client over a mock network) ──────────────────────

PUBLIC = "93.184.216.34"


def _site(pages, addresses=None):
    """Patch DNS and the network under the guarded client.

    ``pages`` is a function of the request, or a dict of path to html, status
    or exception. ``addresses`` maps a host to its DNS answers (default: one
    public address). Yields the list of requests that reached the network.
    """
    calls = []

    async def resolve(host, port):
        return list((addresses or {}).get(host, [PUBLIC]))

    async def handler(request):
        calls.append(request)
        page = pages(request) if callable(pages) else pages.get(request.url.path, 404)
        if asyncio.iscoroutine(page):
            page = await page
        if isinstance(page, Exception):
            raise page
        if isinstance(page, httpx.Response):
            return page
        if isinstance(page, int):
            return httpx.Response(page, stream=httpx.ByteStream(b""))
        return httpx.Response(200, headers={"content-type": "text/html"}, stream=httpx.ByteStream(page.encode()))

    stack = ExitStack()
    stack.enter_context(patch("app.core.public_fetch._resolve", resolve))
    stack.enter_context(
        patch("app.core.public_fetch.httpx.AsyncHTTPTransport", lambda **_kw: httpx.MockTransport(handler))
    )
    stack.calls = calls
    return stack


async def test_scrape_website_non_200_raises_scraping_error():
    from app.services.ingestion import ScrapingError, scrape_website

    with _site({"/": 404}), pytest.raises(ScrapingError) as exc_info:
        await scrape_website("https://example.com")
    assert "HTTP 404" in str(exc_info.value)


async def test_scrape_website_timeout_raises_scraping_error():
    from app.services.ingestion import ScrapingError, scrape_website

    with _site({"/": httpx.ReadTimeout("timed out")}), pytest.raises(ScrapingError) as exc_info:
        await scrape_website("https://example.com")
    assert "timed out" in str(exc_info.value).lower()


async def test_scrape_website_returns_text_from_root_and_posts():
    from app.services.ingestion import scrape_website

    root_html = """
    <html><body>
      <main><p>Root page content</p></main>
      <a href="/blog/post-1">Post 1</a>
      <a href="/blog/post-2">Post 2</a>
    </body></html>
    """
    post_html = "<html><body><article><p>Blog post content</p></article></body></html>"

    with _site({"/": root_html, "/blog/post-1": post_html, "/blog/post-2": post_html}) as site:
        result = await scrape_website("https://example.com")

    assert "Root page content" in result
    assert result.count("Blog post content") == 2
    assert len(site.calls) == 3


async def test_scrape_website_caps_at_50k_chars():
    from app.services.ingestion import scrape_website, MAX_TEXT_CHARS

    huge_text = "A" * 100_000
    with _site({"/": f"<html><body><main><p>{huge_text}</p></main></body></html>"}):
        result = await scrape_website("https://example.com")
    assert len(result) == MAX_TEXT_CHARS


# ── scrape_website: guard and limits (Story 35-1) ────────────────────────────

ROOT_WITH_POSTS = """
<html><body><main><p>Root content</p></main>
<a href="/blog/a">A</a><a href="/blog/b">B</a></body></html>
"""


def _redirect(to):
    return httpx.Response(302, headers={"location": to}, stream=httpx.ByteStream(b""))


async def test_scrape_follows_a_redirect_to_www():
    from app.services.ingestion import scrape_website

    def pages(request):
        if request.headers["host"] == "example.com":
            return _redirect("https://www.example.com/home")
        return "<main><p>Welcome home</p></main>"

    with _site(pages) as site:
        assert await scrape_website("http://example.com") == "Welcome home"
    assert [r.headers["host"] for r in site.calls] == ["example.com", "www.example.com"]


@pytest.mark.parametrize("url,answers", [
    ("http://127.0.0.1/", ["127.0.0.1"]),
    ("http://169.254.169.254/latest/meta-data", ["169.254.169.254"]),
    ("http://[::1]/", ["::1"]),
    ("https://intranet.example.com/", ["10.0.0.5"]),
    ("https://mixed.example.com/", [PUBLIC, "192.168.1.7"]),
])
async def test_scrape_refuses_a_private_target_without_connecting(url, answers):
    from app.services.ingestion import ScrapingError, scrape_website

    host = httpx.URL(url).host
    with _site({}, addresses={host: answers}) as site, pytest.raises(ScrapingError) as exc_info:
        await scrape_website(url)
    assert site.calls == []
    message = str(exc_info.value)
    assert "public" in message and "\u2014" not in message and "--" not in message
    assert host not in message and not any(a in message for a in answers)


async def test_scrape_refuses_a_redirect_to_a_private_address():
    from app.services.ingestion import ScrapingError, scrape_website

    with _site(lambda r: _redirect("http://internal.example.com/admin"),
               addresses={"internal.example.com": ["10.1.2.3"]}) as site, pytest.raises(ScrapingError) as exc_info:
        await scrape_website("https://example.com")
    assert len(site.calls) == 1  # only the public page was contacted
    assert "10.1.2.3" not in str(exc_info.value) and "internal" not in str(exc_info.value)


@pytest.mark.parametrize("url", [
    "ftp://example.com/", "file:///etc/passwd", "example.com", "https://user:secret@example.com/",
    "http://example.com:8080/", "http://example.com:22/", "http://[::1", "http://",
])
async def test_scrape_refuses_an_odd_url(url):
    from app.services.ingestion import ScrapingError, scrape_website

    with _site({}) as site, pytest.raises(ScrapingError) as exc_info:
        await scrape_website(url)
    assert site.calls == []
    assert "secret" not in str(exc_info.value)


class _Endless(httpx.AsyncByteStream):
    """A body that never ends; counts what was read."""

    def __init__(self):
        self.sent = 0

    async def __aiter__(self):
        while True:
            self.sent += 65536
            yield b"<p>x</p>" * 8192


async def test_scrape_stops_a_root_page_over_the_size_limit():
    from app.services.ingestion import MAX_PAGE_BYTES, ScrapingError, scrape_website

    body = _Endless()
    with _site(lambda r: httpx.Response(200, stream=body)), pytest.raises(ScrapingError) as exc_info:
        await scrape_website("https://example.com")
    assert "5 MB" in str(exc_info.value)
    assert body.sent <= MAX_PAGE_BYTES + 2 * 65536


async def test_scrape_skips_a_post_over_the_size_limit_or_with_a_private_redirect():
    from app.services.ingestion import scrape_website

    def pages(request):
        return {
            "/": ROOT_WITH_POSTS.replace("</body>", '<a href="/blog/c">C</a></body>'),
            "/blog/a": httpx.Response(200, stream=_Endless()),
            "/blog/b": "<article><p>Post B</p></article>",
            "/blog/c": _redirect("http://127.0.0.1/"),
        }[request.url.path]

    with _site(pages, addresses={"127.0.0.1": ["127.0.0.1"]}):
        assert await scrape_website("https://example.com") == "Root content\n\n---\n\nPost B"


async def test_scrape_survives_malformed_links():
    from app.services.ingestion import scrape_website

    root = '<main><p>Root content</p></main><a href="http://[x">bad</a><a href="/blog/a">A</a>'
    with _site({"/": root, "/blog/a": "<article><p>Post A</p></article>"}):
        assert await scrape_website("https://example.com") == "Root content\n\n---\n\nPost A"


async def test_scrape_finds_posts_on_the_address_after_redirects():
    from app.services.ingestion import scrape_website

    root = """<main><p>Home</p></main><a href="blog/a">A</a>
    <a href="https://www.example.com/en/blog/b">B</a><a href="https://elsewhere.example.net/blog/c">C</a>"""

    def pages(request):
        if request.headers["host"] == "example.com":
            return _redirect("https://www.example.com/en/")
        return root if request.url.path == "/en/" else f"<article><p>{request.url.path}</p></article>"

    with _site(pages) as site:
        result = await scrape_website("https://example.com")
    assert result.split("\n\n---\n\n") == ["Home", "/en/blog/a", "/en/blog/b"]
    assert [r.headers["host"] for r in site.calls[1:]] == ["www.example.com"] * 3


@pytest.mark.parametrize("content_type,text", [
    (None, "a b"), ("application/xhtml+xml; charset=utf-8", "a b"), ("TEXT/HTML", "a b"),
    ("text/plain", "<p>a <b>b</b></p>"),
    ("application/pdf", None), ("image/svg+xml", None), ("application/json", None),
])
async def test_scrape_reads_only_pages_and_plain_text(content_type, text):
    from app.services.ingestion import ScrapingError, scrape_website

    headers = {"content-type": content_type} if content_type else {}
    page = httpx.Response(200, headers=headers, stream=httpx.ByteStream(b"<p>a <b>b</b></p>"))
    with _site(lambda r: page):
        if text is not None:
            assert await scrape_website("https://example.com") == text
        else:
            with pytest.raises(ScrapingError, match="content that cannot be read"):
                await scrape_website("https://example.com")


def test_nested_containers_are_read_once_and_fast():
    import time

    from app.services.ingestion import MAX_TEXT_CHARS, extract_clean_text

    started = time.monotonic()
    text = extract_clean_text("<article><p>word</p>" * 2000)
    assert time.monotonic() - started < 5  # took 19 seconds and gave 8 million characters
    assert text == "\n".join(["word"] * 2000)
    assert len(extract_clean_text("<main>" + "<p>some words here</p>" * 20_000)) <= MAX_TEXT_CHARS


def test_text_of_nested_blocks_is_kept_in_order_without_repeats():
    from app.services.ingestion import extract_clean_text

    html = """<p>Outside</p><main><ul><li>One <b>bold</b> word<ul><li><p>Inner</p></li></ul> after</li></ul>
    <p>First<p>Second</main><!-- note --><script>var x</script>"""
    assert extract_clean_text(html) == "One bold word\nInner\nafter\nFirst\nSecond"
    assert extract_clean_text("<main></main><div>Only this</div><nav>Menu</nav>") == "Only this"


async def test_scrape_turns_any_parser_error_into_a_scraping_error(monkeypatch):
    from app.services import ingestion

    def broken(*_a, **_k):
        raise RecursionError("too deep")

    monkeypatch.setattr(ingestion, "BeautifulSoup", broken)
    with _site({"/": "<p>x</p>"}), pytest.raises(ingestion.ScrapingError, match="cannot be read"):
        await ingestion.scrape_website("https://example.com")


async def test_a_parse_that_outlives_its_scrape_leaves_the_default_threads_free(monkeypatch):
    import threading

    from app.services import ingestion

    release, names = threading.Event(), []

    def stuck(*_a):
        names.append(threading.current_thread().name)
        release.wait(10)

    monkeypatch.setattr(ingestion, "SCRAPE_TOTAL_SECONDS", 0.3)
    monkeypatch.setattr(ingestion, "_read_root_page", stuck)
    try:
        with _site({"/": "<p>x</p>"}):
            results = await asyncio.wait_for(asyncio.gather(
                *[ingestion.scrape_website("https://example.com") for _ in range(6)], return_exceptions=True), 5)
        assert all("timed out" in str(r) for r in results)
        await asyncio.wait_for(asyncio.to_thread(lambda: None), 1)
    finally:
        release.set()
    assert len(names) == 2 and all(n.startswith("page-parse") for n in names)  # the queued ones never start


@pytest.mark.parametrize("failure,message", [
    (_redirect("/again"), "redirects too many times"),
    (httpx.RemoteProtocolError("bad"), "incomplete or invalid answer"),
    (httpx.ReadError("reset"), "did not answer"),
    (httpx.Response(200, headers={"content-encoding": "br"}, stream=httpx.ByteStream(b"x")), "cannot be read"),
])
async def test_scrape_says_what_went_wrong(failure, message):
    from app.services.ingestion import ScrapingError, scrape_website

    def pages(_request):
        if isinstance(failure, httpx.Response):
            return httpx.Response(failure.status_code, headers=failure.headers, stream=httpx.ByteStream(b"x"))
        return failure

    with _site(pages), pytest.raises(ScrapingError, match=message):
        await scrape_website("https://example.com")


async def test_skipped_posts_are_logged_with_the_reason(caplog):
    from app.services.ingestion import scrape_website

    root = "<main><p>Root</p></main>" + "".join(f'<a href="/blog/{n}">x</a>' for n in ("private", "slow", "pdf"))
    pages = {
        "/": root,
        "/blog/private": _redirect("http://10.0.0.8/"),
        "/blog/slow": httpx.ReadTimeout("slow"),
        "/blog/pdf": httpx.Response(200, headers={"content-type": "application/pdf"}, stream=httpx.ByteStream(b"x")),
    }
    with _site(pages, addresses={"10.0.0.8": ["10.0.0.8"]}), caplog.at_level("WARNING"):
        assert await scrape_website("https://example.com") == "Root"
    lines = sorted(r.getMessage() for r in caplog.records if r.name == "app.services.ingestion")
    assert lines == [
        "Blog post refused, it leads to a non-public address: https://example.com/blog/private",
        "Failed to fetch post: https://example.com/blog/pdf (PublicFetchError failed: content type)",
        "Failed to fetch post: https://example.com/blog/slow (ReadTimeout)",
    ]


async def _never(_request=None):
    await asyncio.Event().wait()


async def test_scrape_stops_a_root_page_past_the_time_limit(monkeypatch):
    from app.services import ingestion

    monkeypatch.setattr(ingestion, "SCRAPE_TOTAL_SECONDS", 0.2)
    with _site(_never), pytest.raises(ingestion.ScrapingError) as exc_info:
        await asyncio.wait_for(ingestion.scrape_website("https://example.com"), 5)
    assert "timed out" in str(exc_info.value)


async def test_scrape_keeps_what_it_has_when_posts_pass_the_time_limit(monkeypatch):
    from app.services import ingestion

    # One limit for the whole scrape: 10 stuck posts, 5 at a time, do not add up.
    monkeypatch.setattr(ingestion, "SCRAPE_TOTAL_SECONDS", 1.0)
    links = "".join(f'<a href="/blog/{i}">p</a>' for i in range(10))
    root = f"<main><p>Root content</p></main>{links}"

    def pages(request):
        return root if request.url.path == "/" else _never()

    with _site(pages):
        assert await asyncio.wait_for(ingestion.scrape_website("https://example.com"), 3) == "Root content"


# ── extract_voice_profile: real implementation (session=None skips DB write) ──

@pytest.mark.asyncio
@patch("app.services.ingestion.update_client", new_callable=AsyncMock)
@patch("app.services.ingestion.gemini")
async def test_extract_voice_profile_returns_dict_from_gemini(mock_gemini, mock_update_client):
    import uuid
    from app.services.ingestion import extract_voice_profile

    bvp = {
        "tone": ["professional"],
        "cadence": {"avg_sentence_length": 12, "variation_pattern": "", "paragraph_structure": ""},
        "banned_jargon": [],
    }
    mock_gemini.extract_brand_voice = AsyncMock(return_value=bvp)

    result = await extract_voice_profile("some text about the brand", uuid.uuid4(), session=None)
    assert isinstance(result, dict)
    assert result["tone"] == ["professional"]
    mock_update_client.assert_not_called()  # session=None → no DB write


# ── extract_clean_text: role attributes ──────────────────────────────────────

def test_extract_clean_text_strips_role_navigation():
    from app.services.ingestion import extract_clean_text

    html = """
    <html><body>
      <div role="navigation">Nav links</div>
      <main><p>Real body text</p></main>
      <div role="banner">Site banner</div>
    </body></html>
    """
    result = extract_clean_text(html)
    assert "Real body text" in result
    assert "Nav links" not in result
    assert "Site banner" not in result


def test_extract_clean_text_extracts_headings():
    from app.services.ingestion import extract_clean_text

    html = """
    <html><body>
      <article>
        <h1>Main Title</h1>
        <h2>Section Heading</h2>
        <h3>Sub-section</h3>
        <p>Body paragraph</p>
      </article>
    </body></html>
    """
    result = extract_clean_text(html)
    assert "Main Title" in result
    assert "Section Heading" in result
    assert "Sub-section" in result
    assert "Body paragraph" in result


# ── scrape_website: ConnectError ──────────────────────────────────────────────

async def test_scrape_website_connect_error_raises_scraping_error():
    from app.services.ingestion import ScrapingError, scrape_website

    with _site({"/": httpx.ConnectError("refused")}), pytest.raises(ScrapingError) as exc_info:
        await scrape_website("https://example.com")
    assert "connection refused" in str(exc_info.value).lower()


# ── scrape_website: no blog URLs discovered → root page only ──────────────────

async def test_scrape_website_no_blog_urls_returns_root_only():
    from app.services.ingestion import scrape_website

    root_html = """
    <html><body>
      <main><p>About us page content only</p></main>
    </body></html>
    """
    with _site({"/": root_html}) as site:
        result = await scrape_website("https://example.com")
    assert "About us page content only" in result
    # Only the root GET was made
    assert len(site.calls) == 1


# ── extract_file_text: corrupted docx ────────────────────────────────────────

def test_extract_file_text_corrupted_docx_returns_empty():
    from app.services.ingestion import extract_file_text

    # Pass garbage bytes as a .docx — python-docx should raise internally
    result = extract_file_text(b"not a real docx file content", "corrupt.docx")
    # Should not raise; returns empty string (logged as warning)
    assert result == ""


# ── scrape_website: text from multiple pages joined correctly ─────────────────

async def test_scrape_website_joins_pages_with_separator():
    from app.services.ingestion import scrape_website

    root_html = """
    <html><body>
      <main><p>Root content</p></main>
      <a href="/blog/post-1">Post 1</a>
    </body></html>
    """
    post_html = "<html><body><article><p>Post content</p></article></body></html>"

    with _site({"/": root_html, "/blog/post-1": post_html}):
        result = await scrape_website("https://example.com")

    assert "Root content" in result
    assert "Post content" in result
    assert "---" in result  # pages are joined with separator
