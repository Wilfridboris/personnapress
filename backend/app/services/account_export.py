"""Account data export: one JSON document of everything the signed-in user owns.

``export_account`` loads each table once (``IN`` queries scoped through the
user's own Clients or ``user_id``), on Postgres inside one read-only
REPEATABLE READ transaction so every section comes from the same snapshot, and
assembles::

    {format_version, exported_at, account, subscription, usage, agent_tokens: [...],
     connected_apps: [...], clients: [...]}

Each client holds its connections, delivery tokens, roadmaps, campaigns (with
their posts with metrics, media items and published posts), articles (with
revisions), recordings (with their transcript) and clips.

Every section is an explicit allow-list of keys (``*_KEYS`` below). Rows that
reuse a browser response model (clips, recordings, articles, revisions, media
items) are validated by that model, encoded with ``model_dump(mode="json")``
and then cut down to the allow-list, so a field later added to the model for
the browser never reaches the export by accident. Other values go through
``to_jsonable_python`` (the same encoding), never plain ``json.dumps`` on
rows. A row that fails validation is skipped with a warning (row id only).
``OMITTED_FIELDS`` lists, per section, the stored fields that are left out on
purpose; the tests check that none of them appears. Jobs, generation logs and
the requests of AI apps to sign in, which are deleted within a day, are not
exported. Media are links to public objects only; recording audio and
uploaded brand files are not included.
"""
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from pydantic import ValidationError
from pydantic_core import to_jsonable_python
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import (
    AgentToken,
    Article,
    ArticleRevision,
    Campaign,
    CampaignPost,
    Client,
    Clip,
    ClipSuggestionUsage,
    DeliveryToken,
    MediaItem,
    OAuthConnection,
    PlatformConnection,
    PostMetric,
    PublishedPost,
    Roadmap,
    SourceRecording,
    SourceTranscript,
    Subscription,
    TranscriptionUsage,
    User,
    YouTubeUploadDay,
)
from app.schemas.article import ArticleResponse, RevisionDetail
from app.schemas.campaign import MediaItemResponse
from app.schemas.client import DeliveryTokenResponse
from app.schemas.clip import ClipResponse
from app.schemas.recording import RecordingResponse
from app.services import youtube_publish
from app.services.clipping.clip_export import INTERNAL_EXPORT_KEYS
from app.services.document_render import DOCUMENT_RENDER_KEY
from app.services.video_removed import STATUS_REMOVED, is_removed

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1

#: Stored fields left out on purpose, by export section (dotted names are nested
#: keys). Secrets: password hash, OAuth, Stripe and GitHub ids, platform
#: credentials, token hashes. Internal details: storage paths and buckets, raw
#: provider payloads, audio part paths, file fingerprints, word timings, publish
#: bookkeeping. The allow-lists below never include these names.
OMITTED_FIELDS: dict[str, tuple[str, ...]] = {
    "account": (
        "hashed_password", "google_sub", "stripe_customer_id", "github_installation_id", "github_installation_proven_at",
    ),
    "subscription": ("stripe_sub_id", "reengagement_email_sent_at"),
    "agent_tokens": ("token_hash",),
    "connected_apps": ("app_id", "tokens"),
    "connections": ("encrypted_credentials",),
    "delivery_tokens": ("token_hash",),
    "media_items": ("meta",),
    "metrics": ("raw",),
    "recordings": ("audio_parts", "fingerprint"),
    "transcript": ("words", "provider", "model"),
    "clips": ("suggestion_job_id",) + tuple(
        f"export.{key}" for key in sorted(INTERNAL_EXPORT_KEYS | {"fingerprint", "render", "expires_at"})
    ),
    "posts": ("meta.publish_progress", "meta.publish_attempt", "meta.publish_claim",
              "meta.publish_checkpoint", "meta.publish_continuation", "meta.publish_failure",
              "meta.publish_timeout", "meta.publish_sent_before", "meta.publish_refused_videos",
              "meta.publish_still_processing", "meta.publish_sent_for_kids", "meta.confirmed_live",
              "meta.sent_media"),
}

