"""add_partially_published_to_campaign_status

Revision ID: be4ddcd305bd
Revises: 9b124bc58957
Create Date: 2026-09-30 18:15:12.364867

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'be4ddcd305bd'
down_revision: Union[str, Sequence[str], None] = '9b124bc58957'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(sa.text("ALTER TYPE campaign_status_enum ADD VALUE IF NOT EXISTS 'partially_published'"))


def downgrade() -> None:
    pass  # PostgreSQL does not support removing enum values
