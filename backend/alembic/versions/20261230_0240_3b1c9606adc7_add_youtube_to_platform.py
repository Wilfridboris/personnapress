"""add_youtube_to_platform

Revision ID: 3b1c9606adc7
Revises: 01ec99fa7a64
Create Date: 2026-12-30 02:40:24.921819

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3b1c9606adc7'
down_revision: Union[str, Sequence[str], None] = '01ec99fa7a64'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # ALTER TYPE ... ADD VALUE cannot run inside a transaction block in PostgreSQL.
    with op.get_context().autocommit_block():
        op.execute(sa.text("ALTER TYPE platform_enum ADD VALUE IF NOT EXISTS 'youtube'"))


def downgrade() -> None:
    """Downgrade schema."""
    raise NotImplementedError(
        "ALTER TYPE ADD VALUE cannot be reversed without dropping and recreating the enum type. "
        "Manual downgrade required: delete the youtube rows before dropping and recreating platform_enum."
    )
