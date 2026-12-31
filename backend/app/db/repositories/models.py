import uuid
from datetime import date, datetime, timezone
from enum import Enum
from typing import Optional

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, Enum as SAEnum, Float, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy import false as sa_false
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


class RoadmapStatus(str, Enum):
    pending = "pending"
    generating = "generating"
    ready = "ready"
    approved = "approved"
    failed = "failed"


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Platform(str, Enum):
    wordpress = "wordpress"
    wordpress_com = "wordpress-com"
    webflow = "webflow"
    x = "x"
    linkedin = "linkedin"
    github_pages = "github_pages"
    instagram = "instagram"
    facebook_page = "facebook_page"
    threads = "threads"
    youtube = "youtube"
    meta_pending = "meta_pending"


class CampaignStatus(str, Enum):
    pending_approval = "pending_approval"
    approved = "approved"
    published = "published"
    rejected = "rejected"
    failed = "failed"
    partially_published = "partially_published"


class ArticleStatus(str, Enum):
    published = "published"
    hidden = "hidden"


class ArticleOrigin(str, Enum):
    """Where an article came from: a Campaign, the Blog of the app, or the public write API."""

    campaign = "campaign"
    app = "app"
    api = "api"


class UnscheduledReason(str, Enum):
    """Why an article lost its scheduled time. None after a Campaign was unscheduled with its social posts."""

    #: Somebody unscheduled or hid the article itself, or unscheduled a Campaign of which only the Blog was
    #: waiting. It stays hidden when the social posts go out, until somebody publishes or schedules the Blog.
    by_hand = "by_hand"
    #: The Campaign was approved again only after the time had passed. It stays hidden like ``by_hand``.
    time_passed = "time_passed"
    campaign_rejected = "campaign_rejected"
    #: The blog was taken out of the Campaign, or the Campaign was deleted.
    blog_removed = "blog_removed"
    #: Its time came, and there was nothing in it.
    empty = "empty"


class PostFormat(str, Enum):
    feed = "feed"
    reel = "reel"
    story = "story"
    carousel = "carousel"
    poll = "poll"
    thread = "thread"
    video = "video"
    document = "document"
    # X and LinkedIn multi-image posts (Story 28.2). Distinct from ``carousel``
    # (the Instagram swipeable carousel) so every dispatch key stays unambiguous;
    # LinkedIn "carousel" is ``(linkedin, document)`` per AD-14.
    multi_image = "multi_image"
    # A YouTube Short: one video with a title and a description (Story 32-5).
    short = "short"


class CampaignPostStatus(str, Enum):
    pending = "pending"
    published = "published"
    failed = "failed"


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    email: str = Field(unique=True, index=True)
    hashed_password: Optional[str] = None
    google_sub: Optional[str] = None
    stripe_customer_id: Optional[str] = None
    github_installation_id: Optional[str] = Field(default=None, nullable=True)
    # When GitHub last confirmed that this person can write to repositories of the
    # installation above (story 36-3). NULL: never confirmed.
    github_installation_proven_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    verified: bool = Field(default=False)
    onboarding_completed: bool = Field(default=False)
    onboarding_step: Optional[int] = Field(
        default=None, sa_column=Column(Integer, nullable=True)
    )
    created_at: datetime = Field(default_factory=utcnow)


