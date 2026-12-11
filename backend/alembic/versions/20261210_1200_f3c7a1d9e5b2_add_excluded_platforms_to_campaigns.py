"""add excluded_platforms to campaigns

Revision ID: f3c7a1d9e5b2
Revises: b5d1e8f04a62
Create Date: 2026-12-10 12:00:00.000000

Story 34-20 (destination cards). Adds ``campaigns.excluded_platforms``: the
connected social platforms the user removed from a Campaign. JSONB list of
platform ids, not null, default ``[]``, so every existing Campaign keeps every
connected platform included, which is what publishing does today.

Additive only: no drops. Downgrade removes the one column.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "f3c7a1d9e5b2"
down_revision: Union[str, Sequence[str], None] = "b5d1e8f04a62"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "campaigns",
        sa.Column(
            "excluded_platforms",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("campaigns", "excluded_platforms")
