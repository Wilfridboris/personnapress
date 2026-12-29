"""Content generation service.

Orchestrates the full text generation pipeline for a campaign:
blog post → voice fidelity check → social posts.

Called ONLY from workers/generate.py (AR-19). Never import gemini.py
directly from routers or workers — this module is the sole caller.
"""

import asyncio
import logging
import re
import uuid
from datetime import datetime, timezone

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.config import settings
from app.db.repositories import generation_logs as generation_logs_repo
from app.db.repositories.campaign_posts import (
    leg_awaits_draft,
    list_campaign_posts_for_campaign,
    update_campaign_post_content_if_empty,
)
from app.db.repositories.jobs import TEXT_WRITTEN_KEY, note_on_job
from app.db.repositories.models import Campaign, Client, Job, PostFormat
from app.schemas.content_schemas import validate_content
from app.services.document_render import needs_render, render_document_leg
from app.services.platform_limits import DOCUMENT_SLIDE_RANGE, nearest_poll_duration, poll_limits
from app.services.pre_publish_validation import validate_post
from app.services.articles import _extract_excerpt
from app.services.publishing import _extract_meta_description

if settings.LLM_PROVIDER == "anthropic":
    from app.integrations import anthropic_client as _llm
else:
    from app.integrations import gemini as _llm  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Thinking token budgets (NFR-9)
_BLOG_THINKING_TOKENS = 1024
_FIDELITY_THINKING_TOKENS = 256
# Story 26.4: hard cap on each of the repair call and the rescore so the
# best-effort repair pass can never stall a generation job.
_REPAIR_STEP_TIMEOUT_SECONDS = 180
_SOCIAL_THINKING_TOKENS = 0
_ESTIMATED_TOTAL_TOKENS = _BLOG_THINKING_TOKENS + _FIDELITY_THINKING_TOKENS + _SOCIAL_THINKING_TOKENS

_RETRY_TRANSIENT_EXCEPTIONS: tuple[type[Exception], ...] = ()

try:
    from google.api_core.exceptions import ResourceExhausted, ServiceUnavailable
    _RETRY_TRANSIENT_EXCEPTIONS = (ServiceUnavailable, ResourceExhausted)
except ImportError:
    pass

try:
    from google.genai.errors import ClientError as _GenaiClientError

    def _is_transient_genai_error(exc: Exception) -> bool:
        return isinstance(exc, _GenaiClientError) and getattr(exc, "status_code", None) in (429, 503)
except ImportError:
    def _is_transient_genai_error(exc: Exception) -> bool:  # type: ignore[misc]
        return False

try:
    import anthropic as _anthropic_mod
    _RETRY_TRANSIENT_EXCEPTIONS_ANTHROPIC: tuple[type[Exception], ...] = (
        _anthropic_mod.RateLimitError,       # 429
        _anthropic_mod.InternalServerError,  # 500
        _anthropic_mod.OverloadedError,      # 529
    )
except ImportError:
    _RETRY_TRANSIENT_EXCEPTIONS_ANTHROPIC = ()


async def _llm_with_retry(fn, *args, max_retries: int = 4, **kwargs):
    """Call an async LLM function with exponential backoff on transient errors.

    Catches Gemini ServiceUnavailable/ResourceExhausted and Anthropic RateLimitError/InternalServerError.
    4 total attempts with 1s, 2s, 4s between them.
    Re-raises on max_retries exhaustion.
    """
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            return await fn(*args, **kwargs)
        except Exception as exc:
            if (
                (_RETRY_TRANSIENT_EXCEPTIONS and isinstance(exc, _RETRY_TRANSIENT_EXCEPTIONS))
                or _is_transient_genai_error(exc)
                or (_RETRY_TRANSIENT_EXCEPTIONS_ANTHROPIC and isinstance(exc, _RETRY_TRANSIENT_EXCEPTIONS_ANTHROPIC))
            ):
                last_exc = exc
                logger.warning(
                    "_llm_with_retry: transient error on attempt %d/%d: %s",
                    attempt + 1,
                    max_retries,
                    exc,
                )
                if attempt < max_retries - 1:
                    await asyncio.sleep(2 ** attempt)  # 1s, 2s, 4s
            else:
                raise
    raise last_exc  # type: ignore[misc]


