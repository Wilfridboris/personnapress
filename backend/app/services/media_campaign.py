"""Post my media: plan where staged files can go, then make a social-only Campaign (Story 34-30, batch 10).

``plan_media`` is pure: for each connected social platform it lists the
formats the staged files fit (best first), the chosen one, whether the
platform can still take the post text alone, and a plain reason when nothing
fits. Format choice follows the clip planner's order and the same rules the
media selection PUT and the publish gate enforce:

- One video: the platform's publishable video formats (Reel, then Video, then
  Story, ``clip_campaign.video_format_candidates``), each checked against the
  constraint-map with the video's verified facts (``fits_for_meta``).
- Images only: one image is a Post (the Campaign's featured image) or a
  Story; two or more are a Carousel or a Multi-image post. Counts come from
  ``MEDIA_COUNT_RANGES`` and file types blocked at publish (WebP on LinkedIn
  Multi-image, on a Facebook Story and in a Threads Carousel) do not fit.
- Images and videos together, or several videos: a format whose ordered
  selection may mix them (the Threads Carousel), each video checked against
  that format's video rules.

``create_media_campaign`` mirrors ``clip_campaign.create_campaign_from_clip``:
copy every staged file to the Campaign's normal paths first (outside the
transaction), then reserve the Campaign under the monthly limit, create the
Campaign, media rows, legs and copy job, and commit once. Any failure rolls
back and deletes the copies. The staged files are deleted after the commit.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

import httpx
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.campaign_posts import set_media_selection, set_post_format
from app.db.repositories.jobs import create_job
from app.db.repositories.media_items import lock_campaign_media
from app.db.repositories.models import Campaign, Job, MediaItem, PostFormat
from app.integrations import supabase_storage
from app.schemas.content_schemas import validate_content
from app.schemas.media_campaign import NOTE_MAX_CHARS
from app.services import media_staging, video_assets
from app.services.clipping.clip_campaign import (
    CLIP_COPY_JOB_TYPE,
    TEXT_POST_PLATFORMS,
    video_format_candidates,
)
from app.services.clipping.clip_copy import ORIGIN_MEDIA, seed_content
from app.services.media_staging import StagedFile
from app.services.platform_limits import media_count_range
from app.services.post_formats import (
    MIXED_MEDIA_PAIRS,
    VALID_FORMATS_BY_PLATFORM,
    format_display_name,
    is_format_publishable,
    is_format_valid,
    is_single_video_format,
    media_post_subject,
    platform_display_name,
    selection_media_types,
)
from app.services.pre_publish_validation import (
    facebook_story_image_format_violations,
    linkedin_image_format_violations,
    threads_carousel_image_violations,
)
from app.services.video_assets import fits_for_meta
from app.services.video_constraints import VIDEO_CONSTRAINTS

logger = logging.getLogger(__name__)

#: Read timeout of one server-side copy: an image, and a video (up to the upload cap, copied on the server).
SHORT_COPY_READ_WAIT = 60.0
LONG_COPY_READ_WAIT = 300.0
#: The whole batch of copies must finish within this time, else 503 and every copy is removed.
COPY_TOTAL_SECONDS = 600.0

#: Image formats in preference order, by how many images there are.
SINGLE_IMAGE_FORMATS: tuple[str, ...] = (PostFormat.feed.value, PostFormat.story.value)
MULTI_IMAGE_FORMATS: tuple[str, ...] = (PostFormat.carousel.value, PostFormat.multi_image.value)


class MediaCampaignRefused(Exception):
    """A plain refusal: ``code`` for the API, ``status`` the HTTP status."""

    def __init__(self, code: str, message: str, status: int = 422, tokens: Optional[list[str]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        #: For ``STAGED_FILE_EXPIRED``: the exact token strings whose staged file is gone.
        self.tokens = list(tokens or [])


NO_MEDIA_PLATFORM = (
    "Choose at least one platform that takes this media. A Campaign made from your media always carries it."
)
PLATFORM_NOT_CONNECTED = "One of the chosen platforms is not connected for this Client. Reload and choose again."
FORMAT_NOT_FITTING = "{label} cannot post this media as {format}. Choose one of the formats listed."
TEXT_ONLY_UNAVAILABLE = "{label} needs a picture or a video for every post, so it cannot take the post text alone."
TEXT_ONLY_WHEN_MEDIA_FITS = "{label} takes this media. Choose a format for it, or leave it out."
CHOSEN_TWICE = "{label} is chosen twice. Choose it once, with the media or as text only."
STORAGE_UNAVAILABLE = "We could not attach your media right now. Try again in a moment."


# ── Plan (pure) ──────────────────────────────────────────────────────────────


@dataclass
class PlatformRow:
    platform: str
    label: str
    chosen_format: Optional[str]
    formats: list[dict] = field(default_factory=list)  # [{post_format, label}], best first
    text_only: bool = False
    reason: Optional[str] = None

    def as_dict(self) -> dict:
        return {
            "platform": self.platform,
            "label": self.label,
            "chosen_format": self.chosen_format,
            "formats": list(self.formats),
            "text_only": self.text_only,
            "reason": self.reason,
        }


@dataclass
class MediaPlan:
    rows: list[PlatformRow] = field(default_factory=list)
    unconnected: list[dict] = field(default_factory=list)  # [{platform, label}]

    def row(self, platform: str) -> Optional[PlatformRow]:
        return next((r for r in self.rows if r.platform == platform), None)


def _available(platform: str, fmt: str) -> bool:
    return is_format_valid(platform, fmt) and is_format_publishable(platform, fmt)


def _count_reason(platform: str, fmt: str, count: int) -> Optional[str]:
    """Why ``count`` items do not fit a ranged format, else None."""
    count_range = media_count_range(platform, fmt)
    if count_range is None or count_range.contains(count):
        return None
    subject = media_post_subject(platform, fmt)
    noun = "items" if (platform, fmt) in MIXED_MEDIA_PAIRS else "images"
    if count_range.min_items == count_range.max_items:
        word = "one image" if count_range.max_items == 1 else f"{count_range.max_items} {noun}"
        return f"{subject} needs exactly {word}."
    if count > count_range.max_items:
        return f"{subject} can have at most {count_range.max_items} {noun}."
    return f"{subject} needs between {count_range.min_items} and {count_range.max_items} {noun}."


def clock(seconds: float, *, round_up: bool = False) -> str:
    """A length as a clock: "6:10", "0:20", "1:02:05" (rounded up for a length over a maximum)."""
    total = int(math.ceil(seconds - 1e-9) if round_up else math.floor(seconds + 1e-9))
    hours, rest = divmod(max(0, total), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _length_reason(platform: str, fmt: str, facts: Optional[dict]) -> Optional[str]:
    """The short length sentence, "this video is 6:10; Threads takes up to 5:00.", else None."""
    entry = VIDEO_CONSTRAINTS.get((platform, fmt))
    duration = (facts or {}).get("duration_seconds")
    if entry is None or not isinstance(duration, (int, float)) or duration <= 0:
        return None
    label = platform_display_name(platform)
    high, low = entry.max_duration_seconds, entry.min_duration_seconds
    if high is not None and duration > high + 1e-6:
        return f"this video is {clock(duration, round_up=True)}; {label} takes up to {clock(high)}."
    if low is not None and duration < low - 1e-6:
        return f"this video is {clock(duration)}; {label} needs at least {clock(low, round_up=True)}."
    return None


def _video_reason(platform: str, fmt: str, facts: Optional[dict]) -> Optional[str]:
    """Why a video does not fit ``(platform, fmt)``, from the constraint-map, else None.

    The fit messages come from ``validate_video``; a length outside the
    format's range is said as a short clock sentence (the most common reason).
    """
    if (platform, fmt) not in VIDEO_CONSTRAINTS:
        return "Video rules for this format are not recorded yet."
    fit = fits_for_meta(facts, [(platform, fmt)])
    if not fit:
        return "This video could not be checked."
    entry = fit[0]
    if entry["blocker"]:
        return entry["blocker"]
    if not entry["fits"]:
        return _length_reason(platform, fmt, facts) or " ".join(entry["messages"])
    return None


def _image_type_reason(platform: str, fmt: str, urls: list[str]) -> Optional[str]:
    """File types the publish gate blocks for this format (never converted), else None."""
    messages: list[str] = []
    if platform == "linkedin" and fmt == PostFormat.multi_image.value:
        messages = linkedin_image_format_violations(urls)
    elif platform == "facebook_page" and fmt == PostFormat.story.value:
        messages = facebook_story_image_format_violations(urls)
    elif platform == "threads" and fmt == PostFormat.carousel.value:
        messages = threads_carousel_image_violations(urls)
    return messages[0] if messages else None


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _shape_reason(label: str, images: int, videos: int, has_video_formats: bool) -> str:
    """The reason when the platform has no format at all for this mix of files."""
    if videos == 0:
        if images == 1:
            return f"{label} does not take an image post yet."
        return f"you added {_count(images, 'image')}; {label} takes one image per post."
    if images == 0 and videos == 1:
        return f"{label} does not take a video post yet." if not has_video_formats else ""
    if images == 0:
        return f"you added {_count(videos, 'video')}; {label} takes one video per post."
    return (
        f"you added {_count(images, 'image')} and {_count(videos, 'video')}; "
        f"{label} does not mix images and videos in one post."
    )


def _candidates(platform: str, files: list[StagedFile]) -> list[str]:
    images = [f for f in files if f.is_image]
    videos = [f for f in files if f.is_video]
    if len(videos) == 1 and not images:
        return video_format_candidates(platform)
    if videos:
        return [
            fmt for (p, fmt) in sorted(MIXED_MEDIA_PAIRS)
            if p == platform and _available(platform, fmt)
        ]
    order = SINGLE_IMAGE_FORMATS if len(images) == 1 else MULTI_IMAGE_FORMATS
    return [fmt for fmt in order if _available(platform, fmt)]


def _fit_reason(platform: str, fmt: str, files: list[StagedFile]) -> Optional[str]:
    """None when ``files`` (in order) fit ``(platform, fmt)``, else the plain reason."""
    allowed = selection_media_types(platform, fmt)
    kinds = {f.kind for f in files}
    if fmt == PostFormat.feed.value:
        # A Post carries the Campaign's one featured image.
        return None if kinds == {"image"} and len(files) == 1 else "A post takes one image."
    if not kinds <= allowed:
        return f"{media_post_subject(platform, fmt)} takes {'a video' if allowed == {'video'} else 'images'} only."
    if is_single_video_format(platform, fmt):
        if len(files) != 1:
            return f"{media_post_subject(platform, fmt)} needs exactly one video."
        return _video_reason(platform, fmt, files[0].video)
    reason = _count_reason(platform, fmt, len(files))
    if reason:
        return reason
    if len(files) == 1 and files[0].is_video:
        # A Story that takes one image or one video.
        return _video_reason(platform, fmt, files[0].video)
    urls = [(f.url or "") if f.is_image else "" for f in files]
    reason = _image_type_reason(platform, fmt, urls)
    if reason:
        return reason
    for index, f in enumerate(files, start=1):
        if f.is_video:
            video = _video_reason(platform, fmt, f.video)
            if video:
                return f"Video {index}: {video}" if len(files) > 1 else video
    return None


def plan_media(connected: list[str], files: list[StagedFile]) -> MediaPlan:
    """One row per connected social platform (platform map order), plus the unconnected ones."""
    plan = MediaPlan()
    connected_set = set(connected)
    images = sum(1 for f in files if f.is_image)
    videos = sum(1 for f in files if f.is_video)
    for platform in VALID_FORMATS_BY_PLATFORM:
        label = platform_display_name(platform)
        if platform not in connected_set:
            plan.unconnected.append({"platform": platform, "label": label})
            continue
        candidates = _candidates(platform, files)
        fitting: list[str] = []
        reasons: list[str] = []
        for fmt in candidates:
            reason = _fit_reason(platform, fmt, files)
            if reason is None:
                fitting.append(fmt)
            else:
                reasons.append(reason)
        text_only = platform in TEXT_POST_PLATFORMS
        if fitting:
            plan.rows.append(
                PlatformRow(
                    platform=platform,
                    label=label,
                    chosen_format=fitting[0],
                    formats=[{"post_format": fmt, "label": format_display_name(fmt)} for fmt in fitting],
                    text_only=text_only,
                    reason=None,
                )
            )
            continue
        if reasons:
            reason = reasons[0]
        else:
            reason = _shape_reason(label, images, videos, bool(video_format_candidates(platform)))
        if reason and not reason.startswith(label):
            reason = f"{label}: {reason}"
        plan.rows.append(
            PlatformRow(platform=platform, label=label, chosen_format=None, formats=[], text_only=text_only, reason=reason)
        )
    return plan


# ── Choice check (pure) ──────────────────────────────────────────────────────


@dataclass
class MediaChoice:
    selected: list[dict]  # [{platform, post_format}]: gets the media
    text_only: list[str]  # platforms that get the post text alone

    def platforms(self) -> list[str]:
        return [c["platform"] for c in self.selected] + list(self.text_only)


def apply_choice(plan: MediaPlan, platforms: list[dict], text_only: list[str]) -> MediaChoice:
    """Revalidate the browser's choice against the plan built from the tokens and connections."""
    selected: list[dict] = []
    seen: set[str] = set()
    for choice in platforms:
        platform, fmt = choice.get("platform"), choice.get("post_format")
        row = plan.row(platform) if isinstance(platform, str) else None
        if row is None:
            raise MediaCampaignRefused("PLATFORM_NOT_CONNECTED", PLATFORM_NOT_CONNECTED)
        if platform in seen:
            raise MediaCampaignRefused("PLATFORM_CHOSEN_TWICE", CHOSEN_TWICE.format(label=row.label))
        if fmt not in {f["post_format"] for f in row.formats}:
            raise MediaCampaignRefused(
                "FORMAT_DOES_NOT_FIT",
                FORMAT_NOT_FITTING.format(label=row.label, format=format_display_name(str(fmt or "")).lower() or "that"),
            )
        seen.add(platform)
        selected.append({"platform": platform, "post_format": fmt})
    texts: list[str] = []
    for platform in text_only:
        row = plan.row(platform) if isinstance(platform, str) else None
        if row is None:
            raise MediaCampaignRefused("PLATFORM_NOT_CONNECTED", PLATFORM_NOT_CONNECTED)
        if platform in seen:
            raise MediaCampaignRefused("PLATFORM_CHOSEN_TWICE", CHOSEN_TWICE.format(label=row.label))
        if row.formats:
            # Text alone is offered only where the media does not fit.
            raise MediaCampaignRefused("TEXT_ONLY_UNAVAILABLE", TEXT_ONLY_WHEN_MEDIA_FITS.format(label=row.label))
        if not row.text_only:
            raise MediaCampaignRefused("TEXT_ONLY_UNAVAILABLE", TEXT_ONLY_UNAVAILABLE.format(label=row.label))
        seen.add(platform)
        texts.append(platform)
    if not selected:
        raise MediaCampaignRefused("NO_MEDIA_PLATFORM", NO_MEDIA_PLATFORM)
    return MediaChoice(selected=selected, text_only=texts)


