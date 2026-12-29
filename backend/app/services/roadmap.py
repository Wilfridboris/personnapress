"""Roadmap generation service.

Orchestrates multi-post generation for a content roadmap (Epic 20).
This is the ONLY place that creates campaigns in bulk for a roadmap.
Delegates text generation to services/generation.py and image generation
to services/image.py. No business logic in routers. (AR-19)
"""

import functools
import logging
import uuid
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Annotated, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from pydantic import AfterValidator, StringConstraints

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.repositories.jobs import create_job
from app.db.repositories.models import Campaign, Client, CampaignStatus, Roadmap, RoadmapStatus
from app.services import generation as generation_service
from app.services import image as image_service
from app.services.angles import fallback_angles
from app.services.generation import run_generation_pipeline
from app.services.subscription_service import check_image_limit_batch

logger = logging.getLogger(__name__)


async def generate_roadmap(roadmap_id: uuid.UUID, db: AsyncSession) -> None:
    """Execute the full generation pipeline for a roadmap.

    Steps:
      1. Load Roadmap row; set status=generating.
      2. Load Client BVP.
      3. Check batch image quota (non-raising).
      4. For each post slot: blog + social (via run_generation_pipeline) or
         social-only (via generate_social_only).
      5. Generate images for the first allowed_images campaigns.
      6. Set Roadmap.status=ready on success; failed on error.
    """
    # ── Step 1: Load and mark generating ────────────────────────────────────
    result = await db.execute(select(Roadmap).where(Roadmap.id == roadmap_id))
    roadmap = result.scalar_one_or_none()
    if not roadmap:
        logger.error("generate_roadmap: roadmap %s not found", roadmap_id)
        return

    roadmap.status = RoadmapStatus.generating
    roadmap.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()

    # ── Step 2: Load client and BVP ─────────────────────────────────────────
    client_result = await db.execute(select(Client).where(Client.id == roadmap.client_id))
    client = client_result.scalar_one_or_none()
    bvp: dict | None = client.brand_voice_profile if client else None
    voice_samples: list[dict] | None = (
        client.voice_samples if client and isinstance(client.voice_samples, list) else None
    )
    user_id = roadmap.user_id

    try:
        # ── Step 3: Determine image quota ────────────────────────────────────
        roadmap_config = client.roadmap_config if client else {}
        config = roadmap_config or {}

        linkedin_count: int = config.get("linkedin_count", 0)
        twitter_count: int = config.get("twitter_count", 0)
        facebook_count: int = config.get("facebook_count", 0)
        instagram_count: int = config.get("instagram_count", 0)
        blog_enabled: bool = not roadmap.skip_blog

        total_posts = (
            twitter_count
            + linkedin_count
            + facebook_count
            + instagram_count
            + (1 if blog_enabled else 0)
        )
        generate_images = roadmap.generate_images and config.get("images_enabled", True)

        if generate_images and total_posts > 0:
            allowed_images, _ = await check_image_limit_batch(db, user_id, total_posts)
        else:
            allowed_images = 0

        # Track generated campaigns in generation order for scheduling/status.
        campaign_ids: list[uuid.UUID] = []
        title_hints: list[str] = []
        # Instagram campaigns collected separately so they win scarce image quota
        # (Instagram cannot publish without an image; publishing.py skips it silently).
        instagram_image_targets: list[tuple[uuid.UUID, str]] = []

        # ── Step 4a: Plan angles for the week (best-effort; fallback on failure) ──
        plan = await generation_service.plan_week_angles(
            roadmap.brain_dump, bvp, linkedin_count, twitter_count,
            facebook_count, instagram_count,
        )

        # ── Step 4: Blog + social slot ────────────────────────────────────────
        if blog_enabled:
            blog_campaign = Campaign(
                client_id=roadmap.client_id,
                brain_dump=roadmap.brain_dump,
                status=CampaignStatus.pending_approval,
                roadmap_id=roadmap_id,
            )
            db.add(blog_campaign)
            await db.flush()
            await db.refresh(blog_campaign)

            job = await create_job(
                db,
                job_type="generate",
                status="pending",
                campaign_id=blog_campaign.id,
            )
            await db.commit()

            await run_generation_pipeline(job.id, db)

            # Reload to get updated title
            await db.refresh(blog_campaign)
            # The plan makes its images later and on its own, so nothing else ends this job.
            await db.refresh(job, with_for_update=True)
            if job.status in ("pending", "in_progress"):
                if blog_campaign.blog_html:
                    job.status = "complete"
                else:
                    job.status = "failed"
                    job.error_details = "The blog was not written. Plan the week again."
                job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
            await db.commit()
            campaign_ids.append(blog_campaign.id)
            title_hints.append(_extract_title(blog_campaign.blog_html or ""))

        # ── Twitter-only slots ────────────────────────────────────────────────
        x_plan = plan.get("x", [])
        for i in range(twitter_count):
            x_campaign = Campaign(
                client_id=roadmap.client_id,
                brain_dump=roadmap.brain_dump,
                status=CampaignStatus.pending_approval,
                roadmap_id=roadmap_id,
            )
            db.add(x_campaign)
            await db.flush()
            await db.refresh(x_campaign)
            await db.commit()

            slot = x_plan[i] if i < len(x_plan) else {}
            slot_angle = slot.get("angle") or None
            slot_hook = slot.get("hook") or None

            await generation_service.generate_social_only(
                roadmap.brain_dump, bvp, "x", x_campaign.id, db,
                angle=slot_angle, hook=slot_hook, voice_samples=voice_samples,
            )

            campaign_ids.append(x_campaign.id)
            title_hints.append(f"Roadmap X post {i + 1}")

        # ── LinkedIn-only slots ───────────────────────────────────────────────
        li_plan = plan.get("linkedin", [])
        for i in range(linkedin_count):
            li_campaign = Campaign(
                client_id=roadmap.client_id,
                brain_dump=roadmap.brain_dump,
                status=CampaignStatus.pending_approval,
                roadmap_id=roadmap_id,
            )
            db.add(li_campaign)
            await db.flush()
            await db.refresh(li_campaign)
            await db.commit()

            slot = li_plan[i] if i < len(li_plan) else {}
            slot_angle = slot.get("angle") or None
            slot_hook = slot.get("hook") or None

            await generation_service.generate_social_only(
                roadmap.brain_dump, bvp, "linkedin", li_campaign.id, db,
                angle=slot_angle, hook=slot_hook, voice_samples=voice_samples,
            )

            campaign_ids.append(li_campaign.id)
            title_hints.append(f"Roadmap LinkedIn post {i + 1}")

        # ── Facebook-only slots ───────────────────────────────────────────────
        fb_plan = plan.get("facebook", [])
        for i in range(facebook_count):
            fb_campaign = Campaign(
                client_id=roadmap.client_id,
                brain_dump=roadmap.brain_dump,
                status=CampaignStatus.pending_approval,
                roadmap_id=roadmap_id,
            )
            db.add(fb_campaign)
            await db.flush()
            await db.refresh(fb_campaign)
            await db.commit()

            slot = fb_plan[i] if i < len(fb_plan) else {}
            slot_angle = slot.get("angle") or None
            slot_hook = slot.get("hook") or None

            await generation_service.generate_social_only(
                roadmap.brain_dump, bvp, "facebook_page", fb_campaign.id, db,
                angle=slot_angle, hook=slot_hook, voice_samples=voice_samples,
            )

            campaign_ids.append(fb_campaign.id)
            title_hints.append(f"Roadmap Facebook post {i + 1}")

        # ── Instagram-only slots ──────────────────────────────────────────────
        ig_plan = plan.get("instagram", [])
        for i in range(instagram_count):
            ig_campaign = Campaign(
                client_id=roadmap.client_id,
                brain_dump=roadmap.brain_dump,
                status=CampaignStatus.pending_approval,
                roadmap_id=roadmap_id,
            )
            db.add(ig_campaign)
            await db.flush()
            await db.refresh(ig_campaign)
            await db.commit()

            slot = ig_plan[i] if i < len(ig_plan) else {}
            slot_angle = slot.get("angle") or None
            slot_hook = slot.get("hook") or None

            await generation_service.generate_social_only(
                roadmap.brain_dump, bvp, "instagram", ig_campaign.id, db,
                angle=slot_angle, hook=slot_hook, voice_samples=voice_samples,
            )

            campaign_ids.append(ig_campaign.id)
            hint = f"Roadmap Instagram post {i + 1}"
            title_hints.append(hint)
            instagram_image_targets.append((ig_campaign.id, hint))

        # ── Step 5: Generate images for first allowed_images campaigns ────────
        # Instagram cannot publish without an image, so Instagram campaigns win
        # scarce image quota first, then blog/X/LinkedIn/Facebook in generation
        # order. Facebook publishes fine as text, so it comes last.
        if generate_images and allowed_images > 0:
            image_queue = _prioritize_image_targets(
                campaign_ids, title_hints, instagram_image_targets
            )
            for cid, hint in image_queue[:allowed_images]:
                await image_service.generate_image_for_roadmap_campaign(cid, user_id, hint, db)

        # ── Step 6: Mark ready ────────────────────────────────────────────────
        roadmap.status = RoadmapStatus.ready
        roadmap.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await db.commit()
        logger.info("generate_roadmap: roadmap %s complete (%d campaigns)", roadmap_id, len(campaign_ids))

    except Exception as exc:
        logger.exception("generate_roadmap: unrecoverable error for roadmap %s: %s", roadmap_id, exc)
        sentry_sdk.capture_exception(exc)
        try:
            await db.rollback()
        except Exception:
            pass
        try:
            result2 = await db.execute(select(Roadmap).where(Roadmap.id == roadmap_id))
            roadmap2 = result2.scalar_one_or_none()
            if roadmap2:
                roadmap2.status = RoadmapStatus.failed
                roadmap2.error_message = str(exc)[:500]
                roadmap2.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await db.commit()
        except Exception:
            logger.exception("generate_roadmap: could not mark roadmap %s as failed", roadmap_id)


