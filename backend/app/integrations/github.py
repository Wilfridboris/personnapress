import base64
import logging
import re
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import datetime, timezone

from bs4 import BeautifulSoup

import httpx
import jwt
from markdownify import markdownify as _md

from app.core.config import settings
from app.core.exceptions import PlatformError

logger = logging.getLogger(__name__)

_GITHUB_API_VERSION = "2026-03-10"

GITHUB_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": _GITHUB_API_VERSION,
}


def slug_from_title(title: str) -> str:
    """Convert a post title to a URL-safe slug (max 60 chars)."""
    slug = title.lower()
    slug = re.sub(r"[^a-z0-9\s-]", "", slug)
    slug = re.sub(r"[\s]+", "-", slug.strip())
    slug = re.sub(r"-+", "-", slug)
    return slug[:60].rstrip("-") or "untitled"


def html_to_markdown(html: str) -> str:
    """Convert blog HTML to Markdown with H1 stripped from body."""
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    if h1:
        h1.decompose()
    clean_html = str(soup)
    return _md(clean_html, heading_style="ATX", newline_style="backslash").strip()


def generate_app_jwt() -> str:
    """Sign a short-lived JWT for GitHub App authentication (RS256, 9-minute validity)."""
    if not settings.GITHUB_APP_PRIVATE_KEY:
        raise PlatformError("github", 0, "GITHUB_APP_PRIVATE_KEY is not configured")
    now = int(time.time())
    payload = {
        "iss": settings.GITHUB_APP_CLIENT_ID,
        "iat": now - 60,   # 60 s in past to tolerate clock skew (GitHub requirement)
        "exp": now + 540,  # 9 minutes (max is 10)
    }
    private_key = settings.GITHUB_APP_PRIVATE_KEY.replace("\\n", "\n")
    return jwt.encode(payload, private_key, algorithm="RS256")


async def get_installation_token(installation_id: str) -> dict:
    """Exchange installation ID for a short-lived token. Returns {"token": ..., "expires_at": ...}."""
    app_jwt = generate_app_jwt()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"https://api.github.com/app/installations/{installation_id}/access_tokens",
            headers={**GITHUB_HEADERS, "Authorization": f"Bearer {app_jwt}"},
        )
    if resp.status_code != 201:
        raise PlatformError("github", resp.status_code, resp.text[:300])
    data = resp.json()
    token = data.get("token")
    expires_at = data.get("expires_at")
    if not token or not expires_at:
        raise PlatformError("github", 201, "Missing token or expires_at in GitHub response")
    return {"token": token, "expires_at": expires_at}


_PAGE_SIZE = 100
_MAX_PAGES = 100
#: For one person's repositories in one installation: the names are kept, so there is a limit.
_MAX_PAGES_OF_A_PERSON = 20

#: What a malformed answer raises. Never let one out: its frames hold a token.
_ODD_ANSWER = (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError)


class GitHubListError(PlatformError):
    """GitHub did not give a list. ``closed``: it will not, for this token. Otherwise asking again can help."""

    def __init__(self, status_code: int, closed: bool = False):
        super().__init__("github", status_code, f"GitHub answered {status_code}." if status_code else "GitHub did not answer.")
        self.closed = closed


def _list_error(resp: httpx.Response) -> GitHubListError:
    limited = (
        "retry-after" in resp.headers
        or resp.headers.get("x-ratelimit-remaining") == "0"
        or "rate limit" in resp.text.lower()
    )
    return GitHubListError(resp.status_code, closed=resp.status_code in (401, 403, 404) and not limited)