# ── Create ───────────────────────────────────────────────────────────────────


@dataclass
class _Copy:
    file: StagedFile
    item_id: uuid.UUID
    bucket: str
    path: str


def _destination(campaign_id: uuid.UUID, client_id: uuid.UUID, f: StagedFile) -> _Copy:
    item_id = uuid.uuid4()
    if f.is_image:
        # The media pool's normal path (``routers.images.store_validated_image``).
        path = f"{client_id}/{uuid.uuid4()}_{media_staging.image_suffix(f.path)}"
        return _Copy(file=f, item_id=item_id, bucket=media_staging.IMAGE_BUCKET, path=path)
    container = os.path.splitext(f.path)[1].lstrip(".") or "mp4"
    return _Copy(
        file=f, item_id=item_id, bucket=video_assets.VIDEO_BUCKET,
        path=video_assets.object_path(campaign_id, item_id, container),
    )


async def _delete_copies(copies: list[_Copy]) -> None:
    for c in copies:
        await media_staging.delete_staged_object(c.bucket, c.path)


async def _cleanup(copies: list[_Copy]) -> None:
    """Delete copies even while the request is being cancelled (shielded, best effort)."""
    if not copies:
        return
    try:
        await asyncio.shield(_delete_copies(list(copies)))
    except asyncio.CancelledError:
        pass  # the shielded delete keeps running