def _prioritize_image_targets(
    campaign_ids: list[uuid.UUID],
    title_hints: list[str],
    instagram_targets: list[tuple[uuid.UUID, str]],
) -> list[tuple[uuid.UUID, str]]:
    """Order campaigns for image assignment: Instagram first, then generation order.

    Instagram cannot publish without an image (publishing.py silently skips it), so
    Instagram campaigns must win scarce image quota. The rest follow in their original
    generation order (blog, X, LinkedIn, Facebook). Returns [(campaign_id, hint), ...].
    """
    instagram_ids = {cid for cid, _ in instagram_targets}
    queue: list[tuple[uuid.UUID, str]] = list(instagram_targets)
    for idx, cid in enumerate(campaign_ids):
        if cid in instagram_ids:
            continue
        hint = title_hints[idx] if idx < len(title_hints) else "Untitled"
        queue.append((cid, hint))
    return queue


def _extract_title(blog_html: str) -> str:
    """Extract plain text from the first H1 in blog HTML."""
    import re
    h1_match = re.search(r"<h1[^>]*>(.*?)</h1>", blog_html, re.IGNORECASE | re.DOTALL)
    if not h1_match:
        return "Untitled"
    raw = h1_match.group(1).strip()
    return re.sub(r"<[^>]+>", "", raw).strip() or "Untitled"


