import logging
import uuid
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import CampaignPost, PostMetric

logger = logging.getLogger(__name__)

# How long after its publish a post is read.
READING_WINDOW = timedelta(days=90)
# Meta gives the numbers of a Story only as long as it is up.
STORY_WINDOW = timedelta(hours=24)
# A little shorter: a post can wait for its turn in a sweep, and must still be up then.
STORY_READING_WINDOW = STORY_WINDOW - timedelta(minutes=10)

# The platform is not connected, or its stored connection cannot be read.
NOT_CONNECTED = "not_connected"
# Reasons that connecting the account again takes away. After that the post is read again.
FIXED_BY_RECONNECT = (
    "token_expired", "permission_missing", "scope_missing", "member_scope_missing", "consent_revoked", NOT_CONNECTED,
)


async def bulk_insert_snapshots(
    session: AsyncSession,
    snapshots: list["MetricSnapshotRow"],
) -> int:
    """Append-only INSERT of MetricSnapshot rows into post_metrics; return how many. Never UPDATEs.

    A post can be deleted while the platform answers. Its reading is left out,
    so the others are kept, and the posts that are there stay there until the
    caller commits (``FOR KEY SHARE``, the lock of the foreign key itself).
    """
    ids = {snap.campaign_post_id for snap in snapshots}
    there = set((await session.execute(
        select(CampaignPost.id).where(CampaignPost.id.in_(ids)).order_by(CampaignPost.id)
        .with_for_update(read=True, key_share=True)
    )).scalars().all())
    if ids - there:
        logger.info("post_metrics: %d post(s) deleted during the reading", len(ids - there))
    rows = [
        PostMetric(
            campaign_post_id=snap.campaign_post_id,
            client_id=snap.client_id,
            platform=snap.platform,
            captured_at=snap.captured_at,
            impressions=snap.impressions,
            engagements=snap.engagements,
            likes=snap.likes,
            comments=snap.comments,
            shares=snap.shares,
            reach=snap.reach,
            avg_watch_ms=snap.avg_watch_ms,
            raw=snap.raw,
            unavailable_reason=snap.unavailable_reason,
        )
        for snap in snapshots if snap.campaign_post_id in there
    ]
    session.add_all(rows)
    await session.flush()
    return len(rows)


# These statements are also in the migrations, for the readings from before them:
# 01ec99fa7a64 has the first, 34be9a2c8b80 the other two.
# The old release stored what people wrote under a Facebook post. Only the number is used.
_DROP_COMMENT_TEXTS = text("""
    UPDATE post_metrics
    SET raw = raw #- '{_object,comments,data}' #- '{_object,comments,paging}'
    WHERE campaign_post_id IS NULL AND platform = 'facebook_page'
      AND (raw #> '{_object,comments,data}' IS NOT NULL OR raw #> '{_object,comments,paging}' IS NOT NULL)
""")
# LinkedIn names the post in every answer about one post. An answer without a name
# is about the whole page (``linkedin_metrics`` follows the same rule).
_EMPTY_PAGE_TOTALS = text("""
    UPDATE post_metrics pm
    SET impressions = NULL, engagements = NULL, likes = NULL, comments = NULL, shares = NULL,
        unavailable_reason = 'org_total_only'
    WHERE pm.campaign_post_id IS NULL AND pm.unavailable_reason IS DISTINCT FROM 'org_total_only'
      AND pm.platform = 'linkedin' AND pm.raw #> '{elements,0,totalShareStatistics}' IS NOT NULL
      AND COALESCE(pm.raw #>> '{elements,0,ugcPost}', '') = '' AND COALESCE(pm.raw #>> '{elements,0,share}', '') = ''
""")
# ``published_at`` has no zone and is UTC.
_ADOPT = text("""
    UPDATE post_metrics pm SET campaign_post_id = cp.id
    FROM published_posts pp
    JOIN campaign_posts cp
      ON cp.campaign_id = pp.campaign_id AND cp.platform = pp.platform AND cp.post_format = 'feed'
    WHERE pm.campaign_post_id IS NULL AND pm.published_post_id = pp.id
      AND pm.captured_at >= cp.published_at AT TIME ZONE 'UTC'
""")
_LEFT = text("""
    SELECT COUNT(*) FROM post_metrics pm JOIN published_posts pp ON pp.id = pm.published_post_id
    WHERE pm.campaign_post_id IS NULL AND pm.captured_at >= pp.published_at AT TIME ZONE 'UTC'
""")


class Adopted(NamedTuple):
    joined: int
    left: int  # of the current publish, without a feed row to join


async def adopt_old_readings(session: AsyncSession) -> Adopted:
    """Join the readings that the release before 36-5a wrote after the migration.

    That release still ran for a moment (``deploy.sh``) and knew only
    ``published_post_id``. It also stored the totals of the whole LinkedIn page
    as one post's numbers: those are emptied here, as the migration did. So are
    the comments under Facebook posts, of which only the number stays. A
    reading from before the current publish is about an earlier post and is not
    joined. In the caller's transaction, no commit. Goes with ``published_post_id``.
    """
    await session.execute(_DROP_COMMENT_TEXTS)
    await session.execute(_EMPTY_PAGE_TOTALS)
    joined = (await session.execute(_ADOPT)).rowcount
    return Adopted(joined, (await session.execute(_LEFT)).scalar_one())


# Type alias used by bulk_insert_snapshots — resolved at runtime from meta_metrics module
class MetricSnapshotRow:
    """Protocol-compatible duck type — accepts MetricSnapshot dataclass from integrations."""
    campaign_post_id: uuid.UUID
    client_id: uuid.UUID
    platform: str
    captured_at: datetime
    impressions: Optional[int]
    engagements: Optional[int]
    likes: Optional[int]
    comments: Optional[int]
    shares: Optional[int]
    reach: Optional[int]
    avg_watch_ms: Optional[int]
    raw: dict
    unavailable_reason: Optional[str]
