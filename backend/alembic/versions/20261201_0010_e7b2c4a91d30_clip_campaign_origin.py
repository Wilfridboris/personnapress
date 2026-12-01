"""campaign origin and clip video foreign key

Revision ID: e7b2c4a91d30
Revises: d48f16ca405d
Create Date: 2026-12-01 00:10:00.000000

Story 31.10 (Clip to Campaign): ``campaigns.origin`` (JSONB, null for every
existing Campaign) records where a Campaign came from, today only
``{"type": "clip", "clip_id", "recording_id", "title", "copy_job_id"}`` so the
Campaign UI can say "Made from a clip". ``clips.video_media_item_id`` gains
its foreign key to ``media_items`` (``ON DELETE SET NULL``) now that the Epic
29 Video Asset table is on this branch.

Built on the ``feat/clip-studio`` branch; re-chain ``down_revision`` at merge.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "e7b2c4a91d30"
down_revision: Union[str, Sequence[str], None] = "d48f16ca405d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("campaigns", sa.Column("origin", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    # A clip may point at a Video Asset that no longer exists (31.9 kept the
    # column without a key); clear those before the key is added.
    op.execute(
        "UPDATE clips SET video_media_item_id = NULL WHERE video_media_item_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM media_items m WHERE m.id = clips.video_media_item_id)"
    )
    op.create_foreign_key(
        "clips_video_media_item_id_fkey",
        "clips",
        "media_items",
        ["video_media_item_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("clips_video_media_item_id_fkey", "clips", type_="foreignkey")
    op.drop_column("campaigns", "origin")
