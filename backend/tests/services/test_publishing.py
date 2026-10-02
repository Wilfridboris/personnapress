"""Tests for services/publishing.py dispatch_publish."""
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch, call
import logging

import pytest


def _make_campaign(client_id=None):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = client_id or uuid.uuid4()
    c.blog_html = "<h1>Title</h1><p>Body</p>"
    c.x_post = "Check out our new blog post!"
    c.linkedin_post = "Excited to share..."
    c.instagram_caption = None
    c.facebook_post = None
    c.threads_post = None
    c.image_url = "https://cdn.example.com/img.png"
    return c


def _make_connection(platform="wordpress", creds=None):
    from app.core.security import encrypt_credential
    conn = MagicMock()
    conn.platform = platform
    if creds is None:
        creds = {"site_url": "https://wp.example.com", "username": "admin", "credential": "pass"}
    conn.encrypted_credentials = encrypt_credential(json.dumps(creds))
    return conn


async def test_dispatch_publish_all_success():
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    wp_conn = _make_connection("wordpress")
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[wp_conn])),
        patch("app.services.publishing.wordpress_integration.publish_post", AsyncMock(return_value="https://wp.example.com/post")),
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results == {"wordpress": "success"}


async def test_dispatch_publish_partial_failure():
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    wp_conn = _make_connection("wordpress")
    x_creds = {"access_token": "token123"}
    x_conn = _make_connection("x", creds=x_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[wp_conn, x_conn])),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.wordpress_integration.publish_post", AsyncMock(return_value="")),
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock(side_effect=Exception("rate limit exceeded"))),
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results["wordpress"] == "success"
    assert "rate limit exceeded" in results["x"]


async def test_credentials_not_logged(caplog):
    from app.services.publishing import dispatch_publish
    from app.core.security import encrypt_credential

    campaign = _make_campaign()
    secret_password = "super_secret_app_password_12345"
    creds = {"site_url": "https://wp.example.com", "username": "admin", "credential": secret_password}
    wp_conn = MagicMock()
    wp_conn.platform = "wordpress"
    wp_conn.encrypted_credentials = encrypt_credential(json.dumps(creds))
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[wp_conn])),
        patch("app.services.publishing.wordpress_integration.publish_post", AsyncMock(side_effect=Exception("connection failed"))),
        caplog.at_level(logging.ERROR, logger="app.services.publishing"),
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results["wordpress"] != "success"
    # The decrypted secret must never appear in any log record
    for record in caplog.records:
        assert secret_password not in record.getMessage()
        assert secret_password not in str(record.args)


# ---------------------------------------------------------------------------
# dispatch_publish — platform filter (AC 5, 7)
# ---------------------------------------------------------------------------

async def test_dispatch_publish_filters_by_platforms():
    """When platforms=['linkedin'], only LinkedIn is dispatched; WordPress skipped."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    wp_conn = _make_connection("wordpress")
    li_creds = {"access_token": "li_token"}
    li_conn = _make_connection("linkedin", creds=li_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[wp_conn, li_conn])),
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.wordpress_integration.publish_post", AsyncMock(return_value=None)) as mock_wp,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4(), platforms=["linkedin"])

    assert results.get("linkedin") == "success"
    assert "wordpress" not in results
    mock_wp.assert_not_called()


async def test_dispatch_publish_empty_platforms_publishes_all():
    """When platforms=[] (empty list), all connected platforms are dispatched."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    wp_conn = _make_connection("wordpress")
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[wp_conn])),
        patch("app.services.publishing.wordpress_integration.publish_post", AsyncMock(return_value=None)),
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4(), platforms=[])

    assert results.get("wordpress") == "success"


# ---------------------------------------------------------------------------
# dispatch_publish — LinkedIn org posting (AC 7, 8)
# ---------------------------------------------------------------------------

async def test_dispatch_publish_linkedin_org_passes_org_id():
    """dispatch_publish passes org_id to create_ugc_post when target=organization."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.image_url = None
    li_creds = {
        "access_token": "li_token",
        "name": "Test User",
        "target": "organization",
        "org_id": "123456",
        "org_name": "Acme Corp",
    }
    li_conn = _make_connection("linkedin", creds=li_creds)
    db = AsyncMock()

    mock_ugc = AsyncMock(return_value="urn:li:ugcPost:1")
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[li_conn])),
        patch("app.services.publishing.linkedin_integration.create_ugc_post", mock_ugc),
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4(), platforms=["linkedin"])

    assert results.get("linkedin") == "success"
    mock_ugc.assert_called_once()
    _, kwargs = mock_ugc.call_args
    assert kwargs.get("org_id") == "123456"


async def test_dispatch_publish_linkedin_legacy_no_target_uses_personal():
    """dispatch_publish uses personal path when cred blob has no 'target' key (legacy)."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.image_url = None
    # Legacy blob without 'target' key
    li_creds = {"access_token": "li_token", "name": "Old User"}
    li_conn = _make_connection("linkedin", creds=li_creds)
    db = AsyncMock()

    mock_ugc = AsyncMock(return_value="urn:li:ugcPost:2")
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[li_conn])),
        patch("app.services.publishing.linkedin_integration.create_ugc_post", mock_ugc),
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4(), platforms=["linkedin"])

    assert results.get("linkedin") == "success"
    mock_ugc.assert_called_once()
    _, kwargs = mock_ugc.call_args
    assert kwargs.get("org_id") is None


# ---------------------------------------------------------------------------
# _publish_github — Jekyll path
# ---------------------------------------------------------------------------

def _make_github_campaign(voice_score=None):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.blog_html = "<h1>My Great Post</h1><h2>Section</h2><p>Body text here.</p>"
    c.voice_score = voice_score
    c.github_pr_url = None
    return c