async def run_generation_pipeline(job_id: uuid.UUID, db: AsyncSession) -> None:
    """Execute the full text generation pipeline for a generation job.

    Steps:
      1. Load job + campaign + client (BVP); mark job in_progress.
      2. Generate blog HTML via LLM provider (512t, 3-retry).
      3. Run voice fidelity check (256t).
      4. Generate social posts (0t).
      5. Commit all campaign text fields in a single write.
      6. Log token usage to generation_logs.

    On unrecoverable error: sets job.status='failed' with error_details; logs to Sentry.
    Job is left in_progress after success (Story 3.4 image generation completes it).

    Args:
        job_id: UUID of the generation job record.
        db: Async SQLAlchemy session (caller owns lifecycle).
    """
    # ── Step 1: Load context ──────────────────────────────────────────────────
    result = await db.execute(select(Job).where(Job.id == job_id))
    job = result.scalar_one_or_none()
    if not job:
        logger.error("run_generation_pipeline: job %s not found", job_id)
        sentry_sdk.capture_message(
            f"run_generation_pipeline: job {job_id} not found in DB", level="error"
        )
        return

    job.status = "in_progress"
    job.started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()
    await db.refresh(job)

    if not job.campaign_id:
        await _fail_job(db, job, "Generation job has no campaign_id")
        return

    campaign_result = await db.execute(
        select(Campaign).where(Campaign.id == job.campaign_id)
    )
    campaign = campaign_result.scalar_one_or_none()
    if not campaign:
        await _fail_job(db, job, f"Campaign {job.campaign_id} not found")
        return

    client_result = await db.execute(
        select(Client).where(Client.id == campaign.client_id)
    )
    client = client_result.scalar_one_or_none()
    brand_voice_profile: dict | None = client.brand_voice_profile if client else None
    voice_samples: list[dict] | None = (
        client.voice_samples if client and isinstance(client.voice_samples, list) else None
    )

    try:
        # ── Step 2: Blog generation ───────────────────────────────────────────
        logger.info(
            "run_generation_pipeline: generating blog for campaign %s", campaign.id
        )
        blog_html: str = await _llm_with_retry(
            _llm.generate_blog,
            campaign.brain_dump,
            brand_voice_profile,
            _BLOG_THINKING_TOKENS,
            campaign.target_keyword,
            campaign.target_audience,
            campaign.secondary_keywords,
            target_word_count=campaign.target_word_count,
            article_template=campaign.article_template,
            generation_mode=campaign.generation_mode,
            voice_samples=voice_samples,
        )
        if not blog_html:
            raise ValueError("generate_blog returned empty content")
        campaign.blog_html = blog_html
        campaign.excerpt = _extract_excerpt(blog_html)
        campaign.meta_description = _extract_meta_description(blog_html)

        # ── Steps 3+4: Voice fidelity + social posts (parallel after blog) ────
        h1_match = re.search(r"<h1[^>]*>(.*?)</h1>", blog_html, re.IGNORECASE | re.DOTALL)
        blog_title_raw = h1_match.group(1).strip() if h1_match else "Untitled"
        blog_title = re.sub(r"<[^>]+>", "", blog_title_raw).strip() or "Untitled"

        is_assist = (campaign.generation_mode or "generate") == "assist"

        if is_assist:
            # Assist mode preserves the author's raw voice intentionally.
            # BVP fidelity scoring is not applicable and is suppressed (AC 6).
            # No samples injection in assist mode (Story 26.3 AC 5).
            voice_score = None
            social = await _llm_with_retry(
                _llm.generate_social,
                campaign.brain_dump,
                blog_title,
                brand_voice_profile,
                _SOCIAL_THINKING_TOKENS,
            )
        else:
            voice_score, social = await asyncio.gather(
                _llm_with_retry(
                    _llm.check_fidelity,
                    blog_html,
                    brand_voice_profile,
                    _FIDELITY_THINKING_TOKENS,
                    campaign.brain_dump,
                    voice_samples=voice_samples,
                ),
                _llm_with_retry(
                    _llm.generate_social,
                    campaign.brain_dump,
                    blog_title,
                    brand_voice_profile,
                    _SOCIAL_THINKING_TOKENS,
                    voice_samples=voice_samples,
                ),
            )

        # ── Repair pass (AC 1, 2) ─────────────────────────────────────────────
        # Only for generate mode (assist has voice_score=None).
        # Repair happens strictly after gather resolves; social posts are not
        # regenerated after repair (3-25 parallel sequencing preserved).
        if voice_score is not None:
            voice_score = await _maybe_repair_blog_voice(
                blog_html, voice_score, brand_voice_profile, voice_samples, campaign
            )

        campaign.voice_score = voice_score
        campaign.x_post = social["x_post"]
        campaign.linkedin_post = social["linkedin_post"]
        campaign.instagram_caption = social.get("instagram_caption")
        campaign.facebook_post = social.get("facebook_post")
        campaign.threads_post = social.get("threads_post")

        # ── Step 5: Single atomic DB write ────────────────────────────────────
        note_on_job(job, TEXT_WRITTEN_KEY, True)
        await db.commit()
        logger.info(
            "run_generation_pipeline: campaign %s text content committed", campaign.id
        )

        # ── Step 6: Log token usage ───────────────────────────────────────────
        user_id = client.user_id if client else None
        if user_id:
            await generation_logs_repo.create_generation_log(
                db,
                user_id=user_id,
                campaign_id=campaign.id,
                gemini_tokens=_ESTIMATED_TOTAL_TOKENS,
            )
            await db.commit()

        # Job stays in_progress — Story 3.4 image generation completes it.
        logger.info(
            "run_generation_pipeline: text generation complete for job %s "
            "(image generation pending via Story 3.4)",
            job_id,
        )

    except Exception as exc:
        logger.exception(
            "run_generation_pipeline: unrecoverable error for job %s: %s", job_id, exc
        )
        sentry_sdk.capture_exception(exc)
        await _fail_job(db, job, "Generation service temporarily unavailable. Retry in a few minutes.")


