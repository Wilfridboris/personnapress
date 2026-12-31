"""add_short_to_post_format

Revision ID: 62dcd1ec8579
Revises: 3b1c9606adc7
Create Date: 2026-12-30 12:41:59.947743

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '62dcd1ec8579'
down_revision: Union[str, Sequence[str], None] = '3b1c9606adc7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # ALTER TYPE ... ADD VALUE cannot run inside a transaction block in PostgreSQL. It only adds a word to
    # the list: no row is read or written, so posts can go on being saved while it runs.
    with op.get_context().autocommit_block():
        op.execute(sa.text("ALTER TYPE post_format_enum ADD VALUE IF NOT EXISTS 'short'"))


def downgrade() -> None:
    """Downgrade schema."""
    raise NotImplementedError(
        "ALTER TYPE ADD VALUE cannot be reversed without dropping and recreating the enum type. "
        "Manual downgrade required: delete the Shorts before dropping and recreating post_format_enum."
    )
