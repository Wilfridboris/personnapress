"""Image generation service.

Orchestrates featured image generation via a configurable image provider
(Replicate or Gemini) and stores results in Supabase Storage.

Called ONLY from workers/generate.py and the regenerate endpoint (AR-19).
"""

import asyncio
import logging
import random
import re
import unicodedata
import uuid
from datetime import datetime, timezone

import sentry_sdk
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.config import settings
from app.db.repositories import generation_logs as generation_logs_repo
from app.db.repositories import media_items as media_items_repo
from app.db.repositories.models import Campaign, Client, Job, Subscription
from app.integrations import supabase_storage
from app.services import subscription_service

if settings.IMAGE_PROVIDER == "gemini":
    from app.integrations import gemini_image as _img
else:
    from app.integrations import replicate as _img  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_IMAGE_REGEN_LIMIT = 3

#: On a completed job whose text is there and whose image is not.
IMAGE_FAILED_MESSAGE = "Image generation failed: blog and social posts are complete."


def _slugify(text: str) -> str:
    """Convert blog title to SEO-friendly filename slug.

    ASCII only: Storage refuses an object path with accented letters, so
    "Café" becomes "cafe" and a title without Latin letters "featured".
    """
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = text.replace("_", "-")
    text = re.sub(r"[-\s]+", "-", text)
    text = text.strip("-")
    return text[:60] or "featured"


def _build_image_alt(blog_title: str) -> str:
    """Generate SEO-compliant alt text from blog title.

    Format: "{title} – featured article image"
    Capped at 125 chars (screen reader truncation threshold).
    """
    alt = f"{blog_title} – featured article image"
    return alt[:125]


def _build_image_prompt(
    blog_title: str,
    brand_voice_profile: dict | None,
    target_keyword: str | None = None,
    target_audience: str | None = None,
    content_excerpt: str | None = None,
) -> str:
    tone_sentence = ""
    if brand_voice_profile:
        tone_list = brand_voice_profile.get("tone", [])
        tone_map = {
            "professional": "clean, corporate editorial aesthetic",
            "casual": "warm, approachable lifestyle atmosphere",
            "formal": "minimalist, refined editorial look",
            "friendly": "inviting, human-centered composition",
            "authoritative": "bold, confident editorial presence",
            "conversational": "relaxed, accessible visual tone",
        }
        visual_tones = [tone_map.get(t.lower(), f"{t} visual style") for t in tone_list[:2]]
        if visual_tones:
            combined = " and ".join(visual_tones)
            tone_sentence = f" The image has a {combined}."

    keyword_sentence = f" The subject of the article is {target_keyword.strip()}." if target_keyword and target_keyword.strip() else ""
    audience_sentence = f" The intended audience is {target_audience.strip()}." if target_audience and target_audience.strip() else ""
    excerpt_text = (content_excerpt or "")[:200].strip()
    excerpt_sentence = f" The article covers: {excerpt_text}." if excerpt_text else ""

    return (
        f"A professional editorial image for the article titled '{blog_title}'."
        f"{keyword_sentence}"
        f"{audience_sentence}"
        f"{excerpt_sentence}"
        f"{tone_sentence}"
        " The composition is clean, with no text overlays, watermarks, or logos."
        " Sharp focus, natural lighting."
        " Center the main subject in the frame with generous safe margins on all sides."
        " The composition should work equally well cropped to any aspect ratio."
        " Square format (1:1)."
    )


async def _generate_with_retry(prompt: str, max_retries: int = 3) -> str | bytes:
    """Call image provider with exponential backoff (8s, 16s between attempts).

    Each attempt is capped at 120s — the Replicate SDK has no built-in timeout
    and a stalled prediction would otherwise block the worker indefinitely.
    """
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            return await asyncio.wait_for(_img.generate_image(prompt), timeout=120.0)
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "_generate_with_retry: attempt %d/%d failed: %s",
                attempt + 1,
                max_retries,
                exc,
            )
            if attempt < max_retries - 1:
                await asyncio.sleep(8 * (2 ** attempt) * random.uniform(0.8, 1.2))
    raise last_exc  # type: ignore[misc]