async def generate_social_only(
    brain_dump: str,
    bvp: dict | None,
    platform: str,
    campaign_id: uuid.UUID,
    db: AsyncSession,
    angle: str | None = None,
    hook: str | None = None,
    voice_samples: list[dict] | None = None,
) -> None:
    """Generate a single social post for a roadmap-only-social campaign.

    Calls generate_social_standalone (0 thinking tokens) and writes only the requested
    platform field to the Campaign row. The other platform field is left NULL.

    When angle/hook are provided (roadmap path), the angle directive is passed through
    to the LLM and persisted on campaign.angle. When None (social_only brain-dump
    campaigns), behavior is identical to the pre-20.8 implementation.
    """
    campaign_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = campaign_result.scalar_one_or_none()
    if not campaign:
        logger.error("generate_social_only: campaign %s not found", campaign_id)
        return

    social: dict = await _llm_with_retry(
        _llm.generate_social_standalone,
        brain_dump,
        bvp,
        _SOCIAL_THINKING_TOKENS,
        angle=angle,
        hook=hook,
        voice_samples=voice_samples,
    )

    if platform == "x":
        post_content = social.get("x_post")
        if not post_content:
            logger.error("generate_social_only: empty x_post from LLM for campaign %s", campaign_id)
            raise ValueError("LLM returned empty x_post content")
        campaign.x_post = post_content
    elif platform == "linkedin":
        post_content = social.get("linkedin_post")
        if not post_content:
            logger.error("generate_social_only: empty linkedin_post from LLM for campaign %s", campaign_id)
            raise ValueError("LLM returned empty linkedin_post content")
        campaign.linkedin_post = post_content
    elif platform == "instagram":
        post_content = social.get("instagram_caption")
        if not post_content:
            logger.error("generate_social_only: empty instagram_caption from LLM for campaign %s", campaign_id)
            raise ValueError("LLM returned empty instagram_caption content")
        campaign.instagram_caption = post_content
    elif platform == "facebook_page":
        post_content = social.get("facebook_post")
        if not post_content:
            logger.error("generate_social_only: empty facebook_post from LLM for campaign %s", campaign_id)
            raise ValueError("LLM returned empty facebook_post content")
        campaign.facebook_post = post_content
    elif platform == "threads":
        post_content = social.get("threads_post")
        if not post_content:
            logger.error("generate_social_only: empty threads_post from LLM for campaign %s", campaign_id)
            raise ValueError("LLM returned empty threads_post content")
        campaign.threads_post = post_content
    else:
        logger.error("generate_social_only: unknown platform %r for campaign %s", platform, campaign_id)
        return

    if angle:
        campaign.angle = angle
    campaign.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()
    logger.info("generate_social_only: campaign %s platform=%s angle=%s done", campaign_id, platform, angle)