_X_TIMES = [8, 12, 17]
_PLATFORM_ORDER = ["blog_full", "linkedin", "instagram", "facebook", "x"]
_STAGGER_HOURS = 3

# Base posting hour per non-X lane (X uses the cycling _X_TIMES).
_BASE_HOURS = {
    "blog_full": 9,
    "linkedin": 9,
    "instagram": 11,
    "facebook": 14,
}


def campaign_lane(c) -> str:
    """The week plan lane a post was written for: blog_full, linkedin,
    instagram, facebook, or x (the fallback when no other text is set)."""
    if getattr(c, "blog_html", None) is not None:
        return "blog_full"
    if getattr(c, "linkedin_post", None) is not None:
        return "linkedin"
    if getattr(c, "instagram_caption", None) is not None:
        return "instagram"
    if getattr(c, "facebook_post", None) is not None:
        return "facebook"
    return "x"


_campaign_platform = campaign_lane


# Plan My Week fixes (amended rule): a slot is never earlier than this long
# after ``now``; a moved slot is never later than 23:00 local time on its day
# and, when it overflows, the next day starts at this hour.
_MIN_LEAD = timedelta(minutes=5)
_LAST_HOUR = 23
_OVERFLOW_START_HOUR = 8
_ONE_HOUR = timedelta(hours=1)
_ONE_MINUTE = timedelta(minutes=1)

