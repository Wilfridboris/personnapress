"""Clip to Campaign (Epic 31, Story 31.10).

An exported, fresh clip becomes an ordinary social-only Campaign: the export
object is copied into the Campaign's video path, registered as a ready Video
Asset (29.2), and every connected platform with a publishable video format the
clip fits gets that format selected with the video. Since Story 31.12 the user
ticks the platforms in the confirm step (``apply_selection``): video platforms
the clip fits, and optionally platforms it does not fit as text only. Post text is drafted
afterwards by the ``clip_copy_generation`` job (``workers/clip_copy.py``) from
the clip's transcript through the existing social generation prompt.

Video formats are DERIVED from ``post_formats`` data at run time
(``SINGLE_VIDEO_PAIRS``, ``VIDEO_OR_IMAGE_PAIRS``, ``PUBLISHABLE_FORMATS_BY_PLATFORM``)
and the 29.1 constraint-map, never from a platform list here, so a new video
pair (Threads video in 29.10, the YouTube Short in 32-5) is picked up when
it is registered. When a platform has several, ``CLIP_FORMAT_PREFERENCE``
decides (vertical short-form first).

Ordering, so a failure leaves nothing behind:
1. Lock the clip row (serializes concurrent clicks; a linked clip answers 409
   with its Campaign id), check the clip and the plan gates, plan platforms.
2. Copy the export object to the Campaign path chosen up front (outside the
   database transaction; the clip lock is held so a second click waits). A
   failed copy leaves no row and no object.
3. Create the Campaign, the Video Asset row, the legs and the job, link the
   clip, and commit once. Any failure rolls back and deletes the copied object.
4. The caller starts the generation job after the commit.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.campaign_posts import set_media_selection, set_post_format
from app.db.repositories.jobs import create_job
from app.db.repositories.media_items import lock_campaign_media
from app.db.repositories.models import Campaign, Clip, ClipStatus, MediaItem, PostFormat, utcnow
from app.db.repositories.platform_connections import get_connections_for_client
from app.db.repositories.source_transcripts import load_transcript
from app.integrations import supabase_storage
from app.integrations.generation_prompts import build_clip_source_text
from app.schemas.content_schemas import validate_content
from app.services import video_assets, youtube_short
from app.services.clipping import clip_export
from app.services.clipping.sentences import join_words
from app.services.post_formats import (
    PUBLISHABLE_FORMATS_BY_PLATFORM,
    SINGLE_VIDEO_PAIRS,
    VALID_FORMATS_BY_PLATFORM,
    VIDEO_OR_IMAGE_PAIRS,
    format_phrase,
    is_format_publishable,
    platform_display_name,
    selection_media_types,
)
from app.services.video_assets import fits_for_meta
from app.services.video_constraints import VIDEO_CONSTRAINTS

logger = logging.getLogger(__name__)

#: ``jobs.job_type`` of the post text draft for a clip Campaign.
CLIP_COPY_JOB_TYPE = "clip_copy_generation"

#: ``campaigns.origin["type"]`` for a Campaign made from a clip.
ORIGIN_CLIP = "clip"

#: Format preference when a platform offers several video formats: vertical
#: short-form first (Reel), then a feed video post, then a Story. A format not
#: listed here ranks after these, in ``VALID_FORMATS_BY_PLATFORM`` order.
CLIP_FORMAT_PREFERENCE: tuple[str, ...] = (
    PostFormat.reel.value,
    PostFormat.video.value,
    PostFormat.story.value,
)


class ClipCampaignRefused(Exception):
    """A plain refusal: ``code`` for the API, ``status`` the HTTP status, ``campaign_id`` when linked."""

    def __init__(self, code: str, message: str, status: int = 409, *, campaign_id: Optional[uuid.UUID] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.campaign_id = campaign_id


NOT_EXPORTED = "Export this clip before making a Campaign from it."
EXPORT_STALE = "This clip changed after its export. Export it again, then make the Campaign."
DISCARDED = "This clip is discarded. Restore it before making a Campaign from it."
ALREADY_LINKED = "This clip already has a Campaign. Open that Campaign instead."
EXPORT_MISSING = "We could not find this clip's exported video. Export it again."
STORAGE_UNAVAILABLE = "We could not attach the video right now. Try again in a moment."
NO_VIDEO_PLATFORM = (
    "None of the connected platforms can take this video. Connect a platform that publishes video, "
    "or check the reasons listed."
)
NO_PLATFORM_SELECTED = "Choose at least one platform for this Campaign."
NO_VIDEO_PLATFORM_SELECTED = (
    "Choose at least one platform that takes this video. A Campaign made from a clip always carries its video."
)
PLATFORM_NOT_CONNECTED = "One of the chosen platforms is not connected for this Client. Reload and choose again."
TEXT_ONLY_UNAVAILABLE = "{label} needs a picture or a video for every post, so it cannot take the post text alone."


def text_only_unavailable(platform: str, label: str) -> str:
    return youtube_short.NO_TEXT_ALONE if platform == youtube_short.PLATFORM else TEXT_ONLY_UNAVAILABLE.format(label=label)


#: Platforms whose feed post publishes with text alone (Story 31.12). A
#: connected platform the clip does not fit may be chosen "text only" when it
#: is listed here; Instagram needs a picture or a video for every post.
TEXT_POST_PLATFORMS: frozenset[str] = frozenset({"x", "linkedin", "facebook_page", "threads"})


# ── Platform plan (pure) ─────────────────────────────────────────────────────


@dataclass
class PlatformPlan:
    selected: list[dict] = field(default_factory=list)  # {platform, post_format, label}: gets the video
    skipped: list[dict] = field(default_factory=list)  # {platform, label, reason, text_only}: no video
    #: Story 31.12: skipped platforms the user chose to get the post text alone.
    text_only: list[dict] = field(default_factory=list)  # {platform, label, reason, text_only}

    def platforms(self) -> list[str]:
        """Every platform that gets a post in the Campaign (video first, then text only)."""
        return [p["platform"] for p in self.selected] + [p["platform"] for p in self.text_only]


def _preference_rank(post_format: str, platform: str) -> tuple[int, int]:
    order = [f.value for f in VALID_FORMATS_BY_PLATFORM.get(platform, [])]
    pref = CLIP_FORMAT_PREFERENCE.index(post_format) if post_format in CLIP_FORMAT_PREFERENCE else len(CLIP_FORMAT_PREFERENCE)
    return pref, order.index(post_format) if post_format in order else len(order)


def video_format_candidates(
    platform: str,
    *,
    single_video_pairs=None,
    video_or_image_pairs=None,
) -> list[str]:
    """The publishable formats of ``platform`` that take a video, best first (derived from data)."""
    pairs = set(single_video_pairs if single_video_pairs is not None else SINGLE_VIDEO_PAIRS)
    pairs |= set(video_or_image_pairs if video_or_image_pairs is not None else VIDEO_OR_IMAGE_PAIRS)
    formats = [fmt for (p, fmt) in pairs if p == platform and is_format_publishable(platform, fmt)]
    return sorted(set(formats), key=lambda fmt: _preference_rank(fmt, platform))


def video_capable_platforms(*, single_video_pairs=None, video_or_image_pairs=None) -> list[str]:
    """Every social platform with at least one publishable video format, in the platform map order."""
    return [
        p for p in VALID_FORMATS_BY_PLATFORM
        if video_format_candidates(p, single_video_pairs=single_video_pairs, video_or_image_pairs=video_or_image_pairs)
    ]


def plan_platforms(connected: list[str], video: dict, **pairs) -> PlatformPlan:
    """Choose one video format per connected social platform the clip fits; record why others are skipped.

    ``video`` is the export's verified facts (29.2 shape, ``status="ready"``);
    fit is ``validate_video`` through ``fits_for_meta``. A blocked format
    (``video_format_blocker``) never counts as a fit.
    """
    plan = PlatformPlan()
    connected_set = set(connected)
    for platform in VALID_FORMATS_BY_PLATFORM:
        if platform not in connected_set:
            continue
        label = platform_display_name(platform)
        candidates = video_format_candidates(platform, **pairs)
        if not candidates:
            plan.skipped.append(
                {
                    "platform": platform,
                    "label": label,
                    "reason": f"{label} does not take a video post yet.",
                    "text_only": platform in TEXT_POST_PLATFORMS,
                }
            )
            continue
        reasons: list[str] = []
        chosen = None
        for fmt in candidates:
            if (platform, fmt) not in VIDEO_CONSTRAINTS:
                reasons.append(f"{format_phrase(platform, fmt)}: video rules are not recorded yet.")
                continue
            fit = fits_for_meta(video, [(platform, fmt)])
            if not fit:
                reasons.append("The exported video could not be checked.")
                continue
            entry = fit[0]
            if entry["blocker"]:
                reasons.append(entry["blocker"])
                continue
            if not entry["fits"]:
                own = youtube_short.video_reason(video, "This clip") if platform == youtube_short.PLATFORM else None
                reasons.append(own or f"{entry['label']}: {' '.join(entry['messages'])}")
                continue
            chosen = {"platform": platform, "post_format": fmt, "label": entry["label"]}
            break
        if chosen is not None:
            plan.selected.append(chosen)
        else:
            plan.skipped.append(
                {
                    "platform": platform,
                    "label": label,
                    "reason": reasons[0] if reasons else "",
                    "text_only": platform in TEXT_POST_PLATFORMS,
                }
            )
    return plan


def apply_selection(plan: PlatformPlan, chosen: Optional[list[str]]) -> PlatformPlan:
    """Keep only the platforms the user ticked (Story 31.12); the rest get nothing.

    ``chosen`` None keeps the default: every platform the video fits but
    YouTube, which only the person ticks, and no text-only post. A chosen platform must be connected (in the plan), a
    text-only one must be able to post text alone, and at least one chosen
    platform must take the video: a Campaign made from a clip always carries
    its video, so a text-only Campaign is refused (409 ``NO_VIDEO_PLATFORM``)
    in favour of an ordinary social Campaign.
    """
    if chosen is None:
        if not plan.selected:
            raise ClipCampaignRefused("NO_VIDEO_PLATFORM", NO_VIDEO_PLATFORM)
        chosen = [p["platform"] for p in plan.selected if p["platform"] != youtube_short.PLATFORM]
    wanted = list(dict.fromkeys(chosen))
    if not wanted:
        raise ClipCampaignRefused("NO_PLATFORM_SELECTED", NO_PLATFORM_SELECTED, 422)
    video = {p["platform"]: p for p in plan.selected}
    other = {p["platform"]: p for p in plan.skipped}
    for platform in wanted:
        if platform not in video and platform not in other:
            raise ClipCampaignRefused("PLATFORM_NOT_CONNECTED", PLATFORM_NOT_CONNECTED, 422)
        if platform in other and not other[platform].get("text_only"):
            raise ClipCampaignRefused(
                "TEXT_ONLY_UNAVAILABLE", text_only_unavailable(platform, other[platform]["label"]), 422
            )
    selected = [p for p in plan.selected if p["platform"] in wanted]
    if not selected:
        raise ClipCampaignRefused("NO_VIDEO_PLATFORM", NO_VIDEO_PLATFORM_SELECTED)
    text_only = [p for p in plan.skipped if p["platform"] in wanted]
    skipped = [p for p in plan.skipped if p["platform"] not in wanted]
    skipped += [
        {"platform": p["platform"], "label": p["label"], "reason": "Not chosen for this Campaign.", "text_only": False}
        for p in plan.selected
        if p["platform"] not in wanted
    ]
    return PlatformPlan(selected=selected, skipped=skipped, text_only=text_only)


# ── Checks ───────────────────────────────────────────────────────────────────


def check_clip(clip: Clip) -> dict:
    """The export source of a clip that may become a Campaign, or a plain refusal."""
    if clip.campaign_id is not None:
        raise ClipCampaignRefused("CLIP_ALREADY_IN_CAMPAIGN", ALREADY_LINKED, campaign_id=clip.campaign_id)
    status = clip.status.value if hasattr(clip.status, "value") else clip.status
    if status == ClipStatus.discarded.value:
        raise ClipCampaignRefused("CLIP_DISCARDED", DISCARDED)
    if clip.export_state != clip_export.STATE_EXPORTED:
        raise ClipCampaignRefused("CLIP_NOT_EXPORTED", NOT_EXPORTED)
    if clip.export_stale:
        raise ClipCampaignRefused("EXPORT_STALE", EXPORT_STALE)
    source = clip_export.export_source(clip)
    if source is None:
        raise ClipCampaignRefused("CLIP_NOT_EXPORTED", NOT_EXPORTED)
    return source


async def connected_platforms(db: AsyncSession, client_id: uuid.UUID) -> list[str]:
    connections = await get_connections_for_client(db, client_id)
    return [getattr(c.platform, "value", c.platform) for c in connections]


async def preview(db: AsyncSession, clip: Clip) -> dict:
    """What creating a Campaign would do now: linked id, refusal, chosen and skipped platforms."""
    refusal = None
    plan = PlatformPlan()
    try:
        source = check_clip(clip)
    except ClipCampaignRefused as exc:
        refusal = {"code": exc.code, "message": exc.message}
        source = None
    if source is not None:
        plan = plan_platforms(await connected_platforms(db, clip.client_id), source["video"])
        if not plan.selected:
            refusal = {"code": "NO_VIDEO_PLATFORM", "message": NO_VIDEO_PLATFORM}
    return {
        "campaign_id": clip.campaign_id,
        "can_create": refusal is None,
        "refusal": refusal,
        "platforms": plan.selected,
        "skipped": plan.skipped,
    }


# ── Source text ──────────────────────────────────────────────────────────────


async def clip_source_text(db: AsyncSession, clip: Clip) -> str:
    """Title, hook and the words inside the clip range (caption corrections applied; "" hides a word)."""
    transcript = await load_transcript(db, clip.client_id, clip.recording_id)
    words: list[str] = []
    if transcript is not None:
        corrections = {}
        if isinstance(clip.captions, dict) and isinstance(clip.captions.get("corrections"), dict):
            corrections = clip.captions["corrections"]
        lo, hi = transcript.word_range(clip.start_seconds, clip.end_seconds)
        for i in range(lo, hi):
            text = corrections.get(str(i), transcript.text[i])
            if isinstance(text, str) and text.strip():
                words.append(text.strip())
    return build_clip_source_text(clip.title, clip.hook, join_words(words))


# ── Create ───────────────────────────────────────────────────────────────────


async def copy_export(source: dict, dest_path: str) -> None:
    """Copy the export object to the Campaign path, mapping storage errors to plain refusals."""
    try:
        await supabase_storage.copy_object(source["bucket"], source["path"], video_assets.VIDEO_BUCKET, dest_path)
    except supabase_storage.StorageObjectMissing as exc:
        raise ClipCampaignRefused("EXPORT_MISSING", EXPORT_MISSING, 409) from exc
    except supabase_storage.StorageNotConfigured as exc:
        raise ClipCampaignRefused("STORAGE_UNAVAILABLE", STORAGE_UNAVAILABLE, 503) from exc
    except (httpx.HTTPError, RuntimeError) as exc:
        logger.warning("clip campaign copy failed path=%s: %s", dest_path, type(exc).__name__)
        # A timeout may still have created the copy: remove it (best effort).
        await video_assets.delete_video_object(dest_path)
        raise ClipCampaignRefused("STORAGE_UNAVAILABLE", STORAGE_UNAVAILABLE, 503) from exc


@dataclass
class CreatedCampaign:
    campaign: Campaign
    job_id: uuid.UUID
    plan: PlatformPlan


async def create_campaign_from_clip(
    db: AsyncSession,
    clip: Clip,
    *,
    source: dict,
    plan: PlatformPlan,
    reserve: Optional[Callable[[], Awaitable[None]]] = None,
) -> CreatedCampaign:
    """Copy the export and create the Campaign, Video Asset, legs and job; commit once.

    The caller holds the clip row lock and has run ``check_clip`` and the
    trial gate. ``reserve`` is the campaign-count gate (``check_campaign_limit``,
    which locks the subscription row and counts the Campaign): it runs AFTER
    the storage copy, inside the transaction, so that lock is never held
    across a network call. Raises ``ClipCampaignRefused`` for a storage
    refusal (nothing created). Any failure after the copy (a gate refusal, a
    database error, a cancelled request) rolls back and deletes the copied object.
    """
    if not plan.selected:
        raise ClipCampaignRefused("NO_VIDEO_PLATFORM", NO_VIDEO_PLATFORM)
    campaign_id = uuid.uuid4()
    item_id = uuid.uuid4()
    dest_path = video_assets.object_path(campaign_id, item_id, "mp4")
    brain_dump = await clip_source_text(db, clip)

    await copy_export(source, dest_path)

    committed = False
    try:
        if reserve is not None:
            await reserve()
        campaign = Campaign(
            id=campaign_id,
            client_id=clip.client_id,
            brain_dump=brain_dump,
            status="pending_approval",
            campaign_type="social_only",
            skip_image=True,
            generation_mode="generate",
            origin={
                "type": ORIGIN_CLIP,
                "clip_id": str(clip.id),
                "recording_id": str(clip.recording_id),
                "title": clip.title,
                # Story 31.12: the platforms that get a post; the copy job drafts these only.
                "platforms": plan.platforms(),
            },
        )
        db.add(campaign)
        await db.flush()

        await lock_campaign_media(db, campaign_id)
        meta = {
            **source["video"],
            "status": video_assets.STATUS_READY,
            "storage_bucket": video_assets.VIDEO_BUCKET,
            "storage_path": dest_path,
            "filename": video_assets.clean_filename(f"{clip.title or 'clip'}.mp4"),
            "mime_type": "video/mp4",
            "source": {"type": ORIGIN_CLIP, "clip_id": str(clip.id)},
        }
        # Facts of the source object (its ETag) do not describe the copy.
        for transient in ("expires_at", "declared_bytes", "pending_delete_path", "etag"):
            meta.pop(transient, None)
        item = MediaItem(
            id=item_id,
            campaign_id=campaign_id,
            client_id=clip.client_id,
            url=supabase_storage.public_object_url(video_assets.VIDEO_BUCKET, dest_path),
            alt=None,
            media_type="video",
            position=0,
            meta=meta,
        )
        db.add(item)
        await db.flush()

        for choice in plan.selected:
            platform, fmt = choice["platform"], choice["post_format"]
            # The same rules the selection PUT applies: the format takes a video
            # and exactly one item; content validated by the registry.
            if "video" not in selection_media_types(platform, fmt):
                raise RuntimeError(f"{platform} {fmt} does not take a video")
            row = await set_post_format(
                db, campaign_id=campaign_id, client_id=clip.client_id,
                platform=platform, post_format=fmt, commit=False,
            )
            # One seed builder for clip and media legs (``clip_copy`` imports this
            # module, so it is imported here, not at the top).
            from app.services.clipping.clip_copy import seed_content

            content = validate_content(PostFormat(fmt), seed_content(platform, fmt, title=clip.title))
            set_media_selection(row, media_refs=[str(item_id)], content=content)
            db.add(row)

        job = await create_job(
            db, job_type=CLIP_COPY_JOB_TYPE, status="pending", campaign_id=campaign_id, client_id=clip.client_id,
        )
        campaign.origin = {**campaign.origin, "copy_job_id": str(job.id)}
        clip.campaign_id = campaign_id
        clip.video_media_item_id = item_id
        if (clip.status.value if hasattr(clip.status, "value") else clip.status) == ClipStatus.suggested.value:
            # A clip in a Campaign is kept: "Find clips again" never replaces it.
            clip.status = ClipStatus.accepted.value
        clip.updated_at = utcnow()
        db.add(clip)
        await db.commit()
        committed = True
    finally:
        if not committed:
            # Also on a cancelled request (BaseException): never leave the copy behind.
            try:
                await db.rollback()
            finally:
                await video_assets.delete_video_object(dest_path)
    return CreatedCampaign(campaign=campaign, job_id=job.id, plan=plan)


__all__ = [
    "CLIP_COPY_JOB_TYPE",
    "CLIP_FORMAT_PREFERENCE",
    "ClipCampaignRefused",
    "PUBLISHABLE_FORMATS_BY_PLATFORM",
    "TEXT_POST_PLATFORMS",
    "apply_selection",
    "check_clip",
    "clip_source_text",
    "create_campaign_from_clip",
    "plan_platforms",
    "preview",
    "video_capable_platforms",
    "video_format_candidates",
]
