"""Voice-matched post text for a Campaign made from a clip (Epic 31, Story 31.10).

The ``clip_copy_generation`` job drafts every platform text from the clip's
transcript (stored as the Campaign's ``brain_dump`` when the Campaign was
made: title, hook, and the words inside the clip with caption corrections)
through the EXISTING social standalone generation, with
``source_mode="clip_transcript"`` (``generation_prompts.apply_source_mode``):
the same Brand Voice Profile, per-surface voice, stylometry and few-shot
samples, character limits and repair as a social-only Campaign, for Anthropic
and Gemini alike. The blog voice-fidelity repair loop (26.4) scores blog
articles only and does not run on social text today, so it does not run here.

Writes are guarded (the 27.7 pattern): a platform column is written only while
it is still empty, and a video leg's caption only while the leg still holds
the exact empty seed it was created with, so text the user already edited is
never overwritten and a re-run (retry or resume after a lost worker) only
fills what is still missing. Text written on an Approved Campaign sends it back
to Needs review in the same commit. A failure fails the job only; the Campaign
keeps its status with empty text and the UI offers a retry.

Post my media (batch 10) shares this job: a Campaign with ``origin.type ==
"media"`` is written with ``source_mode="media"`` from the user's note (the
``brain_dump``), what was attached, and up to four of its images shown to the
model with their alt text. Captions are filled on every chosen media leg
(image legs included) whose content is still the exact empty seed.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Optional

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.repositories.campaign_posts import list_campaign_posts_for_campaign, not_being_published
from app.db.repositories.jobs import create_job
from app.db.repositories.models import Campaign, CampaignPost, CampaignPostStatus, Client, Job, MediaItem, PostFormat
from app.integrations import supabase_storage
from app.services import youtube_short
from app.integrations.generation_prompts import (
    MEDIA_IMAGES_SHOWN,
    SOURCE_MODE_CLIP_TRANSCRIPT,
    SOURCE_MODE_MEDIA,
    build_media_source_text,
    scrub_dashes,
)
from app.schemas.content_schemas import COVER_AND_TRIAL_KEYS, validate_content
from app.services.campaign_review import return_to_review
from app.services.clipping.clip_campaign import CLIP_COPY_JOB_TYPE, ORIGIN_CLIP
from app.services.platform_limits import HARD_LIMITS, media_text_supported, over_limit
from app.services.post_formats import is_media_selection_format, is_single_video_format
from app.services.video_cover import cover_only_ids
from app.services.video_publish import publish_activity, wall_now

logger = logging.getLogger(__name__)

#: Campaign text column per platform (the text a feed publish uses).
PLATFORM_TEXT_COLUMNS: dict[str, str] = {
    "x": "x_post",
    "linkedin": "linkedin_post",
    "instagram": "instagram_caption",
    "facebook_page": "facebook_post",
    "threads": "threads_post",
}

#: An active job older than this is treated as lost; a retry starts a new one.
STALE_COPY_JOB = timedelta(minutes=10)

FAILURE_MESSAGE = "We could not write the post text. Try again, or write it yourself."

GenerateFn = Callable[..., Awaitable[dict]]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_copy_generator(provider: Optional[str] = None) -> GenerateFn:
    """The provider's ``generate_social_standalone`` (``LLM_PROVIDER``), resolved at call time."""
    name = (provider or settings.LLM_PROVIDER or "anthropic").strip().lower()
    if name == "anthropic":
        from app.integrations import anthropic_client

        return anthropic_client.generate_social_standalone
    if name == "gemini":
        from app.integrations import gemini

        return gemini.generate_social_standalone
    raise ValueError(f"unknown LLM provider {name!r}")


def fit_text(platform: str, text) -> str:
    """Dash free and within the platform's hard limit (cut at a word boundary as a last resort)."""
    if not isinstance(text, str):
        return ""
    text = scrub_dashes(text)
    limit = HARD_LIMITS.get(platform)
    guard = 0
    while limit is not None and over_limit(platform, text) > 0 and guard < 50:
        cut = max(0, len(text) - over_limit(platform, text) - 1)
        head = text[:cut]
        text = (head.rsplit(" ", 1)[0] if " " in head else head).rstrip()
        guard += 1
    return text


