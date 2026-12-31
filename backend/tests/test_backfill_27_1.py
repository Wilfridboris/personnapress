"""Tests for Story 27.1 migration backfill logic.

Drives the migration's ``_backfill(bind)`` with a fake SQLAlchemy bind that
records every INSERT, so the union/fallback/status/media-fan-out/HALT rules are
verified without a live database. Covers the I/O & Edge-Case Matrix rows:
multi-platform published, fallback + image, blog-only exclusion, unpublished
pending, and unknown-platform HALT.
"""
import importlib.util
import json
import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest

_MIG_PATH = (
    "alembic/versions/"
    "20260929_2229_9b124bc58957_add_campaign_posts_and_media_items_with_.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("mig_27_1", _MIG_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeBind:
    """Records executes. Answers the two SELECTs, captures the INSERTs."""

    def __init__(self, published_rows, campaign_rows):
        self._published_rows = published_rows
        self._campaign_rows = campaign_rows
        self.cp_inserts = []
        self.mi_inserts = []

    def execute(self, stmt, params=None):
        text = str(stmt).lower()
        if text.startswith("insert into campaign_posts"):
            self.cp_inserts.append(params)
            return _FakeResult([])
        if text.startswith("insert into media_items"):
            self.mi_inserts.append(params)
            return _FakeResult([])
        # The campaigns query selects "from campaigns c"; the published query
        # selects "from published_posts". Match campaigns first because its
        # subquery also references published_posts.
        if "from campaigns c" in text:
            return _FakeResult(self._campaign_rows)
        if "from published_posts" in text:
            return _FakeResult(self._published_rows)
        return _FakeResult([])


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


def _pub(campaign_id, platform, pid="pid", permalink="link", published_at=None):
    return SimpleNamespace(
        campaign_id=campaign_id,
        platform=platform,
        platform_post_id=pid,
        permalink=permalink,
        published_at=published_at or datetime(2026, 1, 1),
    )


def _camp(**kw):
    base = dict(
        id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        x_post=None,
        linkedin_post=None,
        instagram_caption=None,
        facebook_post=None,
        threads_post=None,
        image_url=None,
        image_alt=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _rows_for(inserts, campaign_id):
    return [r for r in inserts if r["campaign_id"] == campaign_id]


# ---------------------------------------------------------------------------
# Multi-platform published, no image
# ---------------------------------------------------------------------------

def test_backfill_multi_platform_published():
    m = _load_migration()
    # x_post + linkedin_post set, no image. x and linkedin are published.
    # Narrow rule: only platforms with their OWN column set (or a publish) get a
    # row, so ONLY x and linkedin are created -- no phantom instagram/facebook/
    # threads fallback rows.
    c = _camp(x_post="x text", linkedin_post="li text")
    bind = _FakeBind(
        published_rows=[_pub(c.id, "x", pid="x1"), _pub(c.id, "linkedin", pid="li1")],
        campaign_rows=[c],
    )
    m._backfill(bind)

    rows = {r["platform"]: r for r in _rows_for(bind.cp_inserts, c.id)}
    assert set(rows) == {"x", "linkedin"}
    # x and linkedin are published (both had publish history)
    for plat, pid in (("x", "x1"), ("linkedin", "li1")):
        r = rows[plat]
        assert r["post_format"] == "feed"
        assert r["status"] == "published"
        assert r["platform_post_id"] == pid
        assert json.loads(r["media_refs"]) == []
    assert json.loads(rows["x"]["content"]) == {"text": "x text"}
    assert json.loads(rows["linkedin"]["content"]) == {"text": "li text"}
    # No image -> no media_items
    assert bind.mi_inserts == []


# ---------------------------------------------------------------------------
# Fallback + image: instagram published, instagram_caption null, linkedin set
# ---------------------------------------------------------------------------

def test_backfill_fallback_and_image():
    m = _load_migration()
    c = _camp(
        linkedin_post="li fallback",
        image_url="https://cdn/x.png",
        image_alt="alt",
    )
    bind = _FakeBind(
        published_rows=[_pub(c.id, "instagram", pid="ig1")],
        campaign_rows=[c],
    )
    m._backfill(bind)

    # one media_item created for the image
    assert len(bind.mi_inserts) == 1
    mi = bind.mi_inserts[0]
    assert mi["url"] == "https://cdn/x.png"
    assert mi["alt"] == "alt"
    media_id = str(mi["id"])

    # instagram row: own column null but PUBLISHED, so it is created with
    # fallback content (linkedin_post) + media_refs, status published.
    # linkedin has its OWN column set, so it gets a pending row too. facebook is
    # NOT created (own null, not published) under the narrow rule.
    rows = {r["platform"]: r for r in _rows_for(bind.cp_inserts, c.id)}
    assert set(rows) == {"instagram", "linkedin"}
    ig = rows["instagram"]
    assert json.loads(ig["content"]) == {"text": "li fallback"}
    assert ig["status"] == "published"
    assert json.loads(ig["media_refs"]) == [media_id]
    # every backfilled row for this campaign carries the media_ref
    for r in _rows_for(bind.cp_inserts, c.id):
        assert json.loads(r["media_refs"]) == [media_id]


# ---------------------------------------------------------------------------
# Blog-only campaign: blog_html only, published to wordpress -> no campaign_posts
# ---------------------------------------------------------------------------

def test_backfill_blog_only_no_campaign_posts():
    m = _load_migration()
    c = _camp()  # no social columns
    bind = _FakeBind(
        published_rows=[_pub(c.id, "wordpress", pid="wp1")],
        campaign_rows=[c],  # union includes it because it has a published_posts row
    )
    m._backfill(bind)
    assert _rows_for(bind.cp_inserts, c.id) == []
    assert bind.mi_inserts == []


# ---------------------------------------------------------------------------
# Unpublished draft: x_post set, no published_posts row -> pending
# ---------------------------------------------------------------------------

def test_backfill_unpublished_draft_is_pending():
    m = _load_migration()
    # Only x_post set, no publish history. Narrow rule: a row is created only
    # for a platform whose OWN column is set (or that was published). threads'
    # own column is null and it was not published, so NO threads row -- only x.
    c = _camp(x_post="draft tweet")
    bind = _FakeBind(published_rows=[], campaign_rows=[c])
    m._backfill(bind)

    rows = {r["platform"]: r for r in _rows_for(bind.cp_inserts, c.id)}
    assert set(rows) == {"x"}
    r = rows["x"]
    assert r["status"] == "pending"
    assert r["platform_post_id"] is None
    assert r["permalink"] is None
    assert r["published_at"] is None
    assert json.loads(r["content"]) == {"text": "draft tweet"}


# ---------------------------------------------------------------------------
# Unknown platform in history -> HALT
# ---------------------------------------------------------------------------

def test_backfill_unknown_platform_halts():
    m = _load_migration()
    c = _camp(x_post="text")
    bind = _FakeBind(
        published_rows=[_pub(c.id, "myspace", pid="ms1")],
        campaign_rows=[c],
    )
    with pytest.raises(RuntimeError, match="unknown platform"):
        m._backfill(bind)


# ---------------------------------------------------------------------------
# Known blog/web platform in published_posts is skipped, not HALTed
# ---------------------------------------------------------------------------

def test_backfill_known_blog_platform_in_history_does_not_halt():
    m = _load_migration()
    c = _camp(x_post="text")
    bind = _FakeBind(
        published_rows=[_pub(c.id, "webflow", pid="wf1"), _pub(c.id, "x", pid="x1")],
        campaign_rows=[c],
    )
    m._backfill(bind)  # must not raise
    rows = {r["platform"]: r for r in _rows_for(bind.cp_inserts, c.id)}
    # webflow gets no row (blog/web, skipped); x gets a published row. threads is
    # NOT created (own null, not published) under the narrow rule.
    assert "webflow" not in rows
    assert set(rows) == {"x"}
    assert rows["x"]["status"] == "published"


# ---------------------------------------------------------------------------
# Column-to-platform map + fallback resolution helper
# ---------------------------------------------------------------------------

def test_column_to_platform_map_exact():
    m = _load_migration()
    assert m._COLUMN_TO_PLATFORM == {
        "x_post": "x",
        "linkedin_post": "linkedin",
        "instagram_caption": "instagram",
        "facebook_post": "facebook_page",
        "threads_post": "threads",
    }


def test_resolve_text_fallbacks():
    m = _load_migration()
    c = _camp(x_post="xt", linkedin_post="lt")
    assert m._resolve_text("x", c) == "xt"
    assert m._resolve_text("linkedin", c) == "lt"
    assert m._resolve_text("instagram", c) == "lt"      # falls back to linkedin
    assert m._resolve_text("facebook_page", c) == "lt"  # falls back to linkedin
    assert m._resolve_text("threads", c) == "xt"        # falls back to x
    # empty when nothing resolves
    empty = _camp()
    assert m._resolve_text("instagram", empty) == ""
    # whitespace-only own column is treated as absent -> falls back
    ws = _camp(instagram_caption="   ", linkedin_post="lt")
    assert m._resolve_text("instagram", ws) == "lt"


# ---------------------------------------------------------------------------
# Enum value sets + ordering (AC: "both enum types carry the specified values")
# ---------------------------------------------------------------------------

def test_postformat_and_status_enum_values_and_order():
    from app.db.repositories.models import PostFormat, CampaignPostStatus
    assert [e.value for e in PostFormat] == [
        "feed", "reel", "story", "carousel", "poll", "thread", "video", "document",
        # Appended by Story 28.2 (ALTER TYPE ... ADD VALUE appends at the end).
        "multi_image",
        # Appended by Story 32-5.
        "short",
    ]
    assert [e.value for e in CampaignPostStatus] == ["pending", "published", "failed"]