class Subscription(SQLModel, table=True):
    __tablename__ = "subscriptions"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    stripe_sub_id: Optional[str] = None
    plan_tier: str
    status: str
    campaigns_used: int = Field(default=0)
    clients_count: int = Field(default=0)
    image_gen_used: int = Field(default=0)
    billing_cycle_start: datetime
    billing_cycle_end: datetime
    roadmaps_used: int = Field(default=0)
    deletion_scheduled_at: Optional[datetime] = Field(default=None, nullable=True)
    reengagement_email_sent_at: Optional[datetime] = Field(default=None, nullable=True)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Client(SQLModel, table=True):
    __tablename__ = "clients"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    name: str
    website_url: Optional[str] = None
    brand_voice_profile: Optional[dict] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    voice_samples: Optional[list] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    roadmap_config: Optional[dict] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class PlatformConnection(SQLModel, table=True):
    __tablename__ = "platform_connections"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    client_id: uuid.UUID = Field(foreign_key="clients.id", index=True)
    platform: str = Field(
        sa_column=Column(
            SAEnum(
                Platform,
                name="platform_enum",
                create_constraint=True,
                # Python 3.11+ changed str(StrEnum.member) to return the member name.
                # Explicitly use .value so PostgreSQL always gets "wordpress-com" not "wordpress_com".
                values_callable=lambda obj: [e.value for e in obj],
            ),
            nullable=False,
        )
    )
    encrypted_credentials: str
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    # Connection health (Story 34-33, migration a9d4c6e2b7f1). All nullable:
    # NULL scopes mean unknown (never "missing"), NULL expiry means renewable
    # or no known lifetime, NULL reason means no reconnect needed.
    token_expires_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    granted_scopes: Optional[list] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    reconnect_reason: Optional[str] = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    reconnect_marked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class Roadmap(SQLModel, table=True):
    __tablename__ = "roadmaps"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    client_id: uuid.UUID = Field(foreign_key="clients.id")
    brain_dump: str = Field(sa_column=Column(Text, nullable=False))
    status: RoadmapStatus = Field(
        default=RoadmapStatus.pending,
        sa_column=Column(
            SAEnum(RoadmapStatus, name="roadmap_status_enum", create_constraint=True),
            nullable=False,
            default=RoadmapStatus.pending,
        ),
    )
    week_start_date: Optional[date] = Field(
        default=None, sa_column=Column(Date, nullable=True)
    )
    generate_images: bool = Field(default=True)
    skip_blog: bool = Field(default=False)
    error_message: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Campaign(SQLModel, table=True):
    __tablename__ = "campaigns"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    client_id: uuid.UUID = Field(foreign_key="clients.id", index=True)
    brain_dump: str
    blog_html: Optional[str] = None
    x_post: Optional[str] = None
    linkedin_post: Optional[str] = None
    instagram_caption: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    facebook_post: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    threads_post: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    image_url: Optional[str] = None
    image_alt: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    excerpt: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    meta_description: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    status: str = Field(
        default=CampaignStatus.pending_approval,
        sa_column=Column(
            SAEnum(CampaignStatus, name="campaign_status_enum", create_constraint=True),
            nullable=False,
            default=CampaignStatus.pending_approval,
        ),
    )
    voice_score: Optional[dict] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    rejection_reason: Optional[str] = None
    # When the social posts go out. The Blog's time is ``Article.scheduled_at``.
    scheduled_at: Optional[datetime] = None
    image_regen_count: int = Field(default=0)
    target_keyword: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    target_audience: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    secondary_keywords: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    campaign_type: str = Field(
        default="blog_full",
        sa_column=Column(Text, nullable=False, server_default="blog_full"),
    )
    skip_image: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=sa_false()),
    )
    target_word_count: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    article_template: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    generation_mode: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    angle: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    github_pr_url: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True, index=True))
    roadmap_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("roadmaps.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    # Where the Campaign came from (Story 31.10): null for a normal Campaign,
    # ``{"type": "clip", "clip_id", "recording_id", "title", "copy_job_id"}``
    # for one made from an exported clip, ``{"type": "media", "platforms",
    # "item_count", "copy_job_id"}`` for one made with Post my media (batch 10).
    origin: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    # Connected social platforms the user removed from this Campaign (Story
    # 34-20). Empty means every connected platform is included, which is what
    # publishing did before the column existed. Every publish path skips these.
    excluded_platforms: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Job(SQLModel, table=True):
    __tablename__ = "jobs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    campaign_id: Optional[uuid.UUID] = Field(default=None, foreign_key="campaigns.id", index=True)
    client_id: Optional[uuid.UUID] = Field(default=None, foreign_key="clients.id", index=True)
    user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    job_type: str
    status: str
    scheduled_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    attempt_count: int = Field(default=0)
    error_details: Optional[str] = None
    result: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    created_at: datetime = Field(default_factory=utcnow)


class GenerationLog(SQLModel, table=True):
    __tablename__ = "generation_logs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    campaign_id: uuid.UUID = Field(foreign_key="campaigns.id", index=True)
    gemini_tokens: Optional[int] = None
    replicate_count: Optional[int] = None
    created_at: datetime = Field(default_factory=utcnow)


class Article(SQLModel, table=True):
    __tablename__ = "articles"
    __table_args__ = (UniqueConstraint("client_id", "slug"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    client_id: uuid.UUID = Field(foreign_key="clients.id", index=True)
    campaign_id: Optional[uuid.UUID] = Field(default=None, foreign_key="campaigns.id", index=True, nullable=True)
    slug: str = Field(sa_column=Column(Text, nullable=False))
    title: str = Field(sa_column=Column(Text, nullable=False))
    html: str = Field(sa_column=Column(Text, nullable=False))
    excerpt: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    meta_description: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    featured_image_url: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    featured_image_alt: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    author: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    tags: Optional[list] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    category: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    status: ArticleStatus = Field(
        default=ArticleStatus.published,
        sa_column=Column(
            SAEnum(
                ArticleStatus,
                name="article_status_enum",
                create_constraint=True,
                values_callable=lambda obj: [e.value for e in obj],
            ),
            nullable=False,
            default=ArticleStatus.published,
        ),
    )
    reading_time_minutes: int = Field(default=1)
    # Never null: until the article is published it holds when it was made.
    published_at: datetime = Field(default_factory=utcnow)
    # The article's own time (Story 36-1a), set only while it is hidden and
    # waiting. ``publish_articles.publish_due_articles`` publishes what is due.
    scheduled_at: Optional[datetime] = Field(default=None, nullable=True, index=True)
    # An ``UnscheduledReason`` value while it has no time any more, for the screens.
    unscheduled_reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    # Null until it is published for the first time.
    first_published_at: Optional[datetime] = Field(default=None, nullable=True)
    # An ``ArticleOrigin`` value.
    origin: str = Field(
        default=ArticleOrigin.campaign.value,
        sa_column=Column(Text, nullable=False, server_default=ArticleOrigin.campaign.value),
    )
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class PublishedPost(SQLModel, table=True):
    __tablename__ = "published_posts"
    __table_args__ = (UniqueConstraint("campaign_id", "platform"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    campaign_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("campaigns.id"), nullable=False, index=True)
    )
    client_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("clients.id"), nullable=False, index=True)
    )
    platform: str = Field(sa_column=Column(Text, nullable=False))
    platform_post_id: str = Field(sa_column=Column(Text, nullable=False))
    permalink: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    published_at: datetime = Field(sa_column=Column(DateTime(), nullable=False))
    created_at: datetime = Field(default_factory=utcnow)


class CampaignPost(SQLModel, table=True):
    """One row per (campaign, platform, post_format) destination.

    The normalized per-platform, per-format content model introduced by the
    Rich-Media Publishing feature (Story 27.1). ``platform`` is stored as text
    (not the Platform SAEnum) to mirror ``PublishedPost.platform`` so the
    dual-write and the future drift metric join on ``(campaign_id, platform)``
    without an enum-vs-text cast. Phase 1 ``content`` shape is ``{"text": str}``
    (feed); ``meta`` and ``media_refs`` default empty.
    """

    __tablename__ = "campaign_posts"
    __table_args__ = (
        UniqueConstraint(
            "campaign_id", "platform", "post_format",
            name="campaign_posts_campaign_platform_format_key",
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    campaign_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("campaigns.id"), nullable=False, index=True)
    )
    client_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("clients.id"), nullable=False, index=True)
    )
    platform: str = Field(sa_column=Column(Text, nullable=False))
    post_format: PostFormat = Field(
        default=PostFormat.feed,
        sa_column=Column(
            SAEnum(
                PostFormat,
                name="post_format_enum",
                create_constraint=True,
                values_callable=lambda obj: [e.value for e in obj],
            ),
            nullable=False,
            default=PostFormat.feed,
        ),
    )
    content: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    meta: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    media_refs: list = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    status: CampaignPostStatus = Field(
        default=CampaignPostStatus.pending,
        sa_column=Column(
            SAEnum(
                CampaignPostStatus,
                name="campaign_post_status_enum",
                create_constraint=True,
                values_callable=lambda obj: [e.value for e in obj],
            ),
            nullable=False,
            default=CampaignPostStatus.pending,
        ),
    )
    platform_post_id: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    permalink: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    published_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(), nullable=True))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class MediaItem(SQLModel, table=True):
    """A Campaign-owned ordered asset pool row (Story 27.1).

    Ordering into a post is via each ``CampaignPost.media_refs`` (a list of
    media_item id strings), never a global order. The legacy single
    ``Campaign.image_url``/``image_alt`` migrates to exactly one row here.
    """

    __tablename__ = "media_items"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    campaign_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("campaigns.id"), nullable=False, index=True)
    )
    client_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("clients.id"), nullable=False, index=True)
    )
    url: str = Field(sa_column=Column(Text, nullable=False))
    alt: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    media_type: str = Field(
        default="image",
        sa_column=Column(Text, nullable=False, server_default="image"),
    )
    position: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    meta: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    created_at: datetime = Field(default_factory=utcnow)