#: ``campaigns.origin["type"]`` for a Campaign made with "Post my media" (batch 10).
ORIGIN_MEDIA = "media"

#: Origins whose post text this job writes.
COPY_JOB_ORIGINS = (ORIGIN_CLIP, ORIGIN_MEDIA)


def _origin_type(campaign: Optional[Campaign]) -> Optional[str]:
    origin = getattr(campaign, "origin", None)
    return origin.get("type") if isinstance(origin, dict) else None


def is_clip_campaign(campaign: Optional[Campaign]) -> bool:
    return _origin_type(campaign) == ORIGIN_CLIP


def is_media_campaign(campaign: Optional[Campaign]) -> bool:
    return _origin_type(campaign) == ORIGIN_MEDIA


def is_copy_job_campaign(campaign: Optional[Campaign]) -> bool:
    """True for a Campaign whose post text this job writes (a clip or "Post my media")."""
    return _origin_type(campaign) in COPY_JOB_ORIGINS


def seed_content(platform: str, post_format: str, count: int = 1, *, title: Optional[str] = None) -> dict:
    """The empty content a media leg is created with (clip and media Campaigns alike).

    A single-video format holds a caption and the Feed choice; every other
    media format holds a caption and one empty slide per selected item. A
    YouTube Short starts with ``title``.
    """
    if post_format == PostFormat.short.value:
        return youtube_short.seed(title)
    if is_single_video_format(platform, post_format):
        return {"caption": "", "share_to_feed": True}
    return {"caption": "", "slides": [{} for _ in range(max(1, count))]}


def chosen_text_columns(campaign: Optional[Campaign]) -> dict[str, str]:
    """The text columns of the platforms chosen for this clip or media Campaign (Story 31.12).

    ``origin.platforms`` lists the platforms that get a post; a Campaign made
    before 31.12 has no list and keeps every column (the old behaviour).
    """
    origin = getattr(campaign, "origin", None)
    chosen = origin.get("platforms") if isinstance(origin, dict) else None
    if not isinstance(chosen, list):
        return dict(PLATFORM_TEXT_COLUMNS)
    return {p: c for p, c in PLATFORM_TEXT_COLUMNS.items() if p in chosen}


def _is_stale(job: Job) -> bool:
    started = job.started_at or job.created_at
    return started is not None and _utcnow() - started > STALE_COPY_JOB


