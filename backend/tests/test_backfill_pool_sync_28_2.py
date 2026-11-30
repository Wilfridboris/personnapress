"""Tests for the Story 28.2 migration's pool sync backfill.

Drives ``_backfill(bind)`` with a fake bind that records every INSERT, mirroring
tests/test_backfill_orphan_media_f10.py.
"""
import importlib.util
import uuid
from types import SimpleNamespace


_MIG_PATH = (
    "alembic/versions/"
    "20261130_1200_a7c2e9d41f38_add_multi_image_post_format_and_pool_sync.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("mig_28_2", _MIG_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeBind:
    def __init__(self, missing_rows):
        self._missing_rows = missing_rows
        self.selects = []
        self.inserts = []

    def execute(self, stmt, params=None):
        text = str(stmt).lower()
        if text.startswith("insert into media_items"):
            self.inserts.append(params)
            return _FakeResult([])
        if "from campaigns c" in text:
            self.selects.append(text)
            return _FakeResult(self._missing_rows)
        return _FakeResult([])


def _row(**kw):
    base = dict(
        id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        image_url="https://cdn.example.com/new.png",
        image_alt="alt",
        next_position=0,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_revision_chain():
    mod = _load_migration()
    assert mod.revision == "a7c2e9d41f38"
    assert mod.down_revision == "cbaea88e6e0c"


def test_backfill_appends_current_image_after_existing_pool():
    mod = _load_migration()
    a = _row(next_position=3)
    b = _row(next_position=0, image_alt=None)
    bind = _FakeBind([a, b])

    mod._backfill(bind)

    by_campaign = {r["campaign_id"]: r for r in bind.inserts}
    assert by_campaign[a.id]["url"] == a.image_url
    assert by_campaign[a.id]["position"] == 3
    assert by_campaign[b.id]["position"] == 0
    assert by_campaign[b.id]["alt"] is None


def test_backfill_guard_matches_on_url_not_any_item():
    """The guard is per URL, so a campaign whose pool holds an older image but
    not its current image_url still gets the current one."""
    mod = _load_migration()
    bind = _FakeBind([])
    mod._backfill(bind)
    assert bind.inserts == []
    assert "m.url = c.image_url" in bind.selects[0]


def test_upgrade_adds_enum_value_in_autocommit_block():
    src = open(_MIG_PATH, encoding="utf-8").read()
    assert "autocommit_block" in src
    assert "ADD VALUE IF NOT EXISTS 'multi_image'" in src
