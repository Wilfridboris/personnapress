import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Union
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.account_service import add_deleted_campaigns, cleanup_after_wipe, collect_wipe_targets

logger = logging.getLogger(__name__)

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.models import Roadmap, RoadmapStatus, utcnow
from app.services.roadmap import ZoneName, with_zone
from app.db.repositories.clients import (
    create_client,
    delete_client,
    get_campaign_count,
    get_client,
    get_clients_by_user,
    update_client,
)
from app.db.repositories.delivery_tokens import (
    create_delivery_token,
    get_delivery_token,
    list_delivery_tokens,
    revoke_delivery_token,
)
from app.db.repositories.jobs import (
    create_job,
    get_active_ingestion_job_for_client,
    get_latest_voice_job_for_client,
)
from app.db.repositories.dashboard import (
    DASHBOARD_SECTION_LIMIT,
    count_needs_review,
    list_articles_going_out_next,
    list_going_out_next,
    list_needs_review,
    list_recent_results,
    stored_job_platforms,
)
from app.db.repositories.platform_connections import get_connections_for_client
from app.schemas.client import (
    ClientCreate,
    ClientListItem,
    ClientListResponse,
    ClientResponse,
    ClientUpdate,
    DeliveryTokenCreate,
    DeliveryTokenCreateResponse,
    DeliveryTokenListResponse,
    DeliveryTokenResponse,
    QuestionnaireRequest,
)
from app.schemas.dashboard import (
    DashboardArticle,
    DashboardCampaignTitle,
    DashboardNeedsReview,
    DashboardRecentResult,
    DashboardResponse,
    DashboardScheduledItem,
)
# The GET /campaigns list builder, imported from its router so the tests that
# patch that module see the same function here.
from app.routers.campaigns import build_campaign_responses
from app.services.publishing import connected_publish_targets
from app.services.post_formats import excluded_platforms
from app.core.config import settings
from app.core.public_fetch import BLOCKED_ADDRESS, PublicFetchError, check_public_url
from app.core.rate_limit import limiter
from app.integrations.generation_prompts import _build_voice_injection, _DEFAULT_VOICE
from app.services.ingestion import BAD_ADDRESS_MESSAGE, PRIVATE_ADDRESS_MESSAGE
from app.services.stylometry import COMPUTED_FIELD_NAMES
from app.services.subscription_service import check_client_limit, check_trial_not_expired, get_user_plan_info
from app.workers.ingest import ingest_worker, questionnaire_worker

router = APIRouter(prefix="/clients", tags=["clients"])