async def plan_week_angles(
    brain_dump: str,
    bvp: dict | None,
    linkedin_count: int,
    twitter_count: int,
    facebook_count: int = 0,
    instagram_count: int = 0,
) -> dict:
    """Call the week planner once and return a validated angle plan.

    On any failure, logs the error and returns a deterministic fallback plan
    built from `fallback_angles` so roadmap generation always continues.

    Returns:
        {
          "linkedin":  [{"angle": str, "hook": str | None, "facet": str}, ...],
          "x":         [{"angle": str, "hook": str | None, "facet": str}, ...],
          "facebook":  [{"angle": str, "hook": str | None, "facet": str}, ...],
          "instagram": [{"angle": str, "hook": str | None, "facet": str}, ...],
        }
    """
    from app.services.angles import fallback_angles

    try:
        plan = await _llm_with_retry(
            _llm.generate_week_plan,
            brain_dump,
            bvp,
            linkedin_count,
            twitter_count,
            facebook_count,
            instagram_count,
        )
        logger.info(
            "plan_week_angles: planner returned %d linkedin, %d x, %d facebook, %d instagram slots",
            len(plan.get("linkedin", [])),
            len(plan.get("x", [])),
            len(plan.get("facebook", [])),
            len(plan.get("instagram", [])),
        )
        return plan
    except Exception as exc:
        logger.warning("plan_week_angles: planner failed, using fallback. Error: %s", exc)
        sentry_sdk.capture_exception(exc)
        return {
            "linkedin": [{"angle": a, "hook": None, "facet": ""} for a in fallback_angles("linkedin", linkedin_count)],
            "x": [{"angle": a, "hook": None, "facet": ""} for a in fallback_angles("x", twitter_count)],
            "facebook": [{"angle": a, "hook": None, "facet": ""} for a in fallback_angles("facebook", facebook_count)],
            "instagram": [{"angle": a, "hook": None, "facet": ""} for a in fallback_angles("instagram", instagram_count)],
        }