async def _upload_generated_image(result: str | bytes, storage_path: str) -> str:
    """Upload the image result (URL or bytes) to Supabase Storage."""
    if isinstance(result, bytes):
        return await supabase_storage.upload_image_bytes(result, storage_path)
    return await supabase_storage.upload_image_from_url(result, storage_path)


async def _sync_media_pool(
    db: AsyncSession,
    campaign_id: uuid.UUID,
    client_id: uuid.UUID,
    url: str,
    alt: str | None,
) -> None:
    """Add the new campaign image to the Campaign media pool (Story 28.2).

    Runs after the image write has committed, in its own transaction, so a pool
    failure can never lose the generated image. Idempotent and race-safe via
    ``ensure_media_item_for_url`` (per-campaign advisory lock plus URL check).
    Best-effort: a failure is logged and rolled back, never raised.
    """
    try:
        await media_items_repo.ensure_media_item_for_url(
            db, campaign_id=campaign_id, client_id=client_id, url=url, alt=alt
        )
        await db.commit()
    except Exception as exc:
        logger.warning(
            "media pool sync failed for campaign %s: %s", campaign_id, exc
        )
        try:
            await db.rollback()
        except Exception:
            pass


async def run_image_generation(
    campaign_id: uuid.UUID, job_id: uuid.UUID, db: AsyncSession
) -> None:
    """Generate featured image for a campaign and store in Supabase Storage.

    Steps:
      1. Subscription quota check.
      2. Build image prompt from blog H1 + brand tone.
      3. Call image provider with retry.
      4. Upload to Supabase Storage with SEO filename.
      5. Update campaign.image_url, campaign.image_alt, job.status=complete, generation_log.

    On image failure: job is set to complete (text content is done);
    error_details notes the image failure so the campaign can proceed.
    """
    # ── Step 1: Load campaign + client ────────────────────────────────────────
    campaign_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = campaign_result.scalar_one_or_none()
    if not campaign:
        logger.error("run_image_generation: campaign %s not found", campaign_id)
        return

    job_result = await db.execute(select(Job).where(Job.id == job_id))
    job = job_result.scalar_one_or_none()
    if not job:
        logger.error("run_image_generation: job %s not found", job_id)
        return

    client_result = await db.execute(select(Client).where(Client.id == campaign.client_id))
    client = client_result.scalar_one_or_none()
    if not client:
        logger.error(
            "run_image_generation: client %s not found for campaign %s, cannot check quota",
            campaign.client_id,
            campaign_id,
        )
        job.status = "complete"
        job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        job.error_details = "Image generation failed: client record not found."
        await db.commit()
        return

    brand_voice_profile: dict | None = client.brand_voice_profile
    user_id = client.user_id

    # ── Step 2: Subscription check ────────────────────────────────────────────
    try:
        await subscription_service.check_image_limit(db, user_id)
    except HTTPException:
        logger.warning(
            "run_image_generation: image limit reached for user %s, skipping", user_id
        )
        job.status = "complete"
        job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        job.error_details = (
            "Image generation skipped: you have reached your plan limit for image generations "
            "this billing cycle."
        )
        await db.commit()
        return

    # ── Step 3: Build prompt ──────────────────────────────────────────────────
    if campaign.blog_html:
        h1_match = re.search(
            r"<h1[^>]*>(.*?)</h1>", campaign.blog_html, re.IGNORECASE | re.DOTALL
        )
        blog_title_raw = h1_match.group(1).strip() if h1_match else "Untitled"
        blog_title = re.sub(r"<[^>]+>", "", blog_title_raw).strip() or "Untitled"
    else:
        # social_only campaign: derive image subject from best available text field
        linkedin_text = (campaign.linkedin_post or "").strip()
        brain_dump_text = (campaign.brain_dump or "").strip()
        if linkedin_text:
            blog_title = linkedin_text[:200].split("\n")[0].strip() or "Untitled"
        elif brain_dump_text:
            blog_title = brain_dump_text[:200].split("\n")[0].strip() or "Untitled"
        else:
            blog_title = "Untitled"
    prompt = _build_image_prompt(
        blog_title,
        brand_voice_profile,
        target_keyword=campaign.target_keyword,
        target_audience=campaign.target_audience,
        content_excerpt=campaign.excerpt,
    )

    image_alt = _build_image_alt(blog_title)
    title_slug = _slugify(blog_title)
    storage_path = f"generated-images/{campaign_id}/{title_slug}.png"

    # ── Step 4: Call image provider ───────────────────────────────────────────
    try:
        provider_result = await _generate_with_retry(prompt)
    except Exception as exc:
        logger.exception(
            "run_image_generation: provider failed after retries for campaign %s: %s",
            campaign_id,
            exc,
        )
        sentry_sdk.capture_exception(exc)
        job.status = "complete"
        job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        job.error_details = IMAGE_FAILED_MESSAGE
        await db.commit()
        return

    # ── Step 5: Upload to Supabase Storage ───────────────────────────────────
    try:
        public_url = await _upload_generated_image(provider_result, storage_path)
    except Exception as exc:
        logger.exception(
            "run_image_generation: Supabase upload failed for campaign %s: %s",
            campaign_id,
            exc,
        )
        sentry_sdk.capture_exception(exc)
        job.status = "complete"
        job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        job.error_details = IMAGE_FAILED_MESSAGE
        await db.commit()
        return

    # ── Step 6: Update campaign + job + generation_log ───────────────────────
    campaign.image_url = public_url
    campaign.image_alt = image_alt
    job.status = "complete"
    job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()

    if user_id:
        await generation_logs_repo.create_generation_log(
            db,
            user_id=user_id,
            campaign_id=campaign_id,
            replicate_count=1,
        )
        await db.commit()

    await _sync_media_pool(db, campaign_id, client.id, public_url, image_alt)

    logger.info(
        "run_image_generation: image complete for campaign %s → %s", campaign_id, public_url
    )