def _github_cred(framework="jekyll", publish_path=""):
    return {
        "installation_id": "12345",
        "installation_token": "ghs_tok123",
        "expires_at": "2099-01-01T00:00:00Z",
        "repo_full_name": "owner/my-blog",
        "detected_framework": framework,
        "publish_path": publish_path,
    }


@pytest.mark.asyncio
async def test_publish_github_jekyll_calls_create_file_commit_with_front_matter():
    """Jekyll path produces correct front matter + markdown file commit."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"tags": ["python", "tips"]})
    cred = _github_cred("jekyll")
    db = AsyncMock()
    db.add = MagicMock()

    captured_path = []
    captured_content = []

    async def mock_create_file_commit(token, repo, file_path, content, message, branch="HEAD"):
        captured_path.append(file_path)
        captured_content.append(content)
        return "abc1234"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create_file_commit),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_repo_root_contents", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="## Section\n\nBody text here."),
    ):
        result = await _publish_github(campaign, cred, db)

    assert result["status"] == "success"
    assert result["commit_sha"] == "abc1234"
    assert len(captured_path) == 1
    path = captured_path[0]
    assert path.startswith("_posts/")
    assert path.endswith("-my-great-post.md")
    content = captured_content[0]
    assert "layout: post" in content
    assert 'title: "My Great Post"' in content
    assert "tags:" in content
    assert '"python"' in content
    assert "categories:" not in content  # voice tags must NOT go to categories:


@pytest.mark.asyncio
async def test_publish_github_jekyll_omits_categories_when_no_tags():
    """Jekyll path omits categories front matter line when no tags in voice_score."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score=None)
    cred = _github_cred("jekyll")
    db = AsyncMock()
    db.add = MagicMock()

    captured_content = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_content.append(content)
        return "abc1234"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_repo_root_contents", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="## Section"),
    ):
        await _publish_github(campaign, cred, db)

    assert "categories:" not in captured_content[0]


@pytest.mark.asyncio
async def test_publish_github_plain_static_creates_html_and_nojekyll():
    """Plain static path creates HTML5 shell + .nojekyll when absent."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign()
    cred = _github_cred("plain_static", publish_path="docs/")
    db = AsyncMock()
    db.add = MagicMock()

    commit_calls = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        commit_calls.append((file_path, content))
        return "abc1234"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_repo_root_contents", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="## Section"),
    ):
        result = await _publish_github(campaign, cred, db)

    assert result["status"] == "success"
    paths = [p for p, _ in commit_calls]
    assert ".nojekyll" in paths
    html_path = next((p for p in paths if p.endswith(".html")), None)
    assert html_path == "docs/my-great-post.html"
    html_content = next((c for p, c in commit_calls if p.endswith(".html")), "")
    assert "<!DOCTYPE html>" in html_content
    assert "<title>My Great Post</title>" in html_content


@pytest.mark.asyncio
async def test_publish_github_plain_static_skips_nojekyll_if_exists():
    """Plain static path does not create .nojekyll if it already exists."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign()
    cred = _github_cred("plain_static", publish_path="docs/")
    db = AsyncMock()
    db.add = MagicMock()

    commit_calls = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        commit_calls.append(file_path)
        return "abc1234"

    async def mock_get_file(token, repo, path):
        if path == ".nojekyll":
            return ""  # already exists
        return None

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.get_file_contents", side_effect=mock_get_file),
        patch("app.services.publishing.github_integration.get_repo_root_contents", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="## Section"),
    ):
        await _publish_github(campaign, cred, db)

    assert ".nojekyll" not in commit_calls


# ---------------------------------------------------------------------------
# _publish_github — Astro path
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_astro_uses_md_when_no_mdx_files():
    """Astro path writes .md when no .mdx files exist in src/content/blog."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"meta_description": "A great post"})
    campaign.image_url = "https://cdn.example.com/img.png"
    cred = _github_cred("astro")
    db = AsyncMock()
    db.add = MagicMock()

    captured = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured.append((file_path, content))
        return "abc1234"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.list_files_in_directory", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body text."),
    ):
        result = await _publish_github(campaign, cred, db)

    assert result["status"] == "success"
    assert len(captured) == 1
    file_path = captured[0][0]
    assert file_path == "src/content/blog/my-great-post.md"
    content = captured[0][1]
    assert "pubDate:" in content
    assert 'heroImage:' in content


@pytest.mark.asyncio
async def test_publish_github_astro_uses_mdx_when_mdx_files_exist():
    """Astro path writes .mdx when .mdx files exist in src/content/blog."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign()
    campaign.image_url = ""
    cred = _github_cred("astro")
    db = AsyncMock()
    db.add = MagicMock()

    captured_paths = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_paths.append(file_path)
        return "abc1234"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.list_files_in_directory", AsyncMock(return_value=["post.mdx"])),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
    ):
        result = await _publish_github(campaign, cred, db)

    assert result["status"] == "success"
    assert captured_paths[0] == "src/content/blog/my-great-post.mdx"


