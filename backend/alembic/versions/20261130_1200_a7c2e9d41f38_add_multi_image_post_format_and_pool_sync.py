"""add_multi_image_post_format_and_pool_sync

Revision ID: a7c2e9d41f38
Revises: cbaea88e6e0c
Create Date: 2026-11-30 12:00:00.000000

Story 28.2.

1. Adds ``multi_image`` to ``post_format_enum``: the canonical key for X and
   LinkedIn multi-image posts. ``carousel`` stays the Instagram swipeable
   carousel and LinkedIn "carousel" stays ``(linkedin, document)`` per AD-14.
2. Pool sync backfill: images generated, regenerated, or attached since the
   Epic 27 backfills set ``campaigns.image_url`` without adding it to the
   Campaign media pool. This adds one ``media_items`` row for every campaign
   whose CURRENT ``image_url`` is not yet in its pool, appended after the
   existing pool items (``max(position) + 1``). Idempotent via the
   ``NOT EXISTS`` guard on the URL, so re-running it is a no-op.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7c2e9d41f38'
down_revision: Union[str, Sequence[str], None] = 'cbaea88e6e0c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _backfill(bind) -> None:
    """Insert one media_item per campaign whose current image_url is not pooled.

    Factored out so a unit test can drive the DML against a recording bind,
    mirroring tests/test_backfill_orphan_media_f10.py.
    """
    import uuid as _uuid
    import logging as _logging
    from datetime import datetime as _datetime, timezone as _timezone

    _log = _logging.getLogger("alembic.runtime.migration")
    # Naive UTC to match the app's utcnow() default on these columns.
    _now = _datetime.now(_timezone.utc).replace(tzinfo=None)

    missing = bind.execute(sa.text(
        "SELECT c.id AS id, c.client_id AS client_id, "
        "c.image_url AS image_url, c.image_alt AS image_alt, "
        "(SELECT COALESCE(MAX(m2.position) + 1, 0) FROM media_items m2 "
        " WHERE m2.campaign_id = c.id) AS next_position "
        "FROM campaigns c "
        "WHERE c.image_url IS NOT NULL AND btrim(c.image_url) <> '' "
        "AND NOT EXISTS (SELECT 1 FROM media_items m "
        "WHERE m.campaign_id = c.id AND m.url = c.image_url)"
    )).fetchall()

    mi_insert = sa.text(
        "INSERT INTO media_items "
        "(id, campaign_id, client_id, url, alt, media_type, position, meta, created_at) "
        "VALUES (:id, :campaign_id, :client_id, :url, :alt, 'image', :position, "
        " CAST('{}' AS jsonb), :created_at)"
    )

    count = 0
    for c in missing:
        bind.execute(mi_insert, {
            "id": _uuid.uuid4(),
            "campaign_id": c.id,
            "client_id": c.client_id,
            "url": c.image_url,
            "alt": c.image_alt,
            "position": int(c.next_position or 0),
            "created_at": _now,
        })
        count += 1

    _log.info("Story 28.2 pool sync backfill complete: media_items added=%d", count)


def upgrade() -> None:
    """Upgrade schema."""
    with op.get_context().autocommit_block():
        op.execute(sa.text("ALTER TYPE post_format_enum ADD VALUE IF NOT EXISTS 'multi_image'"))
    _backfill(op.get_bind())


def downgrade() -> None:
    """Downgrade schema.

    PostgreSQL does not support removing enum values, and the backfilled pool
    rows are indistinguishable from legitimately created ones, so this is an
    intentional no-op.
    """
    pass