async def _pages(url: str, token: str, key: str, max_pages: int = _MAX_PAGES) -> AsyncGenerator[list[dict], None]:
    """The pages of a GitHub list, one by one. Entries that are no objects are left out."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for page in range(1, max_pages + 1):
                resp = await client.get(
                    url,
                    params={"per_page": _PAGE_SIZE, "page": page},
                    headers={**GITHUB_HEADERS, "Authorization": f"Bearer {token}"},
                )
                if resp.status_code != 200:
                    raise _list_error(resp)
                batch = resp.json()[key]
                if not isinstance(batch, list):
                    raise TypeError(key)
                yield [item for item in batch if isinstance(item, dict)]
                if len(batch) < _PAGE_SIZE:
                    return
        logger.warning("GitHub list %s was cut after %s entries", url, max_pages * _PAGE_SIZE)
    except _ODD_ANSWER:
        raise GitHubListError(0) from None


def _repository(item: dict) -> dict | None:
    """{id, full_name, private, push} of a repository, or None when GitHub left out what we need."""
    number, name = item.get("id"), item.get("full_name")
    if not isinstance(number, int) or not isinstance(name, str) or not name:
        return None
    permissions = item.get("permissions")
    return {
        "id": number,
        "full_name": name,
        "private": item.get("private") is not False,
        "push": isinstance(permissions, dict) and permissions.get("push") is True,
    }


async def _repositories(url: str, token: str, max_pages: int = _MAX_PAGES) -> AsyncGenerator[dict, None]:
    async with aclosing(_pages(url, token, "repositories", max_pages)) as pages:
        async for page in pages:
            for item in page:
                repository = _repository(item)
                if repository:
                    yield repository


_INSTALLATION_REPOSITORIES = "https://api.github.com/installation/repositories"


async def get_installation_repositories(installation_token: str) -> list[dict]:
    """List repositories accessible to the installation. Returns list of {id, full_name, private}."""
    return [
        {"id": r["id"], "full_name": r["full_name"], "private": r["private"]}
        async for r in _repositories(_INSTALLATION_REPOSITORIES, installation_token)
    ]


async def find_installation_repository(installation_token: str, full_name: str) -> dict | None:
    """The installation's repository of that name, {id, full_name, private}. Reads no page after the match."""
    async with aclosing(_repositories(_INSTALLATION_REPOSITORIES, installation_token)) as repositories:
        async for r in repositories:
            if r["full_name"].lower() == full_name.lower():
                return {"id": r["id"], "full_name": r["full_name"], "private": r["private"]}
    return None


async def get_installation_created_at(installation_id: str) -> datetime:
    """When the app was installed, as GitHub knows it, in UTC."""
    app_jwt = generate_app_jwt()
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"https://api.github.com/app/installations/{installation_id}",
                headers={**GITHUB_HEADERS, "Authorization": f"Bearer {app_jwt}"},
            )
        if resp.status_code != 200:
            raise _list_error(resp)
        created_at = datetime.fromisoformat(resp.json()["created_at"].replace("Z", "+00:00"))
        if created_at.tzinfo is None:
            raise ValueError("no time zone")
        return created_at.astimezone(timezone.utc)
    except _ODD_ANSWER:
        raise PlatformError("github", 0, "GitHub did not say when the app was installed.") from None


async def exchange_sign_in_code(code: str, code_verifier: str, redirect_uri: str) -> str:
    """The user token for a sign-in code. The caller uses it at once and drops it.

    GitHub answers 200 with an ``error`` field for a bad code. Only the error's name goes
    into the exception, never the answer: a good answer holds the token.
    """
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": settings.GITHUB_APP_CLIENT_ID,
                    "client_secret": settings.GITHUB_APP_CLIENT_SECRET,
                    "code": code,
                    "code_verifier": code_verifier,
                    "redirect_uri": redirect_uri,
                },
            )
        body = resp.json()
        token, error = body.get("access_token"), body.get("error")
    except _ODD_ANSWER:
        raise PlatformError("github", 0, "GitHub did not answer the sign-in.") from None
    if resp.status_code != 200 or error or not isinstance(token, str) or not token:
        name = error if isinstance(error, str) and re.fullmatch(r"[a-z_]{1,60}", error) else "no token"
        raise PlatformError("github", resp.status_code, f"GitHub refused the sign-in: {name}")
    return token


