"""Brand voice ingestion service.

Provides:
- scrape_website(url) — fetches and extracts clean text from a website
- extract_clean_text(html) — strips nav/footer/ads from HTML, returns text
- extract_file_text(file_bytes, filename) — extracts text from .txt/.md/.docx
- extract_voice_profile(combined_text, client_id, session) — calls Gemini with retry
- select_voice_samples(texts) — select up to 12 representative excerpt dicts
"""

import asyncio
import html
import io
import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx
import sentry_sdk
from bs4 import BeautifulSoup, CData, NavigableString, Tag
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.public_fetch import (
    BLOCKED_ADDRESS,
    FAILED,
    NOT_ALLOWED,
    NOT_FOUND,
    TOO_LARGE,
    PublicFetchError,
    decode_text,
    public_web_client,
    read_capped,
)
from app.db.repositories.clients import get_client, update_client
from app.integrations import gemini  # AR-19: only called from ingestion.py / generation.py
from app.services.stylometry import compute_stylometric_fields

logger = logging.getLogger(__name__)

# Cost-control cap: max characters passed to Gemini
MAX_TEXT_CHARS = 50_000

# Limits of one website scrape (Story 35-1)
MAX_PAGE_BYTES = 5 * 1024 * 1024
# Only this much of a page is parsed: about 10 seconds for the worst markup.
MAX_PARSE_CHARS = 1_500_000
SCRAPE_TOTAL_SECONDS = 90.0

# A thread cannot be stopped, so a parse goes on after its scrape timed out.
# It then holds one of these threads, never one of the default executor,
# which DNS lookups need.
_parse_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="page-parse")

_PAGE_TYPES = {"", "text/html", "application/xhtml+xml", "text/plain"}

BAD_ADDRESS_MESSAGE = (
    "This website address cannot be used. Enter a public address that starts with http:// or https://, "
    "without a user name, a password or a port number."
)
PRIVATE_ADDRESS_MESSAGE = "This website address is not public, so it cannot be read. Enter a public website address."

# Heuristic path segments that indicate blog/article pages
_BLOG_PATH_PATTERNS = re.compile(
    r"(/blog/|/post/|/posts/|/article/|/articles/|/news/|/journal/)",
    re.IGNORECASE,
)
# URL date pattern: /YYYY/MM/ — strong signal for blog posts
_DATE_PATH_PATTERN = re.compile(r"/(\d{4})/(\d{2})/")

# HTML elements to strip (noise — nav, footer, ads, etc.)
_STRIP_TAGS = {"nav", "footer", "header", "aside", "script", "style", "noscript"}
_STRIP_ROLES = {"navigation", "banner", "complementary"}
_CONTENT_TAGS = {"article", "main"}
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li"}
_STRIP_CLASS_PATTERNS = re.compile(
    r"\b(menu|cookie|banner|ad|sidebar|social|widget|promo|popup|modal|overlay)\b",
    re.IGNORECASE,
)


# Array-typed BVP fields that are unioned (not replaced) on refresh
_ARRAY_FIELDS: frozenset = frozenset({"banned_jargon", "signature_phrases", "voice_anchor_sentences"})


class ScrapingError(Exception):
    """Raised when website scraping fails in a way that should be reported."""


class VoiceExtractionError(Exception):
    """Raised when Gemini voice extraction fails after all retries."""


class _Parts:
    """Text collected as one line per block, up to ``MAX_TEXT_CHARS``."""

    def __init__(self) -> None:
        self.lines: list[list[str]] = []
        self.block: object = None
        self.size = 0

    def add(self, block: object, text: str) -> None:
        if self.size >= MAX_TEXT_CHARS:
            return
        if block is not self.block:
            self.block = block
            self.lines.append([])
        self.lines[-1].append(text)
        self.size += len(text) + 1

    def text(self) -> str:
        joined = "\n".join(" ".join(words) for words in self.lines)
        # Collapse multiple blank lines
        return re.sub(r"\n{3,}", "\n\n", joined).strip()[:MAX_TEXT_CHARS]


def _is_noise(tag: Tag) -> bool:
    """Navigation, footers, headers, sidebars, ads and cookie banners."""
    if tag.name in _STRIP_TAGS or tag.get("role") in _STRIP_ROLES:
        return True
    classes = tag.get("class") or ""
    return bool(_STRIP_CLASS_PATTERNS.search(classes if isinstance(classes, str) else " ".join(classes)))