class PostMetric(SQLModel, table=True):
    """One reading of one post's numbers.

    The sweep only adds rows. Three things change one afterwards, all for readings
    of the release before 36-5a (``post_metrics.adopt_old_readings``): it is joined
    to its post, LinkedIn page totals are emptied, and the texts of Facebook
    comments are removed.
    """

    __tablename__ = "post_metrics"
    __table_args__ = (
        CheckConstraint(
            "campaign_post_id IS NOT NULL OR published_post_id IS NOT NULL", name="post_metrics_has_a_post"
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    # The post (Story 36-5a). NULL for a reading of the old release that was not
    # joined to one: it is about an earlier publish, or the next sweep joins it.
    campaign_post_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("campaign_posts.id", name="post_metrics_campaign_post_id_fkey", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    # Only readings from before 36-5a have it. Goes with ``published_posts``.
    published_post_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("published_posts.id"), nullable=True),
    )
    client_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("clients.id"), nullable=False)
    )
    platform: str = Field(sa_column=Column(Text, nullable=False))
    captured_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    impressions: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    engagements: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    likes: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    comments: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    shares: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    reach: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    avg_watch_ms: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    raw: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    unavailable_reason: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )


# post_metrics indexes, created in migration 444913f949d4 (the composite one by
# raw SQL) and 34be9a2c8b80 (the one on campaign_post_id). Declared here so the
# metadata matches the database: without them every `alembic revision
# --autogenerate` proposed dropping them (as the autogenerated 5c08a8909153
# did). Names and column order must stay identical.
Index("ix_post_metrics_client_id", PostMetric.__table__.c.client_id)
Index(
    "ix_post_metrics_post_captured",
    PostMetric.__table__.c.published_post_id,
    PostMetric.__table__.c.captured_at.desc(),
)
Index(
    "ix_post_metrics_campaign_post_captured",
    PostMetric.__table__.c.campaign_post_id,
    PostMetric.__table__.c.captured_at.desc(),
)


