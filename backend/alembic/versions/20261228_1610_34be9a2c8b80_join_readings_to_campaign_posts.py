"""join readings to campaign posts

Revision ID: 34be9a2c8b80
Revises: ef20a40f0108
Create Date: 2026-12-28 16:10:13.718170

Story 36-5a, second part. Gives the readings of the old code their
``campaign_post_id``, and empties the LinkedIn readings that hold the totals of
the whole company page (their ``raw`` answer is kept). Only the metrics sweep and
the deletion of a Campaign or Client wait for this, never publishing.

Readings from before a post was published again are about the earlier post, so
they get no ``campaign_post_id``. Nor do those of a post that the migration
before this one left alone. The number of both is printed.

The new code does the same with what the old code writes until its restart
(``post_metrics.adopt_old_readings``). Going back only drops the index: the
migration before this one removes the column.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '34be9a2c8b80'
down_revision: Union[str, Sequence[str], None] = 'ef20a40f0108'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# ``published_at`` has no zone and is UTC.
_JOIN_READINGS = """
    UPDATE post_metrics pm SET campaign_post_id = cp.id
    FROM published_posts pp
    JOIN campaign_posts cp
      ON cp.campaign_id = pp.campaign_id AND cp.platform = pp.platform AND cp.post_format = 'feed'
    WHERE pm.campaign_post_id IS NULL AND pm.published_post_id = pp.id
      AND pm.captured_at >= cp.published_at AT TIME ZONE 'UTC'
"""

# LinkedIn names the post in every answer about one post. An answer without a
# name is about the whole page (``linkedin_metrics`` follows the same rule).
_EMPTY_PAGE_TOTALS = """
    UPDATE post_metrics pm
    SET impressions = NULL, engagements = NULL, likes = NULL, comments = NULL, shares = NULL,
        unavailable_reason = 'org_total_only'
    WHERE pm.platform = 'linkedin' AND pm.raw #> '{elements,0,totalShareStatistics}' IS NOT NULL
      AND COALESCE(pm.raw #>> '{elements,0,ugcPost}', '') = '' AND COALESCE(pm.raw #>> '{elements,0,share}', '') = ''
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    # First and alone: a request that deletes a Campaign starts with this table too.
    op.execute("LOCK TABLE post_metrics IN SHARE ROW EXCLUSIVE MODE")
    bind = op.get_bind()
    joined = bind.execute(sa.text(_JOIN_READINGS)).rowcount
    emptied = bind.execute(sa.text(_EMPTY_PAGE_TOTALS)).rowcount
    left = bind.execute(sa.text("SELECT COUNT(*) FROM post_metrics WHERE campaign_post_id IS NULL")).scalar()
    print(f"Readings joined to their post: {joined}")
    print(f"Readings of an earlier publish, or of a Campaign that is not done, left as they are: {left}")
    print(f"LinkedIn readings emptied, because they held the totals of the whole page: {emptied}")
    op.execute("ALTER TABLE post_metrics VALIDATE CONSTRAINT post_metrics_campaign_post_id_fkey")
    op.execute("ALTER TABLE post_metrics VALIDATE CONSTRAINT post_metrics_has_a_post")
    op.create_index(
        "ix_post_metrics_campaign_post_captured", "post_metrics", ["campaign_post_id", sa.text("captured_at DESC")]
    )


def downgrade() -> None:
    op.drop_index("ix_post_metrics_campaign_post_captured", table_name="post_metrics")
