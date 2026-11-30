"""restore_apscheduler_jobs_and_post_metrics_indexes

Revision ID: d3b8f61a2c47
Revises: a7c2e9d41f38
Create Date: 2026-11-30 13:00:00.000000

Repairs autogenerate drift shipped in 5c08a8909153 (add_voice_samples_to_clients),
which also dropped objects the models did not declare:

- ``apscheduler_jobs`` and ``ix_apscheduler_jobs_next_run_time``: owned by
  APScheduler's SQLAlchemyJobStore (apscheduler 3.11.0), which recreates them
  at startup, so they usually exist again already. Schema matches the job
  store's Table: id Unicode(191) PK, next_run_time Float(25) indexed (DOUBLE
  PRECISION on PostgreSQL), job_state LargeBinary NOT NULL (BYTEA).
- ``ix_post_metrics_client_id`` and ``ix_post_metrics_post_captured``: created in
  444913f949d4 and never restored. Definitions copied from that migration.

Every statement is IF NOT EXISTS, so this is safe whether or not 5c08a8909153
dropped anything on a given database. 5c08a8909153 itself is left untouched
because it is already applied. The model now declares the post_metrics indexes
and env.py filters unowned tables, so autogenerate stops proposing these drops.
"""
from typing import Sequence, Union

from alembic import op


revision: str = "d3b8f61a2c47"
down_revision: Union[str, Sequence[str], None] = "a7c2e9d41f38"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS apscheduler_jobs ("
        "id VARCHAR(191) NOT NULL, "
        "next_run_time DOUBLE PRECISION, "
        "job_state BYTEA NOT NULL, "
        "CONSTRAINT apscheduler_jobs_pkey PRIMARY KEY (id))"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_apscheduler_jobs_next_run_time "
        "ON apscheduler_jobs (next_run_time)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_metrics_client_id "
        "ON post_metrics (client_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_metrics_post_captured "
        "ON post_metrics (published_post_id ASC, captured_at DESC)"
    )


def downgrade() -> None:
    # Intentionally a no-op. upgrade() only ensures objects exist; it cannot tell
    # whether it created them or they were already there (APScheduler recreates
    # its table at startup, and databases where 5c08a8909153's drops failed or
    # were skipped still have the indexes). Dropping them here would delete the
    # live scheduler job store and indexes the running code and the model
    # metadata rely on, so downgrading past this revision leaves them in place.
    pass
