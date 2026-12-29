"""articles own schedule

Revision ID: 2aa62cd3cde3
Revises: 9ac297d38b03
Create Date: 2026-12-28 13:27:13.063019

Story 36-1a. ``articles.scheduled_at`` holds an article's own time, so
``campaigns.scheduled_at`` means the social schedule only.

The old code still runs while this migrates (``deploy.sh``): the new columns
are nullable or have a server default, and ``backfill`` moves every waiting
Blog schedule to its article, then removes the per-article triggers, so the
sweep (``app/workers/publish_articles.py``) is the only thing that publishes it.
What the old code writes between this and its restart, the new code takes over
when it starts (``take_over_from_old_release``). Start the new code also when a
later migration of the same release fails: from here on the old code publishes no
scheduled Blog, and those that came due go out at the first sweep.

Going back loses the times of articles that the old release cannot schedule:
those without a Campaign, those whose Campaign keeps a time for its social
posts, and those whose Campaign is not Approved or in review any more. They
stay hidden, and ``downgrade`` prints each of them. Schedule or publish them by
hand.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '2aa62cd3cde3'
down_revision: Union[str, Sequence[str], None] = '9ac297d38b03'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_WAITING_JOB = """
    EXISTS (SELECT 1 FROM jobs j WHERE j.campaign_id = c.id
            AND j.job_type = 'scheduled_publish' AND j.status = 'scheduled')
"""
_RUNNING_JOB = """
    EXISTS (SELECT 1 FROM jobs j WHERE j.campaign_id = c.id
            AND j.job_type IN ('publish', 'scheduled_publish') AND j.status IN ('pending', 'in_progress'))
"""
# Takes the tables this changes all at once or not at all, and holds nothing
# while it waits, so it can never deadlock with a request of the old code. A
# busy table for 30 seconds ends this migration with nothing of it changed: run it
# again. The locks and ``lock_timeout`` last until its transaction ends.
_LOCK_TABLES = """
DO $$
BEGIN
    FOR attempt IN 1..150 LOOP
        BEGIN
            LOCK TABLE articles IN ACCESS EXCLUSIVE MODE NOWAIT;
            LOCK TABLE campaigns, jobs, article_revisions IN EXCLUSIVE MODE NOWAIT;
            RETURN;
        EXCEPTION WHEN lock_not_available THEN
            PERFORM pg_sleep(0.2);
        END;
    END LOOP;
    RAISE EXCEPTION 'articles, campaigns or jobs stayed in use for 30 seconds: run the migration again';
