"""add agent tokens

Revision ID: 0b0b486c79b7
Revises: c194ebfad44f
Create Date: 2026-12-24 14:18:07.665586

Story 35-2 (MCP server and access tokens). One new table for the access tokens
a user gives to AI agents. Only the SHA-256 of a token is stored. Additive
only: no existing table or row changes.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0b0b486c79b7'
down_revision: Union[str, Sequence[str], None] = 'c194ebfad44f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("token_prefix", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), server_default="draft", nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(op.f("ix_agent_tokens_user_id"), "agent_tokens", ["user_id"], unique=False)
    # Supabase grants its public API roles access to new tables. With row level
    # security on and no policy, that API can neither read nor add tokens; the
    # app connects as the table's owner, which this does not affect.
    op.execute("ALTER TABLE agent_tokens ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index(op.f("ix_agent_tokens_user_id"), table_name="agent_tokens")
    op.drop_table("agent_tokens")