async def run_social_only_pipeline(job_id: uuid.UUID, db: AsyncSession) -> None:
    """Social-only generation pipeline for campaign_type='social_only' brain dump campaigns.

    Steps:
      1. Load job + campaign + client BVP; mark job in_progress.
      2. Call generate_social_standalone (0 thinking tokens) for both X + LinkedIn.
      3. Write x_post + linkedin_post to campaign; mark job complete.
    """
    result = await db.execute(select(Job).where(Job.id == job_id))
    job = result.scalar_one_or_none()
    if not job:
        logger.error("run_social_only_pipeline: job %s not found", job_id)
        return

    job.status = "in_progress"
    job.started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()
    await db.refresh(job)

    if not job.campaign_id:
        await _fail_job(db, job, "Generation job has no campaign_id")
        return

    campaign_result = await db.execute(select(Campaign).where(Campaign.id == job.campaign_id))
    campaign = campaign_result.scalar_one_or_none()
    if not campaign:
        await _fail_job(db, job, f"Campaign {job.campaign_id} not found")
        return

    client_result = await db.execute(select(Client).where(Client.id == campaign.client_id))
    client = client_result.scalar_one_or_none()
    if not client:
        logger.warning("run_social_only_pipeline: client %s not found for campaign %s, proceeding without BVP", campaign.client_id, campaign.id)
    brand_voice_profile: dict | None = client.brand_voice_profile if client else None
    voice_samples: list[dict] | None = (
        client.voice_samples if client and isinstance(client.voice_samples, list) else None
    )

    try:
        social: dict = await _llm_with_retry(
            _llm.generate_social_standalone,
            campaign.brain_dump,
            brand_voice_profile,
            _SOCIAL_THINKING_TOKENS,
            generation_mode=campaign.generation_mode,
            voice_samples=voice_samples,
        )

        x_post = social.get("x_post")
        linkedin_post = social.get("linkedin_post")

        if not x_post:
            raise ValueError("run_social_only_pipeline: LLM returned empty x_post")
        if not linkedin_post:
            raise ValueError("run_social_only_pipeline: LLM returned empty linkedin_post")

        campaign.x_post = x_post
        campaign.linkedin_post = linkedin_post
        campaign.instagram_caption = social.get("instagram_caption")
        campaign.facebook_post = social.get("facebook_post")
        campaign.threads_post = social.get("threads_post")
        campaign.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        note_on_job(job, TEXT_WRITTEN_KEY, True)
        await db.commit()

        logger.info(
            "run_social_only_pipeline: campaign %s text complete, returning to worker",
            campaign.id,
        )

    except Exception as exc:
        logger.exception("run_social_only_pipeline: error for job %s: %s", job_id, exc)
        sentry_sdk.capture_exception(exc)
        await _fail_job(db, job, "Social post generation failed. Please retry.")


