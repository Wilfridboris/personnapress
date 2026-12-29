"""when a github installation was proven

Revision ID: 0f06cecfe2e6
Revises: 09055409acd5
Create Date: 2026-12-28 14:37:17.730870

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0f06cecfe2e6'
down_revision: Union[str, Sequence[str], None] = '09055409acd5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """NULL for everybody who connected before: they prove their number once, at the next connect."""
    op.add_column("users", sa.Column("github_installation_proven_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "github_installation_proven_at")