ACCOUNT_KEYS = ("id", "email", "verified", "onboarding_completed", "onboarding_step", "created_at",
                "has_password", "google_linked", "github_linked")
SUBSCRIPTION_KEYS = (
    "plan_tier", "status", "campaigns_used", "clients_count", "image_gen_used", "roadmaps_used",
    "billing_cycle_start", "billing_cycle_end", "deletion_scheduled_at", "created_at", "updated_at",
)
AGENT_TOKEN_KEYS = ("id", "name", "token_prefix", "scope", "expires_at", "revoked_at", "last_used_at", "created_at")
CONNECTED_APP_KEYS = ("id", "name", "redirect_uri", "scope", "created_at", "last_used_at", "ended_at")
CLIENT_KEYS = ("id", "name", "website_url", "brand_voice_profile", "voice_samples", "roadmap_config",
               "created_at", "updated_at")
CONNECTION_KEYS = ("id", "platform", "created_at", "updated_at")
DELIVERY_TOKEN_KEYS = ("id", "name", "token_prefix", "scope", "created_at", "last_used_at", "revoked")
ROADMAP_KEYS = ("id", "brain_dump", "status", "week_start_date", "generate_images", "skip_blog",
                "error_message", "created_at", "updated_at")
CAMPAIGN_FIELDS = (
    "id", "brain_dump", "blog_html", "x_post", "linkedin_post", "instagram_caption", "facebook_post",
    "threads_post", "image_url", "image_alt", "excerpt", "meta_description", "voice_score",
    "rejection_reason", "scheduled_at", "image_regen_count", "target_keyword", "target_audience",
    "secondary_keywords", "campaign_type", "skip_image", "target_word_count", "article_template",
    "generation_mode", "angle", "github_pr_url", "roadmap_id", "origin", "created_at", "updated_at",
)
POST_KEYS = ("id", "platform", "post_format", "content", "meta", "media_refs", "status", "platform_post_id",
             "permalink", "published_at", "created_at", "updated_at", "sent_made_for_kids")
#: ``CampaignPost.meta`` keeps only the public facts of a rendered LinkedIn Document PDF.
POST_META_DOCUMENT_KEYS = ("status", "url", "page_count", "media_item_id")
MEDIA_ITEM_KEYS = ("id", "url", "alt", "media_type", "position", "created_at")
PUBLISHED_POST_KEYS = ("id", "platform", "platform_post_id", "permalink", "published_at", "created_at")
METRIC_KEYS = ("id", "platform", "captured_at", "impressions", "engagements", "likes", "comments", "shares",
               "reach", "avg_watch_ms", "unavailable_reason")
ARTICLE_KEYS = ("id", "client_id", "campaign_id", "slug", "title", "html", "excerpt", "meta_description",
                "featured_image_url", "featured_image_alt", "author", "tags", "category", "status",
                "reading_time_minutes", "published_at", "scheduled_at", "unscheduled_reason", "first_published_at",
                "origin", "created_at", "updated_at")
REVISION_KEYS = ("revision_number", "title", "html", "excerpt", "meta_description", "tags", "category",
                 "author", "source", "created_at")
RECORDING_KEYS = ("id", "client_id", "file_name", "byte_size", "duration_seconds", "width", "height",
                  "frame_rate", "container", "video_codec", "audio_codec", "has_audio", "status",
                  "failure_reason", "audio_format", "audio_sample_rate", "audio_part_count", "audio_ready_at",
                  "audio_deleted_at", "created_at", "updated_at")
TRANSCRIPT_KEYS = ("text", "segments")
CLIP_KEYS = ("id", "recording_id", "status", "origin", "start_seconds", "end_seconds", "title", "hook", "score",
             "reason", "keep_segments", "pause_threshold", "crop", "captions", "export_state", "export_stale",
             "export", "video_media_item_id", "campaign_id", "created_at", "updated_at", "duration_seconds",
             "effective_duration_seconds", "removed_seconds")