# Longest IANA zone name accepted from the browser.
MAX_ZONE_NAME_LENGTH = 64

# Stored zone names that mean UTC: they take the exact UTC path.
_UTC_NAMES = frozenset({"UTC", "Etc/UTC"})


@functools.lru_cache(maxsize=1)
def _known_zone_names() -> frozenset[str]:
    """The canonical IANA keys (case as published). ``ZoneInfo`` alone accepts
    a wrong-case name on Windows that then fails on Linux."""
    return frozenset(available_timezones())


def load_zone(name: Optional[str]) -> Optional[ZoneInfo]:
    """The IANA zone called ``name``, or None when it is not a string, empty,
    too long, not a canonical IANA key or not loadable."""
    if not isinstance(name, str) or not name or len(name) > MAX_ZONE_NAME_LENGTH:
        return None
    if name not in _known_zone_names():
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def _check_zone_name(value: str) -> str:
    if load_zone(value) is None:
        raise ValueError("Unknown time zone.")
    return value


# A browser IANA zone in a request body: unknown, wrong-case, empty or
# too-long names fail validation (a 422).
ZoneName = Annotated[
    str,
    StringConstraints(max_length=MAX_ZONE_NAME_LENGTH),
    AfterValidator(_check_zone_name),
]


def with_zone(config: dict, requested: Optional[str], previous: Optional[dict]) -> dict:
    """``config`` plus the client's zone: the requested one, else the stored
    one from ``previous`` when it still loads. A create or Save never wipes a
    good stored zone, and never carries a bad one forward."""
    stored = previous.get("timezone") if isinstance(previous, dict) else None
    zone_name = requested if load_zone(requested) else (stored if load_zone(stored) else None)
    merged = dict(config)
    if zone_name:
        merged["timezone"] = zone_name
    return merged


def client_zone(client) -> tzinfo:
    """The zone a client's Plan My Week runs in: the browser zone stored in
    ``roadmap_config["timezone"]``, or UTC when none is stored, it no longer
    loads, or it names UTC."""
    config = getattr(client, "roadmap_config", None)
    name = config.get("timezone") if isinstance(config, dict) else None
    if name in _UTC_NAMES:
        return timezone.utc
    return load_zone(name) or timezone.utc


def _naive_utc(now: datetime) -> datetime:
    """``now`` as naive UTC (a naive value already is)."""
    if now.tzinfo is None:
        return now
    return now.astimezone(timezone.utc).replace(tzinfo=None)


def _to_local(now: datetime, tz: tzinfo) -> datetime:
    """Naive local wall time for ``now`` (naive means UTC)."""
    return _naive_utc(now).replace(tzinfo=timezone.utc).astimezone(tz).replace(tzinfo=None)


def _to_utc(local: datetime, tz: tzinfo) -> datetime:
    """Naive UTC for a naive local wall time (fold 0 on a DST change)."""
    return local.replace(tzinfo=tz, fold=0).astimezone(timezone.utc).replace(tzinfo=None)


def local_today(tz: tzinfo, now: Optional[datetime] = None) -> date:
    """Today's date in ``tz``; ``now`` is naive UTC (default: the clock)."""
    if now is None:
        now = datetime.now(timezone.utc)
    return _to_local(now, tz).date()