async def _copy_one(c: _Copy) -> None:
    timeout = LONG_COPY_READ_WAIT if c.file.is_video else SHORT_COPY_READ_WAIT
    try:
        await supabase_storage.copy_object(c.file.bucket, c.file.path, c.bucket, c.path, timeout=timeout)
    except httpx.ReadTimeout:
        # Storage may have finished the copy after the read timed out: keep it if it is there.
        try:
            info = await supabase_storage.object_info(c.bucket, c.path)
        except Exception:  # noqa: BLE001 - treat as not there
            info = None
        if info is None:
            raise


async def copy_staged_files(copies: list[_Copy]) -> None:
    """Copy each staged object to its Campaign path, within ``COPY_TOTAL_SECONDS``.

    On any failure (a storage error, the time bound, a cancelled request)
    every copy made so far, and the one in flight, is deleted. A missing
    staged object does not stop the others being checked: the 410 names every
    token whose file is gone.
    """
    done: list[_Copy] = []
    current: Optional[_Copy] = None
    missing: list[str] = []
    try:
        async with asyncio.timeout(COPY_TOTAL_SECONDS):
            for c in copies:
                current = c
                try:
                    await _copy_one(c)
                except supabase_storage.StorageObjectMissing:
                    missing.append(c.file.token)
                    current = None
                    continue
                done.append(c)
                current = None
    except BaseException as exc:
        await _cleanup(done + ([current] if current is not None else []))
        if isinstance(exc, supabase_storage.StorageNotConfigured):
            raise MediaCampaignRefused("STORAGE_UNAVAILABLE", STORAGE_UNAVAILABLE, 503) from exc
        if isinstance(exc, (httpx.HTTPError, RuntimeError, TimeoutError)):
            logger.warning("media campaign copy failed: %s", type(exc).__name__)
            raise MediaCampaignRefused("STORAGE_UNAVAILABLE", STORAGE_UNAVAILABLE, 503) from exc
        raise
    if missing:
        await _cleanup(done)
        raise MediaCampaignRefused("STAGED_FILE_EXPIRED", media_staging.EXPIRED_MESSAGE, 410, tokens=missing)


