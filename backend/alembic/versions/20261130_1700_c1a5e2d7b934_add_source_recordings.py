"""add source_recordings

Revision ID: c1a5e2d7b934
Revises: d3b8f61a2c47
Create Date: 2026-11-30 17:00:00.000000

Story 31.2 (Video Clipping Studio): one row per long local recording opened
for a Client. Only metadata is stored (the video never leaves the browser);
extracted audio parts are tracked in ``audio_parts`` and live in the private
``recording-audio`` storage bucket. Rows go with their Client (ON DELETE
CASCADE) and ``(client_id, fingerprint)`` is unique so re-selecting the same
file reopens the same recording.

Built on the ``feat/clip-studio`` branch while ``main`` adds its own
migrations after ``d3b8f61a2c47``; re-chain ``down_revision`` at merge time.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c1a5e2d7b934"
down_revision: Union[str, Sequence[str], None] = "d3b8f61a2c47"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "source_recordings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("frame_rate", sa.Float(), nullable=True),
        sa.Column("container", sa.Text(), nullable=False),
        sa.Column("video_codec", sa.Text(), nullable=True),
        sa.Column("audio_codec", sa.Text(), nullable=True),
        sa.Column("has_audio", sa.Boolean(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="created", nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("audio_format", sa.Text(), nullable=True),
        sa.Column("audio_sample_rate", sa.Integer(), nullable=True),
        sa.Column("audio_part_count", sa.Integer(), nullable=True),
        sa.Column(
            "audio_parts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("audio_ready_at", sa.DateTime(), nullable=True),
        sa.Column("audio_deleted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", "fingerprint", name="uq_source_recordings_client_fingerprint"),
    )
    op.create_index(
        op.f("ix_source_recordings_client_id"), "source_recordings", ["client_id"], unique=False
    )
    op.create_index(
        op.f("ix_source_recordings_user_id"), "source_recordings", ["user_id"], unique=False
    )
    op.create_index(
        "ix_source_recordings_status_updated",
        "source_recordings",
        ["status", "updated_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_source_recordings_status_updated", table_name="source_recordings")
    op.drop_index(op.f("ix_source_recordings_user_id"), table_name="source_recordings")
    op.drop_index(op.f("ix_source_recordings_client_id"), table_name="source_recordings")
    op.drop_table("source_recordings")