#: Public facts of a clip export; storage paths, fingerprints and render facts stay on the server.
CLIP_EXPORT_KEYS = ("id", "target", "quality", "url", "started_at", "finished_at", "failed_at", "cancelled_at",
                    "error_code", "error_message")
USAGE_TRANSCRIPTION_KEYS = ("client_id", "month", "seconds", "recordings", "updated_at")
USAGE_SUGGESTION_KEYS = ("client_id", "month", "runs", "updated_at")
USAGE_YOUTUBE_KEYS = ("day", "sessions", "updated_at")

#: Media item statuses that are exported; an item with no status (images,
#: rendered documents) counts as ready. Pending or cancelled uploads are left out.
#: A video deleted 7 days after it was posted (Story 36-9) is listed as removed, without an address.
_EXPORTED_MEDIA_STATUSES = {"ready", None, STATUS_REMOVED}


def _jsonable(value: Any) -> Any:
    return to_jsonable_python(value)


def _only(data: dict, keys: Iterable[str]) -> dict:
    """The allow-listed keys of ``data`` (missing keys are left out)."""
    return {key: data[key] for key in keys if key in data}


def _pick(row: Any, fields: Iterable[str]) -> dict:
    return {name: _jsonable(getattr(row, name)) for name in fields}


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _group(rows: Iterable[Any], key: str) -> dict:
    out: dict = {}
    for row in rows:
        out.setdefault(getattr(row, key), []).append(row)
    return out


async def _all(db: AsyncSession, stmt) -> list:
    return list((await db.execute(stmt)).scalars().all())


def _dump(kind: str, row: Any, build: Callable[[Any], dict]) -> Optional[dict]:
    """``build(row)``, or None (logged, row id only) when the row fails model validation."""
    try:
        return build(row)
    except ValidationError:
        logger.warning("Account export skipped an invalid %s row id=%s", kind, str(getattr(row, "id", None)))
        return None


def _dump_all(kind: str, rows: Iterable[Any], build: Callable[[Any], dict]) -> list[dict]:
    out = []
    for row in rows:
        data = _dump(kind, row, build)
        if data is not None:
            out.append(data)
    return out


def _account(user: User) -> dict:
    data = _pick(user, ("id", "email", "verified", "onboarding_completed", "onboarding_step", "created_at"))
    data["has_password"] = bool(user.hashed_password)
    data["google_linked"] = bool(user.google_sub)
    data["github_linked"] = bool(user.github_installation_id)
    return _only(data, ACCOUNT_KEYS)


def _subscription(sub: Optional[Subscription]) -> Optional[dict]:
    return None if sub is None else _pick(sub, SUBSCRIPTION_KEYS)


def _media_status(item: MediaItem) -> Optional[str]:
    meta = item.meta if isinstance(item.meta, dict) else {}
    return meta.get("status")


def _post_meta(meta: Any) -> dict:
    """Only the public facts of a rendered Document PDF; publish bookkeeping stays on the server."""
    if not isinstance(meta, dict):
        return {}
    state = meta.get(DOCUMENT_RENDER_KEY)
    if not isinstance(state, dict):
        return {}
    return {DOCUMENT_RENDER_KEY: _jsonable(_only(state, POST_META_DOCUMENT_KEYS))}


def _campaign_post(post: CampaignPost) -> dict:
    data = _pick(post, ("id", "platform", "content", "media_refs", "platform_post_id", "permalink",
                        "published_at", "created_at", "updated_at"))
    data["post_format"] = _enum_value(post.post_format)
    data["status"] = _enum_value(post.status)
    data["meta"] = _post_meta(post.meta)
    if post.platform == youtube_publish.PLATFORM:
        data["sent_made_for_kids"] = youtube_publish.sent_made_for_kids(post)
    return _only(data, POST_KEYS)


