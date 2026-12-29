"""post metrics belong to campaign posts

Revision ID: ef20a40f0108
Revises: 0f06cecfe2e6
Create Date: 2026-12-28 15:39:42.951225

Story 36-5a. ``post_metrics.campaign_post_id`` points at ``campaign_posts``,
which every publisher writes, so every Post Format can have numbers.

Expand only: the old code still runs while this migrates (``deploy.sh``). It
goes on writing and reading ``published_post_id``, which is only nullable now.
What it writes between this and its restart, the new code joins at the start of
its next sweep (``post_metrics.adopt_old_readings``).

``repair`` makes or corrects the feed row of every social post that only
``published_posts`` knew, and prints the rows it changed. A reading of a post that
should have a feed row and has none stops the migration, with nothing changed.

It leaves a post alone when its Campaign is not done with it: one that waits,
goes out now or failed, or that has a row still to go out. A published feed row
would mark that work as done, and next to a waiting Reel the publisher would
post the feed post again in place of the Reel. Such a post has no numbers until
it is published again.

Publishing waits while this runs, so everything that reads all of ``post_metrics``
into the new columns is in the next migration, 34be9a2c8b80.

Going back deletes every reading that ``published_posts`` has no post for: those
of all posts that are not feed posts. ``downgrade`` prints how many. The readings
that stay lose their reach and watch time. The repaired feed rows are not changed
back.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ef20a40f0108'
down_revision: Union[str, Sequence[str], None] = '0f06cecfe2e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Takes the tables this changes all at once or not at all, and holds nothing
# while it waits, so it can never deadlock with a request of the old code. A new
# feed row checks its Campaign, which a request can hold (SELECT ... FOR UPDATE),
# so campaigns is locked too. A busy table for 30 seconds ends this migration with
# nothing of it changed: run it again. The locks last until its transaction ends.
_LOCK_TABLES = """
DO $$
BEGIN
    FOR attempt IN 1..150 LOOP
        BEGIN
            LOCK TABLE post_metrics IN ACCESS EXCLUSIVE MODE NOWAIT;
            LOCK TABLE campaigns, published_posts, campaign_posts IN EXCLUSIVE MODE NOWAIT;
            RETURN;
        EXCEPTION WHEN lock_not_available THEN
            PERFORM pg_sleep(0.2);
        END;
    END LOOP;
    RAISE EXCEPTION 'post_metrics, campaigns, published_posts or campaign_posts stayed in use for 30 seconds: run the migration again';
END $$
"""

# Every social post of ``published_posts`` (feed posts only), with the text the platform
# was sent: its own, or the one the publisher falls back to
# (``publishing._resolve_platform_content``). ``waits``: its Campaign is not done.
_SENT = r"""
    SELECT pp.*, c.image_url,
           jsonb_build_object('text', COALESCE(
               CASE WHEN t.own ~ '\S' THEN t.own END, CASE WHEN t.fallback ~ '\S' THEN t.fallback END, '')) AS content,
           c.status IN ('pending_approval', 'approved', 'failed') OR EXISTS (
               SELECT 1 FROM jobs j WHERE j.campaign_id = c.id AND j.job_type IN ('publish', 'scheduled_publish')
               AND j.status IN ('pending', 'scheduled', 'in_progress')) AS waits
    FROM published_posts pp
    JOIN campaigns c ON c.id = pp.campaign_id
    CROSS JOIN LATERAL (SELECT
        CASE pp.platform WHEN 'x' THEN c.x_post WHEN 'linkedin' THEN c.linkedin_post
            WHEN 'instagram' THEN c.instagram_caption WHEN 'facebook_page' THEN c.facebook_post
            WHEN 'threads' THEN c.threads_post END AS own,
        CASE pp.platform WHEN 'instagram' THEN c.linkedin_post WHEN 'facebook_page' THEN c.linkedin_post
            WHEN 'threads' THEN c.x_post END AS fallback
    ) t
    WHERE pp.platform IN ('x', 'linkedin', 'instagram', 'facebook_page', 'threads')