def _read_page(html_content: str) -> tuple[str, list[str]]:
    """Parse a page once: its clean text, and the ``href`` of every link.

    One walk over the tree, so the work grows with the size of the page and
    not with how deep its tags are nested. Text is taken from the paragraphs,
    headings and list items of the article/main elements, else of the whole
    page, else all text there is. Each piece of text is taken once, also when
    these elements are nested.
    """
    soup = BeautifulSoup(html_content[:MAX_PARSE_CHARS], "html.parser")
    content, page, anything = _Parts(), _Parts(), _Parts()
    has_content_tag = False
    links: list[str] = []

    # One entry per open tag: children left, noise?, in article/main?, block.
    # A block is a fresh object for each run of text between block borders.
    stack: list[list] = [[iter(soup.contents), False, False, None]]
    while stack:
        children, noise, in_content, block = stack[-1]
        child = next(children, None)
        if child is None:
            stack.pop()
            if stack and block is not None and stack[-1][3] is not None and stack[-1][3] is not block:
                stack[-1][3] = object()  # text after an inner block starts a new line
        elif isinstance(child, Tag):
            if child.name == "a" and child.get("href"):
                links.append(child["href"])
            noise = noise or _is_noise(child)
            in_content = in_content or (not noise and child.name in _CONTENT_TAGS)
            has_content_tag = has_content_tag or in_content
            if child.name in _BLOCK_TAGS:
                block = object()
            stack.append([iter(child.contents), noise, in_content, block])
        elif not noise and type(child) in (NavigableString, CData) and (text := child.strip()):
            anything.add(child, text)
            if block is not None:
                page.add(block, text)
                if in_content:
                    content.add(block, text)

    return (content if has_content_tag else page).text() or anything.text(), links


def extract_clean_text(html_content: str) -> str:
    """Parse HTML and return clean readable text (at most ``MAX_TEXT_CHARS``).

    Removes navigation, footers, headers, sidebars, ads, and cookie banners.
    Extracts text from article/main/p/h1-h4/li elements.
    """
    return _read_page(html_content)[0]


def _score_url_recency(url: str) -> tuple[int, int]:
    """Return (year, month) from URL date pattern, or (0, 0) if no date."""
    m = _DATE_PATH_PATTERN.search(url)
    if m:
        return int(m.group(1)), int(m.group(2))
    return 0, 0