class DeliveryToken(SQLModel, table=True):
    __tablename__ = "delivery_tokens"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    client_id: uuid.UUID = Field(foreign_key="clients.id", index=True)
    name: str = Field(sa_column=Column(Text, nullable=False))
    token_prefix: str = Field(sa_column=Column(Text, nullable=False, index=True))
    token_hash: str = Field(sa_column=Column(Text, nullable=False))
    scope: str = Field(
        default="read",
        sa_column=Column(Text, nullable=False, server_default="read"),
    )
    revoked_at: Optional[datetime] = Field(default=None, nullable=True)
    last_used_at: Optional[datetime] = Field(default=None, nullable=True)
    created_at: datetime = Field(default_factory=utcnow)


class AgentToken(SQLModel, table=True):
    """An access token a user gives to an AI agent (Story 35-2).

    It belongs to the user, not to a Client, and covers every Client of the
    account. Only the SHA-256 of the raw token is stored. ``scope`` is
    ``draft`` or ``full``; ``expires_at`` NULL means no expiry.
    """

    __tablename__ = "agent_tokens"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    name: str = Field(sa_column=Column(Text, nullable=False))
    token_prefix: str = Field(sa_column=Column(Text, nullable=False))
    token_hash: str = Field(sa_column=Column(Text, nullable=False, unique=True))
    scope: str = Field(
        default="draft",
        sa_column=Column(Text, nullable=False, server_default="draft"),
    )
    expires_at: Optional[datetime] = Field(default=None, nullable=True)
    revoked_at: Optional[datetime] = Field(default=None, nullable=True)
    last_used_at: Optional[datetime] = Field(default=None, nullable=True)
    created_at: datetime = Field(default_factory=utcnow)