END $$
"""
_TRIGGER = "EXISTS (SELECT 1 FROM headless_triggers t WHERE t.campaign_id = CAST(c.id AS text))"


def backfill(bind) -> None:
    """Move the waiting Blog schedules from the Campaigns to their articles."""
    bind.execute(sa.text("UPDATE articles SET origin = 'api' WHERE campaign_id IS NULL"))

    # The Blog triggers of the old code: headless_{campaign_id}. The scheduler
    # makes its table when it first starts, so a new database has none.
    bind.execute(sa.text("CREATE TEMP TABLE headless_triggers (campaign_id text, fires_at timestamp) ON COMMIT DROP"))
    has_scheduler_table = bind.execute(sa.text("SELECT to_regclass('apscheduler_jobs') IS NOT NULL")).scalar()
    if has_scheduler_table:
        bind.execute(sa.text(r"""
            INSERT INTO headless_triggers
            SELECT substr(id, 10), to_timestamp(next_run_time) AT TIME ZONE 'UTC'
            FROM apscheduler_jobs WHERE id LIKE 'headless\_%'
        """))

    # A Blog with a trigger waits for the Campaign's time, or for the trigger's
    # when the social posts are going out (the time is theirs) or went out
    # (which cleared it). An approved Campaign without a time was cancelled.
    bind.execute(sa.text(f"""
        UPDATE articles a SET scheduled_at = CASE
            WHEN {_RUNNING_JOB} THEN COALESCE(t.fires_at, c.scheduled_at)
            ELSE COALESCE(c.scheduled_at, t.fires_at) END
        FROM campaigns c JOIN headless_triggers t ON t.campaign_id = CAST(c.id AS text)
        WHERE a.campaign_id = c.id AND a.status = 'hidden' AND c.status <> 'rejected'
          AND (c.scheduled_at IS NOT NULL OR c.status NOT IN ('approved', 'pending_approval') OR {_RUNNING_JOB})
    """))
    # Without a trigger (a deploy lost it) the Campaign's time is the Blog's
    # when no social job waits for it.
    bind.execute(sa.text(f"""
        UPDATE articles a SET scheduled_at = c.scheduled_at
        FROM campaigns c
        WHERE a.campaign_id = c.id AND a.status = 'hidden' AND c.scheduled_at IS NOT NULL
          AND c.status IN ('approved', 'pending_approval')
          AND NOT ({_TRIGGER} OR {_WAITING_JOB} OR {_RUNNING_JOB})
    """))

    # When an article was public first is known only for one that still is. A
    # hidden one was, as far as its row shows, when it went out on a schedule
    # (that moved published_at), or when its Campaign is published and nothing
    # waits: a publish made it live, and somebody hid it. The rest never was.
    bind.execute(sa.text("UPDATE articles SET first_published_at = published_at WHERE status = 'published'"))
    bind.execute(sa.text("""
        UPDATE articles a SET first_published_at = a.published_at
        WHERE a.status = 'hidden' AND a.scheduled_at IS NULL AND a.campaign_id IS NOT NULL
          AND (a.published_at > a.created_at + interval '1 minute'
               OR EXISTS (SELECT 1 FROM campaigns c WHERE c.id = a.campaign_id
                          AND c.status IN ('published', 'partially_published')))
    """))

    # A waiting article takes the text and the image of its Campaign again,
    # unless it was edited in Blog, which its revisions show. They hold no
    # image, so an image that differs gets a revision of its own.
    bind.execute(sa.text("""
        INSERT INTO article_revisions (id, article_id, revision_number, title, html, excerpt, meta_description,
                                       tags, category, author, source, created_at)
        SELECT gen_random_uuid(), a.id, 2, a.title, a.html, a.excerpt, a.meta_description,
               a.tags, a.category, a.author, 'edit', now() AT TIME ZONE 'UTC'
        FROM articles a JOIN campaigns c ON c.id = a.campaign_id
        WHERE a.status = 'hidden'
          AND (a.featured_image_url IS DISTINCT FROM c.image_url OR a.featured_image_alt IS DISTINCT FROM c.image_alt)
          AND (SELECT array_agg(r.revision_number) FROM article_revisions r WHERE r.article_id = a.id) = ARRAY[1]
    """))

    # From here on the Campaign's time is the social one only.
    bind.execute(sa.text(f"""
        UPDATE campaigns c SET scheduled_at = NULL
        WHERE c.scheduled_at IS NOT NULL AND NOT {_WAITING_JOB}
    """))
    # Scheduling the Blog after the social posts had put its own time there.
    bind.execute(sa.text(f"""
        UPDATE campaigns c SET scheduled_at = j.scheduled_at
        FROM jobs j
        WHERE j.campaign_id = c.id AND j.job_type = 'scheduled_publish' AND j.status = 'scheduled'
          AND j.scheduled_at IS NOT NULL AND c.scheduled_at <> j.scheduled_at AND {_TRIGGER}
    """))
    if has_scheduler_table:
        bind.execute(sa.text(r"DELETE FROM apscheduler_jobs WHERE id LIKE 'headless\_%'"))
    bind.execute(sa.text("DROP TABLE headless_triggers"))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.execute(_LOCK_TABLES)
    op.add_column("articles", sa.Column("scheduled_at", sa.DateTime(), nullable=True))
    op.add_column("articles", sa.Column("unscheduled_reason", sa.Text(), nullable=True))
    op.add_column("articles", sa.Column("first_published_at", sa.DateTime(), nullable=True))
    op.add_column("articles", sa.Column("origin", sa.Text(), server_default="campaign", nullable=False))
    op.create_index(op.f("ix_articles_scheduled_at"), "articles", ["scheduled_at"], unique=False)
    backfill(op.get_bind())


def _times_lost_by_downgrade(bind) -> list:
    return bind.execute(sa.text("""
        SELECT a.id, a.slug, a.scheduled_at
        FROM articles a LEFT JOIN campaigns c ON c.id = a.campaign_id
        WHERE a.scheduled_at IS NOT NULL
          AND (c.id IS NULL OR c.scheduled_at IS NOT NULL OR c.status NOT IN ('approved', 'pending_approval'))
        ORDER BY a.scheduled_at, a.id
    """)).all()


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.execute(_LOCK_TABLES)
    for article_id, slug, scheduled_at in _times_lost_by_downgrade(op.get_bind()):
        print(f"No longer scheduled: article {article_id} ({slug}), was due {scheduled_at} UTC")
    # The old catch-up publishes a due Blog without a trigger, so the time is enough.
    op.execute("""
        UPDATE campaigns c SET scheduled_at = a.scheduled_at
        FROM articles a
        WHERE a.campaign_id = c.id AND a.status = 'hidden' AND a.scheduled_at IS NOT NULL
          AND c.scheduled_at IS NULL AND c.status IN ('approved', 'pending_approval')
    """)
    op.drop_index(op.f("ix_articles_scheduled_at"), table_name="articles")
    op.drop_column("articles", "origin")
    op.drop_column("articles", "first_published_at")
    op.drop_column("articles", "unscheduled_reason")
    op.drop_column("articles", "scheduled_at")
