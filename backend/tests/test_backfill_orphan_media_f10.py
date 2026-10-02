"""Tests for the Epic 27 retro F10 corrective backfill migration.

Drives the migration's ``_backfill(bind)`` with a fake SQLAlchemy bind that
records every INSERT, so the orphan-detection and idempotency rules are verified
without a live database, mirroring tests/test_backfill_27_1.py.
"""
import importlib.util
import uuid
from types import SimpleNamespace


_MIG_PATH = (
    "alembic/versions/"
    "20261002_1425_cbaea88e6e0c_backfill_orphan_image_only_media_items.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("mig_f10", _MIG_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeBind:
    """Answers the orphans SELECT, captures media_items INSERTs."""

    def __init__(self, orphan_rows):
        self._orphan_rows = orphan_rows
        self.mi_inserts = []

    def execute(self, stmt, params=None):
        text = str(stmt).lower()
        if text.startswith("insert into media_items"):
            self.mi_inserts.append(params)
            return _FakeResult([])
        if "from campaigns c" in text:
            return _FakeResult(self._orphan_rows)
        return _FakeResult([])


def _orphan(**kw):
    base = dict(
        id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        image_url="https://cdn.example.com/pic.png",
        image_alt="a picture",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_backfill_creates_one_media_item_per_orphan():
    mod = _load_migration()
    a, b = _orphan(), _orphan()
    bind = _FakeBind([a, b])

    mod._backfill(bind)

    assert len(bind.mi_inserts) == 2
    by_campaign = {r["campaign_id"]: r for r in bind.mi_inserts}
    assert by_campaign[a.id]["url"] == a.image_url
    assert by_campaign[a.id]["alt"] == a.image_alt
    assert by_campaign[b.id]["client_id"] == b.client_id


def test_backfill_no_orphans_is_noop():
    """When the guarded SELECT returns nothing (every image already has a media
    item), no INSERT is issued."""
    mod = _load_migration()
    bind = _FakeBind([])

    mod._backfill(bind)

    assert bind.mi_inserts == []


def test_backfill_carries_null_alt_through():
    mod = _load_migration()
    o = _orphan(image_alt=None)
    bind = _FakeBind([o])

    mod._backfill(bind)

    assert len(bind.mi_inserts) == 1
    assert bind.mi_inserts[0]["alt"] is None