async def _maybe_repair_blog_voice(
    blog_html: str,
    voice_score: dict,
    brand_voice_profile: dict | None,
    voice_samples: list[dict] | None,
    campaign,
) -> dict:
    """Attempt one repair pass if fidelity is failing. Hard bound of one repair per campaign.

    Returns an updated voice_score dict with additive initial/final/repaired keys.
    Flat keys (tone_score, cadence_score, jargon_violations, etc.) always hold FINAL values.

    On any exception, falls back to original score with repaired=False.
    The pipeline never fails because of repair (best-effort only).
    """
    tone_score = voice_score.get("tone_score", 10)
    cadence_score = voice_score.get("cadence_score", 10)
    jargon_violations = voice_score.get("jargon_violations", 0)

    needs_repair = (
        tone_score < 7
        or cadence_score < 6
        or jargon_violations > 0
    )

    if not needs_repair:
        return {**voice_score, "repaired": False}

    # Build the failing dimensions description
    failing_dimensions: list[str] = []
    if tone_score < 7:
        failing_dimensions.append(f"tone scored {tone_score}/10 against the voice profile (threshold: 7)")
    if cadence_score < 6:
        failing_dimensions.append(f"cadence scored {cadence_score}/10 against the voice profile (threshold: 6)")
    if jargon_violations > 0:
        banned = brand_voice_profile.get("banned_jargon", []) if brand_voice_profile else []
        banned_str = f": check for {', '.join(str(j) for j in banned[:5])}" if banned else ""
        failing_dimensions.append(f"{jargon_violations} banned jargon violation(s) found{banned_str}")

    # Build voice section for the repair prompt
    if brand_voice_profile and brand_voice_profile.get("voice_brief"):
        from app.integrations.generation_prompts import _build_voice_injection
        voice_section = _build_voice_injection(brand_voice_profile)
    elif brand_voice_profile:
        import json as _json
        voice_section = _json.dumps(brand_voice_profile)
    else:
        voice_section = ""

    initial_score = {k: v for k, v in voice_score.items()}

    try:
        logger.info(
            "_maybe_repair_blog_voice: initiating repair for campaign %s, failing: %s",
            campaign.id,
            failing_dimensions,
        )
        repaired_html = await asyncio.wait_for(
            _llm.repair_blog_voice(
                blog_html,
                failing_dimensions,
                voice_section,
                voice_samples=voice_samples,
            ),
            timeout=_REPAIR_STEP_TIMEOUT_SECONDS,
        )

        if not repaired_html or not repaired_html.strip():
            logger.warning(
                "_maybe_repair_blog_voice: repair returned empty HTML for campaign %s, keeping original",
                campaign.id,
            )
            return {**voice_score, "repaired": False}

        # Re-score the repaired HTML (one rescore, no recursion)
        repaired_score = await asyncio.wait_for(
            _llm.check_fidelity(
                repaired_html,
                brand_voice_profile,
                _FIDELITY_THINKING_TOKENS,
                campaign.brain_dump,
                voice_samples=voice_samples,
            ),
            timeout=_REPAIR_STEP_TIMEOUT_SECONDS,
        )

        # Pick the higher-scoring version: compare tone + cadence, tiebreak fewer jargon
        def _composite(s: dict) -> tuple:
            return (
                s.get("tone_score", 0) + s.get("cadence_score", 0),
                -(s.get("jargon_violations", 0)),  # negate: fewer violations is higher score
            )

        # Strictly higher wins: on a tie the original stays, since the rewrite
        # bought nothing and the original is the untouched generation.
        if _composite(repaired_score) > _composite(initial_score):
            campaign.blog_html = repaired_html
            final_score = repaired_score
            logger.info(
                "_maybe_repair_blog_voice: repair improved score for campaign %s "
                "(tone %s->%s, cadence %s->%s, jargon %s->%s)",
                campaign.id,
                initial_score.get("tone_score"), final_score.get("tone_score"),
                initial_score.get("cadence_score"), final_score.get("cadence_score"),
                initial_score.get("jargon_violations"), final_score.get("jargon_violations"),
            )
        else:
            final_score = initial_score
            logger.info(
                "_maybe_repair_blog_voice: repair did not improve score for campaign %s, keeping original",
                campaign.id,
            )

        return {
            **final_score,
            "repaired": True,
            "initial": {
                "tone_score": initial_score.get("tone_score"),
                "cadence_score": initial_score.get("cadence_score"),
                "jargon_violations": initial_score.get("jargon_violations"),
            },
            "final": {
                "tone_score": final_score.get("tone_score"),
                "cadence_score": final_score.get("cadence_score"),
                "jargon_violations": final_score.get("jargon_violations"),
            },
        }

    except Exception as exc:
        logger.warning(
            "_maybe_repair_blog_voice: repair failed for campaign %s, keeping original score. Error: %s",
            campaign.id,
            exc,
        )
        return {**voice_score, "repaired": False}


def normalize_poll_draft(drafted, platform: str):
    """Fit a drafted poll to ``platform``'s rules where that is lossless (Story 28.8).

    Keeps at most the platform's maximum number of options and snaps the
    duration to the closest value the platform accepts (a LinkedIn poll runs
    1 day, 3 days, 1 week, or 2 weeks). Text is never cut: a question or option
    over its length limit is left for a re-draft or the validation message.
    Any other key is left untouched for the registry to judge.
    """
    if not isinstance(drafted, dict):
        return drafted
    limits = poll_limits(platform)
    result = dict(drafted)
    options = result.get("options")
    if isinstance(options, list) and len(options) > limits.max_options:
        result["options"] = options[: limits.max_options]
    if "duration_minutes" in result:
        result["duration_minutes"] = nearest_poll_duration(platform, result.get("duration_minutes"))
    return result


_FORMAT_GENERATORS = {
    PostFormat.thread: "generate_thread",
    PostFormat.poll: "generate_poll",
    PostFormat.document: "generate_document",
}


def normalize_document_draft(drafted):
    """Fit a drafted document to the slide range (Story 28.9).

    Keeps at most ``DOCUMENT_SLIDE_RANGE.max_items`` slides (the extra slides
    are dropped) and drops slides without a heading, which the content schema
    would reject. Text within a slide is never cut: an overlong heading or body is
    shrunk or continued by the renderer, and validation reports it plainly.
    """
    if not isinstance(drafted, dict):
        return drafted
    result = dict(drafted)
    slides = result.get("slides")
    if isinstance(slides, list):
        kept = [
            s for s in slides
            if isinstance(s, dict) and isinstance(s.get("title"), str) and s["title"].strip()
        ]
        result["slides"] = kept[: DOCUMENT_SLIDE_RANGE.max_items]
    return result


