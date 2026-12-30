import asyncio
import base64
import logging

import httpx
from bs4 import BeautifulSoup

from app.core.exceptions import PlatformError
from app.core.public_fetch import PublicFetchError, PublicOnlyTransport, check_public_url
from app.core.safe_fetch import MEDIA_FETCH_MAX_IMAGE_BYTES, fetch_media
from app.integrations.public_request import live_url, nothing_public_yet

logger = logging.getLogger(__name__)


_CHECK_SECONDS = 20


class SiteNotReached(PlatformError):
    """The site gave no answer, or its address may not be used. One text for every reason: whoever typed
    the address must not learn from it what our server can reach."""

    def __init__(self) -> None:
        super().__init__("wordpress", 400, "PersonPress could not reach this site. Check the address.")


def _site_client(timeout: float) -> httpx.AsyncClient:
    """For requests to the address a person typed: it only reaches public websites, on port 80 or 443."""
    return httpx.AsyncClient(transport=PublicOnlyTransport(), trust_env=False, timeout=timeout)


async def validate_credentials(site_url: str, username: str, application_password: str) -> str:
    """Validate WordPress credentials. Returns the site URL on success."""
    token = base64.b64encode(f"{username}:{application_password}".encode()).decode()
    url = f"{site_url.rstrip('/')}/wp-json/wp/v2/users/me"
    try:
        check_public_url(site_url)
        if any(sign in site_url for sign in "?#\\"):
            raise SiteNotReached()  # the rest of the address would not be ours any more
        async with asyncio.timeout(_CHECK_SECONDS), _site_client(10.0) as client:
            # The body is never read: only the status counts.
            async with client.stream("GET", url, headers={"Authorization": f"Basic {token}"}) as resp:
                status = resp.status_code
    except (PublicFetchError, httpx.HTTPError, httpx.InvalidURL, TimeoutError) as exc:
        logger.info("WordPress site not reached: %s", type(exc).__name__)
        raise SiteNotReached() from exc
    if status == 401:
        raise PlatformError("wordpress", 401, "check your Application Password")
    if status != 200:
        raise PlatformError("wordpress", status, "connection test failed")
    return site_url


def _extract_title(html: str) -> str:
    """Extract the first <h1> text from blog HTML."""
    soup = BeautifulSoup(html or "", "html.parser")
    h1 = soup.find("h1")
    if h1:
        return h1.get_text(strip=True)
    return "Untitled"


async def _upload_featured_image(
    client: httpx.AsyncClient,
    site_url: str,
    headers: dict,
    image_url: str,
) -> int | None:
    """Download image from URL and upload to WordPress media library."""
    try:
        fetched = await fetch_media(image_url, max_bytes=MEDIA_FETCH_MAX_IMAGE_BYTES, timeout=20.0)
        content_type = fetched.content_type or "image/png"
        media_headers = {
            **headers,
            "Content-Disposition": 'attachment; filename="featured.png"',
            "Content-Type": content_type,
        }
        media_resp = await client.post(
            f"{site_url}/wp-json/wp/v2/media",
            headers=media_headers,
            content=fetched.data,
        )
        if media_resp.status_code in (200, 201):
            return media_resp.json().get("id")
    except Exception as exc:
        logger.warning("Featured image upload failed: %s", exc)
    return None


async def publish_post(creds: dict, campaign) -> str:
    """Draft-first publish. Returns the live post URL ("" when the answer does not say it)."""
    async with _site_client(30.0) as client:
        with nothing_public_yet():
            site_url = creds["site_url"].rstrip("/")
            username = creds.get("username", "admin")
            app_password = creds.get("credential") or creds.get("application_password", "")
            auth = base64.b64encode(f"{username}:{app_password}".encode()).decode()
            headers = {"Authorization": f"Basic {auth}", "Content-Type": "application/json"}

            # Step 1: Create draft
            draft_resp = await client.post(
                f"{site_url}/wp-json/wp/v2/posts",
                headers=headers,
                json={
                    "title": _extract_title(campaign.blog_html),
                    "content": campaign.blog_html,
                    "status": "draft",
                },
            )
            draft_resp.raise_for_status()
            post_id = draft_resp.json()["id"]

            # Step 2: Upload featured image (non-blocking)
            media_id = None
            if campaign.image_url:
                media_id = await _upload_featured_image(client, site_url, headers, campaign.image_url)

        # Step 3: Publish
        patch_body: dict = {"status": "publish"}
        if media_id:
            patch_body["featured_media"] = media_id
        pub_resp = await client.patch(
            f"{site_url}/wp-json/wp/v2/posts/{post_id}",
            headers=headers,
            json=patch_body,
        )
        if pub_resp.status_code != 200:
            refused = PlatformError("wordpress", pub_resp.status_code, "publish step failed, draft cleaned up")
            # Clean up draft to avoid orphan
            try:
                deleted = await client.delete(
                    f"{site_url}/wp-json/wp/v2/posts/{post_id}",
                    headers=headers,
                    params={"force": "true"},
                )
                gone = deleted.status_code in (200, 404, 410)
            except Exception as cleanup_exc:
                logger.warning("WordPress draft cleanup failed for post %s: %s", post_id, cleanup_exc)
                gone = False
            if gone:
                with nothing_public_yet():  # whatever the site did with it, the post is deleted
                    raise refused
            raise refused

        return live_url(pub_resp, "link")