async def revoke_user_token(token: str) -> None:
    """End one user token at GitHub. Best effort: it never raises. The person's authorization stays."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.request(
                "DELETE",
                f"https://api.github.com/applications/{settings.GITHUB_APP_CLIENT_ID}/token",
                headers=GITHUB_HEADERS,
                auth=(settings.GITHUB_APP_CLIENT_ID, settings.GITHUB_APP_CLIENT_SECRET),
                json={"access_token": token},
            )
        if resp.status_code != 204:
            logger.warning("GitHub did not end a user token: it answered %s", resp.status_code)
    except Exception as e:
        logger.warning("GitHub did not end a user token: %s", type(e).__name__)


async def list_user_installations(user_token: str) -> list[dict]:
    """Installations of our app this person can see: {id, login, type, suspended}, newest first."""
    found: list[dict] = []
    async with aclosing(_pages("https://api.github.com/user/installations", user_token, "installations")) as pages:
        async for page in pages:
            found.extend(i for i in page if isinstance(i.get("id"), int))
    found.sort(key=lambda i: str(i.get("created_at") or ""), reverse=True)

    def shown(i: dict) -> dict:
        account = i.get("account") if isinstance(i.get("account"), dict) else {}
        return {
            "id": str(i["id"]),
            "login": str(account.get("login") or account.get("slug") or i["id"]),
            "type": str(i.get("target_type") or account.get("type") or ""),
            "suspended": bool(i.get("suspended_at")),
        }

    return [shown(i) for i in found]


async def list_writable_repositories(user_token: str, installation_id: str) -> list[dict]:
    """The installation's repositories this person can push to: {id, name}."""
    url = f"https://api.github.com/user/installations/{installation_id}/repositories"
    return [
        {"id": r["id"], "name": r["full_name"]}
        async for r in _repositories(url, user_token, _MAX_PAGES_OF_A_PERSON)
        if r["push"]
    ]


async def get_repo_root_contents(installation_token: str, repo_full_name: str) -> list[dict]:
    """Fetch root-level file listing. Returns list of {name, type, path} dicts."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"https://api.github.com/repos/{repo_full_name}/contents/",
            headers={**GITHUB_HEADERS, "Authorization": f"Bearer {installation_token}"},
        )
    if resp.status_code != 200:
        raise PlatformError("github", resp.status_code, "contents API error")
    data = resp.json()
    if not isinstance(data, list):
        return []
    return [{"name": item.get("name", ""), "type": item.get("type", "file"), "path": item.get("path", "")} for item in data if item.get("name")]


async def get_directory_contents(installation_token: str, repo_full_name: str, path: str) -> list[dict]:
    """Fetch directory listing. Returns [] if path doesn't exist (404) or is not a directory."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"https://api.github.com/repos/{repo_full_name}/contents/{path}",
            headers={**GITHUB_HEADERS, "Authorization": f"Bearer {installation_token}"},
        )
    if resp.status_code == 404:
        return []
    if resp.status_code != 200:
        raise PlatformError("github", resp.status_code, "contents API error")
    data = resp.json()
    return data if isinstance(data, list) else []


async def get_file_contents(installation_token: str, repo_full_name: str, file_path: str) -> str | None:
    """Return decoded file content or None if the file does not exist (404)."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"https://api.github.com/repos/{repo_full_name}/contents/{file_path}",
            headers={**GITHUB_HEADERS, "Authorization": f"Bearer {installation_token}"},
        )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise PlatformError("github", resp.status_code, resp.text[:300])
    data = resp.json()
    encoded = data.get("content", "")
    return base64.b64decode(encoded.replace("\n", "")).decode("utf-8", errors="replace")


async def get_default_branch(installation_token: str, repo_full_name: str) -> str:
    """Return the repository default branch name."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"https://api.github.com/repos/{repo_full_name}",
            headers={**GITHUB_HEADERS, "Authorization": f"Bearer {installation_token}"},
        )
    if resp.status_code != 200:
        raise PlatformError("github", resp.status_code, resp.text[:300])
    return resp.json().get("default_branch", "main")


async def list_files_in_directory(
    installation_token: str,
    repo_full_name: str,
    path: str,
    extension: str | None = None,
) -> list[str]:
    """Return file names in a directory, optionally filtered by extension. Returns [] on 404."""
    items = await get_directory_contents(installation_token, repo_full_name, path)
    names = [
        item.get("name", "")
        for item in items
        if item.get("type") == "file" and item.get("name")
    ]
    if extension:
        names = [n for n in names if n.endswith(extension)]
    return names


async def get_first_post_files(
    installation_token: str,
    repo_full_name: str,
    path: str,
    max: int = 3,
) -> list[str]:
    """Return decoded content of up to `max` files from the given directory."""
    items = await get_directory_contents(installation_token, repo_full_name, path)
    file_paths = [
        item.get("path", "")
        for item in items
        if item.get("type") == "file" and item.get("path")
    ][:max]
    contents = []
    for fp in file_paths:
        content = await get_file_contents(installation_token, repo_full_name, fp)
        if content is not None:
            contents.append(content)
    return contents