def effective_week_start(
    week_start_date: date, now: Optional[datetime] = None, tz: tzinfo = timezone.utc
) -> date:
    """The week a plan is scheduled in.

    The plan keeps its week while any day of it is left (today counts, in
    ``tz``). When its Sunday has passed, the whole plan moves to the coming
    Monday (today, when today is a Monday).
    """
    if now is None:
        return week_start_date
    today = local_today(tz, now)
    if today <= week_start_date + timedelta(days=6):
        return week_start_date
    return today + timedelta(days=(0 - today.weekday()) % 7)


def _round_up_to_minute(value: datetime) -> datetime:
    floor = value.replace(second=0, microsecond=0)
    return floor if floor == value else floor + _ONE_MINUTE


def _next_free_slot(
    start: datetime,
    platform: str,
    taken: list[tuple[str, datetime]],
) -> datetime:
    """The first time from ``start`` with no post of ``platform`` within the
    hour and no post at the same minute, by 23:00 (wall time); later ones go to the
    next day from 08:00, even past the plan's Sunday (a post is never dropped)."""
    t = start
    while True:  # ends: each step moves t forward and ``taken`` is finite
        if t > datetime(t.year, t.month, t.day, _LAST_HOUR, 0):
            nxt = t.date() + timedelta(days=1)
            t = datetime(nxt.year, nxt.month, nxt.day, _OVERFLOW_START_HOUR, 0)
            continue
        same_platform = [dt for p, dt in taken if p == platform and abs(dt - t) < _ONE_HOUR]
        if same_platform:
            t = max(same_platform) + _ONE_HOUR
            continue
        if any(dt == t for _, dt in taken):
            t += _ONE_MINUTE
            continue
        return t


def distribute_schedule(
    campaigns: list,
    week_start_date: date,
    now: Optional[datetime] = None,
    tz: tzinfo = timezone.utc,
) -> dict[uuid.UUID, datetime]:
    """Distribute approved roadmap campaigns across the week deterministically.

    Returns {campaign_id: scheduled_datetime_utc_naive} for every campaign: a
    post with no hour left on its day goes on to the next free time (from 08:00
    the next morning), even past the plan's Sunday.

    Algorithm:
    - Classify by platform: blog_full > linkedin > instagram > facebook > x
    - num_days = 5 if total <= 5, else 7 (Mon-Fri or Mon-Sun)
    - Round-robin: round n assigns one post per platform to day n % num_days
    - X times cycle globally: 08:00, 12:00, 17:00, 08:00, ...
    - Other lanes use their base hour; stagger 3h on same-day collision
    - Two posts never share a minute: a later one moves on by a minute.

    ``now`` (naive UTC), when given (the review preview and approve pass it):
    - the plan's week is ``effective_week_start`` (the coming Monday once the
      week is over); posts spread over the days left in it, starting today;
    - a slot earlier than now plus 5 minutes moves to the next free time from
      then: one post per platform per hour, never past 23:00 (later ones go
      to the next day from 08:00, even past the plan's Sunday).

    ``tz`` is the client's zone: every rule above (slot hours, 23:00, 08:00,
    today, the days left) runs on its wall time, and each slot is returned as
    naive UTC. A re-check on the UTC result then guarantees only the two UTC
    invariants: no slot before now plus 5 minutes, and no two posts at the
    same minute. It only changes anything for wall times on a DST change (a
    skipped or repeated hour); it does not re-apply the other rules.
    """
    local_now = _to_local(now, tz) if now is not None else None
    local = _distribute_local(campaigns, week_start_date, local_now)
    if tz is timezone.utc:
        return local

    floor = _round_up_to_minute(_naive_utc(now) + _MIN_LEAD) if now is not None else None
    converted = {cid: _to_utc(slot, tz) for cid, slot in local.items()}
    result: dict[uuid.UUID, datetime] = {}
    used: set[datetime] = set()
    for cid, slot in sorted(converted.items(), key=lambda item: item[1]):
        if floor is not None and slot < floor:
            slot = floor
        while slot in used:
            slot += _ONE_MINUTE
        used.add(slot)
        result[cid] = slot
    return result