class OAuthApp(SQLModel, table=True):
    """An AI app that registered itself for sign-in (Story 35-5). It has no access of its own.

    ``name`` and the addresses are what the app claims. ``id`` is its client id.
    A client secret is derived from the id, never stored (``app.mcp.oauth``).
    """

    __tablename__ = "oauth_apps"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    redirect_uris: list = Field(sa_column=Column(JSONB, nullable=False))
    auth_method: str = Field(sa_column=Column(Text, nullable=False))
    #: When it last got or lost a connection. Null: nobody ever connected it. Without one it is deleted after a while.
    connected_at: Optional[datetime] = Field(default=None, nullable=True)
    created_at: datetime = Field(default_factory=utcnow, index=True)


class OAuthConnection(SQLModel, table=True):
    """An AI app a person allowed in, at the level they chose (Story 35-5).

    It is made when the app fetches its first tokens. ``name`` and
    ``redirect_uri`` are what the consent page showed. ``ended_at`` is set by a
    disconnect, a password reset or a replayed code or refresh token.
    """

    __tablename__ = "oauth_connections"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    app_id: uuid.UUID = Field(foreign_key="oauth_apps.id", index=True)
    name: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    redirect_uri: str = Field(sa_column=Column(Text, nullable=False))
    scope: str = Field(sa_column=Column(Text, nullable=False))
    last_used_at: Optional[datetime] = Field(default=None, nullable=True)
    ended_at: Optional[datetime] = Field(default=None, nullable=True)
    created_at: datetime = Field(default_factory=utcnow)


class OAuthRequest(SQLModel, table=True):
    """One sign-in an app asked for, from the link to the code (Story 35-5).

    ``ticket_hash``: the value in the link, good for one browser.
    ``browser_hash``: the value that browser then holds in its cookie.
    ``user_id``, ``scope`` and ``code_hash`` are set by Allow. Only SHA-256
    hashes of the three secrets are stored.
    """

    __tablename__ = "oauth_requests"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    app_id: uuid.UUID = Field(foreign_key="oauth_apps.id", index=True)
    ticket_hash: str = Field(sa_column=Column(Text, nullable=False, unique=True))
    browser_hash: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True, unique=True))
    redirect_uri: str = Field(sa_column=Column(Text, nullable=False))
    #: False when the app left the address out because it registered only one.
    redirect_uri_sent: bool = Field(default=True, sa_column=Column(Boolean, nullable=False))
    state: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    code_challenge: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utcnow, index=True)
    decided_at: Optional[datetime] = Field(default=None, nullable=True)
    user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    scope: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    code_hash: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True, unique=True))
    code_used_at: Optional[datetime] = Field(default=None, nullable=True)
    connection_id: Optional[uuid.UUID] = Field(default=None, foreign_key="oauth_connections.id", index=True)