"""

# A feed row that missed its publish, or the newest one of two. A row that is not
# published is corrected only when nothing happened to it after that publish.
_CORRECT_FEED_ROWS = f"""
    UPDATE campaign_posts cp SET
        content = CASE WHEN cp.content = '{{}}' THEN sent.content ELSE cp.content END,
        meta = cp.meta - 'publish_failure',
        status = 'published', platform_post_id = sent.platform_post_id, permalink = sent.permalink,
        published_at = sent.published_at, updated_at = now() AT TIME ZONE 'UTC'
    FROM ({_SENT}) sent
    WHERE cp.campaign_id = sent.campaign_id AND cp.platform = sent.platform AND cp.post_format = 'feed'
      AND CASE WHEN cp.status = 'published' THEN
            cp.platform_post_id IS NULL OR cp.published_at IS NULL
            OR (cp.platform_post_id <> sent.platform_post_id AND cp.published_at < sent.published_at)
          ELSE
            NOT sent.waits
            AND NOT cp.meta ?| ARRAY['publish_claim', 'publish_attempt', 'publish_continuation',
                                     'publish_checkpoint', 'publish_progress', 'publish_timeout']
            AND (cp.status <> 'failed' OR sent.published_at >= COALESCE(
                CAST(cp.meta #>> '{{publish_failure,failed_at}}' AS timestamp), cp.updated_at))
            AND NOT EXISTS (
                SELECT 1 FROM campaign_posts other WHERE other.campaign_id = cp.campaign_id
                AND other.platform = cp.platform AND other.id <> cp.id AND other.status <> 'published')
          END
    RETURNING cp.id
"""

_MAKE_FEED_ROWS = f"""
    INSERT INTO campaign_posts
        (id, campaign_id, client_id, platform, post_format, content, meta, media_refs, status,
         platform_post_id, permalink, published_at, created_at, updated_at)
    SELECT gen_random_uuid(), sent.campaign_id, sent.client_id, sent.platform, 'feed', sent.content, '{{}}',
           COALESCE((SELECT jsonb_build_array(CAST(m.id AS text)) FROM media_items m
                     WHERE m.campaign_id = sent.campaign_id AND m.url = sent.image_url
                     ORDER BY m.position, m.created_at LIMIT 1), '[]'),
           'published', sent.platform_post_id, sent.permalink, sent.published_at,
           now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC'
    FROM ({_SENT}) sent
    WHERE NOT sent.waits AND NOT EXISTS (
        SELECT 1 FROM campaign_posts cp WHERE cp.campaign_id = sent.campaign_id AND cp.platform = sent.platform
        AND (cp.post_format = 'feed' OR cp.status <> 'published'))
    RETURNING id
"""

# Readings of the current post that still have no feed row, without a reason to leave them.
_LOST_READINGS = f"""
    SELECT pm.id
    FROM post_metrics pm
    JOIN published_posts pp ON pp.id = pm.published_post_id
    LEFT JOIN ({_SENT}) sent ON sent.id = pp.id
    WHERE pm.platform IN ('facebook_page', 'instagram', 'threads', 'linkedin')
      AND pm.captured_at >= pp.published_at AT TIME ZONE 'UTC'
      AND sent.waits IS NOT TRUE AND NOT EXISTS (
          SELECT 1 FROM campaign_posts cp WHERE cp.campaign_id = pp.campaign_id AND cp.platform = pp.platform
          AND (cp.post_format = 'feed' OR cp.status <> 'published'))
    ORDER BY pm.id
"""


def repair(bind) -> None:
    """Give every feed post that only ``published_posts`` knew its row, for the readings to point at."""
    for what, statement in (("corrected", _CORRECT_FEED_ROWS), ("made", _MAKE_FEED_ROWS)):
        ids = bind.execute(sa.text(statement)).scalars().all()
        if ids:
            print(f"Feed rows {what} in campaign_posts ({len(ids)}): {', '.join(str(i) for i in ids)}")
    lost = bind.execute(sa.text(_LOST_READINGS)).scalars().all()
    if lost:
        raise RuntimeError(
            f"{len(lost)} post_metrics rows have no feed row in campaign_posts, so nothing was changed. "
            f"The first ones: {', '.join(str(i) for i in lost[:10])}"
        )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.execute(_LOCK_TABLES)
    op.add_column("post_metrics", sa.Column("campaign_post_id", sa.UUID(), nullable=True))
    op.add_column("post_metrics", sa.Column("reach", sa.BigInteger(), nullable=True))
    op.add_column("post_metrics", sa.Column("avg_watch_ms", sa.BigInteger(), nullable=True))
    op.alter_column("post_metrics", "published_post_id", existing_type=sa.UUID(), nullable=True)
    repair(op.get_bind())
    # A post that is deleted takes its readings with it: a change of format deletes stray rows.
    op.create_foreign_key(
        "post_metrics_campaign_post_id_fkey", "post_metrics", "campaign_posts", ["campaign_post_id"], ["id"],
        ondelete="CASCADE", postgresql_not_valid=True,
    )
    # The old code always writes published_post_id.
    op.create_check_constraint(
        "post_metrics_has_a_post", "post_metrics", "campaign_post_id IS NOT NULL OR published_post_id IS NOT NULL",
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.execute(_LOCK_TABLES)
    op.execute("""
        UPDATE post_metrics pm SET published_post_id = pp.id
        FROM campaign_posts cp
        JOIN published_posts pp ON pp.campaign_id = cp.campaign_id AND pp.platform = cp.platform
        WHERE pm.published_post_id IS NULL AND pm.campaign_post_id = cp.id AND cp.post_format = 'feed'
    """)
    deleted = op.get_bind().execute(sa.text("DELETE FROM post_metrics WHERE published_post_id IS NULL")).rowcount
    print(f"Readings deleted, because published_posts has no post for them: {deleted}")
    op.drop_constraint("post_metrics_has_a_post", "post_metrics", type_="check")
    op.drop_constraint("post_metrics_campaign_post_id_fkey", "post_metrics", type_="foreignkey")
    op.alter_column("post_metrics", "published_post_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("post_metrics", "avg_watch_ms")
    op.drop_column("post_metrics", "reach")
    op.drop_column("post_metrics", "campaign_post_id")