def _distribute_local(
    campaigns: list, week_start_date: date, now: Optional[datetime] = None
) -> dict[uuid.UUID, datetime]:
    """``distribute_schedule`` on naive wall time: ``now`` and every slot are
    in the same (local) clock."""
    start = effective_week_start(week_start_date, now)
    week_end = start + timedelta(days=6)

    groups: dict[str, list] = {p: [] for p in _PLATFORM_ORDER}
    for c in campaigns:
        groups[_campaign_platform(c)].append(c)

    total = len(campaigns)
    num_days = 5 if total <= 5 else 7
    first_day = start
    if now is not None and now.date() > start:
        first_day = now.date()
        num_days = min(num_days, (week_end - first_day).days + 1)
    days = [first_day + timedelta(days=i) for i in range(num_days)]

    max_rounds = max((len(g) for g in groups.values()), default=0)

    # day_hours[(day_i, platform)] = list of assigned hours (for stagger tracking)
    day_hours: dict[tuple, list[int]] = {}

    x_global_idx = 0  # tracks X cycling position across the whole week
    # (campaign_id, platform, slot) in assignment order
    slots: list[tuple[uuid.UUID, str, datetime]] = []
    late: list[tuple[uuid.UUID, str, date]] = []

    for round_num in range(max_rounds):
        day_i = round_num % num_days
        day = days[day_i]

        for platform in _PLATFORM_ORDER:
            queue = groups[platform]
            if round_num >= len(queue):
                continue

            campaign = queue[round_num]
            key = (day_i, platform)
            existing = day_hours.get(key, [])

            if platform == "x":
                if not existing:
                    hour = _X_TIMES[x_global_idx % 3]
                    x_global_idx += 1
                else:
                    hour = max(existing) + _STAGGER_HOURS
            else:  # blog_full / linkedin / instagram / facebook: per-lane base hour
                base = _BASE_HOURS.get(platform, 9)
                hour = base if not existing else max(existing) + _STAGGER_HOURS

            if hour < 24:
                day_hours.setdefault(key, []).append(hour)
                slots.append((campaign.id, platform, datetime(day.year, day.month, day.day, hour, 0, 0)))
            else:
                # Staggered past midnight: placed after the others, never dropped.
                late.append((campaign.id, platform, day))

    order = {p: i for i, p in enumerate(_PLATFORM_ORDER)}

    def _sort_key(item: tuple[int, tuple[uuid.UUID, str, datetime]]):
        idx, (_, platform, slot) = item
        return (slot, order[platform], idx)

    taken: list[tuple[str, datetime]] = []
    result: dict[uuid.UUID, datetime] = {}
    passed: list[tuple[uuid.UUID, str, datetime]] = []
    floor = _round_up_to_minute(now.replace(tzinfo=None) + _MIN_LEAD) if now is not None else None

    # Slots still ahead keep their time (moved on by a minute on a clash).
    for _, (cid, platform, slot) in sorted(enumerate(slots), key=_sort_key):
        if floor is not None and slot < floor:
            passed.append((cid, platform, slot))
            continue
        while any(dt == slot for _, dt in taken):
            slot += _ONE_MINUTE
        taken.append((platform, slot))
        result[cid] = slot

    # Passed slots, in their original order, take the next free times.
    for cid, platform, _slot in passed:
        moved = _next_free_slot(floor, platform, taken)
        taken.append((platform, moved))
        result[cid] = moved

    # Posts with no hour left on their day: the next free time from 23:00 of
    # that day (so the next morning), the same rules as a passed slot.
    for cid, platform, day in late:
        start = datetime(day.year, day.month, day.day, _LAST_HOUR, 0)
        if floor is not None and floor > start:
            start = floor
        placed = _next_free_slot(start, platform, taken)
        taken.append((platform, placed))
        result[cid] = placed

    return result