class OAuthToken(SQLModel, table=True):
    """An access or refresh token of a connection (Story 35-5). Only its SHA-256 is stored."""

    __tablename__ = "oauth_tokens"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    connection_id: uuid.UUID = Field(foreign_key="oauth_connections.id", index=True)
    #: ``access`` or ``refresh``.
    kind: str = Field(sa_column=Column(Text, nullable=False))
    token_hash: str = Field(sa_column=Column(Text, nullable=False, unique=True))
    created_at: datetime = Field(default_factory=utcnow, index=True)
    #: When a refresh token was first exchanged for a new one.
    replaced_at: Optional[datetime] = Field(default=None, nullable=True)


class ArticleRevision(SQLModel, table=True):
    __tablename__ = "article_revisions"
    __table_args__ = (UniqueConstraint("article_id", "revision_number"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    article_id: uuid.UUID = Field(foreign_key="articles.id", index=True)
    revision_number: int
    title: str = Field(sa_column=Column(Text, nullable=False))
    html: str = Field(sa_column=Column(Text, nullable=False))
    excerpt: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    meta_description: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    tags: Optional[list] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    category: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    author: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    source: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utcnow)


class SourceRecordingStatus(str, Enum):
    """Lifecycle of a source recording's extracted audio (Story 31.2).

    created -> audio_uploading -> audio_ready; any state but audio_ready can
    move to failed (cancel, stale upload sweep); failed, created, and
    audio_expired can restart the upload (audio_uploading). audio_ready moves
    to audio_expired when the retention window deletes unused audio. Story 31.3
    adds the transcription states after audio_ready (see
    ``app/services/recordings.py`` for every transition).
    """

    created = "created"
    audio_uploading = "audio_uploading"
    audio_ready = "audio_ready"
    audio_expired = "audio_expired"
    failed = "failed"
    # Story 31.3: audio_ready -> transcribing -> transcribed | transcription_failed.
    transcribing = "transcribing"
    transcribed = "transcribed"
    transcription_failed = "transcription_failed"


class SourceRecording(SQLModel, table=True):
    """A long local recording opened for a Client (Epic 31, Story 31.2).

    Only metadata is stored: the video never leaves the browser (D-2). The
    extracted audio parts live in the private ``recording-audio`` bucket under
    ``{client_id}/{recording_id}/``; ``audio_parts`` is their bookkeeping (index,
    start and duration in seconds, byte size, content type, object path,
    confirmed time). ``fingerprint`` identifies the same local file on return.
    """

    __tablename__ = "source_recordings"
    __table_args__ = (
        UniqueConstraint("client_id", "fingerprint", name="uq_source_recordings_client_fingerprint"),
        Index("ix_source_recordings_status_updated", "status", "updated_at"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    client_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    )
    file_name: str = Field(sa_column=Column(Text, nullable=False))
    byte_size: int = Field(sa_column=Column(BigInteger, nullable=False))
    duration_seconds: float = Field(sa_column=Column(Float, nullable=False))
    width: int = Field(sa_column=Column(Integer, nullable=False))
    height: int = Field(sa_column=Column(Integer, nullable=False))
    frame_rate: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    container: str = Field(sa_column=Column(Text, nullable=False))
    video_codec: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    audio_codec: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    has_audio: bool = Field(sa_column=Column(Boolean, nullable=False))
    fingerprint: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(
        default=SourceRecordingStatus.created.value,
        sa_column=Column(Text, nullable=False, server_default=SourceRecordingStatus.created.value),
    )
    failure_reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    audio_format: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    audio_sample_rate: Optional[int] = Field(default=None, sa_column=Column(Integer, nullable=True))
    audio_part_count: Optional[int] = Field(default=None, sa_column=Column(Integer, nullable=True))
    audio_parts: list = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    audio_ready_at: Optional[datetime] = Field(default=None, nullable=True)
    audio_deleted_at: Optional[datetime] = Field(default=None, nullable=True)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SourceTranscript(SQLModel, table=True):
    """The word-level transcript of one source recording (Epic 31, Story 31.3).

    ``words`` and ``segments`` are columnar JSON (see
    ``app/services/transcription/store.py``): times are source seconds,
    ascending and non-overlapping. One row per recording.
    """

    __tablename__ = "source_transcripts"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    recording_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("source_recordings.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        )
    )
    client_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    provider: str = Field(sa_column=Column(Text, nullable=False))
    model: str = Field(sa_column=Column(Text, nullable=False))
    language: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    duration_seconds: float = Field(sa_column=Column(Float, nullable=False))
    word_count: int = Field(sa_column=Column(Integer, nullable=False))
    words: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    segments: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    text: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SourceTranscriptPart(SQLModel, table=True):
    """One audio part's finished transcription, kept until the merge (Story 31.3).

    Written as each part finishes so a retried or resumed job never sends a
    finished part again; deleted once ``source_transcripts`` is written.
    Times are relative to the part.
    """

    __tablename__ = "source_transcript_parts"
    __table_args__ = (
        UniqueConstraint("recording_id", "part_index", name="uq_source_transcript_parts_recording_part"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    recording_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("source_recordings.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    part_index: int = Field(sa_column=Column(Integer, nullable=False))
    #: Fingerprint of the part this result belongs to (object path, size, start);
    #: a re-uploaded plan with other parts never reuses a stale result.
    part_key: str = Field(sa_column=Column(Text, nullable=False))
    language: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    duration_seconds: float = Field(sa_column=Column(Float, nullable=False))
    words: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    segments: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    text: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utcnow)


class TranscriptionUsage(SQLModel, table=True):
    """Transcribed seconds per user, Client and calendar month (Story 31.3 hook for 31.11).

    Only successful transcriptions are added (failed parts and failed jobs
    are never charged). ``month`` is the first day of the UTC month.
    """

    __tablename__ = "transcription_usage"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "client_id", "month", name="uq_transcription_usage_user_client_month",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    client_id: Optional[uuid.UUID] = Field(
        default=None,
        # Story 31.11: no foreign key, so deleting a Client keeps its id here
        # and the (user, client, month) key stays unique; see the 31.11 migration.
        sa_column=Column(PGUUID(as_uuid=True), nullable=True),
    )
    month: date = Field(sa_column=Column(Date, nullable=False))
    seconds: float = Field(default=0.0, sa_column=Column(Float, nullable=False, server_default="0"))
    recordings: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default="0"))
    updated_at: datetime = Field(default_factory=utcnow)


class YouTubeUploadDay(SQLModel, table=True):
    """Upload sessions an account opened at YouTube on one day (Story 32-5). ``day`` is Google's: Pacific time."""

    __tablename__ = "youtube_upload_days"
    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_youtube_upload_days_user_day"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    )
    day: date = Field(sa_column=Column(Date, nullable=False, index=True))
    sessions: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default="0"))
    updated_at: datetime = Field(default_factory=utcnow)