def _is_format_target(leg) -> bool:
    """A leg this job works on: an empty thread/poll/document leg, or a
    drafted document leg whose PDF render was requested (Story 28.9)."""
    if leg.post_format not in _FORMAT_GENERATORS:
        return False
    if not leg.content:
        return True
    return leg.post_format is PostFormat.document and needs_render(leg)


async def run_format_generation(job_id: uuid.UUID, db: AsyncSession) -> None:
    """Draft rich-format content (thread, poll, LinkedIn document) for a campaign.

    Stories 27.7, 28.8, and 28.9. A LinkedIn Document leg is drafted (slides
    in the Client's voice) and then rendered to a stored PDF; a drafted
    document whose render was requested is rendered without redrafting. A
    render failure is recorded on the leg and never fails the job. The worker derives its target from ``campaign_posts`` at run
    time: every leg whose ``post_format`` is thread or poll and whose ``content``
    is still empty is drafted in the Client's brand voice, validated against the
    Story 27.3 content-schema registry, and written via
    ``update_campaign_post_content_if_empty`` with ``status='pending'``. On any
    LLM or validation failure the job is marked ``failed`` and no content is
    written (the leg stays empty ``{}``).

    Rapid format switches converge: the target is derived from the live
    ``campaign_posts`` rows, and the write is a guarded UPDATE that touches the
    leg only while its format is unchanged and its content still empty. A draft
    whose format was switched mid-flight writes 0 rows (never inserting a stray
    row) and is skipped, so the one-active-row invariant always holds.
    """
    result = await db.execute(select(Job).where(Job.id == job_id))
    job = result.scalar_one_or_none()
    if not job:
        logger.error("run_format_generation: job %s not found", job_id)
        sentry_sdk.capture_message(
            f"run_format_generation: job {job_id} not found in DB", level="error"
        )
        return

    job.status = "in_progress"
    job.started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()
    await db.refresh(job)

    if not job.campaign_id:
        await _fail_job(db, job, "Format generation job has no campaign_id")
        return

    campaign_result = await db.execute(
        select(Campaign).where(Campaign.id == job.campaign_id)
    )
    campaign = campaign_result.scalar_one_or_none()
    if not campaign:
        await _fail_job(db, job, f"Campaign {job.campaign_id} not found")
        return

    client_result = await db.execute(select(Client).where(Client.id == campaign.client_id))
    client = client_result.scalar_one_or_none()
    brand_voice_profile: dict | None = client.brand_voice_profile if client else None
    voice_samples: list[dict] | None = (
        client.voice_samples if client and isinstance(client.voice_samples, list) else None
    )

    try:
        posts = await list_campaign_posts_for_campaign(db, campaign.id)
        targets = [p for p in posts if _is_format_target(p)]

        if not targets:
            logger.info(
                "run_format_generation: no thread/poll legs with empty content for campaign %s",
                campaign.id,
            )
            job.status = "complete"
            job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
            await db.commit()
            return

        for leg in targets:
            if leg.content:
                # A drafted document whose PDF is requested: render only.
                continue
            fn_name = _FORMAT_GENERATORS[leg.post_format]
            fn = getattr(_llm, fn_name)
            logger.info(
                "run_format_generation: drafting %s for campaign %s platform %s",
                leg.post_format.value, campaign.id, leg.platform,
            )
            # A poll is drafted for its own platform's rules (Story 28.8):
            # LinkedIn and X differ on lengths and durations.
            extra_kwargs = {"platform": leg.platform} if leg.post_format is PostFormat.poll else {}
            drafted = await _llm_with_retry(
                fn,
                campaign.brain_dump or "",
                brand_voice_profile,
                voice_samples=voice_samples,
                **extra_kwargs,
            )
            if leg.post_format is PostFormat.poll:
                drafted = normalize_poll_draft(drafted, leg.platform)
                first_violations = validate_post(leg.platform, PostFormat.poll, drafted)
                if first_violations:
                    # A question or option over the platform's length limit:
                    # draft once more and keep the attempt with fewer
                    # violations (validation then reports any remaining
                    # overrun plainly before publish). A failed re-draft
                    # keeps the first, usable draft.
                    logger.info(
                        "run_format_generation: poll draft over %s limits, drafting again",
                        leg.platform,
                    )
                    try:
                        retry = normalize_poll_draft(
                            await _llm_with_retry(
                                fn,
                                campaign.brain_dump or "",
                                brand_voice_profile,
                                voice_samples=voice_samples,
                                **extra_kwargs,
                            ),
                            leg.platform,
                        )
                        validate_content(leg.post_format, retry)
                    except Exception:
                        logger.warning(
                            "run_format_generation: poll re-draft failed, keeping the first draft",
                            exc_info=True,
                        )
                    else:
                        if len(validate_post(leg.platform, PostFormat.poll, retry)) <= len(first_violations):
                            drafted = retry
            if leg.post_format is PostFormat.document:
                drafted = normalize_document_draft(drafted)
            # Shape-validate through the registry before writing (fails the job on violation).
            validated = validate_content(leg.post_format, drafted)
            # Write only if the leg still exists with this format and empty content.
            # If the user switched format (or another job drafted first) during the
            # LLM call, this writes 0 rows and we skip -- never inserting a stray row
            # that would break the one-active-row invariant.
            written = await update_campaign_post_content_if_empty(
                db,
                campaign_id=campaign.id,
                platform=leg.platform,
                post_format=leg.post_format.value,
                content=validated,
                status="pending",
                commit=False,
            )
            if written == 0:
                # Only a leg that was really switched, removed or filled meanwhile
                # may be skipped: an empty leg still waiting for this draft means
                # the write failed, and the job must not report success.
                if await leg_awaits_draft(
                    db,
                    campaign_id=campaign.id,
                    platform=leg.platform,
                    post_format=leg.post_format.value,
                ):
                    raise RuntimeError(f"draft was not saved for {leg.platform}/{leg.post_format.value}")
                logger.info(
                    "run_format_generation: leg %s/%s superseded before write "
                    "(format switched or already drafted), skipping",
                    leg.platform, leg.post_format.value,
                )

        await db.commit()

        # Render requested LinkedIn Document PDFs (Story 28.9) from the live
        # rows, so a format switched away during drafting renders nothing. A
        # render failure is recorded on the leg (plain message, retryable) and
        # never fails the job or blocks the Campaign's other legs.
        if any(t.post_format is PostFormat.document for t in targets):
            for leg in await list_campaign_posts_for_campaign(db, campaign.id):
                if leg.post_format is not PostFormat.document:
                    continue
                # The draft was written by a guarded SQL UPDATE: reload the row
                # so the render reads the committed content.
                await db.refresh(leg)
                if needs_render(leg):
                    await render_document_leg(
                        db, campaign, leg, client_name=getattr(client, "name", None)
                    )
                    await db.commit()

        logger.info(
            "run_format_generation: processed %d format leg(s) for campaign %s",
            len(targets), campaign.id,
        )

        job.status = "complete"
        job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await db.commit()

    except Exception as exc:
        logger.exception(
            "run_format_generation: unrecoverable error for job %s: %s", job_id, exc
        )
        sentry_sdk.capture_exception(exc)
        await _fail_job(db, job, "Drafting is temporarily unavailable. Please try again in a moment.")


async def _fail_job(db: AsyncSession, job: Job, error_details: str) -> None:
    """Mark a job as failed with the given error details and commit."""
    try:
        await db.rollback()
    except Exception:
        logger.warning("_fail_job: rollback failed for job %s", job.id, exc_info=True)
    try:
        job.status = "failed"
        job.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        job.error_details = error_details
        await db.commit()
        logger.error("run_generation_pipeline: job %s failed: %s", job.id, error_details)
    except Exception:
        logger.exception(
            "run_generation_pipeline: could not mark job %s as failed", job.id
        )