# ── Idempotent create ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ExistingMediaCampaign:
    campaign_id: uuid.UUID
    job_id: Optional[uuid.UUID]


def staged_ids(files: list[StagedFile]) -> list[str]:
    """The batch's staged ids, sorted: stored on ``origin.staged_ids``."""
    return sorted(f.staged_id for f in files)


async def lock_media_create(db: AsyncSession, client_id: uuid.UUID) -> None:
    """Serialize "Post my media" creates of one Client for the rest of this transaction.

    A double click, two tabs or a retry after a lost response then sees the
    Campaign the first request made instead of copying the files again.
    """
    await db.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"media_campaign_create:{client_id}"},
    )


async def find_existing_media_campaign(
    db: AsyncSession, client_id: uuid.UUID, ids: list[str]
) -> Optional[ExistingMediaCampaign]:
    """A media Campaign of this Client already holding any of these staged ids, else None."""
    if not ids:
        return None
    holds_any = Campaign.origin["staged_ids"].has_any(sa.cast(postgresql.array(ids), postgresql.ARRAY(sa.Text)))
    result = await db.execute(
        sa.select(Campaign.id, Campaign.origin)
        .where(Campaign.client_id == client_id, Campaign.origin["type"].astext == ORIGIN_MEDIA, holds_any)
        .order_by(Campaign.created_at)
        .limit(1)
    )
    row = result.first()
    if row is None:
        return None
    origin = row[1] if isinstance(row[1], dict) else {}
    try:
        job_id = uuid.UUID(str(origin.get("copy_job_id"))) if origin.get("copy_job_id") else None
    except ValueError:
        job_id = None
    if job_id is None:
        # Never expected (the job id is written in the same commit); fall back to its latest copy job.
        job_id = (
            await db.execute(
                sa.select(Job.id).where(Job.campaign_id == row[0], Job.job_type == CLIP_COPY_JOB_TYPE)
                .order_by(Job.created_at.desc()).limit(1)
            )
        ).scalar_one_or_none()
    return ExistingMediaCampaign(campaign_id=row[0], job_id=job_id)