def _is_blog_url(url: str, base_domain: str) -> bool:
    """Return True if the URL looks like a blog post / article page."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    # Must be same domain
    if parsed.netloc and parsed.netloc != base_domain:
        return False
    path = parsed.path
    if _BLOG_PATH_PATTERNS.search(path):
        return True
    if _DATE_PATH_PATTERN.search(path):
        return True
    return False


def _find_post_urls(links: list[str], url: str) -> list[str]:
    """Up to 10 blog post links of the page at ``url``, the most recent first."""
    base_domain = urlparse(url).netloc
    candidate_urls: list[str] = []
    seen: set[str] = set()

    for href in links:
        try:
            # Resolve relative URLs, strip query/fragment for deduplication
            clean = urlparse(urljoin(url, href.strip()))._replace(query="", fragment="").geturl()
        except ValueError:
            continue  # a malformed link, such as "http://[x"
        if clean in seen:
            continue
        seen.add(clean)
        if _is_blog_url(clean, base_domain):
            candidate_urls.append(clean)

    # Sort by recency (date in URL is strongest signal)
    candidate_urls.sort(key=lambda u: _score_url_recency(u), reverse=True)
    return candidate_urls[:10]


def _read_root_page(html_content: str, url: str) -> tuple[str, list[str]]:
    """The text of the root page and the blog posts it links to."""
    text, links = _read_page(html_content)
    return text, _find_post_urls(links, url)


async def _fetch_page(client: httpx.AsyncClient, url: str) -> tuple[int, str, str]:
    """GET one page through the guarded client: ``(status, html, address after redirects)``.

    The html is only read for a 200. Anything but a web page or plain text is
    refused with FAILED.
    """
    async with client.stream("GET", url) as resp:
        if resp.status_code != 200:
            return resp.status_code, "", str(resp.url)
        content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in _PAGE_TYPES:
            raise PublicFetchError(FAILED, "content type")
        text = decode_text(resp, await read_capped(resp, MAX_PAGE_BYTES))
        return 200, html.escape(text) if content_type == "text/plain" else text, str(resp.url)


async def _parse(func, *args):
    """Run a parser in the parse threads; whatever it raises on odd markup is FAILED."""
    try:
        return await asyncio.get_running_loop().run_in_executor(_parse_pool, func, *args)
    except Exception as exc:  # RecursionError too
        raise PublicFetchError(FAILED, f"parser: {type(exc).__name__}") from exc


def _failure_message(url: str, exc: Exception) -> str:
    """Plain reason why the root page could not be read; a refused address is never repeated."""
    if isinstance(exc, PublicFetchError):
        return {
            NOT_ALLOWED: BAD_ADDRESS_MESSAGE,
            BLOCKED_ADDRESS: PRIVATE_ADDRESS_MESSAGE,
            NOT_FOUND: f"Could not reach {url}: no website was found at this address",
            TOO_LARGE: f"Could not read {url}: the page is over {MAX_PAGE_BYTES // (1024 * 1024)} MB",
        }.get(exc.kind, f"Could not read {url}: the website answered with content that cannot be read")
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return f"Could not reach {url}: request timed out"
    if isinstance(exc, httpx.ConnectError):
        return f"Could not reach {url}: connection refused"
    if isinstance(exc, httpx.InvalidURL):
        return BAD_ADDRESS_MESSAGE
    if isinstance(exc, httpx.TooManyRedirects):
        return f"Could not read {url}: the website redirects too many times"
    if isinstance(exc, httpx.ProtocolError):
        return f"Could not read {url}: the website sent an incomplete or invalid answer"
    return f"Could not reach {url}: the website did not answer"


def _log_skipped_post(post_url: str, exc: Exception) -> None:
    if isinstance(exc, PublicFetchError) and exc.kind == BLOCKED_ADDRESS:
        logger.warning("Blog post refused, it leads to a non-public address: %s", post_url)
        return
    reason = type(exc).__name__ + (f" {exc}" if isinstance(exc, PublicFetchError) else "")
    logger.warning("Failed to fetch post: %s (%s)", post_url, reason)


async def scrape_website(url: str) -> str:
    """Scrape a website and return clean combined text from up to 10 blog posts.

    Only public web addresses are read, checked again on every redirect
    (``app.core.public_fetch``). A page may hold ``MAX_PAGE_BYTES`` and the
    whole scrape may take ``SCRAPE_TOTAL_SECONDS``: past a limit the root page
    fails the scrape, a blog post is left out.

    Args:
        url: The root URL of the website to scrape.

    Returns:
        Combined clean text from all extracted pages (capped at MAX_TEXT_CHARS).

    Raises:
        ScrapingError: When the site is refused, unreachable, too large, too
            slow, unreadable, or returns a non-200 response. The ingest worker
            logs its message and goes on with the uploaded files; the message
            does not reach the job or the user.
    """
    deadline = asyncio.get_running_loop().time() + SCRAPE_TOTAL_SECONDS

    async with public_web_client(
        timeout=httpx.Timeout(60.0, connect=10.0),
        headers={"User-Agent": "PersonnaPress/1.0 (+https://www.personpress.com/bot)"},
    ) as client:
        # 1. Fetch root page and discover its blog posts. Parsing a large page
        # takes seconds, so it runs off the event loop and inside the time limit.
        try:
            async with asyncio.timeout_at(deadline):
                status, root_html, final_url = await _fetch_page(client, url)
                if status == 200:
                    root_text, post_urls = await _parse(_read_root_page, root_html, final_url)
        except (PublicFetchError, httpx.HTTPError, httpx.InvalidURL, TimeoutError) as exc:
            raise ScrapingError(_failure_message(url, exc)) from exc

        if status != 200:
            raise ScrapingError(f"Could not reach {url}: HTTP {status}")

        # 2. Fetch blog posts concurrently (max 5 at a time)
        sem = asyncio.Semaphore(5)

        async def fetch_post(post_url: str) -> str:
            try:
                # The wait for a free slot counts too, so no post starts late.
                async with asyncio.timeout_at(deadline), sem:
                    status, page_html, _ = await _fetch_page(client, post_url)
                    if status == 200:
                        return await _parse(extract_clean_text, page_html)
            except Exception as exc:
                _log_skipped_post(post_url, exc)
            return ""

        post_texts = await asyncio.gather(*[fetch_post(u) for u in post_urls])

        # 3. Combine root page + post texts
        all_texts = [root_text] + [t for t in post_texts if t]
        combined = "\n\n---\n\n".join(all_texts)
        return combined[:MAX_TEXT_CHARS]


def extract_file_text(file_bytes: bytes, filename: str) -> str:
    """Extract plain text from uploaded file bytes.

    Supports .txt, .md (UTF-8 decoded), and .docx (via python-docx).
    Unknown extensions return an empty string (files are validated on upload).
    """
    lower = filename.lower()
    if lower.endswith(".txt") or lower.endswith(".md"):
        return file_bytes.decode("utf-8", errors="replace")

    if lower.endswith(".docx"):
        try:
            from docx import Document  # python-docx

            doc = Document(io.BytesIO(file_bytes))
            paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
            return "\n".join(paragraphs)
        except Exception as exc:
            logger.warning("Failed to extract text from %s: %s", filename, exc)
            return ""

    # Unknown extension — safety fallback (upload validation should prevent this)
    logger.warning("extract_file_text: unsupported extension for %s", filename)
    return ""


def _trim_to_sentence_boundary(text: str, min_len: int, max_len: int) -> str:
    """Trim text to fit within [min_len, max_len] at a sentence boundary.

    Returns empty string if no suitable trim can be found.
    """
    text = text.strip()
    if len(text) < min_len:
        return ""
    if len(text) <= max_len:
        return text

    truncated = text[:max_len]
    match = re.search(r"[.!?][^.!?]*$", truncated)
    if match:
        end = match.start() + 1
        candidate = truncated[:end].strip()
        if len(candidate) >= min_len:
            return candidate

    last_space = truncated.rfind(" ")
    if last_space >= min_len:
        return truncated[:last_space].strip()

    return ""


VOICE_SAMPLES_CAP = 12


def merge_voice_samples(
    existing: Optional[list],
    new_samples: list[dict],
    replace_source: str,
) -> Optional[list[dict]]:
    """Replace the ``replace_source`` entries of ``existing`` with ``new_samples``.

    Entries from other sources are preserved and kept first (they are the user's
    own words), then the new entries fill the remaining room so the stored list
    never exceeds ``VOICE_SAMPLES_CAP``. Returns None when nothing is left, so the
    column stays NULL like a legacy client.
    """
    preserved = [
        s for s in (existing or [])
        if isinstance(s, dict) and s.get("source") != replace_source
    ]
    merged = (preserved + list(new_samples))[:VOICE_SAMPLES_CAP]
    return merged or None


def select_voice_samples(
    texts: list[tuple[str, str]],
) -> list[dict]:
    """Select up to 12 representative voice sample excerpts from (text, source) pairs.

    Args:
        texts: List of (text, source) tuples where source is "scrape", "questionnaire",
               or "transcript".

    Returns:
        List of up to 12 dicts: {text: str, source: str, added_at: str (ISO 8601)}.
        Selection is deterministic given the same input.
    """
    _MIN_CHARS = 200
    _MAX_CHARS = 600
    _MAX_SAMPLES = 12
    _SHORT_MAX = 300

    candidates: list[tuple[str, str]] = []

    for raw_text, source in texts:
        if not raw_text or not raw_text.strip():
            continue
        paragraphs = re.split(r"\n{2,}", raw_text.strip())
        for para in paragraphs:
            para = para.strip()
            if not para:
                continue
            para = re.sub(r"\n+", " ", para)
            trimmed = _trim_to_sentence_boundary(para, _MIN_CHARS, _MAX_CHARS)
            if trimmed:
                candidates.append((trimmed, source))

    if not candidates:
        return []

    seen_prefixes: set[str] = set()
    unique: list[tuple[str, str]] = []
    for text, source in candidates:
        prefix = re.sub(r"\W+", "", text[:80].lower())
        if prefix in seen_prefixes:
            continue
        seen_prefixes.add(prefix)
        unique.append((text, source))

    short_pool = [(t, s) for t, s in unique if len(t) <= _SHORT_MAX]
    long_pool = [(t, s) for t, s in unique if len(t) > _SHORT_MAX]

    selected: list[tuple[str, str]] = []
    short_target = min(len(short_pool), _MAX_SAMPLES // 3)
    long_target = min(len(long_pool), _MAX_SAMPLES - short_target)
    short_target = _MAX_SAMPLES - long_target

    selected.extend(short_pool[:short_target])
    selected.extend(long_pool[:long_target])

    if len(selected) < _MAX_SAMPLES:
        already_texts: set[str] = {text for text, _ in selected}
        for pair in unique:
            if len(selected) >= _MAX_SAMPLES:
                break
            if pair[0] not in already_texts:
                selected.append(pair)
                already_texts.add(pair[0])

    selected = selected[:_MAX_SAMPLES]

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        {"text": text, "source": source, "added_at": now_iso}
        for text, source in selected
    ]


async def extract_voice_profile(
    combined_text: str,
    client_id: uuid.UUID,
    session: Optional[AsyncSession] = None,
) -> dict:
    """Extract a brand voice profile from combined text using Gemini.

    Calls integrations/gemini.py → extract_brand_voice() with up to 3 attempts.
    Exponential backoff: 1 s after attempt 1, 2 s after attempt 2.

    On success:
      - Updates clients.brand_voice_profile via the repository (if session provided).
      - Returns the BVP dict.

    On 3 consecutive failures:
      - Logs to Sentry.
      - Raises VoiceExtractionError.

    Args:
        combined_text: Content to analyse (caller is responsible for capping length).
        client_id: UUID of the client whose BVP is being extracted.
        session: Optional async DB session; if provided, updates client record on success.

    Raises:
        VoiceExtractionError: When all 3 Gemini call attempts fail.
    """
    logger.info(
        "extract_voice_profile: starting extraction for client %s (%d chars)",
        client_id,
        len(combined_text),
    )

    try:
        computed = compute_stylometric_fields(combined_text)
    except Exception:
        logger.exception("stylometry failed; proceeding without computed fields")
        computed = {}

    # Read existing BVP for enrichment merge (Story 16.2 AC 8/9)
    existing_bvp: dict = {}
    if session is not None:
        try:
            existing_client = await get_client(session, client_id)
            if (
                existing_client is not None
                and isinstance(existing_client.brand_voice_profile, dict)
                and existing_client.brand_voice_profile
            ):
                existing_bvp = dict(existing_client.brand_voice_profile)
        except Exception:
            logger.warning(
                "extract_voice_profile: could not read existing BVP for client %s; treating as initial extraction",
                client_id,
            )

    last_error: Optional[Exception] = None
    for attempt in range(3):
        try:
            bvp = await gemini.extract_brand_voice(combined_text, thinking_tokens=1024)
            bvp.update(computed)

            if existing_bvp:
                merged: dict = dict(existing_bvp)
                for key, value in bvp.items():
                    if key in _ARRAY_FIELDS:
                        existing_arr: list = existing_bvp.get(key) or []
                        new_arr: list = value or []
                        try:
                            seen: set = set(existing_arr)
                            merged[key] = existing_arr + [v for v in new_arr if v not in seen]
                        except TypeError:
                            # Fallback for unhashable items (e.g. nested dicts from model)
                            merged[key] = existing_arr + [v for v in new_arr if v not in existing_arr]
                    else:
                        merged[key] = value
                bvp = merged
                # Regenerate voice_brief from the merged full BVP (AC 8: always from merged result)
                bvp["voice_brief"] = await gemini.synthesize_voice_brief(bvp)

            if session is not None:
                await update_client(session, client_id, brand_voice_profile=bvp)
                logger.info(
                    "extract_voice_profile: client %s BVP updated in DB",
                    client_id,
                )

            logger.info(
                "extract_voice_profile: success for client %s on attempt %d",
                client_id,
                attempt + 1,
            )
            return bvp

        except ValueError:
            # Non-transient: Gemini returned unparseable JSON — no point retrying
            raise
        except Exception as exc:
            last_error = exc
            logger.warning(
                "extract_voice_profile: attempt %d failed for client %s: %s",
                attempt + 1,
                client_id,
                exc,
            )
            if attempt < 2:
                await asyncio.sleep(2**attempt)  # 1 s, 2 s

    sentry_sdk.capture_exception(last_error)
    raise VoiceExtractionError(str(last_error))
