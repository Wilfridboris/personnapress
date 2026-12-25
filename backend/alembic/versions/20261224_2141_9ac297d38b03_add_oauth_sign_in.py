"""add oauth sign in

Revision ID: 9ac297d38b03
Revises: 0b0b486c79b7
Create Date: 2026-12-24 21:41:08.253040

Story 35-5 (sign-in for AI apps). Four new tables: the apps that registered,
the sign-ins they asked for, the connections people allowed and the tokens of
those connections. Codes and tokens are stored only as SHA-256 hashes. Additive
only: no existing table or row changes.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '9ac297d38b03'
down_revision: Union[str, Sequence[str], None] = '0b0b486c79b7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "oauth_apps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("redirect_uris", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("auth_method", sa.Text(), nullable=False),
        sa.Column("connected_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_oauth_apps_created_at"), "oauth_apps", ["created_at"], unique=False)
    op.create_table(
        "oauth_connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("app_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["app_id"], ["oauth_apps.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_oauth_connections_user_id"), "oauth_connections", ["user_id"], unique=False)
    op.create_index(op.f("ix_oauth_connections_app_id"), "oauth_connections", ["app_id"], unique=False)
    op.create_table(
        "oauth_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("app_id", sa.Uuid(), nullable=False),
        sa.Column("ticket_hash", sa.Text(), nullable=False),
        sa.Column("browser_hash", sa.Text(), nullable=True),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("redirect_uri_sent", sa.Boolean(), nullable=False),
        sa.Column("state", sa.Text(), nullable=True),
        sa.Column("code_challenge", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("code_hash", sa.Text(), nullable=True),
        sa.Column("code_used_at", sa.DateTime(), nullable=True),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["app_id"], ["oauth_apps.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["connection_id"], ["oauth_connections.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ticket_hash"),
        sa.UniqueConstraint("browser_hash"),
        sa.UniqueConstraint("code_hash"),
    )
    for column in ("app_id", "user_id", "connection_id", "created_at"):
        op.create_index(op.f(f"ix_oauth_requests_{column}"), "oauth_requests", [column], unique=False)
    op.create_table(
        "oauth_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("replaced_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["connection_id"], ["oauth_connections.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(op.f("ix_oauth_tokens_connection_id"), "oauth_tokens", ["connection_id"], unique=False)
    op.create_index(op.f("ix_oauth_tokens_created_at"), "oauth_tokens", ["created_at"], unique=False)
    # As for agent_tokens: closed to the public Supabase API. The app connects
    # as the tables' owner, which this does not affect.
    for table in ("oauth_apps", "oauth_connections", "oauth_requests", "oauth_tokens"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("oauth_tokens")
    op.drop_table("oauth_requests")
    op.drop_table("oauth_connections")
    op.drop_table("oauth_apps")