async def _latest_open_job(db: AsyncSession, campaign_id: uuid.UUID) -> Optional[Job]:
    result = await db.execute(
        sa.select(Job)
        .where(
            Job.campaign_id == campaign_id,
            Job.job_type == CLIP_COPY_JOB_TYPE,
            Job.status.in_(("pending", "in_progress")),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def active_copy_job(db: AsyncSession, campaign_id: uuid.UUID) -> Optional[Job]:
    """The newest pending or running copy job that is not stale, else None (dedup per Campaign)."""
    job = await _latest_open_job(db, campaign_id)
    if job is None or _is_stale(job):
        return None
    return job


async def ensure_copy_job(db: AsyncSession, campaign: Campaign) -> tuple[Job, bool]:
    """Reuse the active copy job or create a new one (committed). Returns ``(job, created)``.

    The Campaign row is locked first, so two retries at once start one job. A
    stale (lost) job is marked failed when a new one replaces it.
    """
    await db.execute(sa.select(Campaign.id).where(Campaign.id == campaign.id).with_for_update())
    existing = await _latest_open_job(db, campaign.id)
    if existing is not None and not _is_stale(existing):
        await db.rollback()
        return existing, False
    if existing is not None:
        existing.status = "failed"
        existing.completed_at = _utcnow()
        existing.error_details = "Replaced by a new attempt."
        db.add(existing)
    job = await create_job(
        db, job_type=CLIP_COPY_JOB_TYPE, status="pending", campaign_id=campaign.id, client_id=campaign.client_id
    )
    origin = dict(campaign.origin or {})
    origin["copy_job_id"] = str(job.id)
    campaign.origin = origin
    db.add(campaign)
    await db.commit()
    return job, True


async def _complete(db: AsyncSession, job: Job) -> None:
    job.status = "complete"
    job.completed_at = _utcnow()
    job.error_details = None
    db.add(job)
    await db.commit()


async def _fail(db: AsyncSession, job: Job, message: str) -> None:
    try:
        await db.rollback()
    except Exception:  # pragma: no cover - best effort
        logger.warning("clip copy: rollback failed job=%s", job.id)
    job.status = "failed"
    job.completed_at = _utcnow()
    job.error_details = message
    db.add(job)
    await db.commit()


async def write_texts(db: AsyncSession, campaign_id: uuid.UUID, texts: dict[str, str]) -> list[str]:
    """Guarded column writes: only a column that is still empty. Returns the columns written."""
    written = []
    for platform, column_name in PLATFORM_TEXT_COLUMNS.items():
        text = texts.get(platform)
        if not text:
            continue
        column = getattr(Campaign, column_name)
        result = await db.execute(
            sa.update(Campaign)
            .where(Campaign.id == campaign_id, sa.or_(column.is_(None), column == ""))
            .values({column_name: text, "updated_at": _utcnow()})
        )
        if result.rowcount:
            written.append(column_name)
    return written


def _caption_beside_choices(leg_id: uuid.UUID, fmt: str, seed: dict, caption: str):
    """Write a video leg's caption when its content is the empty seed plus a cover or a trial."""
    text_only = CampaignPost.content
    for key in COVER_AND_TRIAL_KEYS:
        text_only = text_only.op("-", return_type=JSONB)(sa.bindparam(None, key, type_=sa.Text))
    return (
        sa.update(CampaignPost)
        .where(
            CampaignPost.id == leg_id, CampaignPost.post_format == fmt, text_only == seed,
            *not_being_published(wall_now()),
        )
        .values(
            content=CampaignPost.content.op("||", return_type=JSONB)(sa.type_coerce({"caption": caption}, JSONB)),
            updated_at=_utcnow(),
        )
    )


async def write_leg_captions(db: AsyncSession, campaign_id: uuid.UUID, texts: dict[str, str]) -> list[str]:
    """Fill each unpublished media leg's caption while it still holds its exact empty seed.

    Video legs (clips) and image legs (Post my media) alike: the seed is the
    empty content for the leg's format and number of selected items, so a
    caption or per-item text the user already wrote is never replaced.
    """
    written = []
    for leg in await list_campaign_posts_for_campaign(db, campaign_id):
        platform = leg.platform
        fmt = leg.post_format.value if hasattr(leg.post_format, "value") else leg.post_format
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        text = texts.get(platform)
        activity = publish_activity(leg)
        if (
            not text
            or (activity and activity.get("in_flight"))
            or status == CampaignPostStatus.published.value
            or not is_media_selection_format(fmt)
            or not media_text_supported(platform, fmt)
        ):
            continue
        refs = leg.media_refs if isinstance(getattr(leg, "media_refs", None), list) else []
        seed = validate_content(PostFormat(fmt), seed_content(platform, fmt, len(refs) or 1))
        if seed.get("caption", None) != "":
            continue
        content = validate_content(PostFormat(fmt), {**seed, "caption": text})
        result = await db.execute(
            sa.update(CampaignPost)
            .where(
                CampaignPost.id == leg.id,
                CampaignPost.post_format == fmt,
                # A dict compared with the JSONB column binds as JSONB once
                # (json.dumps plus a JSONB cast would encode it twice).
                CampaignPost.content == seed,
                *not_being_published(wall_now()),
            )
            .values(content=content, updated_at=_utcnow())
        )
        if not result.rowcount and is_single_video_format(platform, fmt):
            # Story 36-8a: a cover or a trial chosen before the text arrived is
            # not text. The caption is still written and the choice is kept,
            # as the row holds it now.
            result = await db.execute(_caption_beside_choices(leg.id, fmt, seed, content["caption"]))
        if result.rowcount:
            written.append(platform)
    return written


async def write_short_title(db: AsyncSession, campaign: Campaign) -> bool:
    """A Short made before its Campaign had a title gets it now, unless the person wrote one (Story 32-5)."""
    title = youtube_short.seed_for(campaign)["title"]
    if not title or youtube_short.PLATFORM not in ((campaign.origin or {}).get("platforms") or []):
        return False
    result = await db.execute(
        sa.update(CampaignPost)
        .where(
            CampaignPost.campaign_id == campaign.id, CampaignPost.platform == youtube_short.PLATFORM,
            CampaignPost.post_format == PostFormat.short, CampaignPost.content["title"].astext == "",
            *not_being_published(wall_now()),
        )
        .values(
            content=CampaignPost.content.op("||", return_type=JSONB)(sa.type_coerce({"title": title}, JSONB)),
            updated_at=_utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    return bool(result.rowcount)


_IMAGE_MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}


def _image_media_type(path: str) -> Optional[str]:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    return _IMAGE_MEDIA_TYPES.get(ext)


#: Largest image sent to the model (raw bytes; a provider takes about 5 MB base64).
MEDIA_IMAGE_MAX_BYTES = int(3.75 * 1024 * 1024)
#: Total raw bytes of the images sent with one request.
MEDIA_IMAGES_TOTAL_MAX_BYTES = 12 * 1024 * 1024


@dataclass
class MediaSource:
    """What the copy job sends for a media Campaign, with and without its images."""

    text: str
    images: list[dict]
    text_without_images: str


async def media_source(db: AsyncSession, campaign: Campaign) -> MediaSource:
    """The source text and the images shown to the model for a media Campaign.

    Reads the Campaign's media rows in upload order. Images are downloaded in
    order until ``MEDIA_IMAGES_SHOWN`` are kept; an image that cannot be read,
    is over ``MEDIA_IMAGE_MAX_BYTES`` or would pass ``MEDIA_IMAGES_TOTAL_MAX_BYTES``
    is left out, never failing the job. Every image keeps its number among the
    Campaign's images, so its alt text (as the user has it now) names the
    right image. An image that only serves as a video's cover is not one of
    the Campaign's images here (Story 36-8a).
    """
    result = await db.execute(
        sa.select(MediaItem)
        .where(MediaItem.campaign_id == campaign.id, MediaItem.media_type.in_(("image", "video")))
        .order_by(MediaItem.position, MediaItem.created_at)
    )
    items = list(result.scalars().all())
    image_items = [i for i in items if i.media_type == "image"]
    if image_items:
        posts = await list_campaign_posts_for_campaign(db, campaign.id)
        covers = cover_only_ids(image_items, posts, campaign.image_url)
        image_items = [i for i in image_items if str(i.id) not in covers]
    videos = sum(1 for i in items if i.media_type == "video")
    images: list[dict] = []
    shown: list[int] = []
    total = 0
    for number, item in enumerate(image_items, start=1):
        if len(images) >= MEDIA_IMAGES_SHOWN:
            break
        meta = item.meta if isinstance(item.meta, dict) else {}
        bucket, path = meta.get("storage_bucket"), meta.get("storage_path")
        media_type = _image_media_type(path) if isinstance(path, str) else None
        if not isinstance(bucket, str) or not isinstance(path, str) or media_type is None:
            continue
        try:
            data = await supabase_storage.download_file(bucket, path)
        except Exception as exc:  # noqa: BLE001 - an unreadable image is left out
            logger.warning("clip copy: media image not read campaign=%s: %s", campaign.id, type(exc).__name__)
            continue
        if not data or len(data) > MEDIA_IMAGE_MAX_BYTES or total + len(data) > MEDIA_IMAGES_TOTAL_MAX_BYTES:
            continue
        total += len(data)
        images.append({"data": data, "media_type": media_type})
        shown.append(number)
    alts = [(number, item.alt) for number, item in enumerate(image_items, start=1)]

    def text(with_images: bool) -> str:
        return build_media_source_text(
            campaign.brain_dump,
            image_count=len(image_items),
            video_count=videos,
            alts=alts,
            shown=shown if with_images else None,
        )

    return MediaSource(text=text(True), images=images, text_without_images=text(False))


async def run_clip_copy(job_id: uuid.UUID, db: AsyncSession, *, generate: Optional[GenerateFn] = None) -> None:
    """Draft the clip Campaign's texts. Idempotent: a re-run only fills what is still empty."""
    job = (await db.execute(sa.select(Job).where(Job.id == job_id))).scalar_one_or_none()
    if job is None:
        logger.error("clip copy: job %s not found", job_id)
        return
    if job.status in ("complete", "failed"):
        return
    # Atomic claim: only a pending job, or a running one whose worker was lost,
    # moves to in_progress; a second invocation of the same job stops here.
    now = _utcnow()
    claim = await db.execute(
        sa.update(Job)
        .where(
            Job.id == job_id,
            sa.or_(
                Job.status == "pending",
                sa.and_(Job.status == "in_progress", Job.started_at < now - STALE_COPY_JOB),
            ),
        )
        .values(status="in_progress", started_at=now, attempt_count=Job.attempt_count + 1)
    )
    await db.commit()
    if not claim.rowcount:
        logger.info("clip copy: job %s already claimed", job_id)
        return
    job.status = "in_progress"
    job.started_at = now

    campaign = (
        await db.execute(sa.select(Campaign).where(Campaign.id == job.campaign_id))
    ).scalar_one_or_none() if job.campaign_id else None
    if campaign is None or not is_copy_job_campaign(campaign):
        await _fail(db, job, FAILURE_MESSAGE)
        return
    if not chosen_text_columns(campaign):
        # Only YouTube was chosen, and nothing writes a text for it (Story 32-5).
        await _complete(db, job)
        return
    client = (await db.execute(sa.select(Client).where(Client.id == campaign.client_id))).scalar_one_or_none()
    bvp = client.brand_voice_profile if client else None
    samples = client.voice_samples if client and isinstance(client.voice_samples, list) else None

    try:
        from app.services.generation import _llm_with_retry

        fn = generate or get_copy_generator()
        fallback: Optional[str] = None
        if is_media_campaign(campaign):
            media = await media_source(db, campaign)
            source, extra = media.text, {"source_mode": SOURCE_MODE_MEDIA}
            if media.images:
                extra["images"] = media.images
                fallback = media.text_without_images
        else:
            source, extra = campaign.brain_dump, {"source_mode": SOURCE_MODE_CLIP_TRANSCRIPT}
        try:
            social = await _llm_with_retry(
                fn, source, bvp, 0, generation_mode="generate", voice_samples=samples, **extra,
            )
        except Exception as exc:
            if fallback is None:
                raise
            # The provider refused the request with images: write once more from
            # the note and the brand voice alone.
            logger.warning("clip copy: job %s retrying without images: %s", job_id, type(exc).__name__)
            extra.pop("images", None)
            social = await _llm_with_retry(
                fn, fallback, bvp, 0, generation_mode="generate", voice_samples=samples, **extra,
            )
        if not isinstance(social, dict):
            raise ValueError("clip copy: provider returned no posts")
        # Only the platforms the user chose get text: an unchosen platform
        # never receives a text-only post (Story 31.12).
        texts = {
            platform: fit_text(platform, social.get(column))
            for platform, column in chosen_text_columns(campaign).items()
        }
        if not any(texts.values()):
            raise ValueError("clip copy: provider returned empty posts")
        written = await write_texts(db, campaign.id, texts)
        # Legs take the column's current value: the drafted text, or the
        # user's own text when they wrote it while the draft ran. The row lock
        # also holds the status still: the user may have approved meanwhile.
        fresh = (
            await db.execute(
                sa.select(Campaign)
                .where(Campaign.id == campaign.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        current = {p: getattr(fresh, c) or "" for p, c in PLATFORM_TEXT_COLUMNS.items()}
        captions = await write_leg_captions(db, campaign.id, current)
        titled = await write_short_title(db, fresh)
        if written or captions or titled:
            # Story 34-24 (D5): drafted text is a content edit like any other.
            return_to_review(db, fresh)
        await _complete(db, job)
        logger.info("clip copy: campaign %s drafted", campaign.id)
    except Exception as exc:
        logger.warning("clip copy: job %s failed: %s", job_id, type(exc).__name__)
        await _fail(db, job, FAILURE_MESSAGE)