_INVALID_SESSION = {"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}}
_NOT_FOUND = {"error": {"code": "CLIENT_NOT_FOUND", "message": "Client not found.", "detail": {}}}
_FORBIDDEN = {"error": {"code": "FORBIDDEN", "message": "Access denied.", "detail": {}}}
_SAMPLE_NOT_FOUND = {"error": {"code": "SAMPLE_NOT_FOUND", "message": "Writing sample not found.", "detail": {}}}
_SAMPLE_CHANGED = {
    "error": {
        "code": "SAMPLE_CHANGED",
        "message": "Your writing samples changed since this page loaded. Refresh and try again.",
        "detail": {},
    }
}


class VoiceSampleDeleteRequest(BaseModel):
    """Optional body for DELETE /clients/{id}/voice-samples/{index}.

    ``text`` is the sample the caller believes sits at ``index``. Samples are
    addressed by position, and a rescan or questionnaire run can reorder or
    replace them between page load and delete, so the server refuses (409)
    rather than deleting a different sample than the one the user clicked.
    """

    text: str


def _refuse_unusable_website(url: str) -> None:
    """422 with a plain message for an address the scraper would always refuse.

    Checked here and not in the schemas: a validation error reaches the page
    as a list without a message, and an update must stay possible while the
    address already stored breaks the rule.
    """
    try:
        # HttpUrl also turns number forms such as http://2130706433/ into the address.
        check_public_url(str(HttpUrl(url)))
    except PublicFetchError as exc:
        message = PRIVATE_ADDRESS_MESSAGE if exc.kind == BLOCKED_ADDRESS else BAD_ADDRESS_MESSAGE
        raise HTTPException(
            status_code=422, detail={"error": {"code": "INVALID_WEBSITE_URL", "message": message, "detail": {}}}
        ) from exc


def _extract_domain(url: str) -> str:
    try:
        return urlparse(url).netloc or url
    except Exception:
        return url


@router.get("", response_model=ClientListResponse)
async def list_clients(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClientListResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    plan_tier, client_limit = await get_user_plan_info(user_id, db)
    rows = await get_clients_by_user(db, user_id)

    clients = []
    for client, campaign_count, has_active_ingestion in rows:
        if has_active_ingestion:
            bvp_status = "analyzing"
        elif client.brand_voice_profile is not None:
            bvp_status = "ready"
        else:
            bvp_status = "incomplete"

        clients.append(ClientListItem(
            id=client.id,
            name=client.name,
            website_url=client.website_url,
            brand_voice_profile_status=bvp_status,
            brand_voice_profile=client.brand_voice_profile,
            campaign_count=campaign_count or 0,
        ))

    return ClientListResponse(
        clients=clients,
        plan_at_limit=len(clients) >= client_limit,
        plan_tier=plan_tier,
        client_limit=client_limit,
    )


@router.post("", response_model=ClientResponse, status_code=201)
async def create_new_client(
    body: ClientCreate,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClientResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    await check_trial_not_expired(user_id, db, "add Clients")
    await check_client_limit(user_id, db)
    if body.website_url:
        _refuse_unusable_website(body.website_url)

    client = await create_client(db, user_id, body.name, body.website_url)

    job_id: uuid.UUID | None = None
    if body.website_url:
        job = await create_job(db, job_type="ingestion", status="pending", client_id=client.id)
        job_id = job.id
        background_tasks.add_task(ingest_worker, job_id=job.id, client_id=client.id)

    await db.commit()

    return ClientResponse(
        id=client.id,
        name=client.name,
        website_url=client.website_url,
        brand_voice_profile=client.brand_voice_profile,
        job_id=job_id,
        campaign_count=0,
        created_at=client.created_at,
    )


@router.get("/{client_id}", response_model=ClientResponse)
async def get_client_detail(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClientResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    active_job = await get_active_ingestion_job_for_client(db, client_id)
    latest_job = await get_latest_voice_job_for_client(db, client_id)
    campaign_count = await get_campaign_count(db, client_id)

    _job_failed_no_content = (
        active_job is None
        and latest_job is not None
        and latest_job.status == "failed"
        and latest_job.error_details == "no_content"
        and client.brand_voice_profile is None
    )
    ingestion_no_content = _job_failed_no_content
    ingestion_failed = (
        active_job is None
        and latest_job is not None
        and latest_job.status == "failed"
        and latest_job.error_details != "no_content"
        and client.brand_voice_profile is None
    )

    return ClientResponse(
        id=client.id,
        name=client.name,
        website_url=client.website_url,
        brand_voice_profile=client.brand_voice_profile,
        job_id=active_job.id if active_job else None,
        campaign_count=campaign_count,
        created_at=client.created_at,
        ingestion_failed=ingestion_failed,
        ingestion_no_content=ingestion_no_content,
        ingestion_error=latest_job.error_details if ingestion_failed and latest_job else None,
        roadmap_config=client.roadmap_config,
    )


@router.get("/{client_id}/dashboard", response_model=DashboardResponse)
async def get_client_dashboard(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> DashboardResponse:
    """The Dashboard summary: what needs review, what goes out next, what went out.

    Read-only. Needs review and Going out next carry list-shaped Campaigns (the
    same fields as GET /campaigns); Recent results come from published
    campaign_posts rows, which carry the format and the live link.
    """
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    now = utcnow()
    scheduled_articles = await list_articles_going_out_next(db, client_id, now)
    if await get_campaign_count(db, client_id) == 0:
        return DashboardResponse(
            has_campaigns=False,
            going_out_next=[
                DashboardScheduledItem(
                    article=DashboardArticle.model_validate(article),
                    scheduled_at=article.scheduled_at,
                    platforms=["headless"],
                )
                for article, _ in scheduled_articles
            ],
        )

    review_total = await count_needs_review(db, client_id)
    review_campaigns = await list_needs_review(db, client_id) if review_total else []
    scheduled_runs = await list_going_out_next(db, client_id, now)
    posts = await list_recent_results(db, client_id)

    # One bulk build for both Campaign sections (a Campaign can be in both).
    blog_campaigns = [c for _, c in scheduled_articles if c is not None]
    unique = {c.id: c for c in [*review_campaigns, *(run[0] for run in scheduled_runs), *blog_campaigns]}
    built = {r.id: r for r in await build_campaign_responses(db, list(unique.values()))}

    going_out_next: list[DashboardScheduledItem] = []
    connection_names: list[str] = []
    if scheduled_runs:
        connection_names = [
            c.platform if isinstance(c.platform, str) else c.platform.value
            for c in await get_connections_for_client(db, client_id)
        ]
    for campaign, job, run_at in scheduled_runs:
        if job is None:
            platforms = []
        else:
            stored = stored_job_platforms(job)
            # Every stored list goes through the publish rule against today's
            # connections: [] is all connected, a disconnected platform drops
            # out, WordPress wins over WordPress.com, a removed platform (34-20) drops out.
            platforms = (
                []
                if stored is None
                else sorted(
                    set(
                        n
                        for n in connected_publish_targets(
                            connection_names, stored, excluded_platforms(campaign)
                        )
                        if n != "meta_pending"
                    )
                )
            )
        going_out_next.append(
            DashboardScheduledItem(
                campaign=built[campaign.id],
                scheduled_at=run_at,
                platforms=platforms,
                has_social_posts=True,
            )
        )
    # A Blog that goes out together with its social posts is one row, else its own.
    social_rows = {(item.campaign.id, item.scheduled_at): item for item in going_out_next}
    for article, campaign in scheduled_articles:
        blog = DashboardArticle.model_validate(article)
        row = social_rows.get((campaign.id, article.scheduled_at)) if campaign is not None else None
        if row is not None:
            row.article = blog
            row.platforms = [*row.platforms, "headless"]
            continue
        going_out_next.append(
            DashboardScheduledItem(
                campaign=built[campaign.id] if campaign is not None else None,
                article=blog,
                scheduled_at=article.scheduled_at,
                platforms=["headless"],
            )
        )
    going_out_next.sort(key=lambda item: item.scheduled_at)
    going_out_next = going_out_next[:DASHBOARD_SECTION_LIMIT]

    return DashboardResponse(
        has_campaigns=True,
        needs_review=DashboardNeedsReview(
            items=[built[c.id] for c in review_campaigns],
            total=review_total,
        ),
        going_out_next=going_out_next,
        recent_results=[
            DashboardRecentResult(
                campaign_id=post.campaign_id,
                campaign=DashboardCampaignTitle.model_validate(campaign),
                platform=post.platform,
                post_format=post.post_format if isinstance(post.post_format, str) else post.post_format.value,
                published_at=post.published_at,
                permalink=post.permalink,
            )
            for post, campaign in posts
        ],
    )


@router.patch("/{client_id}", response_model=Union[ClientResponse, dict])
async def update_client_detail(
    client_id: uuid.UUID,
    body: ClientUpdate,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Union[ClientResponse, dict]:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    if client.user_id != user_id:
        raise HTTPException(status_code=403, detail=_FORBIDDEN)

    url_changed = body.website_url is not None and body.website_url != client.website_url
    if url_changed:
        _refuse_unusable_website(body.website_url)

    if url_changed and not body.confirm_url_change:
        # Frontend must show re-analyze dialog before resubmitting
        return {"requires_confirmation": True, "domain": _extract_domain(body.website_url)}

    update_fields: dict = {}
    if body.name is not None:
        update_fields["name"] = body.name
    if body.brand_voice_profile is not None:
        # Discard computed-only fields silently; they are set by the ingestion pipeline.
        filtered_bvp = {
            k: v for k, v in body.brand_voice_profile.items()
            if k not in COMPUTED_FIELD_NAMES
        }
        if filtered_bvp:
            update_fields["brand_voice_profile"] = filtered_bvp

    if not update_fields and not url_changed:
        # Nothing to change — return current state without touching the DB
        active_job = await get_active_ingestion_job_for_client(db, client_id)
        campaign_count = await get_campaign_count(db, client_id)
        return ClientResponse(
            id=client.id,
            name=client.name,
            website_url=client.website_url,
            brand_voice_profile=client.brand_voice_profile,
            job_id=active_job.id if active_job else None,
            campaign_count=campaign_count,
            created_at=client.created_at,
        )

    job_id: uuid.UUID | None = None

    if url_changed and body.confirm_url_change:
        update_fields["website_url"] = body.website_url
        update_fields["brand_voice_profile"] = None
        updated = await update_client(db, client_id, **update_fields)
        if not updated:
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        job = await create_job(db, job_type="ingestion", status="pending", client_id=client_id)
        job_id = job.id
        background_tasks.add_task(ingest_worker, job_id=job.id, client_id=client_id)
    else:
        updated = await update_client(db, client_id, **update_fields)
        if not updated:
            raise HTTPException(status_code=404, detail=_NOT_FOUND)

    await db.commit()

    active_job = await get_active_ingestion_job_for_client(db, client_id) if not job_id else None
    campaign_count = await get_campaign_count(db, client_id)

    return ClientResponse(
        id=updated.id,
        name=updated.name,
        website_url=updated.website_url,
        brand_voice_profile=updated.brand_voice_profile,
        job_id=job_id or (active_job.id if active_job else None),
        campaign_count=campaign_count,
        created_at=updated.created_at,
    )


@router.delete("/{client_id}", status_code=204)
async def delete_client_detail(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    if client.user_id != user_id:
        raise HTTPException(status_code=403, detail=_FORBIDDEN)

    # Same wipe as account delete: stored files and scheduler jobs are read
    # first and removed only after the rows are gone (best effort).
    targets = await collect_wipe_targets(db, [client_id])
    campaign_ids = await delete_client(db, client_id)
    await db.commit()
    await cleanup_after_wipe(add_deleted_campaigns(targets, campaign_ids))

    return Response(status_code=204)


@router.post("/{client_id}/ingest", status_code=202)
async def trigger_voice_ingest(
    client_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Trigger (or re-trigger) voice profile ingestion for a client.

    Creates a pending ingestion job and dispatches the ingest worker.
    Returns ``{job_id}`` immediately (HTTP 202).  The existing BVP is
    preserved until a new one is successfully extracted.
    """
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    if client.user_id != user_id:
        raise HTTPException(status_code=403, detail=_FORBIDDEN)

    # P2: Return existing job if one is already running to prevent concurrent workers
    active_job = await get_active_ingestion_job_for_client(db, client_id)
    if active_job:
        return {"job_id": str(active_job.id)}

    # P5: Wrap job creation in try/except to roll back if commit fails
    try:
        job = await create_job(db, job_type="ingestion", status="pending", client_id=client_id)
        await db.commit()
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=500, detail="Failed to create ingestion job.")

    # Dispatch worker regardless of whether a URL is set; the worker handles the
    # no-content case by setting error_details='no_content' (AC#5)
    background_tasks.add_task(ingest_worker, job_id=job.id, client_id=client_id)

    return {"job_id": str(job.id)}


@router.post("/{client_id}/questionnaire", status_code=202)
async def submit_voice_questionnaire(
    client_id: uuid.UUID,
    body: QuestionnaireRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Submit a voice questionnaire and kick off Gemini extraction.

    Returns ``{job_id}`` immediately (HTTP 202).  The frontend polls the job
    until it reaches a terminal state and then refreshes the voice setup page.
    """
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    if client.user_id != user_id:
        raise HTTPException(status_code=403, detail=_FORBIDDEN)

    active_job = await get_active_ingestion_job_for_client(db, client_id)
    if active_job:
        return {"job_id": str(active_job.id)}

    job = await create_job(
        db, job_type="questionnaire", status="pending", client_id=client_id
    )
    await db.commit()

    background_tasks.add_task(
        questionnaire_worker,
        job_id=job.id,
        client_id=client_id,
        questionnaire_data=body,
    )

    return {"job_id": str(job.id)}


_TOKEN_NOT_FOUND = {"error": {"code": "TOKEN_NOT_FOUND", "message": "Delivery token not found.", "detail": {}}}


@router.post("/{client_id}/delivery-tokens", response_model=DeliveryTokenCreateResponse, status_code=201)
async def create_client_delivery_token(
    client_id: uuid.UUID,
    body: DeliveryTokenCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> DeliveryTokenCreateResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    token_record, raw_token = await create_delivery_token(db, client_id, body.name, body.scope)
    await db.commit()

    return DeliveryTokenCreateResponse(
        id=token_record.id,
        name=token_record.name,
        token_prefix=token_record.token_prefix,
        scope=token_record.scope,
        created_at=token_record.created_at,
        token=raw_token,
    )


@router.get("/{client_id}/delivery-tokens", response_model=DeliveryTokenListResponse)
async def list_client_delivery_tokens(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> DeliveryTokenListResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    tokens = await list_delivery_tokens(db, client_id)
    items = [
        DeliveryTokenResponse(
            id=t.id,
            name=t.name,
            token_prefix=t.token_prefix,
            scope=t.scope,
            created_at=t.created_at,
            last_used_at=t.last_used_at,
            revoked=t.revoked_at is not None,
        )
        for t in tokens
    ]
    return DeliveryTokenListResponse(items=items)


@router.delete("/{client_id}/delivery-tokens/{token_id}", status_code=204)
async def revoke_client_delivery_token(
    client_id: uuid.UUID,
    token_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    token = await get_delivery_token(db, token_id)
    if not token or token.client_id != client_id:
        raise HTTPException(status_code=404, detail=_TOKEN_NOT_FOUND)

    await revoke_delivery_token(db, token)
    await db.commit()

    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Roadmap config (Epic 20)
# ---------------------------------------------------------------------------

# A pending or generating plan older than this is stuck, not generating.
_PLAN_GENERATING_WINDOW = timedelta(minutes=30)


class RoadmapConfigRequest(BaseModel):
    linkedin_count: int = Field(ge=0, le=14)
    twitter_count: int = Field(ge=0, le=14)
    facebook_count: int = Field(default=0, ge=0, le=14)
    instagram_count: int = Field(default=0, ge=0, le=14)
    blog_enabled: bool
    images_enabled: bool
    # The browser's IANA zone; absent keeps the stored one.
    timezone: Optional[ZoneName] = None


class RoadmapConfigResponse(BaseModel):
    roadmap_config: dict


@router.patch("/{client_id}/roadmap-config", response_model=RoadmapConfigResponse)
async def patch_roadmap_config(
    client_id: uuid.UUID,
    body: RoadmapConfigRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RoadmapConfigResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    # A plan being generated still reads these settings: refuse the change
    # until it is ready (the next plan picks the new settings up). A plan stuck
    # in generation for longer than the window never blocks Save.
    generating = (
        await db.execute(
            sa_select(Roadmap.id)
            .where(
                Roadmap.client_id == client_id,
                Roadmap.status.in_([RoadmapStatus.pending, RoadmapStatus.generating]),
                Roadmap.updated_at >= utcnow() - _PLAN_GENERATING_WINDOW,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if generating is not None:
        raise HTTPException(
            status_code=409,
            detail={"error": {
                "code": "PLAN_GENERATING",
                "message": "Settings apply to your next plan. Wait until this one is ready.",
                "detail": {},
            }},
        )

    client.roadmap_config = with_zone({
        "linkedin_count": body.linkedin_count,
        "twitter_count": body.twitter_count,
        "facebook_count": body.facebook_count,
        "instagram_count": body.instagram_count,
        "blog_enabled": body.blog_enabled,
        "images_enabled": body.images_enabled,
    }, body.timezone, client.roadmap_config)
    client.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()

    return RoadmapConfigResponse(roadmap_config=client.roadmap_config)


@router.delete("/{client_id}/voice-samples/{index}", status_code=204)
async def delete_voice_sample(
    client_id: uuid.UUID,
    index: int,
    body: VoiceSampleDeleteRequest | None = Body(default=None),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Delete a single voice sample by its 0-based index in client.voice_samples.

    When the body carries the expected sample ``text`` and the stored sample at
    ``index`` differs, nothing is deleted and 409 SAMPLE_CHANGED is returned.
    """
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    samples: list = list(client.voice_samples or [])
    if index < 0 or index >= len(samples):
        raise HTTPException(status_code=404, detail=_SAMPLE_NOT_FOUND)

    if body is not None:
        stored = samples[index]
        stored_text = stored.get("text") if isinstance(stored, dict) else None
        if stored_text != body.text:
            raise HTTPException(status_code=409, detail=_SAMPLE_CHANGED)

    samples.pop(index)
    await update_client(db, client_id, voice_samples=samples if samples else None)
    await db.commit()

    return Response(status_code=204)



# ---------------------------------------------------------------------------
# Voice preview (Story 26.5, AC 2)
# ---------------------------------------------------------------------------

# Fixed neutral source paragraph for the voice proof. Two sentences of plain
# content that any voice can rewrite -- no em-dashes, no markdown.
_VOICE_PREVIEW_SOURCE = (
    "Planning content for the week ahead takes time and intention. "
    "Most people start with a topic and hope the words come together from there."
)

_VOICE_PREVIEW_TIMEOUT = 10.0  # seconds; preview must never block step progression


_PREVIEW_PAIR = re.compile(r"<\s*preview\b[^>]*>(.*?)<\s*/\s*preview\s*>", re.IGNORECASE | re.DOTALL)
_PREVIEW_OPEN = re.compile(r"<\s*preview\b[^>]*>", re.IGNORECASE)
# A closing tag, or the start of one at the very end of a reply cut off at max_tokens.
_PREVIEW_CLOSE = re.compile(r"<\s*/\s*preview\s*>|<\s*/\s*p?r?e?v?i?e?w?\s*$", re.IGNORECASE)
# Introductions a model puts before the sample when it ignores the tags ("Sure!",
# "Here's the rewritten version in that voice:"). Only these openers on a line of
# their own: a hook such as "Here's the deal:" belongs to the sample and stays.
_PREVIEW_INTRODUCTION = re.compile(
    r"^[*_#\s]*(?:"
    r"(?:sure|certainly|of course|absolutely|okay|ok)(?: thing)?[!.,]?"
    r"|(?:(?:sure|certainly|of course|absolutely|okay|ok)\b[^\n:]{0,20})?"
    r"(?:here(?:['\u2019]s| is| are)\b[^\n:]{0,60}\b(?:rewrit\w*|rewrote|revised|version|preview|sample)\b[^\n:]{0,60}"
    r"|here (?:it is|you go)|(?:the )?(?:rewritten|rewrite|revised|preview)\b[^\n:]{0,60})[:.!]"
    r")[*_]*[ \t\r]*(?:\n+|$)",
    re.IGNORECASE,
)


def _extract_preview(raw: str) -> str:
    """The voice sample alone, without the tags, an introduction or quotes.

    Uses the last complete ``<preview>`` pair. A reply cut off at ``max_tokens``
    has no closing tag; one that ignored the tags is used whole, minus known
    introduction lines. Returns "" when nothing is left.
    """
    pairs = [_PREVIEW_OPEN.split(text)[-1].strip() for text in _PREVIEW_PAIR.findall(raw) if text.strip()]
    if pairs:
        text = pairs[-1]
    else:
        text = _PREVIEW_OPEN.split(raw)[-1]
        text = _PREVIEW_CLOSE.split(text, maxsplit=1)[0].strip()
        while True:
            shorter = _PREVIEW_INTRODUCTION.sub("", text, count=1).strip()
            if shorter == text:
                break
            text = shorter
    for left, right in (('"', '"'), ("\u201c", "\u201d")):
        inner = text[1:-1]
        if text[:1] == left and text[-1:] == right and left not in inner and right not in inner:
            text = inner.strip()
    return text


_gemini_client_instance = None  # module-level singleton


def _get_gemini_client():
    """Return a module-level cached Gemini client (lazy-init to avoid import at startup)."""
    global _gemini_client_instance
    if _gemini_client_instance is None:
        from google import genai as _genai  # type: ignore[import]
        _gemini_client_instance = _genai.Client(api_key=settings.GEMINI_API_KEY)  # type: ignore[assignment]
    return _gemini_client_instance


async def _call_llm_preview(voice_section: str) -> str:
    """Call the active LLM provider synchronously (no job row) to generate a voice proof.

    Returns 2-3 sentences of plain text rewritten in the client's voice.
    Raises on provider error so the endpoint can return 502 quickly.
    """
    prompt = (
        f"Rewrite the source text in the voice described below. "
        f"Write 2-3 plain sentences. No markdown, no bullet points, no em-dashes.\n\n"
        f"Voice:\n{voice_section}\n\n"
        f"Source text:\n{_VOICE_PREVIEW_SOURCE}\n\n"
        f"Reply with the rewritten sentences between <preview> and </preview> and nothing else: "
        f"no introduction, label or comment."
    )

    if settings.LLM_PROVIDER == "anthropic":
        from app.integrations.anthropic_client import _call as anthropic_call  # type: ignore[import]
        return await asyncio.wait_for(anthropic_call(prompt, max_tokens=256), timeout=_VOICE_PREVIEW_TIMEOUT)
    elif settings.LLM_PROVIDER == "gemini":
        # Use the same google-genai SDK and async client pattern as integrations/gemini.py
        gemini_client = _get_gemini_client()
        response = await asyncio.wait_for(
            gemini_client.aio.models.generate_content(
                model=settings.GEMINI_MODEL,
                contents=prompt,
            ),
            timeout=_VOICE_PREVIEW_TIMEOUT,
        )
        return (response.text or "").strip()
    else:
        raise ValueError(f"Unknown LLM_PROVIDER: {settings.LLM_PROVIDER!r}")


class VoicePreviewResponse(BaseModel):
    preview: str


@router.post("/{client_id}/voice-preview", response_model=VoicePreviewResponse)
@limiter.limit("10/minute")
async def get_voice_preview(
    request: Request,
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> VoicePreviewResponse:
    """Generate a live voice proof paragraph for the onboarding InlineProfileReview.

    Synchronous (no job row). Returns 502 quickly on any provider error.
    Ownership check + 404 if no BVP yet. Each call is a paid LLM request, so it
    carries a light per-IP limit (the UI makes one request per profile).
    """
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    if not client.brand_voice_profile:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NO_BVP", "message": "No brand voice profile yet.", "detail": {}}},
        )

    bvp: dict = client.brand_voice_profile
    voice_section = _build_voice_injection(bvp) or _DEFAULT_VOICE

    try:
        preview_text = await _call_llm_preview(voice_section)
    except asyncio.TimeoutError:
        logger.warning("voice-preview: timeout for client %s after %.0fs", client_id, _VOICE_PREVIEW_TIMEOUT)
        raise HTTPException(status_code=502, detail={"error": {"code": "PROVIDER_ERROR", "message": "Voice preview unavailable.", "detail": {}}})
    except Exception as exc:
        logger.warning("voice-preview: provider error for client %s: %s", client_id, exc)
        raise HTTPException(status_code=502, detail={"error": {"code": "PROVIDER_ERROR", "message": "Voice preview unavailable.", "detail": {}}})

    # The prompt forbids em-dashes, but models still emit them; apply the same
    # output sanitization as every other generation path (project rule).
    preview_text = re.sub(r"\s*(?:—|--+)\s*", ", ", _extract_preview(preview_text)).strip(" ,\n")
    if not preview_text:
        logger.warning("voice-preview: no sample in the reply for client %s", client_id)
        raise HTTPException(status_code=502, detail={"error": {"code": "PROVIDER_ERROR", "message": "Voice preview unavailable.", "detail": {}}})

    return VoicePreviewResponse(preview=preview_text)