async def generate_image_for_roadmap_campaign(
    campaign_id: uuid.UUID,
    user_id: uuid.UUID,
    title_hint: str,
    db: AsyncSession,
) -> None:
    """Generate an image for a roadmap campaign without a quota check.

    The caller (roadmap service) has already run check_image_limit_batch and
    determined that this campaign is within the allowed count. This function
    generates the image, uploads it, and increments image_gen_used directly.
    On any error, logs a warning and returns without raising.
    """
    campaign_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = campaign_result.scalar_one_or_none()
    if not campaign:
        logger.warning("generate_image_for_roadmap_campaign: campaign %s not found", campaign_id)
        return

    campaign_client_id = campaign.client_id
    client_result = await db.execute(select(Client).where(Client.id == campaign.client_id))
    client = client_result.scalar_one_or_none()
    brand_voice_profile = client.brand_voice_profile if client else None

    blog_title = title_hint or "Untitled"
    prompt = _build_image_prompt(blog_title, brand_voice_profile)
    image_alt = _build_image_alt(blog_title)
    title_slug = _slugify(blog_title)
    storage_path = f"generated-images/{campaign_id}/{title_slug}.png"

    try:
        provider_result = await _generate_with_retry(prompt)
        public_url = await _upload_generated_image(provider_result, storage_path)
    except Exception as exc:
        logger.warning(
            "generate_image_for_roadmap_campaign: image generation failed for campaign %s: %s",
            campaign_id,
            exc,
        )
        sentry_sdk.capture_exception(exc)
        return

    campaign.image_url = public_url
    campaign.image_alt = image_alt

    sub_res = await db.execute(
        select(Subscription).where(Subscription.user_id == user_id).with_for_update()
    )
    sub = sub_res.scalars().first()
    if sub:
        sub.image_gen_used = sub.image_gen_used + 1
    else:
        logger.warning(
            "generate_image_for_roadmap_campaign: no subscription row for user %s; image_gen_used not tracked",
            user_id,
        )

    await generation_logs_repo.create_generation_log(
        db,
        user_id=user_id,
        campaign_id=campaign_id,
        replicate_count=1,
    )
    await db.commit()
    await _sync_media_pool(db, campaign_id, campaign_client_id, public_url, image_alt)
    logger.info(
        "generate_image_for_roadmap_campaign: image complete for campaign %s → %s",
        campaign_id,
        public_url,
    )


