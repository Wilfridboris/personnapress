"""add youtube upload days

Revision ID: afb45f8b7aab
Revises: 62dcd1ec8579
Create Date: 2026-12-30 18:12:41.451630

Story 32-5. One new table: how many upload sessions an account opened at YouTube on one day, as Google
allows a number for all accounts together. Additive only: no existing table or row changes.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'afb45f8b7aab'
down_revision: Union[str, Sequence[str], None] = '62dcd1ec8579'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "youtube_upload_days",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("sessions", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "day", name="uq_youtube_upload_days_user_day"),
    )
    op.create_index(op.f("ix_youtube_upload_days_day"), "youtube_upload_days", ["day"], unique=False)
    # Closed to the public Supabase API, like the other tables. The app connects as the owner.
    op.execute("ALTER TABLE youtube_upload_days ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("youtube_upload_days")
