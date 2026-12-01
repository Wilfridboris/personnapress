"""add source_transcripts, source_transcript_parts, transcription_usage

Revision ID: f29b5397b2b6
Revises: c1a5e2d7b934
Create Date: 2026-11-30 19:00:00.000000

Story 31.3 (Video Clipping Studio): the word-level transcript of a source
recording (columnar JSON words and segments, one row per recording), the
per-part results a transcription job writes as each part finishes (so a
retry never re-sends a finished part; removed after the merge), and
transcribed seconds per user, Client and month (the usage hook Story 31.11
enforces). Recording statuses are plain text, so the new
``transcribing``/``transcribed``/``transcription_failed`` values need no DDL.

Built on the ``feat/clip-studio`` branch; re-chain ``down_revision`` at merge.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f29b5397b2b6"
down_revision: Union[str, Sequence[str], None] = "c1a5e2d7b934"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "source_transcripts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recording_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("word_count", sa.Integer(), nullable=False),
        sa.Column("words", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("segments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["recording_id"], ["source_recordings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("recording_id"),
    )
    op.create_index(op.f("ix_source_transcripts_client_id"), "source_transcripts", ["client_id"], unique=False)

    op.create_table(
        "source_transcript_parts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recording_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("part_index", sa.Integer(), nullable=False),
        sa.Column("part_key", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("words", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("segments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["recording_id"], ["source_recordings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("recording_id", "part_index", name="uq_source_transcript_parts_recording_part"),
    )
    op.create_index(
        op.f("ix_source_transcript_parts_recording_id"), "source_transcript_parts", ["recording_id"], unique=False
    )

    op.create_table(
        "transcription_usage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("seconds", sa.Float(), server_default="0", nullable=False),
        sa.Column("recordings", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "client_id", "month", name="uq_transcription_usage_user_client_month"),
    )
    op.create_index(op.f("ix_transcription_usage_user_id"), "transcription_usage", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_transcription_usage_user_id"), table_name="transcription_usage")
    op.drop_table("transcription_usage")
    op.drop_index(op.f("ix_source_transcript_parts_recording_id"), table_name="source_transcript_parts")
    op.drop_table("source_transcript_parts")
    op.drop_index(op.f("ix_source_transcripts_client_id"), table_name="source_transcripts")
    op.drop_table("source_transcripts")