async def regenerate_image(
    campaign_id: uuid.UUID, user_id: uuid.UUID, db: AsyncSession
) -> tuple[str, str, int]:
    """Regenerate the featured image for a campaign.

    Returns:
        (new_image_url, image_alt, updated_image_regen_count)

    Raises:
        HTTPException 400 IMAGE_REGEN_LIMIT_REACHED if at limit.
        HTTPException 400 IMAGE_LIMIT_EXCEEDED if subscription quota exceeded.
    """
    campaign_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = campaign_result.scalar_one_or_none()
    if not campaign:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "CAMPAIGN_NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        )

    # Subscription quota check first (spec AC 3.4-5: quota before regen limit)
    await subscription_service.check_image_limit(db, user_id)

    # Regen count check
    if campaign.image_regen_count >= _IMAGE_REGEN_LIMIT:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "IMAGE_REGEN_LIMIT_REACHED",
                    "message": "0 regenerations remaining.",
                    "detail": {"limit": _IMAGE_REGEN_LIMIT},
                }
            },
        )

    # Build prompt
    client_result = await db.execute(select(Client).where(Client.id == campaign.client_id))
    client = client_result.scalar_one_or_none()
    brand_voice_profile: dict | None = client.brand_voice_profile if client else None

    if campaign.blog_html:
        h1_match = re.search(
            r"<h1[^>]*>(.*?)</h1>", campaign.blog_html, re.IGNORECASE | re.DOTALL
        )
        blog_title_raw = h1_match.group(1).strip() if h1_match else "Untitled"
        blog_title = re.sub(r"<[^>]+>", "", blog_title_raw).strip() or "Untitled"
    else:
        linkedin_text = (campaign.linkedin_post or "").strip()
        brain_dump_text = (campaign.brain_dump or "").strip()
        if linkedin_text:
            blog_title = linkedin_text[:200].split("\n")[0].strip() or "Untitled"
        elif brain_dump_text:
            blog_title = brain_dump_text[:200].split("\n")[0].strip() or "Untitled"
        else:
            blog_title = "Untitled"
    prompt = _build_image_prompt(
        blog_title,
        brand_voice_profile,
        target_keyword=campaign.target_keyword,
        target_audience=campaign.target_audience,
        content_excerpt=campaign.excerpt,
    )

    image_alt = _build_image_alt(blog_title)
    title_slug = _slugify(blog_title)
    new_regen_count = campaign.image_regen_count + 1
    storage_path = f"generated-images/{campaign_id}/{title_slug}-{new_regen_count}.png"

    # Call provider
    provider_result = await _generate_with_retry(prompt)

    # Upload
    public_url = await _upload_generated_image(provider_result, storage_path)

    # Update campaign
    campaign.image_url = public_url
    campaign.image_alt = image_alt
    campaign.image_regen_count += 1
    await db.commit()

    new_count = campaign.image_regen_count
    campaign_client_id = campaign.client_id

    await generation_logs_repo.create_generation_log(
        db,
        user_id=user_id,
        campaign_id=campaign_id,
        replicate_count=1,
    )
    await db.commit()

    await _sync_media_pool(db, campaign_id, campaign_client_id, public_url, image_alt)

    return public_url, image_alt, new_count