@dataclass
class CreatedMediaCampaign:
    campaign: Campaign
    job_id: uuid.UUID
    choice: MediaChoice


def _video_meta(c: _Copy) -> dict:
    facts = dict(c.file.video or {})
    container = os.path.splitext(c.path)[1].lstrip(".")
    mime = "video/quicktime" if container == "mov" else "video/mp4"
    meta = {
        **facts,
        "status": video_assets.STATUS_READY,
        "storage_bucket": video_assets.VIDEO_BUCKET,
        "storage_path": c.path,
        "filename": video_assets.clean_filename(c.file.name or f"video.{container}"),
        "mime_type": mime,
        "source": {"type": ORIGIN_MEDIA},
    }
    for transient in ("expires_at", "declared_bytes", "pending_delete_path", "etag"):
        meta.pop(transient, None)
    return meta


async def create_media_campaign(
    db: AsyncSession,
    *,
    client_id: uuid.UUID,
    connected: list[str],
    files: list[StagedFile],
    choice: MediaChoice,
    note: str,
    reserve: Optional[Callable[[], Awaitable[None]]] = None,
) -> CreatedMediaCampaign:
    """Copy the staged files and create the Campaign, media rows, legs and copy job; commit once.

    ``files`` are verified ready tokens in upload order and ``choice`` was
    revalidated against the plan. ``reserve`` is the monthly Campaign gate
    (``check_campaign_limit``, which locks the subscription row): it runs
    AFTER the storage copies, inside the transaction, so that lock is never
    held across a network call. Any failure after the copies (a gate refusal,
    a database error, a cancelled request) rolls back and deletes the copies.
    After the commit the staged files are deleted (best effort).
    """
    if not choice.selected:
        raise MediaCampaignRefused("NO_MEDIA_PLATFORM", NO_MEDIA_PLATFORM)
    campaign_id = uuid.uuid4()
    copies = [_destination(campaign_id, client_id, f) for f in files]

    await copy_staged_files(copies)

    committed = False
    try:
        if reserve is not None:
            await reserve()
        chosen = choice.platforms()
        campaign = Campaign(
            id=campaign_id,
            client_id=client_id,
            brain_dump=note,
            status="pending_approval",
            campaign_type="social_only",
            skip_image=True,
            generation_mode="generate",
            # Connected platforms not chosen are left out of this Campaign
            # (Story 34-20), so their cards read "Not included".
            excluded_platforms=[p for p in connected if p in VALID_FORMATS_BY_PLATFORM and p not in chosen],
            origin={
                "type": ORIGIN_MEDIA,
                # The platforms that get a post; the copy job writes these only.
                "platforms": chosen,
                "item_count": len(files),
                # Idempotency: a repeat create with any of these files returns this Campaign.
                "staged_ids": staged_ids(files),
            },
        )
        db.add(campaign)
        await db.flush()

        await lock_campaign_media(db, campaign_id)
        items: list[MediaItem] = []
        for position, c in enumerate(copies):
            if c.file.is_image:
                item = MediaItem(
                    id=c.item_id, campaign_id=campaign_id, client_id=client_id,
                    url=supabase_storage.public_object_url(c.bucket, c.path), alt=None, media_type="image",
                    position=position,
                    meta={"storage_bucket": c.bucket, "storage_path": c.path, "source": {"type": ORIGIN_MEDIA}},
                )
            else:
                item = MediaItem(
                    id=c.item_id, campaign_id=campaign_id, client_id=client_id,
                    url=supabase_storage.public_object_url(c.bucket, c.path), alt=None, media_type="video",
                    position=position, meta=_video_meta(c),
                )
            db.add(item)
            items.append(item)
        await db.flush()

        for sel in choice.selected:
            platform, fmt = sel["platform"], sel["post_format"]
            row = await set_post_format(
                db, campaign_id=campaign_id, client_id=client_id, platform=platform, post_format=fmt, commit=False,
            )
            if fmt == PostFormat.feed.value:
                # A Post publishes the Campaign's featured image (the one image).
                image = next(i for i in items if i.media_type == "image")
                campaign.image_url = image.url
                db.add(row)
                continue
            allowed = selection_media_types(platform, fmt)
            refs = [i for i in items if i.media_type in allowed]
            if is_single_video_format(platform, fmt):
                refs = refs[:1]
            # The same rules the selection PUT applies, checked again here.
            if not refs or any(i.media_type not in allowed for i in refs):
                raise RuntimeError(f"{platform} {fmt} does not take this media")
            content = validate_content(PostFormat(fmt), seed_content(platform, fmt, len(refs)))
            set_media_selection(row, media_refs=[str(i.id) for i in refs], content=content)
            db.add(row)

        job = await create_job(
            db, job_type=CLIP_COPY_JOB_TYPE, status="pending", campaign_id=campaign_id, client_id=client_id,
        )
        campaign.origin = {**campaign.origin, "copy_job_id": str(job.id)}
        db.add(campaign)
        await db.commit()
        committed = True
    finally:
        if not committed:
            # Also on a cancelled request (BaseException): never leave a copy behind.
            try:
                await db.rollback()
            finally:
                await _cleanup(copies)
    await media_staging.delete_staged_files(files)
    return CreatedMediaCampaign(campaign=campaign, job_id=job.id, choice=choice)


__all__ = [
    "ExistingMediaCampaign",
    "MediaCampaignRefused",
    "MediaChoice",
    "MediaPlan",
    "NOTE_MAX_CHARS",
    "ORIGIN_MEDIA",
    "apply_choice",
    "create_media_campaign",
    "find_existing_media_campaign",
    "lock_media_create",
    "plan_media",
    "seed_content",
]