class ClipStatus(str, Enum):
    """Review state of a clip (Story 31.4; 31.5 moves it)."""

    suggested = "suggested"
    accepted = "accepted"
    discarded = "discarded"


class ClipOrigin(str, Enum):
    """Where a clip came from: the suggestion job (31.4) or a manual selection (31.5)."""

    suggested = "suggested"
    manual = "manual"


class Clip(SQLModel, table=True):
    """A short clip of a source recording (Epic 31, Story 31.4 onward).

    ``start_seconds``/``end_seconds`` are the trim range in source seconds,
    snapped to word boundaries. The edit description that both renderers read
    (31.9 local, 31.13 cloud) lives on the row:

    - ``keep_segments`` (31.6): ``[[start, end], ...]`` source seconds inside the
      trim, or null for continuous; ``pause_threshold`` the gap in seconds used.
    - ``crop`` (31.7): ``{"aspect", "mode": "auto" | "manual", "path": [...],
      "manual_x"}``; the manual override wins at export.
    - ``captions`` (31.8): ``{"enabled", "style", "corrections": {word index:
      text}}``; the source transcript is never changed.
    - ``export_state`` (31.9/31.13): null, ``exporting``, ``exported``,
      ``failed``; ``export_stale`` is set when an edit follows an export;
      ``export`` holds details (target, job id, error code, finished time).
    - ``video_media_item_id`` (31.9): the exported Video Asset. A plain UUID
      until the Epic 29 Video Asset table is on this branch (31.9 adds the FK).
    - ``campaign_id`` (31.10): the Campaign made from this clip.
    """

    __tablename__ = "clips"
    __table_args__ = (
        Index("ix_clips_recording_score", "recording_id", "score"),
        CheckConstraint("status IN ('suggested', 'accepted', 'discarded')", name="ck_clips_status"),
        CheckConstraint("origin IN ('suggested', 'manual')", name="ck_clips_origin"),
        CheckConstraint("start_seconds >= 0 AND end_seconds > start_seconds", name="ck_clips_range"),
        CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)", name="ck_clips_score"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    recording_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True), ForeignKey("source_recordings.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    client_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    status: str = Field(
        default=ClipStatus.suggested.value,
        sa_column=Column(Text, nullable=False, server_default=ClipStatus.suggested.value),
    )
    origin: str = Field(
        default=ClipOrigin.suggested.value,
        sa_column=Column(Text, nullable=False, server_default=ClipOrigin.suggested.value),
    )
    start_seconds: float = Field(sa_column=Column(Float, nullable=False))
    end_seconds: float = Field(sa_column=Column(Float, nullable=False))
    title: str = Field(sa_column=Column(Text, nullable=False))
    hook: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    score: Optional[int] = Field(default=None, sa_column=Column(Integer, nullable=True))
    reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    suggestion_job_id: Optional[uuid.UUID] = Field(
        default=None, sa_column=Column(PGUUID(as_uuid=True), nullable=True)
    )
    keep_segments: Optional[list] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    pause_threshold: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    crop: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    captions: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    export_state: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    export_stale: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default=sa_false())
    )
    export: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    video_media_item_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            PGUUID(as_uuid=True), ForeignKey("media_items.id", ondelete="SET NULL"), nullable=True
        ),
    )
    campaign_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True),
    )
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class ClipSuggestionUsage(SQLModel, table=True):
    """Clip suggestion runs per user, Client and UTC month (Story 31.4 cost guard; 31.11 limits by plan).

    A run is counted when it starts (it spends LLM tokens even when it fails);
    one that finds no clip is given back when it ends.
    """

    __tablename__ = "clip_suggestion_usage"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "client_id", "month", name="uq_clip_suggestion_usage_user_client_month",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    client_id: Optional[uuid.UUID] = Field(
        default=None,
        # Story 31.11: no foreign key, so deleting a Client keeps its id here
        # and the (user, client, month) key stays unique; see the 31.11 migration.
        sa_column=Column(PGUUID(as_uuid=True), nullable=True),
    )
    month: date = Field(sa_column=Column(Date, nullable=False))
    runs: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default="0"))
    updated_at: datetime = Field(default_factory=utcnow)