# ---------------------------------------------------------------------------
# _publish_github — Next.js path
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_nextjs_uses_posts_md_when_found():
    """Next.js path uses posts/{slug}.md when posts/*.md files exist."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"meta_description": "desc"})
    cred = _github_cred("nextjs")
    db = AsyncMock()
    db.add = MagicMock()

    captured_paths = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_paths.append(file_path)
        return "abc1234"

    async def mock_list_files(token, repo, path, extension=None):
        if path == "posts" and extension == ".md":
            return ["2024-01-01-old-post.md"]
        return []

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.list_files_in_directory", side_effect=mock_list_files),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
    ):
        result = await _publish_github(campaign, cred, db)

    assert result["status"] == "success"
    assert captured_paths[0] == "posts/my-great-post.md"


@pytest.mark.asyncio
async def test_publish_github_nextjs_low_confidence_when_neither_found():
    """Next.js path returns low_confidence when neither posts/*.md nor content/*.mdx exist."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign()
    cred = _github_cred("nextjs")
    db = AsyncMock()
    db.add = MagicMock()

    with (
        patch("app.services.publishing.github_integration.list_files_in_directory", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
        patch("app.services.publishing.encrypt_credential", return_value=b"enc"),
        patch("app.services.publishing.upsert_connection", AsyncMock()),
    ):
        result = await _publish_github(campaign, cred, db)

    assert result["status"] == "low_confidence"
    assert "Content folder not detected" in result["message"]


# ---------------------------------------------------------------------------
# _publish_github — Hugo path
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_hugo_toml_front_matter():
    """Hugo path uses TOML front matter when existing post starts with +++."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"tags": ["go", "backend"], "meta_description": "Hugo post"})
    campaign.image_url = "https://cdn.example.com/img.png"
    cred = _github_cred("hugo")
    db = AsyncMock()
    db.add = MagicMock()

    captured_content = []
    captured_paths = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_content.append(content)
        captured_paths.append(file_path)
        return "abc1234"

    toml_post = "+++\ntitle = \"Old Post\"\ndate = \"2024-01-01\"\ndraft = false\n+++\n\nBody"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[toml_post])),
        patch("app.services.publishing.github_integration.detect_front_matter_format", return_value="toml"),
        patch("app.services.publishing.github_integration.get_directory_contents", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
    ):
        result = await _publish_github(campaign, cred, db)

    assert result["status"] == "success"
    content = captured_content[0]
    assert content.startswith("+++")
    assert 'title = "My Great Post"' in content
    assert "draft = false" in content
    assert '"go"' in content


# ---------------------------------------------------------------------------
# _publish_github — Eleventy path
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_eleventy_custom_input_dir():
    """Eleventy path reads custom dir.input from .eleventy.js and places post there."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"meta_description": "Eleventy post"})
    cred = _github_cred("eleventy")
    db = AsyncMock()
    db.add = MagicMock()

    captured_paths = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_paths.append(file_path)
        return "abc1234"

    eleventy_config = "module.exports = function(eleventyConfig) { return { dir: { input: \"docs\", output: \"_site\" } }; };"

    async def mock_get_file(token, repo, path):
        if path == ".eleventy.js":
            return eleventy_config
        return None

    existing_post = "---\ntitle: Old\ndate: 2024-01-01\nlayout: post\n---\nBody"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.get_file_contents", side_effect=mock_get_file),
        patch("app.services.publishing.github_integration.get_directory_contents", AsyncMock(return_value=[{"type": "file", "name": "old.md", "path": "docs/posts/old.md"}])),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[existing_post])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
    ):
        result = await _publish_github(campaign, cred, db)

    assert result["status"] == "success"
    assert captured_paths[0] == "docs/posts/my-great-post.md"


# ---------------------------------------------------------------------------
# AC-5: get_first_post_files called with max=3; no new keys introduced
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_astro_no_new_keys_introduced():
    """Astro path does not introduce keys absent from existing posts."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"meta_description": "desc"})
    campaign.image_url = ""
    cred = _github_cred("astro")
    db = AsyncMock()
    db.add = MagicMock()

    captured_content = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_content.append(content)
        return "abc1234"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.list_files_in_directory", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
    ):
        await _publish_github(campaign, cred, db)

    # Without a config file, only the 4 minimum keys should appear
    content = captured_content[0]
    assert "title:" in content
    assert "description:" in content
    assert "pubDate:" in content
    assert "heroImage:" in content
    # No extra keys from a config parse that didn't happen
    assert "# TODO" not in content


# ---------------------------------------------------------------------------
# _extract_meta_description
# ---------------------------------------------------------------------------

def test_extract_meta_description_extracts_comment():
    from app.services.publishing import _extract_meta_description

    html = '<h1>Title</h1>\n<!-- meta: Great post about SEO -->\n<p>Body</p>'
    assert _extract_meta_description(html) == "Great post about SEO"


def test_extract_meta_description_case_insensitive():
    from app.services.publishing import _extract_meta_description

    html = '<h1>T</h1><!-- META: Uppercase tag --><p>Body</p>'
    assert _extract_meta_description(html) == "Uppercase tag"


def test_extract_meta_description_returns_empty_when_comment_absent():
    from app.services.publishing import _extract_meta_description

    html = '<h1>My Post</h1><p>Body text here.</p>'
    assert _extract_meta_description(html) == ""


def test_extract_meta_description_returns_empty_when_no_content():
    from app.services.publishing import _extract_meta_description

    html = '<h1>My Post</h1>'
    assert _extract_meta_description(html) == ""


def test_extract_meta_description_strips_whitespace():
    from app.services.publishing import _extract_meta_description

    html = '<!-- meta:   Padded description   -->'
    assert _extract_meta_description(html) == "Padded description"


# ---------------------------------------------------------------------------
# description extracted from blog HTML (not voice_score.meta_description)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_jekyll_extracts_description_from_html():
    """Jekyll path extracts description from <!-- meta: ... --> comment in blog_html."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score=None)
    campaign.blog_html = '<h1>My Great Post</h1>\n<!-- meta: SEO description here -->\n<p>Body</p>'
    cred = _github_cred("jekyll")
    db = AsyncMock()
    db.add = MagicMock()

    captured_content = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_content.append(content)
        return "sha"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_repo_root_contents", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        await _publish_github(campaign, cred, db)

    assert len(captured_content) >= 1, "create_file_commit was not called"
    assert 'description: "SEO description here"' in captured_content[0]


# ---------------------------------------------------------------------------
# Astro tags — unconditional (AC 4)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_astro_writes_tags_unconditionally():
    """Astro path writes tags from voice_score without checking template keys."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"tags": ["astro", "ssg", "blog"]})
    campaign.image_url = ""
    cred = _github_cred("astro")
    db = AsyncMock()
    db.add = MagicMock()

    captured_content = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_content.append(content)
        return "sha"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.list_files_in_directory", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
    ):
        await _publish_github(campaign, cred, db)

    assert len(captured_content) >= 1, "create_file_commit was not called"
    content = captured_content[0]
    assert "tags:" in content
    assert '"astro"' in content


# ---------------------------------------------------------------------------
# Next.js tags — unconditional (AC 5)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_nextjs_writes_tags_without_template_key_gate():
    """Next.js path writes tags even when template posts don't have a tags key."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"tags": ["nextjs", "blog"]})
    cred = _github_cred("nextjs")
    db = AsyncMock()
    db.add = MagicMock()

    captured_content = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_content.append(content)
        return "sha"

    template_post_no_tags = "---\ntitle: Old Post\ndate: 2024-01-01\n---\nBody"

    async def mock_list_files(token, repo, path, extension=None):
        if path == "posts" and extension == ".md":
            return ["old-post.md"]
        return []

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.list_files_in_directory", side_effect=mock_list_files),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[template_post_no_tags])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
    ):
        await _publish_github(campaign, cred, db)

    assert len(captured_content) >= 1, "create_file_commit was not called"
    content = captured_content[0]
    assert "tags:" in content
    assert '"nextjs"' in content


# ---------------------------------------------------------------------------
# Eleventy tags — unconditional (AC 6)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_github_eleventy_writes_tags_without_template_key_gate():
    """Eleventy path writes tags even when template posts don't have a tags key."""
    from app.services.publishing import _publish_github

    campaign = _make_github_campaign(voice_score={"tags": ["eleventy", "jamstack"]})
    cred = _github_cred("eleventy")
    db = AsyncMock()
    db.add = MagicMock()

    captured_content = []

    async def mock_create(token, repo, file_path, content, message, branch="HEAD"):
        captured_content.append(content)
        return "sha"

    template_post_no_tags = "---\ntitle: Old Post\ndate: 2024-01-01\n---\nBody"

    with (
        patch("app.services.publishing.github_integration.create_file_commit", side_effect=mock_create),
        patch("app.services.publishing.github_integration.get_file_contents", AsyncMock(return_value=None)),
        patch("app.services.publishing.github_integration.get_directory_contents", AsyncMock(return_value=[{"type": "file", "name": "old.md"}])),
        patch("app.services.publishing.github_integration.get_first_post_files", AsyncMock(return_value=[template_post_no_tags])),
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body."),
    ):
        await _publish_github(campaign, cred, db)

    assert len(captured_content) >= 1, "create_file_commit was not called"
    content = captured_content[0]
    assert "tags:" in content
    assert '"eleventy"' in content


# ---------------------------------------------------------------------------
# Jekyll frontmatter: date format, tags field, author, categories (AC 1,2,5,6,7,10)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_jekyll_date_format_is_canonical():
    """Jekyll date: field uses 'YYYY-MM-DD HH:MM:SS +0000', not ISO 8601 T/Z form (AC 1, 11)."""
    import re
    from app.services.publishing import generate_github_post_file

    campaign = _make_github_campaign(voice_score=None)
    cred = _github_cred("jekyll")
    db = AsyncMock()

    with (
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        file_path, file_content, commit_message, title = await generate_github_post_file(campaign, cred, db)

    assert file_content is not None
    date_line = next(l for l in file_content.splitlines() if l.startswith("date: "))
    assert re.match(r"date: \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \+0000", date_line), f"Bad date format: {date_line}"
    assert "T" not in date_line, "ISO 8601 T separator must not appear in Jekyll date"
    assert date_line.endswith("+0000"), "Jekyll date must end with +0000, not Z"


@pytest.mark.asyncio
async def test_jekyll_voice_tags_go_to_tags_field_not_categories():
    """Voice score tags → tags: field; categories: absent when no user categories (AC 2)."""
    from app.services.publishing import generate_github_post_file

    campaign = _make_github_campaign(voice_score={"tags": ["facebook business page", "social media"]})
    cred = _github_cred("jekyll")
    db = AsyncMock()

    with (
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        _, file_content, _, _ = await generate_github_post_file(campaign, cred, db)

    assert file_content is not None
    assert "tags:" in file_content
    assert '"facebook business page"' in file_content
    assert "categories:" not in file_content


@pytest.mark.asyncio
async def test_jekyll_author_absent_when_none():
    """author: line absent when author param is None (AC 5)."""
    from app.services.publishing import generate_github_post_file

    campaign = _make_github_campaign(voice_score=None)
    cred = _github_cred("jekyll")
    db = AsyncMock()

    with (
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        _, file_content, _, _ = await generate_github_post_file(campaign, cred, db, author=None)

    assert file_content is not None
    assert "author:" not in file_content


@pytest.mark.asyncio
async def test_jekyll_author_written_when_provided():
    """author: field is written when a non-empty author string is passed (AC 5)."""
    from app.services.publishing import generate_github_post_file

    campaign = _make_github_campaign(voice_score=None)
    cred = _github_cred("jekyll")
    db = AsyncMock()

    with (
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        _, file_content, _, _ = await generate_github_post_file(campaign, cred, db, author="Jane Smith")

    assert file_content is not None
    assert 'author: "Jane Smith"' in file_content


@pytest.mark.asyncio
async def test_jekyll_categories_absent_when_not_provided():
    """categories: line absent when user provides no categories (AC 6)."""
    from app.services.publishing import generate_github_post_file

    campaign = _make_github_campaign(voice_score=None)
    cred = _github_cred("jekyll")
    db = AsyncMock()

    with (
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        _, file_content, _, _ = await generate_github_post_file(campaign, cred, db, categories=None)

    assert file_content is not None
    assert "categories:" not in file_content


@pytest.mark.asyncio
async def test_jekyll_categories_written_as_list():
    """categories: [guides, facebook] when categories=["guides", "facebook"] (AC 7)."""
    from app.services.publishing import generate_github_post_file

    campaign = _make_github_campaign(voice_score=None)
    cred = _github_cred("jekyll")
    db = AsyncMock()

    with (
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        _, file_content, _, _ = await generate_github_post_file(campaign, cred, db, categories=["guides", "facebook"])

    assert file_content is not None
    assert "categories: [guides, facebook]" in file_content


@pytest.mark.asyncio
async def test_jekyll_double_quote_in_author_is_yaml_escaped():
    """Double-quote in author value is escaped as \\\" to produce valid YAML (AC 10)."""
    from app.services.publishing import generate_github_post_file

    campaign = _make_github_campaign(voice_score=None)
    cred = _github_cred("jekyll")
    db = AsyncMock()

    with (
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        _, file_content, _, _ = await generate_github_post_file(campaign, cred, db, author='Say "Hello"')

    assert file_content is not None
    assert 'author: "Say \\"Hello\\""' in file_content


@pytest.mark.asyncio
async def test_jekyll_double_quote_in_category_is_yaml_escaped():
    """Double-quote in category value is escaped as \\\" to produce valid YAML (AC 10)."""
    from app.services.publishing import generate_github_post_file

    campaign = _make_github_campaign(voice_score=None)
    cred = _github_cred("jekyll")
    db = AsyncMock()

    with (
        patch("app.services.publishing.github_integration.slug_from_title", return_value="my-great-post"),
        patch("app.services.publishing.github_integration.html_to_markdown", return_value="Body"),
    ):
        _, file_content, _, _ = await generate_github_post_file(campaign, cred, db, categories=['say "hi"'])

    assert file_content is not None
    assert 'say \\"hi\\"' in file_content


# ---------------------------------------------------------------------------
# Publishing service: image attachment for X (AC 10, 11)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_x_publish_with_image_calls_upload_and_tweet_with_media():
    """When campaign.image_url is set, downloads image and calls create_tweet_with_media."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    x_creds = {"access_token": "x_tok"}
    x_conn = _make_connection("x", creds=x_creds)
    db = AsyncMock()

    fake_image_resp = MagicMock()
    fake_image_resp.content = b"imgdata"
    fake_image_resp.raise_for_status = MagicMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.httpx.AsyncClient") as mock_httpx,
        patch("app.services.publishing.twitter_integration.upload_media", AsyncMock(return_value="media_id_123")),
        patch("app.services.publishing.twitter_integration.create_tweet_with_media", AsyncMock(return_value="tweet_id")),
        patch("app.services.publishing.twitter_integration.create_tweet") as mock_tweet,
    ):
        mock_httpx.return_value.__aenter__ = AsyncMock(return_value=mock_httpx.return_value)
        mock_httpx.return_value.__aexit__ = AsyncMock(return_value=False)
        mock_httpx.return_value.get = AsyncMock(return_value=fake_image_resp)
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results.get("x") == "success"
    mock_tweet.assert_not_called()


@pytest.mark.asyncio
async def test_x_publish_image_download_failure_falls_back_to_text_only():
    """If image download fails (HTTP error), falls back to text-only tweet."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    x_creds = {"access_token": "x_tok"}
    x_conn = _make_connection("x", creds=x_creds)
    db = AsyncMock()

    def raise_http_error():
        raise Exception("404 not found")

    fake_image_resp = MagicMock()
    fake_image_resp.raise_for_status = MagicMock(side_effect=Exception("404 not found"))

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.httpx.AsyncClient") as mock_httpx,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock(return_value="t1")) as mock_tweet,
        patch("app.services.publishing.twitter_integration.create_tweet_with_media") as mock_media_tweet,
    ):
        mock_httpx.return_value.__aenter__ = AsyncMock(return_value=mock_httpx.return_value)
        mock_httpx.return_value.__aexit__ = AsyncMock(return_value=False)
        mock_httpx.return_value.get = AsyncMock(return_value=fake_image_resp)
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results.get("x") == "success_text_only"
    mock_tweet.assert_called_once()
    mock_media_tweet.assert_not_called()


@pytest.mark.asyncio
async def test_x_publish_no_image_url_uses_text_only():
    """When campaign.image_url is None, always calls create_tweet directly."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.image_url = None
    campaign.status = "approved"
    x_creds = {"access_token": "x_tok"}
    x_conn = _make_connection("x", creds=x_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock(return_value="t1")) as mock_tweet,
        patch("app.services.publishing.twitter_integration.create_tweet_with_media") as mock_media_tweet,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results.get("x") == "success"
    mock_tweet.assert_called_once()
    mock_media_tweet.assert_not_called()


# ---------------------------------------------------------------------------
# Publishing service: image attachment for LinkedIn (AC 10, 11)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_linkedin_publish_image_upload_failure_falls_back_to_ugc_post():
    """If LinkedIn image upload_image raises, falls back to create_ugc_post."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    li_creds = {"access_token": "li_tok"}
    li_conn = _make_connection("linkedin", creds=li_creds)
    db = AsyncMock()

    fake_image_resp = MagicMock()
    fake_image_resp.content = b"imgdata"
    fake_image_resp.raise_for_status = MagicMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[li_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.httpx.AsyncClient") as mock_httpx,
        patch("app.services.publishing.linkedin_integration._get_linkedin_author_urn", AsyncMock(return_value="author")),
        patch("app.services.publishing.linkedin_integration.upload_image", AsyncMock(side_effect=Exception("upload failed"))),
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock(return_value="urn")) as mock_ugc,
        patch("app.services.publishing.linkedin_integration.create_post_with_image") as mock_img_post,
    ):
        mock_httpx.return_value.get = AsyncMock(return_value=fake_image_resp)
        # Also mock the context manager for _get_linkedin_author_urn call
        mock_httpx.return_value.__aenter__ = AsyncMock(return_value=mock_httpx.return_value)
        mock_httpx.return_value.__aexit__ = AsyncMock(return_value=False)
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results.get("linkedin") == "success"
    mock_ugc.assert_called_once()
    mock_img_post.assert_not_called()


# ---------------------------------------------------------------------------
# AC4: Platform-native field fallback in publishing
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_instagram_publish_uses_instagram_caption_when_set():
    """dispatch_publish_for_platform uses instagram_caption when it is set."""
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.instagram_caption = "Native IG caption"
    ig_creds = {"instagram_user_id": "ig123", "page_access_token": "tok"}
    ig_conn = _make_connection("instagram", creds=ig_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=ig_conn)),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock(return_value=None)) as mock_ig,
    ):
        result = await dispatch_publish_for_platform(db, campaign.id, "instagram")

    assert result.get("instagram") == "success"
    mock_ig.assert_called_once()
    _, _, _, caption = mock_ig.call_args.args
    assert caption == "Native IG caption"


@pytest.mark.asyncio
async def test_instagram_publish_falls_back_to_linkedin_post_when_instagram_caption_null():
    """dispatch_publish_for_platform falls back to linkedin_post when instagram_caption is None."""
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.instagram_caption = None
    campaign.linkedin_post = "LinkedIn fallback text"
    ig_creds = {"instagram_user_id": "ig123", "page_access_token": "tok"}
    ig_conn = _make_connection("instagram", creds=ig_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=ig_conn)),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock(return_value=None)) as mock_ig,
    ):
        result = await dispatch_publish_for_platform(db, campaign.id, "instagram")

    assert result.get("instagram") == "success"
    mock_ig.assert_called_once()
    _, _, _, caption = mock_ig.call_args.args
    assert caption == "LinkedIn fallback text"


@pytest.mark.asyncio
async def test_facebook_publish_uses_facebook_post_when_set():
    """dispatch_publish_for_platform uses facebook_post when it is set."""
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.facebook_post = "Native FB post"
    fb_creds = {"page_id": "pg123", "page_access_token": "tok"}
    fb_conn = _make_connection("facebook_page", creds=fb_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=fb_conn)),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.meta_integration.publish_facebook_page_post", AsyncMock(return_value=None)) as mock_fb,
    ):
        result = await dispatch_publish_for_platform(db, campaign.id, "facebook_page")

    assert result.get("facebook_page") == "success"
    mock_fb.assert_called_once()
    _, _, message, _ = mock_fb.call_args.args
    assert message == "Native FB post"


@pytest.mark.asyncio
async def test_facebook_publish_falls_back_to_linkedin_post_when_facebook_post_null():
    """dispatch_publish_for_platform falls back to linkedin_post when facebook_post is None."""
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.facebook_post = None
    campaign.linkedin_post = "LinkedIn fallback for FB"
    fb_creds = {"page_id": "pg123", "page_access_token": "tok"}
    fb_conn = _make_connection("facebook_page", creds=fb_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=fb_conn)),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.meta_integration.publish_facebook_page_post", AsyncMock(return_value=None)) as mock_fb,
    ):
        result = await dispatch_publish_for_platform(db, campaign.id, "facebook_page")

    assert result.get("facebook_page") == "success"
    mock_fb.assert_called_once()
    _, _, message, _ = mock_fb.call_args.args
    assert message == "LinkedIn fallback for FB"


@pytest.mark.asyncio
async def test_threads_publish_uses_threads_post_when_set():
    """dispatch_publish_for_platform uses threads_post when it is set."""
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.threads_post = "Native Threads post"
    th_creds = {"threads_user_id": "th123", "user_access_token": "tok", "token_expires_at": None}
    th_conn = _make_connection("threads", creds=th_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=th_conn)),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing._refresh_threads_token_if_needed", AsyncMock(return_value=th_creds)),
        patch("app.services.publishing.meta_integration.publish_threads_post", AsyncMock(return_value=None)) as mock_th,
    ):
        result = await dispatch_publish_for_platform(db, campaign.id, "threads")

    assert result.get("threads") == "success"
    mock_th.assert_called_once()
    _, _, text = mock_th.call_args.args
    assert text == "Native Threads post"


@pytest.mark.asyncio
async def test_threads_publish_falls_back_to_x_post_when_threads_post_null():
    """dispatch_publish_for_platform falls back to x_post when threads_post is None."""
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.threads_post = None
    campaign.x_post = "X fallback for Threads"
    th_creds = {"threads_user_id": "th123", "user_access_token": "tok", "token_expires_at": None}
    th_conn = _make_connection("threads", creds=th_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=th_conn)),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing._refresh_threads_token_if_needed", AsyncMock(return_value=th_creds)),
        patch("app.services.publishing.meta_integration.publish_threads_post", AsyncMock(return_value=None)) as mock_th,
    ):
        result = await dispatch_publish_for_platform(db, campaign.id, "threads")

    assert result.get("threads") == "success"
    mock_th.assert_called_once()
    _, _, text = mock_th.call_args.args
    assert text == "X fallback for Threads"


# ---------------------------------------------------------------------------
# derive_campaign_status: the single campaign-level status derivation authority
# ---------------------------------------------------------------------------


def test_derive_campaign_status_all_succeeded():
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    result = derive_campaign_status({"x": "success", "linkedin": "success"})
    assert result == CampaignStatus.published


def test_derive_campaign_status_success_variants():
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    result = derive_campaign_status(
        {"x": "success_text_only", "linkedin": "already_published"}
    )
    assert result == CampaignStatus.published


def test_derive_campaign_status_all_failed():
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    result = derive_campaign_status(
        {"x": "x returned 401: bad", "linkedin": "over_limit"}
    )
    assert result == CampaignStatus.failed


def test_derive_campaign_status_mixed_is_partially_published():
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    result = derive_campaign_status({"x": "success", "linkedin": "boom"})
    assert result == CampaignStatus.partially_published


def test_derive_campaign_status_success_plus_skipped():
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    result = derive_campaign_status({"x": "success", "linkedin": "skipped"})
    assert result == CampaignStatus.published


def test_derive_campaign_status_failure_plus_skipped():
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    result = derive_campaign_status({"x": "boom", "linkedin": "skipped"})
    assert result == CampaignStatus.failed


def test_derive_campaign_status_nothing_accomplished_all_skipped():
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    assert derive_campaign_status({"x": "skipped"}) == CampaignStatus.failed


def test_derive_campaign_status_nothing_accomplished_empty():
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    assert derive_campaign_status({}) == CampaignStatus.failed


def test_derive_campaign_status_retry_text_only_is_published():
    """Fixes prior retry divergence: success_text_only is a success everywhere."""
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    assert derive_campaign_status({"x": "success_text_only"}) == CampaignStatus.published


def test_derive_campaign_status_unknown_string_is_failure():
    """Any value outside the success/neutral vocabulary (typo, garbage) is a failure."""
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    assert derive_campaign_status({"x": "succes"}) == CampaignStatus.failed
    assert (
        derive_campaign_status({"x": "success", "linkedin": "weird_status"})
        == CampaignStatus.partially_published
    )


def test_derive_campaign_status_three_way_mix_is_partially_published():
    """Success + failure + skipped together -> partially_published (realistic multi-platform)."""
    from app.services.publishing import derive_campaign_status
    from app.db.repositories.models import CampaignStatus

    result = derive_campaign_status(
        {"x": "success", "linkedin": "boom", "facebook_page": "skipped"}
    )
    assert result == CampaignStatus.partially_published


# ---------------------------------------------------------------------------
# Story 27.9: X Poll publish branch in dispatch_publish
# ---------------------------------------------------------------------------

def _make_poll_leg():
    leg = MagicMock()
    leg.content = {
        "question": "Which matters most for your launch?",
        "options": ["Speed", "Polish", "Price"],
        "duration_minutes": 1440,
    }
    return leg


async def test_dispatch_publish_poll_routes_to_engine_and_succeeds():
    """A non-None (x, poll) leg routes through run_resumable_publish; result is success
    and no feed tweet is posted."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    x_conn = _make_connection("x", creds={"access_token": "tok", "handle": "acme"})
    poll_leg = _make_poll_leg()
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=poll_leg)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock()) as engine,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as feed_tweet,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results["x"] == "success"
    engine.assert_awaited_once()
    # Poll never falls into the feed tweet path.
    feed_tweet.assert_not_awaited()
    # Engine called with the poll format and the poll step plan.
    kwargs = engine.await_args.kwargs
    assert kwargs["post_format"].value == "poll"
    assert kwargs["step_calls"][0]["name"] == "x_poll"
    assert kwargs["step_calls"][0]["kwargs"]["options"] == ["Speed", "Polish", "Price"]
    assert kwargs["step_calls"][0]["kwargs"]["duration_minutes"] == 1440
    # The leg's question must be the posted poll text: this mapping is the only
    # thing connecting content["question"] to the published poll, and the engine
    # is mocked here so PollContent never re-validates it.
    assert kwargs["step_calls"][0]["kwargs"]["text"] == poll_leg.content["question"]
    assert kwargs["content"] == poll_leg.content


async def test_dispatch_publish_poll_rejection_sets_failed_and_returns_error():
    """When the engine re-raises a PlatformError (X rejects the poll), the branch sets
    the leg failed and returns a plain error string (no feed tweet posted)."""
    from app.services.publishing import dispatch_publish
    from app.core.exceptions import PlatformError

    campaign = _make_campaign()
    campaign.status = "approved"
    x_conn = _make_connection("x", creds={"access_token": "tok", "handle": "acme"})
    poll_leg = _make_poll_leg()
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=poll_leg)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock(side_effect=PlatformError("X", 400, "invalid poll options"))),
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as feed_tweet,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert "X returned 400" in results["x"]
    assert "invalid poll options" in results["x"]
    feed_tweet.assert_not_awaited()
    fail.assert_awaited_once()
    fail_kwargs = fail.await_args.kwargs
    assert fail_kwargs["platform"] == "x"
    assert fail_kwargs["post_format"] == "poll"
    # The recorded reason carries no token or credential.
    assert "tok" not in fail_kwargs["reason"]


async def test_dispatch_publish_poll_invalid_content_rejected_before_engine():
    """A poll leg that violates a Phase 1 business rule (here, one option) is
    rejected by the publisher guard before the resumable engine runs, so no tweet
    is attempted and the leg is marked failed with the plain validation reason."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    x_conn = _make_connection("x", creds={"access_token": "tok", "handle": "acme"})
    poll_leg = _make_poll_leg()
    poll_leg.content = {
        "question": "Only one option?",
        "options": ["Just one"],
        "duration_minutes": 1440,
    }
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=poll_leg)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock()) as engine,
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert "A poll needs between 2 and 4 options." in results["x"]
    engine.assert_not_awaited()
    fail.assert_awaited_once()
    assert fail.await_args.kwargs["post_format"] == "poll"


async def test_dispatch_publish_thread_invalid_content_rejected_before_engine():
    """A thread leg longer than the Phase 1 ceiling is rejected by the publisher
    guard before any tweet is posted."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    x_conn = _make_connection("x", creds={"access_token": "tok", "handle": "acme"})
    thread_leg = _make_thread_leg()
    thread_leg.content = {"posts": [{"text": "post"} for _ in range(26)]}
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", _thread_only_get_campaign_post(thread_leg)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock()) as engine,
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert "A thread can have at most 25 posts." in results["x"]
    engine.assert_not_awaited()
    fail.assert_awaited_once()
    assert fail.await_args.kwargs["post_format"] == "thread"


async def test_dispatch_publish_feed_unaffected_when_no_poll_leg():
    """A feed campaign with no poll leg runs the existing feed tweet path unchanged."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.image_url = None  # text-only feed path
    x_conn = _make_connection("x", creds={"access_token": "tok"})
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock()) as engine,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock(return_value="tweet_1")) as feed_tweet,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results["x"] == "success"
    engine.assert_not_awaited()
    feed_tweet.assert_awaited_once()


async def test_dispatch_publish_for_platform_poll_routes_to_engine():
    """The retry path also routes an active poll leg through the engine."""
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _make_campaign()
    x_conn = _make_connection("x", creds={"access_token": "tok", "handle": "acme"})
    poll_leg = _make_poll_leg()
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=x_conn)),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=poll_leg)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock()) as engine,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as feed_tweet,
    ):
        results = await dispatch_publish_for_platform(db, campaign.id, "x")

    assert results["x"] == "success"
    engine.assert_awaited_once()
    feed_tweet.assert_not_awaited()


# ---------------------------------------------------------------------------
# Story 27.10: X Thread publish branch in dispatch_publish
# ---------------------------------------------------------------------------

def _make_thread_leg():
    leg = MagicMock()
    leg.content = {
        "posts": [
            {"text": "First post in the thread"},
            {"text": "Second post replies to the first"},
            {"text": "Third and final post"},
        ]
    }
    return leg


def _thread_only_get_campaign_post(thread_leg):
    """Return None for the poll lookup and the thread_leg for the thread lookup,
    so the poll check falls through and thread detection routes it."""
    async def _getter(db, campaign_id, platform, post_format):
        if post_format == "thread":
            return thread_leg
        return None
    return _getter


async def test_dispatch_publish_thread_routes_to_engine_and_succeeds():
    """A non-None (x, thread) leg routes through run_resumable_publish; result is
    success, no feed tweet is posted, and the thread step plan chains each post."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    x_conn = _make_connection("x", creds={"access_token": "tok", "handle": "acme"})
    thread_leg = _make_thread_leg()
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_thread_only_get_campaign_post(thread_leg))),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock()) as engine,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as feed_tweet,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results["x"] == "success"
    engine.assert_awaited_once()
    # Thread never falls into the feed tweet path.
    feed_tweet.assert_not_awaited()
    kwargs = engine.await_args.kwargs
    assert kwargs["post_format"].value == "thread"
    # The ROOT tweet is the canonical ref.
    assert kwargs["primary_ref_index"] == 0
    # One step-call per post, named x_thread_i, each chaining from the prior.
    step_calls = kwargs["step_calls"]
    assert [sc["name"] for sc in step_calls] == ["x_thread_0", "x_thread_1", "x_thread_2"]
    assert all(sc["chain_from_prior"] is True for sc in step_calls)
    assert step_calls[0]["kwargs"]["text"] == "First post in the thread"
    assert step_calls[2]["kwargs"]["text"] == "Third and final post"
    assert kwargs["content"] == thread_leg.content


async def test_dispatch_publish_thread_failure_sets_failed_and_returns_error():
    """When the engine re-raises a PlatformError mid-thread, the branch sets the
    leg failed and returns a plain error string with no token (no feed tweet)."""
    from app.services.publishing import dispatch_publish
    from app.core.exceptions import PlatformError

    campaign = _make_campaign()
    campaign.status = "approved"
    x_conn = _make_connection("x", creds={"access_token": "tok", "handle": "acme"})
    thread_leg = _make_thread_leg()
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_thread_only_get_campaign_post(thread_leg))),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock(side_effect=PlatformError("X", 400, "tweet too long"))),
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as feed_tweet,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert "X returned 400" in results["x"]
    assert "tweet too long" in results["x"]
    feed_tweet.assert_not_awaited()
    fail.assert_awaited_once()
    fail_kwargs = fail.await_args.kwargs
    assert fail_kwargs["platform"] == "x"
    assert fail_kwargs["post_format"] == "thread"
    # The recorded reason carries no token or credential.
    assert "tok" not in fail_kwargs["reason"]


async def test_dispatch_publish_feed_unaffected_when_no_thread_or_poll_leg():
    """A feed campaign with neither a poll nor a thread leg runs the existing feed
    tweet path unchanged (thread detection does not disturb it)."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.image_url = None  # text-only feed path
    x_conn = _make_connection("x", creds={"access_token": "tok"})
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[x_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock()) as engine,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock(return_value="tweet_1")) as feed_tweet,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results["x"] == "success"
    engine.assert_not_awaited()
    feed_tweet.assert_awaited_once()


async def test_dispatch_publish_for_platform_thread_routes_to_engine():
    """The retry path also routes an active thread leg through the engine."""
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _make_campaign()
    x_conn = _make_connection("x", creds={"access_token": "tok", "handle": "acme"})
    thread_leg = _make_thread_leg()
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=x_conn)),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_thread_only_get_campaign_post(thread_leg))),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock()) as engine,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as feed_tweet,
    ):
        results = await dispatch_publish_for_platform(db, campaign.id, "x")

    assert results["x"] == "success"
    engine.assert_awaited_once()
    assert engine.await_args.kwargs["post_format"].value == "thread"
    feed_tweet.assert_not_awaited()
