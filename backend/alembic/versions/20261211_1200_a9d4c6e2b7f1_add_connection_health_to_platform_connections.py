"""add connection health fields to platform_connections

Revision ID: a9d4c6e2b7f1
Revises: f3c7a1d9e5b2
Create Date: 2026-12-11 12:00:00.000000

Story 34-33 (connection health). Approved by Boris 2026-12-11 as one add-only
migration. Adds four nullable columns to ``platform_connections`` so the
Connections list can show "Reconnect needed" and "Missing permission" without
decrypting every credential blob:

- ``token_expires_at`` (timestamptz): when the stored access token stops
  working, when the provider says so and it cannot renew itself.
- ``granted_scopes`` (JSONB list of strings): the permissions the provider
  granted at the last sign-in. NULL means unknown, never "missing".
- ``reconnect_reason`` (text): ``expired``, ``refresh_failed`` or
  ``signed_out`` when the connection needs a new sign-in.
- ``reconnect_marked_at`` (timestamptz): when that mark was set.

Additive only: no drops, no data rewrite. Every existing row reads NULL in all
four, which shows Connected, as today. Downgrade drops only these four columns.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "a9d4c6e2b7f1"
down_revision: Union[str, Sequence[str], None] = "f3c7a1d9e5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "platform_connections",
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "platform_connections",
        sa.Column("granted_scopes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "platform_connections",
        sa.Column("reconnect_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "platform_connections",
        sa.Column("reconnect_marked_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("platform_connections", "reconnect_marked_at")
    op.drop_column("platform_connections", "reconnect_reason")
    op.drop_column("platform_connections", "granted_scopes")
    op.drop_column("platform_connections", "token_expires_at")