def _clip(clip: Clip) -> dict:
    data = _only(ClipResponse.model_validate(clip).model_dump(mode="json"), CLIP_KEYS)
    if isinstance(data.get("export"), dict):
        data["export"] = _only(data["export"], CLIP_EXPORT_KEYS)
    return data


def _delivery_token(token: DeliveryToken) -> dict:
    return _only(DeliveryTokenResponse(
        id=token.id,
        name=token.name,
        token_prefix=token.token_prefix,
        scope=token.scope,
        created_at=token.created_at,
        last_used_at=token.last_used_at,
        revoked=token.revoked_at is not None,
    ).model_dump(mode="json"), DELIVERY_TOKEN_KEYS)


def latest_by_recording(rows: Iterable[SourceTranscript]) -> dict:
    """The latest transcript of each recording (by created_at, then id), whatever the row order.

    ``source_transcripts.recording_id`` is unique today; this keeps the choice
    deterministic should a recording ever hold more than one.
    """
    out: dict = {}
    for row in sorted(rows, key=lambda t: (t.created_at, str(t.id))):
        out[row.recording_id] = row
    return out


async def _begin_snapshot(db: AsyncSession) -> bool:
    """On Postgres, start a read-only REPEATABLE READ transaction for the export reads.

    Returns True when one was started (the caller ends it). No-op elsewhere
    (SQLite), and skipped when the session has unflushed changes.
    """
    if db.get_bind().dialect.name != "postgresql":
        return False
    if db.new or db.dirty or db.deleted:
        return False
    if db.in_transaction():
        # SET TRANSACTION must come first in its transaction: end the open
        # read-only one (nothing is pending).
        await db.rollback()
    await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
    return True


async def export_account(db: AsyncSession, user_id: uuid.UUID) -> Optional[dict]:
    """Everything the user owns, as JSON-ready data; None when the user row does not exist."""
    snapshot = await _begin_snapshot(db)
    try:
        return await _export_account(db, user_id)
    finally:
        if snapshot:
            await db.rollback()


