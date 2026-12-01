"""add clips and clip_suggestion_usage

Revision ID: d48f16ca405d
Revises: f29b5397b2b6
Create Date: 2026-11-30 17:43:25.469311

Story 31.4 (Video Clipping Studio): one row per short clip of a source
recording (suggested by the LLM job or made by hand), with the edit
description later stories fill in (keep-segments 31.6, crop 31.7, captions
31.8, export state 31.9/31.13, Video Asset 31.9, Campaign 31.10), and the
monthly count of clip suggestion runs per user and Client (the cost guard
Story 31.11 limits by plan). Clip status and origin are plain text.

Built on the ``feat/clip-studio`` branch; re-chain ``down_revision`` at merge.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "d48f16ca405d"
down_revision: Union[str, Sequence[str], None] = "f29b5397b2b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "clips",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recording_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.Text(), server_default="suggested", nullable=False),
        sa.Column("origin", sa.Text(), server_default="suggested", nullable=False),
        sa.Column("start_seconds", sa.Float(), nullable=False),
        sa.Column("end_seconds", sa.Float(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("hook", sa.Text(), nullable=True),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("suggestion_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("keep_segments", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("pause_threshold", sa.Float(), nullable=True),
        sa.Column("crop", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("captions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("export_state", sa.Text(), nullable=True),
        sa.Column("export_stale", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("export", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("video_media_item_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("campaign_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["recording_id"], ["source_recordings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('suggested', 'accepted', 'discarded')", name="ck_clips_status"),
        sa.CheckConstraint("origin IN ('suggested', 'manual')", name="ck_clips_origin"),
        sa.CheckConstraint("start_seconds >= 0 AND end_seconds > start_seconds", name="ck_clips_range"),
        sa.CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)", name="ck_clips_score"),
    )
    op.create_index(op.f("ix_clips_recording_id"), "clips", ["recording_id"], unique=False)
    op.create_index(op.f("ix_clips_client_id"), "clips", ["client_id"], unique=False)
    op.create_index(op.f("ix_clips_user_id"), "clips", ["user_id"], unique=False)
    op.create_index("ix_clips_recording_score", "clips", ["recording_id", "score"], unique=False)

    op.create_table(
        "clip_suggestion_usage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("runs", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "client_id", "month", name="uq_clip_suggestion_usage_user_client_month"),
    )
    op.create_index(op.f("ix_clip_suggestion_usage_user_id"), "clip_suggestion_usage", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_clip_suggestion_usage_user_id"), table_name="clip_suggestion_usage")
    op.drop_table("clip_suggestion_usage")
    op.drop_index("ix_clips_recording_score", table_name="clips")
    op.drop_index(op.f("ix_clips_user_id"), table_name="clips")
    op.drop_index(op.f("ix_clips_client_id"), table_name="clips")
    op.drop_index(op.f("ix_clips_recording_id"), table_name="clips")
    op.drop_table("clips")