def detect_front_matter_format(content: str) -> str:
    """Return 'toml' if front matter starts with +++, else 'yaml'."""
    if content.lstrip().startswith("+++"):
        return "toml"
    return "yaml"


async def get_branch_sha(installation_token: str, repo: str, branch: str) -> str:
    """Return the SHA of the branch tip."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"https://api.github.com/repos/{repo}/git/ref/heads/{branch}",
            headers={**GITHUB_HEADERS, "Authorization": f"Bearer {installation_token}"},
        )
    if resp.status_code != 200:
        raise PlatformError("github", resp.status_code, resp.text[:300])
    sha = resp.json().get("object", {}).get("sha")
    if not sha:
        raise PlatformError("github", 200, "Branch SHA missing from GitHub response")
    return sha


async def create_branch(installation_token: str, repo: str, branch_name: str, from_sha: str) -> None:
    """Create a new branch from the given commit SHA. Idempotent — no-ops if branch already exists."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"https://api.github.com/repos/{repo}/git/refs",
            headers={**GITHUB_HEADERS, "Authorization": f"Bearer {installation_token}"},
            json={"ref": f"refs/heads/{branch_name}", "sha": from_sha},
        )
    if resp.status_code == 422 and "already exists" in resp.text:
        return
    if resp.status_code not in (200, 201):
        raise PlatformError("github", resp.status_code, resp.text[:300])


async def create_pull_request(
    installation_token: str,
    repo: str,
    head: str,
    base: str,
    title: str,
    body: str,
) -> str:
    """Create a PR and return its html_url, or that of the one already open for ``head``.

    GitHub answers 422 when the branch has an open one: a publish that was cut
    off after this call, or done again, has made it before.
    """
    url = f"https://api.github.com/repos/{repo}/pulls"
    headers = {**GITHUB_HEADERS, "Authorization": f"Bearer {installation_token}"}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, headers=headers, json={"title": title, "head": head, "base": base, "body": body})
        if resp.status_code == 422:
            owner = repo.split("/", 1)[0]
            found = await client.get(
                url, headers=headers, params={"head": f"{owner}:{head}", "base": base, "state": "open"}
            )
            pulls = found.json() if found.status_code == 200 else None
            if isinstance(pulls, list) and pulls and pulls[0].get("html_url"):
                return pulls[0]["html_url"]
    if resp.status_code not in (200, 201):
        raise PlatformError("github", resp.status_code, resp.text[:300])
    html_url = resp.json().get("html_url")
    if not html_url:
        raise PlatformError("github", resp.status_code, "PR html_url missing from GitHub response")
    return html_url


async def create_file_commit(
    installation_token: str,
    repo_full_name: str,
    file_path: str,
    content: str,
    commit_message: str,
    branch: str = "HEAD",
) -> str:
    """Create or update a file via the GitHub Contents API. Returns the 7-char short commit SHA."""
    headers = {**GITHUB_HEADERS, "Authorization": f"Bearer {installation_token}"}
    encoded_content = base64.b64encode(content.encode("utf-8")).decode("ascii")

    body: dict = {
        "message": commit_message,
        "content": encoded_content,
    }
    if branch != "HEAD":
        body["branch"] = branch

    # Check if the file exists, on the branch it goes to, to get its SHA (required for updates)
    async with httpx.AsyncClient(timeout=15.0) as client:
        check_resp = await client.get(
            f"https://api.github.com/repos/{repo_full_name}/contents/{file_path}",
            headers=headers,
            params={"ref": branch} if branch != "HEAD" else None,
        )
        if check_resp.status_code == 200:
            existing_sha = check_resp.json().get("sha")
            if existing_sha:
                body["sha"] = existing_sha
        elif check_resp.status_code != 404:
            raise PlatformError("github", check_resp.status_code, check_resp.text[:300])

        resp = await client.put(
            f"https://api.github.com/repos/{repo_full_name}/contents/{file_path}",
            headers=headers,
            json=body,
        )

    if resp.status_code not in (200, 201):
        raise PlatformError("github", resp.status_code, resp.text[:300])

    commit_sha = resp.json().get("commit", {}).get("sha", "")
    return commit_sha[:7] if commit_sha else ""