async def _export_account(db: AsyncSession, user_id: uuid.UUID) -> Optional[dict]:
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        return None

    subscription = (await db.execute(
        select(Subscription)
        .where(Subscription.user_id == user_id)
        .order_by(Subscription.created_at.desc())
        .limit(1)
    )).scalar_one_or_none()
    transcription_usage = await _all(db, select(TranscriptionUsage).where(
        TranscriptionUsage.user_id == user_id).order_by(TranscriptionUsage.month))
    suggestion_usage = await _all(db, select(ClipSuggestionUsage).where(
        ClipSuggestionUsage.user_id == user_id).order_by(ClipSuggestionUsage.month))
    youtube_uploads = await _all(db, select(YouTubeUploadDay).where(
        YouTubeUploadDay.user_id == user_id).order_by(YouTubeUploadDay.day))
    agent_tokens = await _all(db, select(AgentToken).where(
        AgentToken.user_id == user_id).order_by(AgentToken.created_at))
    connected_apps = await _all(db, select(OAuthConnection).where(
        OAuthConnection.user_id == user_id).order_by(OAuthConnection.created_at))

    clients = await _all(db, select(Client).where(Client.user_id == user_id).order_by(Client.created_at))
    client_ids = [c.id for c in clients]

    connections: dict = {}
    tokens: dict = {}
    roadmaps: dict = {}
    campaigns: dict = {}
    articles: dict = {}
    recordings: dict = {}
    clips: dict = {}
    posts_by_campaign: dict = {}
    media_by_campaign: dict = {}
    published_by_campaign: dict = {}
    metrics_by_post: dict = {}
    # Readings the old release took just before 36-5a, until the next sweep joins them to their post.
    old_metrics_by_published: dict = {}
    revisions_by_article: dict = {}
    transcripts: dict = {}

    if client_ids:
        connections = _group(await _all(db, select(PlatformConnection).where(
            PlatformConnection.client_id.in_(client_ids)).order_by(PlatformConnection.created_at)), "client_id")
        tokens = _group(await _all(db, select(DeliveryToken).where(
            DeliveryToken.client_id.in_(client_ids)).order_by(DeliveryToken.created_at)), "client_id")
        roadmaps = _group(await _all(db, select(Roadmap).where(
            Roadmap.client_id.in_(client_ids)).order_by(Roadmap.created_at)), "client_id")
        campaign_rows = await _all(db, select(Campaign).where(
            Campaign.client_id.in_(client_ids)).order_by(Campaign.created_at))
        campaigns = _group(campaign_rows, "client_id")
        article_rows = await _all(db, select(Article).where(
            Article.client_id.in_(client_ids)).order_by(Article.created_at))
        articles = _group(article_rows, "client_id")
        recording_rows = await _all(db, select(SourceRecording).where(
            SourceRecording.client_id.in_(client_ids)).order_by(SourceRecording.created_at))
        recordings = _group(recording_rows, "client_id")
        clips = _group(await _all(db, select(Clip).where(
            Clip.client_id.in_(client_ids)).order_by(Clip.created_at)), "client_id")

        campaign_ids = [c.id for c in campaign_rows]
        if campaign_ids:
            posts_by_campaign = _group(await _all(db, select(CampaignPost).where(
                CampaignPost.campaign_id.in_(campaign_ids),
                CampaignPost.client_id.in_(client_ids),
            ).order_by(CampaignPost.created_at)), "campaign_id")
            media_rows = await _all(db, select(MediaItem).where(
                MediaItem.campaign_id.in_(campaign_ids),
                MediaItem.client_id.in_(client_ids),
            ).order_by(MediaItem.position, MediaItem.created_at))
            media_by_campaign = _group(
                [m for m in media_rows if _media_status(m) in _EXPORTED_MEDIA_STATUSES], "campaign_id"
            )
            published_rows = await _all(db, select(PublishedPost).where(
                PublishedPost.campaign_id.in_(campaign_ids),
                PublishedPost.client_id.in_(client_ids),
            ).order_by(PublishedPost.published_at))
            published_by_campaign = _group(published_rows, "campaign_id")
            # Only what is written below: ``raw`` holds the whole answer of the platform.
            metric_columns = (getattr(PostMetric, k) for k in ("campaign_post_id", "published_post_id", *METRIC_KEYS))
            metric_rows = (await db.execute(select(*metric_columns).where(
                PostMetric.client_id.in_(client_ids)).order_by(PostMetric.captured_at))).all()
            metrics_by_post = _group([m for m in metric_rows if m.campaign_post_id], "campaign_post_id")
            old_metrics_by_published = _group([m for m in metric_rows if not m.campaign_post_id], "published_post_id")

        article_ids = [a.id for a in article_rows]
        if article_ids:
            revisions_by_article = _group(await _all(db, select(ArticleRevision).where(
                ArticleRevision.article_id.in_(article_ids)).order_by(ArticleRevision.revision_number)), "article_id")

        recording_ids = [r.id for r in recording_rows]
        if recording_ids:
            transcript_rows = await _all(db, select(SourceTranscript).where(
                SourceTranscript.recording_id.in_(recording_ids),
                SourceTranscript.client_id.in_(client_ids),
            ).order_by(SourceTranscript.created_at, SourceTranscript.id))
            transcripts = latest_by_recording(transcript_rows)

    def _media_item(item: MediaItem) -> dict:
        data = _only(MediaItemResponse.model_validate(item).model_dump(mode="json"), MEDIA_ITEM_KEYS)
        if is_removed(item):
            data.update(url=None, status=STATUS_REMOVED, removed_at=item.meta.get("removed_at"))
        return data

    def _post(post: CampaignPost) -> dict:
        data = _campaign_post(post)
        data["metrics"] = [_pick(m, METRIC_KEYS) for m in metrics_by_post.get(post.id, [])]
        return data

    def _published(post: PublishedPost) -> dict:
        data = _pick(post, PUBLISHED_POST_KEYS)
        data["metrics"] = [_pick(m, METRIC_KEYS) for m in old_metrics_by_published.get(post.id, [])]
        return data

    def _campaign(campaign: Campaign) -> dict:
        data = _pick(campaign, CAMPAIGN_FIELDS)
        data["status"] = _enum_value(campaign.status)
        data["posts"] = [_post(p) for p in posts_by_campaign.get(campaign.id, [])]
        data["media_items"] = _dump_all("media_item", media_by_campaign.get(campaign.id, []), _media_item)
        data["published_posts"] = [_published(p) for p in published_by_campaign.get(campaign.id, [])]
        return data

    def _revision(revision: ArticleRevision) -> dict:
        return _only(RevisionDetail.model_validate(revision).model_dump(mode="json"), REVISION_KEYS)

    def _article(article: Article) -> dict:
        data = _only(ArticleResponse.model_validate(article).model_dump(mode="json"), ARTICLE_KEYS)
        data["revisions"] = _dump_all("article_revision", revisions_by_article.get(article.id, []), _revision)
        return data

    def _recording(recording: SourceRecording) -> dict:
        data = _only(RecordingResponse.model_validate(recording).model_dump(mode="json"), RECORDING_KEYS)
        transcript = transcripts.get(recording.id)
        data["transcript"] = (
            None if transcript is None
            else _only({"text": transcript.text, "segments": _jsonable(transcript.segments)}, TRANSCRIPT_KEYS)
        )
        return data

    def _roadmap(roadmap: Roadmap) -> dict:
        data = _pick(roadmap, [key for key in ROADMAP_KEYS if key != "status"])
        data["status"] = _enum_value(roadmap.status)
        return _only(data, ROADMAP_KEYS)

    def _connection(connection: PlatformConnection) -> dict:
        data = _pick(connection, ("id", "created_at", "updated_at"))
        data["platform"] = _enum_value(connection.platform)
        return _only(data, CONNECTION_KEYS)

    client_sections = []
    for client in clients:
        section = _pick(client, CLIENT_KEYS)
        section["connections"] = [_connection(c) for c in connections.get(client.id, [])]
        section["delivery_tokens"] = _dump_all("delivery_token", tokens.get(client.id, []), _delivery_token)
        section["roadmaps"] = [_roadmap(r) for r in roadmaps.get(client.id, [])]
        section["campaigns"] = [_campaign(c) for c in campaigns.get(client.id, [])]
        section["articles"] = _dump_all("article", articles.get(client.id, []), _article)
        section["recordings"] = _dump_all("recording", recordings.get(client.id, []), _recording)
        section["clips"] = _dump_all("clip", clips.get(client.id, []), _clip)
        client_sections.append(section)

    return {
        "format_version": FORMAT_VERSION,
        "exported_at": _jsonable(datetime.now(timezone.utc)),
        "account": _account(user),
        "subscription": _subscription(subscription),
        "usage": {
            "transcription": [_pick(u, USAGE_TRANSCRIPTION_KEYS) for u in transcription_usage],
            "clip_suggestions": [_pick(u, USAGE_SUGGESTION_KEYS) for u in suggestion_usage],
            "youtube_uploads": [_pick(u, USAGE_YOUTUBE_KEYS) for u in youtube_uploads],
        },
        "agent_tokens": [_pick(t, AGENT_TOKEN_KEYS) for t in agent_tokens],
        "connected_apps": [_pick(c, CONNECTED_APP_KEYS) for c in connected_apps],
        "clients": client_sections,
    }


def export_filename(now: Optional[datetime] = None) -> str:
    """``personnapress-export-YYYY-MM-DD.json`` for the UTC date."""
    day = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    return f"personnapress-export-{day.isoformat()}.json"


def render_export(data: dict, user_id: uuid.UUID) -> bytes:
    """Serialize JSON-ready export data to UTF-8 bytes and log its size (never the email)."""
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    logger.info("Account export prepared for user %s (%d bytes)", str(user_id), len(body))
    return body
