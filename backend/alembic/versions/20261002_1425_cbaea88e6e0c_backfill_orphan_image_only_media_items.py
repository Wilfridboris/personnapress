"""backfill_orphan_image_only_media_items

Revision ID: cbaea88e6e0c
Revises: be4ddcd305bd
Create Date: 2026-10-02 14:25:19.683367

Corrective backfill (Epic 27 retro F10).

The Story 27.1 expand migration only created a ``media_items`` row for a
campaign when that campaign also had a non-null social column or a
``published_posts`` row (the UNION in its SELECT). A campaign whose only
asset was ``image_url`` (no social text, no publish history) was therefore
skipped, leaving its image out of the Campaign media pool. When the Epic 28
media manager arrives, that image is orphaned.

This migration adds exactly the missing rows: one ``media_items`` row per
campaign that has a non-null ``image_url`` and no ``media_items`` row yet.
It never creates ``campaign_posts`` rows (those campaigns have no authored
social content; a format selection creates the leg later) and it is
idempotent via the ``NOT EXISTS`` guard, so re-running it is a no-op.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'cbaea88e6e0c'
down_revision: Union[str, Sequence[str], None] = 'be4ddcd305bd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _backfill(bind) -> None:
    """Insert one media_item per image-only campaign still missing one.

    Factored out so a unit test can drive the DML against a recording bind,
    mirroring tests/test_backfill_27_1.py.
    """
    import uuid as _uuid
    import logging as _logging
    from datetime import datetime as _datetime

    _log = _logging.getLogger("alembic.runtime.migration")
    # Naive UTC to match the app's utcnow() default on these columns, exactly as
    # the Story 27.1 backfill did.
    _now = _datetime.utcnow()

    # Campaigns with an image but no media_items row yet. The NOT EXISTS guard
    # makes this idempotent and skips every campaign the 27.1 backfill already
    # covered (any campaign that had a social column or publish history already
    # got its image_url media_item there).
    orphans = bind.execute(sa.text(
        "SELECT c.id AS id, c.client_id AS client_id, "
        "c.image_url AS image_url, c.image_alt AS image_alt "
        "FROM campaigns c "
        "WHERE c.image_url IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM media_items m WHERE m.campaign_id = c.id)"
    )).fetchall()

    mi_insert = sa.text(
        "INSERT INTO media_items "
        "(id, campaign_id, client_id, url, alt, media_type, position, meta, created_at) "
        "VALUES (:id, :campaign_id, :client_id, :url, :alt, 'image', 0, "
        " CAST('{}' AS jsonb), :created_at)"
    )

    mi_count = 0
    for c in orphans:
        bind.execute(mi_insert, {
            "id": _uuid.uuid4(),
            "campaign_id": c.id,
            "client_id": c.client_id,
            "url": c.image_url,
            "alt": c.image_alt,
            "created_at": _now,
        })
        mi_count += 1

    _log.info("Epic 27 retro F10 backfill complete: media_items added=%d", mi_count)


def upgrade() -> None:
    """Upgrade schema."""
    _backfill(op.get_bind())


def downgrade() -> None:
    """Downgrade schema.

    Data-only corrective backfill: there is no schema change to reverse, and the
    rows added here are indistinguishable from legitimately-created pool items,
    so the downgrade is an intentional no-op. The media_items table itself is
    dropped by the Story 27.1 expand migration's downgrade.
    """
    pass
