import json
import logging
import uuid
from urllib.parse import quote
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

import httpx

logger = logging.getLogger(__name__)

from app.db.repositories.campaign_posts import clear_publish_attempt, list_campaign_posts_for_campaign
from app.services.publishing import connections_taking_part, has_publish_continuation
from app.services.video_publish import leg_publish_in_flight
from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, field_validator
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.exceptions import PlatformError
from app.core.rate_limit import limiter
from app.core.security import decrypt_credential, encrypt_credential
from app.core.sentry import mark_private
from app.db.connection import get_session
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.clients import get_client
from app.db.repositories.models import ArticleStatus, Client, PlatformConnection, UnscheduledReason, User, utcnow
from app.db.repositories.jobs import (
    create_job,
    finished_publish_jobs,
    is_reached_result,
    get_finished_publish_job,
    get_last_publish_results,
    get_publish_job_for_campaign,
    get_published_platforms_for_campaign,
    publishes_with_blog,
    read_scheduled_platforms,
    set_scheduled_platforms,
    set_with_blog,
    waiting_runs,
)
from app.db.repositories.platform_connections import (
    delete_connection,
    get_connection,
    get_connections_for_client,
    upsert_connection,
)
from app.services.connection_health import (
    connection_health,
    expiry_from_expires_in,
    parse_scopes,
    threads_token_expiry,
    x_token_expiry,
)
from app.integrations import github as github_integration
from app.integrations import linkedin as linkedin_integration
from app.integrations import meta as meta_integration
from app.integrations import threads_auth
from app.services import github_sign_in, repo_detection, running_work, youtube_connection
from app.services.github_connection import change_github_credential, lock_github_credential
from app.integrations import twitter as twitter_integration
from app.integrations import webflow as webflow_integration
from app.integrations import wordpress as wordpress_integration
from app.integrations import wordpress_com as wordpress_com_integration
from app.routers.account import session_rate_limit_key
from app.routers.leg_guard import VIDEO_STILL_PROCESSING_MESSAGE, still_publishing_message
from app.schemas.publishing import PublishRequest, PublishHeadlessRequest
from app.services import youtube_publish
from app.services.pre_publish_validation import uses_removed_video, validate_campaign_for_publish
from app.services.post_formats import (
    NOTHING_INCLUDED_MESSAGE,
    as_connected,
    excluded_platforms,
    same_destination,
    is_platform_included,
    platform_display_name,
)
from app.services.publish_results import OUTCOME_UNKNOWN_RESULT, is_failed_result, publish_result_message, request_began
from app.services.subscription_service import check_trial_not_expired
from app.workers.publish import publish_github_job, run_publish
from app.workers.publish_retry import run_publish_retry
from app.workers.running_publishes import detached
from app.services.video_removed import MEDIA_VIDEO_REMOVED, VIDEO_REMOVED_MESSAGE
from app.db.repositories.articles import (
    is_published,
    lock_waiting_article,
    set_article_schedule,
)
from app.services.articles import (
    article_error,
    copy_campaign_text,
    create_or_update_article_from_campaign,
    future_utc,
    has_content,
    publish_article,
    refuse_without_content,
)
from app.services import campaign_schedule
from app.services.campaign_review import drop_blog_schedule, lock_status
from app.services.campaign_schedule import Run
from app.services.confirm_live import (
    CONFIRMED_RESULT,
    PublishRunsError,
    ResultKnownError,
    confirm_live,
    platforms_with_unknown_result,
)

router = APIRouter(prefix="", tags=["publishing"])

ALL_PLATFORMS = ["wordpress", "webflow", "x", "linkedin", "github_pages", "instagram", "facebook_page", "threads", "youtube"]


def _extract_linkedin_target(encrypted_credentials: str) -> tuple[str, Optional[str], bool, bool]:
    """Return (target, org_name, org_capable, member_capable) from a LinkedIn credential blob.

    Defaults to personal. `org_capable` reflects whether the connection can post/read as an
    organization (w_organization_social). `member_capable` reflects whether the connection
    holds r_member_postAnalytics, the scope memberCreatorPostAnalytics requires for personal
    post analytics. Connections that predate the scope grant read False and degrade gracefully.
    """
    try:
        data = json.loads(decrypt_credential(encrypted_credentials))
        scopes = data.get("scopes") or ""
        target = data.get("target", "personal")
        org_name = data.get("org_name") or None
        org_capable = "w_organization_social" in scopes
        member_capable = "r_member_postAnalytics" in scopes
        return target, org_name, org_capable, member_capable
    except Exception:
        return "personal", None, False, False


def _extract_identifier(platform: str, encrypted_credentials: str) -> Optional[str]:
    try:
        data = json.loads(decrypt_credential(encrypted_credentials))
        if platform == "wordpress":
            return data.get("site_url") or None
        if platform == "wordpress-com":
            return data.get("blog_url") or None
        if platform == "webflow":
            return data.get("collection_id") or None
        if platform == "github_pages":
            return data.get("repo_full_name") or None
        if platform == "instagram":
            return data.get("username") or None
        if platform == "facebook_page":
            return data.get("page_name") or None
        if platform == "threads":
            return data.get("username") or None
        if platform == "youtube":
            return data.get("channel_title") or None
        return data.get("handle") or data.get("name") or None
    except Exception:
        return None


def _extract_github_account(encrypted_credentials: str) -> Optional[str]:
    """The GitHub account the app is installed on, when GitHub named it at a sign-in."""
    try:
        return json.loads(decrypt_credential(encrypted_credentials)).get("account_login") or None
    except Exception:
        return None


def _extract_github_detection(encrypted_credentials: str) -> Optional[dict]:
    try:
        data = json.loads(decrypt_credential(encrypted_credentials))
        detected_framework = data.get("detected_framework")
        if not detected_framework:
            return None
        return {
            "detected_framework": detected_framework,
            "publish_path": data.get("publish_path", ""),
            "confidence": data.get("confidence", "low"),
            "signals": data.get("signals", []),
            "candidates": data.get("candidates", []),
        }
    except Exception:
        logger.warning("Failed to extract github detection from credentials", exc_info=True)
        return None


def _extract_direct_commit_default(encrypted_credentials: str) -> bool:
    try:
        data = json.loads(decrypt_credential(encrypted_credentials))
        return bool(data.get("direct_commit_default", False))
    except Exception:
        logger.warning("Failed to extract direct_commit_default from GitHub credentials", exc_info=True)
        return False


def _check_ownership(client, user_id: uuid.UUID) -> None:
    if not client or client.user_id != user_id:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Client not found.", "detail": {}}},
        )


def _parse_user_id(current_user: dict) -> uuid.UUID:
    try:
        return uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}},
        )


@router.get("/clients/{client_id}/connections")
async def list_platform_connections(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    connections = await get_connections_for_client(db, client_id)
    connected_map = {pc.platform: pc for pc in connections}

    items = []
    for platform in ALL_PLATFORMS:
        if platform in connected_map:
            pc = connected_map[platform]
            item: dict = {
                "platform": platform,
                "connected": True,
                "account_identifier": _extract_identifier(platform, pc.encrypted_credentials),
            }
            linkedin_target: Optional[str] = None
            if platform == "github_pages":
                item["github_account"] = _extract_github_account(pc.encrypted_credentials)
                item["github_detection"] = _extract_github_detection(pc.encrypted_credentials)
                item["direct_commit_default"] = _extract_direct_commit_default(pc.encrypted_credentials)
            if platform == "linkedin":
                target, org_name, org_capable, member_capable = _extract_linkedin_target(pc.encrypted_credentials)
                linkedin_target = target
                item["linkedin_target"] = target
                if org_name:
                    item["linkedin_org_name"] = org_name
                item["linkedin_org_capable"] = org_capable
                item["linkedin_member_capable"] = member_capable
            if platform == "youtube":
                item.update(await youtube_connection.list_fields(db, user_id, pc))
            item.update(_health_fields(pc, platform, linkedin_target=linkedin_target))
            items.append(item)
        elif platform == "wordpress" and "wordpress-com" in connected_map:
            # WordPress.com connection shown under the wordpress card
            pc = connected_map["wordpress-com"]
            item = {
                "platform": "wordpress",
                "connected": True,
                "account_identifier": _extract_identifier("wordpress-com", pc.encrypted_credentials),
                "connected_via": "wordpress-com",
            }
            item.update(_health_fields(pc, "wordpress-com"))
            items.append(item)
        else:
            items.append({"platform": platform, "connected": False})

    return {
        "items": items,
        "linkedin_org_posting_enabled": bool(settings.LINKEDIN_ORG_POSTING_ENABLED),
        "youtube_available": youtube_connection.is_on(),
    }


def _health_fields(
    pc: PlatformConnection,
    platform: str,
    *,
    linkedin_target: Optional[str] = None,
) -> dict:
    """Health fields for one connected item (Story 34-33), read from columns only.

    Read-only: a token past ``token_expires_at`` reads ``expired`` without
    writing a mark.
    """
    stored_reason = getattr(pc, "reconnect_reason", None)
    expires_at = getattr(pc, "token_expires_at", None)
    if not isinstance(stored_reason, str):
        stored_reason = None
    if not isinstance(expires_at, datetime):
        expires_at = None
    scopes = getattr(pc, "granted_scopes", None)
    if not isinstance(scopes, list):
        scopes = None
    return connection_health(
        platform,
        granted_scopes=scopes,
        token_expires_at=expires_at,
        reconnect_reason=stored_reason,
        linkedin_target=linkedin_target,
        linkedin_org_enabled=bool(settings.LINKEDIN_ORG_POSTING_ENABLED),
    )


class ConnectionCreate(BaseModel):
    platform: str
    # WordPress fields
    site_url: Optional[str] = None
    credential: Optional[str] = None
    username: Optional[str] = None
    # Webflow fields
    token: Optional[str] = None
    collection_id: Optional[str] = None
    # X/LinkedIn fields (Story 5.2)
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    handle: Optional[str] = None


@router.post("/clients/{client_id}/connections", status_code=201)
@limiter.limit("10/minute", key_func=session_rate_limit_key)
async def create_platform_connection_route(
    request: Request,
    client_id: uuid.UUID,
    body: ConnectionCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await create_platform_connection(client_id, body, current_user, db)


async def create_platform_connection(
    client_id: uuid.UUID, body: ConnectionCreate, current_user: dict, db: AsyncSession
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    if body.platform == "wordpress":
        if not body.site_url or not body.credential:
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "MISSING_FIELDS", "message": "site_url and credential are required for WordPress.", "detail": {}}},
            )
        username = body.username or "admin"
        try:
            await wordpress_integration.validate_credentials(body.site_url, username, body.credential)
        except wordpress_integration.SiteNotReached as e:
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "SITE_NOT_REACHED", "message": e.message, "detail": {}}},
            )
        except PlatformError as e:
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "CREDENTIAL_VALIDATION_FAILED", "message": f"WordPress returned {e.status_code}: {e.message}", "detail": {}}},
            )
        cred_json = json.dumps({"site_url": body.site_url, "username": username, "credential": body.credential})
        account_identifier = body.site_url

    elif body.platform == "webflow":
        if not body.token or not body.collection_id:
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "MISSING_FIELDS", "message": "token and collection_id are required for Webflow.", "detail": {}}},
            )
        try:
            await webflow_integration.validate_token(body.token)
        except PlatformError as e:
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "CREDENTIAL_VALIDATION_FAILED", "message": f"Webflow returned {e.status_code}: {e.message}", "detail": {}}},
            )
        cred_json = json.dumps({"token": body.token, "collection_id": body.collection_id})
        account_identifier = body.collection_id

    else:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "UNSUPPORTED_PLATFORM", "message": f"Platform '{body.platform}' is not supported in this endpoint.", "detail": {}}},
        )

    encrypted = encrypt_credential(cred_json)
    # Saving working credentials is a sign-in: it clears any reconnect mark.
    await upsert_connection(
        db, client_id, body.platform, encrypted,
        token_expires_at=None,
        granted_scopes=None,
        clear_reconnect=True,
    )

    return {"platform": body.platform, "connected": True, "account_identifier": account_identifier}


@router.get("/clients/{client_id}/webflow/collections")
async def get_webflow_collections(
    client_id: uuid.UUID,
    token: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    try:
        collections = await webflow_integration.fetch_collections(token)
    except PlatformError as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "WEBFLOW_API_ERROR", "message": f"Webflow returned {e.status_code}: {e.message}", "detail": {}}},
        )

    return {"collections": collections}


class OAuthCallbackRequest(BaseModel):
    code: str
    code_verifier: Optional[str] = None


class MetaSelectPageRequest(BaseModel):
    page_id: str


_CREDENTIAL_SUBSTRINGS = frozenset(["client_secret", "access_token", "appsecret", "client_id"])

_SAFE_ERROR_MSGS: dict[tuple[str, str], str] = {
    ("meta", "TOKEN_EXCHANGE_FAILED"): "Meta authorization failed. Please try connecting again.",
    ("meta", "ACCOUNT_DISCOVERY_FAILED"): "Could not fetch your Facebook Pages. Ensure your Instagram is linked to a Facebook Page and try again.",
    ("threads", "TOKEN_EXCHANGE_FAILED"): "Threads authorization failed. Please try connecting again.",
    ("threads", "USER_FETCH_FAILED"): "Threads authorization failed. Please try connecting again.",
}


def _platform_error_msg(e: Exception, error_code: str = "") -> str:
    """Return a safe, non-credential error message for HTTP responses."""
    msg = getattr(e, "message", None)
    raw = str(msg) if msg is not None else str(e)
    platform = getattr(e, "platform", "")
    if any(sub in raw.lower() for sub in _CREDENTIAL_SUBSTRINGS):
        return _SAFE_ERROR_MSGS.get(
            (platform, error_code),
            "Authorization failed. Please try connecting again.",
        )
    return raw


@router.post("/clients/{client_id}/connections/x/callback", status_code=201)
async def x_oauth_callback(
    client_id: uuid.UUID,
    body: OAuthCallbackRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    if not body.code_verifier:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "MISSING_CODE_VERIFIER", "message": "code_verifier is required for X OAuth PKCE", "detail": {}}},
        )

    redirect_uri = f"{settings.APP_URL}/api/auth/x/callback"
    try:
        tokens = await twitter_integration.exchange_code_for_tokens(
            body.code, body.code_verifier, redirect_uri
        )
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": _platform_error_msg(e), "detail": {}}},
        )

    access_token = tokens.get("access_token", "")
    if not access_token:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": "X token exchange returned no access_token", "detail": {}}},
        )
    refresh_token = tokens.get("refresh_token", "")
    handle = await twitter_integration.get_user_handle(access_token)

    cred_json = json.dumps({"access_token": access_token, "refresh_token": refresh_token, "handle": handle})
    encrypted = encrypt_credential(cred_json)
    await upsert_connection(
        db, client_id, "x", encrypted,
        token_expires_at=x_token_expiry(tokens),
        granted_scopes=parse_scopes(tokens.get("scope")),
        clear_reconnect=True,
    )

    return {"platform": "x", "connected": True, "account_identifier": f"@{handle}"}


@router.post("/clients/{client_id}/connections/linkedin/callback", status_code=201)
async def linkedin_oauth_callback(
    client_id: uuid.UUID,
    body: OAuthCallbackRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    redirect_uri = f"{settings.APP_URL}/api/auth/linkedin/callback"
    try:
        token_data = await linkedin_integration.exchange_code_for_token(body.code, redirect_uri)
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": _platform_error_msg(e), "detail": {}}},
        )

    access_token = token_data["access_token"]
    scope_str = token_data.get("scope") or ""
    name = await linkedin_integration.get_user_name(access_token)

    # Preserve target/org selection from any existing credential so reconnect does not reset posting target.
    preserved: dict = {}
    existing_conn = await get_connection(db, client_id, "linkedin")
    if existing_conn:
        try:
            existing_data = json.loads(decrypt_credential(existing_conn.encrypted_credentials))
            for key in ("target", "org_id", "org_name"):
                if key in existing_data:
                    preserved[key] = existing_data[key]
        except Exception:
            pass

    cred_json = json.dumps({"access_token": access_token, "name": name, "scopes": scope_str, **preserved})
    encrypted = encrypt_credential(cred_json)
    await upsert_connection(
        db, client_id, "linkedin", encrypted,
        token_expires_at=expiry_from_expires_in(token_data.get("expires_in")),
        granted_scopes=parse_scopes(scope_str),
        clear_reconnect=True,
    )

    return {"platform": "linkedin", "connected": True, "account_identifier": name}


class LinkedInTargetPatchRequest(BaseModel):
    target: Literal["personal", "organization"]
    org_id: Optional[str] = None
    org_name: Optional[str] = None


@router.get("/clients/{client_id}/connections/linkedin/organizations")
async def list_linkedin_organizations(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    if not settings.LINKEDIN_ORG_POSTING_ENABLED:
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "FEATURE_DISABLED", "message": "LinkedIn company page posting is not yet enabled.", "detail": {}}},
        )

    connections = await get_connections_for_client(db, client_id)
    linkedin_conn = next((c for c in connections if c.platform == "linkedin"), None)
    if not linkedin_conn:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "LinkedIn connection not found.", "detail": {}}},
        )

    try:
        cred = json.loads(decrypt_credential(linkedin_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CREDENTIAL_ERROR", "message": "Failed to read LinkedIn credentials.", "detail": {}}},
        )

    access_token = cred.get("access_token", "")
    li_headers = {
        "Authorization": f"Bearer {access_token}",
        "LinkedIn-Version": linkedin_integration.LINKEDIN_API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as http_client:
            # Step 1: get org URNs where user is ADMINISTRATOR via versioned REST endpoint.
            acl_resp = await http_client.get(
                "https://api.linkedin.com/rest/organizationAcls",
                params={
                    "q": "roleAssignee",
                    "role": "ADMINISTRATOR",
                    "state": "APPROVED",
                },
                headers=li_headers,
            )
            if acl_resp.status_code in (401, 403):
                raise HTTPException(
                    status_code=403,
                    detail={"error": {"code": "token_insufficient_scope", "message": "Please reconnect LinkedIn to enable company page access.", "detail": {}}},
                )
            if acl_resp.status_code != 200:
                raise HTTPException(
                    status_code=502,
                    detail={"error": {"code": "LINKEDIN_API_ERROR", "message": f"LinkedIn API returned {acl_resp.status_code}.", "detail": {}}},
                )

            acl_elements = acl_resp.json().get("elements", [])
            # Parse org numeric IDs from URNs: urn:li:organization:123456
            org_ids = []
            for el in acl_elements:
                urn = el.get("organization", "")
                parts = urn.rsplit(":", 1)
                if len(parts) == 2 and parts[1].isdigit():
                    org_ids.append(parts[1])

            if not org_ids:
                return {"organizations": []}

            # Step 2: resolve name via /rest/organizations/{id} (localizedName is in the body;
            # no field projection supported). Step 3: follower count from /rest/networkSizes.
            organizations = []
            for org_id in org_ids:
                try:
                    org_resp = await http_client.get(
                        f"https://api.linkedin.com/rest/organizations/{org_id}",
                        headers=li_headers,
                    )
                    if org_resp.status_code != 200:
                        continue
                    org_name = org_resp.json().get("localizedName", "")
                    if not org_name:
                        continue
                    # Follower count lives on a separate endpoint.
                    follower_count = 0
                    try:
                        encoded_urn = quote(f"urn:li:organization:{org_id}", safe="")
                        size_resp = await http_client.get(
                            f"https://api.linkedin.com/rest/networkSizes/{encoded_urn}",
                            params={"edgeType": "COMPANY_FOLLOWED_BY_MEMBER"},
                            headers=li_headers,
                        )
                        if size_resp.status_code == 200:
                            follower_count = size_resp.json().get("firstDegreeSize", 0)
                    except Exception:
                        pass
                    organizations.append({"id": org_id, "name": org_name, "follower_count": follower_count})
                except Exception:
                    pass  # skip orgs whose detail call fails rather than aborting the whole list

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail={"error": {"code": "LINKEDIN_API_ERROR", "message": f"Failed to reach LinkedIn API: {str(exc)[:100]}", "detail": {}}},
        )

    return {"organizations": organizations}


@router.patch("/clients/{client_id}/connections/linkedin/target", status_code=200)
async def update_linkedin_target(
    client_id: uuid.UUID,
    body: LinkedInTargetPatchRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    if body.target == "organization" and not (body.org_id and body.org_name):
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "MISSING_ORG_FIELDS", "message": "org_id and org_name are required when target is 'organization'.", "detail": {}}},
        )

    connections = await get_connections_for_client(db, client_id)
    linkedin_conn = next((c for c in connections if c.platform == "linkedin"), None)
    if not linkedin_conn:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "LinkedIn connection not found.", "detail": {}}},
        )

    try:
        cred = json.loads(decrypt_credential(linkedin_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CREDENTIAL_ERROR", "message": "Failed to read LinkedIn credentials.", "detail": {}}},
        )

    cred["target"] = body.target
    if body.target == "organization":
        cred["org_id"] = body.org_id
        cred["org_name"] = body.org_name
    else:
        cred.pop("org_id", None)
        cred.pop("org_name", None)

    encrypted = encrypt_credential(json.dumps(cred))
    await upsert_connection(db, client_id, "linkedin", encrypted)

    return {
        "target": body.target,
        "org_id": cred.get("org_id"),
        "org_name": cred.get("org_name"),
    }


class WpComCallbackRequest(BaseModel):
    code: str


@router.post("/clients/{client_id}/connections/wordpress-com/callback", status_code=201)
async def wordpress_com_oauth_callback(
    client_id: uuid.UUID,
    body: WpComCallbackRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    redirect_uri = settings.WP_COM_REDIRECT_URI or f"{settings.APP_URL}/api/auth/wordpress-com/callback"
    try:
        tokens = await wordpress_com_integration.exchange_code_for_tokens(body.code, redirect_uri)
    except PlatformError as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": f"WordPress.com token exchange failed: {e.message}", "detail": {}}},
        )
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": f"WordPress.com token exchange failed: {str(e)[:200]}", "detail": {}}},
        )

    cred_json = json.dumps(tokens)
    encrypted = encrypt_credential(cred_json)
    # WordPress.com tokens have no known lifetime and no scope string.
    await upsert_connection(
        db, client_id, "wordpress-com", encrypted,
        token_expires_at=None,
        granted_scopes=None,
        clear_reconnect=True,
    )

    result: dict = {"platform": "wordpress-com", "connected": True}
    if tokens.get("blog_url"):
        result["account_identifier"] = tokens["blog_url"]
    return result


@router.post("/clients/{client_id}/connections/meta/callback", status_code=201, response_model=None)
async def meta_oauth_callback(
    client_id: uuid.UUID,
    body: OAuthCallbackRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict | JSONResponse:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    redirect_uri = f"{settings.APP_URL}/api/auth/meta/callback"

    # Step a: Exchange code for short-lived user token
    try:
        short_lived_token = await meta_integration.exchange_code_for_short_lived_token(body.code, redirect_uri)
    except Exception as e:
        logger.warning("Meta OAuth token exchange failed: %s", _platform_error_msg(e, "TOKEN_EXCHANGE_FAILED"), exc_info=True)
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": _platform_error_msg(e, "TOKEN_EXCHANGE_FAILED"), "detail": {}}},
        )

    # Step b: Exchange short-lived for 60-day long-lived token
    try:
        long_lived_token = await meta_integration.exchange_short_lived_for_long_lived_token(short_lived_token)
    except Exception as e:
        logger.warning("Meta OAuth token exchange failed: %s", _platform_error_msg(e, "TOKEN_EXCHANGE_FAILED"), exc_info=True)
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": _platform_error_msg(e, "TOKEN_EXCHANGE_FAILED"), "detail": {}}},
        )

    # Step c: Discover linked Pages and Instagram accounts
    try:
        pages = await meta_integration.discover_accounts(long_lived_token)
    except Exception as e:
        logger.warning("Meta OAuth step failed: %s", _platform_error_msg(e, "ACCOUNT_DISCOVERY_FAILED"), exc_info=True)
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "ACCOUNT_DISCOVERY_FAILED", "message": _platform_error_msg(e, "ACCOUNT_DISCOVERY_FAILED"), "detail": {}}},
        )

    # Multi-page path: require user selection
    if len(pages) > 1:
        pages_for_storage = []
        pages_for_picker = []
        for page in pages:
            page_id = page.get("id", "")
            page_name = page.get("name", "")
            page_access_token = page.get("access_token", "")
            ig_account = page.get("instagram_business_account")
            ig_user_id = ig_account.get("id", "") if ig_account else None
            ig_username = ig_account.get("username", "") if ig_account else None

            pages_for_storage.append({
                "id": page_id,
                "name": page_name,
                "access_token": page_access_token,
                "instagram_user_id": ig_user_id,
                "instagram_username": ig_username,
            })
            pages_for_picker.append({
                "id": page_id,
                "name": page_name,
                "has_instagram": bool(ig_user_id),
                "instagram_username": ig_username,
            })

        pending_cred = json.dumps({
            "long_lived_token": long_lived_token,
            "pages": pages_for_storage,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        encrypted_pending = encrypt_credential(pending_cred)
        await upsert_connection(db, client_id, "meta_pending", encrypted_pending)

        return JSONResponse(
            status_code=200,
            content={
                "status": "page_selection_required",
                "pages": pages_for_picker,
            },
        )

    # Single-page path: auto-select (existing logic)
    connected_platforms: list[str] = []

    for page in pages:
        page_id = page.get("id", "")
        page_name = page.get("name", "")
        page_access_token = page.get("access_token", "")
        ig_account = page.get("instagram_business_account")

        # Step d: Upsert Instagram connection for the first page that has a linked Instagram
        # Business Account. Only the first account is stored (one instagram row per client).
        if ig_account and "instagram" not in connected_platforms:
            ig_user_id = ig_account.get("id", "")
            ig_username = ig_account.get("username", "")
            if ig_user_id:
                ig_cred = json.dumps({
                    "instagram_user_id": ig_user_id,
                    "username": ig_username,
                    "page_access_token": page_access_token,
                    "facebook_page_id": page_id,
                    "facebook_page_name": page_name,
                })
                encrypted_ig = encrypt_credential(ig_cred)
                await upsert_connection(
                    db, client_id, "instagram", encrypted_ig,
                    token_expires_at=None,
                    granted_scopes=None,
                    clear_reconnect=True,
                )
                connected_platforms.append("instagram")

        # Step e: Upsert Facebook Page connection for the first page found
        if page_id and "facebook_page" not in connected_platforms:
            fb_cred = json.dumps({
                "page_id": page_id,
                "page_name": page_name,
                "page_access_token": page_access_token,
            })
            encrypted_fb = encrypt_credential(fb_cred)
            await upsert_connection(
                db, client_id, "facebook_page", encrypted_fb,
                token_expires_at=None,
                granted_scopes=None,
                clear_reconnect=True,
            )
            connected_platforms.append("facebook_page")

    if not connected_platforms:
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "NO_ACCOUNTS_FOUND", "message": "No Facebook Pages or Instagram Business Accounts were found for this Meta account.", "detail": {}}},
        )

    return {"connected_platforms": connected_platforms}


@router.post("/clients/{client_id}/connections/meta/select-page", status_code=201)
async def meta_select_page(
    client_id: uuid.UUID,
    body: MetaSelectPageRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    connections = await get_connections_for_client(db, client_id)
    pending_conn = next(
        (c for c in connections if c.platform == "meta_pending"), None
    )
    if not pending_conn:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NO_PENDING_CONNECTION", "message": "No pending Meta connection found. Please reconnect.", "detail": {}}},
        )

    try:
        pending_data = json.loads(decrypt_credential(pending_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "INVALID_PENDING_DATA", "message": "Pending Meta connection is corrupt. Please reconnect.", "detail": {}}},
        )

    created_at_str = pending_data.get("created_at", "")
    try:
        created_at = datetime.fromisoformat(created_at_str)
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - created_at > timedelta(seconds=600):
            raise ValueError("expired")
    except ValueError:
        raise HTTPException(
            status_code=410,
            detail={"error": {"code": "PENDING_CONNECTION_EXPIRED", "message": "The Meta connection session has expired. Please reconnect.", "detail": {}}},
        )

    long_lived_token = pending_data.get("long_lived_token", "")
    pages = pending_data.get("pages", [])

    selected = next((p for p in pages if p.get("id") == body.page_id), None)
    if not selected:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_PAGE_SELECTION", "message": "Selected page not found. Please reconnect.", "detail": {}}},
        )

    page_id = selected["id"]
    page_name = selected["name"]
    page_access_token = selected["access_token"]
    ig_user_id = selected.get("instagram_user_id")
    ig_username = selected.get("instagram_username")

    connected_platforms: list[str] = []

    if ig_user_id:
        ig_cred = json.dumps({
            "instagram_user_id": ig_user_id,
            "username": ig_username or "",
            "page_access_token": page_access_token,
            "facebook_page_id": page_id,
            "facebook_page_name": page_name,
        })
        await upsert_connection(
            db, client_id, "instagram", encrypt_credential(ig_cred),
            token_expires_at=None,
            granted_scopes=None,
            clear_reconnect=True,
        )
        connected_platforms.append("instagram")

    fb_cred = json.dumps({
        "page_id": page_id,
        "page_name": page_name,
        "page_access_token": page_access_token,
    })
    await upsert_connection(
        db, client_id, "facebook_page", encrypt_credential(fb_cred),
        token_expires_at=None,
        granted_scopes=None,
        clear_reconnect=True,
    )
    connected_platforms.append("facebook_page")

    if ig_user_id:
        threads_user_id = await meta_integration.discover_threads_user_id(
            ig_user_id, long_lived_token
        )
        if threads_user_id:
            # Threads through the Meta sign-in: a 60-day long-lived token like the
            # Threads callback, so it renews and expires the same way. No scope string.
            threads_acquired_at = datetime.now(timezone.utc)
            threads_cred = json.dumps({
                "threads_user_id": threads_user_id,
                "username": ig_username or "",
                "user_access_token": long_lived_token,
                "token_acquired_at": threads_acquired_at.isoformat(),
            })
            await upsert_connection(
                db, client_id, "threads", encrypt_credential(threads_cred),
                token_expires_at=threads_token_expiry(threads_acquired_at),
                granted_scopes=None,
                clear_reconnect=True,
            )
            connected_platforms.append("threads")

    await delete_connection(db, client_id, "meta_pending")

    return {"connected_platforms": connected_platforms}


@router.post("/clients/{client_id}/connections/threads/callback", status_code=201)
async def threads_oauth_callback(
    client_id: uuid.UUID,
    body: OAuthCallbackRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    redirect_uri = f"{settings.APP_URL}/api/auth/threads/callback"

    # Step a: Exchange code for short-lived token
    try:
        short_lived_token = await threads_auth.exchange_code_for_short_lived_token(body.code, redirect_uri)
    except Exception as e:
        logger.warning("Threads OAuth token exchange failed: %s", _platform_error_msg(e, "TOKEN_EXCHANGE_FAILED"), exc_info=True)
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": _platform_error_msg(e, "TOKEN_EXCHANGE_FAILED"), "detail": {}}},
        )

    # Step b: Exchange for 60-day long-lived token
    try:
        long_lived_token = await threads_auth.exchange_short_lived_for_long_lived_token(short_lived_token)
    except Exception as e:
        logger.warning("Threads OAuth token exchange failed: %s", _platform_error_msg(e, "TOKEN_EXCHANGE_FAILED"), exc_info=True)
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "TOKEN_EXCHANGE_FAILED", "message": _platform_error_msg(e, "TOKEN_EXCHANGE_FAILED"), "detail": {}}},
        )

    # Step c: Fetch Threads user info
    try:
        user_info = await threads_auth.get_threads_user(long_lived_token)
    except Exception as e:
        logger.warning("Threads OAuth user fetch failed: %s", _platform_error_msg(e, "USER_FETCH_FAILED"), exc_info=True)
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "USER_FETCH_FAILED", "message": _platform_error_msg(e, "USER_FETCH_FAILED"), "detail": {}}},
        )

    threads_user_id = user_info.get("id", "")
    username = user_info.get("username", "")
    if not threads_user_id:
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "USER_FETCH_FAILED", "message": "Could not retrieve Threads user ID.", "detail": {}}},
        )

    # Step d: Upsert the threads platform connection
    token_acquired_at = datetime.now(timezone.utc)
    threads_cred = json.dumps({
        "threads_user_id": threads_user_id,
        "username": username,
        "user_access_token": long_lived_token,
        "token_acquired_at": token_acquired_at.isoformat(),
    })
    encrypted = encrypt_credential(threads_cred)
    await upsert_connection(
        db, client_id, "threads", encrypted,
        token_expires_at=threads_token_expiry(token_acquired_at),
        granted_scopes=None,
        clear_reconnect=True,
    )

    return {"connected_platforms": ["threads"]}


class YouTubeStartRequest(BaseModel):
    state: str = Field(pattern=r"^[A-Za-z0-9_-]{32,128}$")
    code_challenge: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class YouTubeCallbackRequest(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    code_verifier: str = Field(min_length=43, max_length=128)


class YouTubeSettingsPatch(BaseModel):
    made_for_kids: StrictBool
    # The channel the person was asked about. Refused when another one is connected by now.
    channel_id: Optional[str] = Field(default=None, max_length=128)


def _youtube_error(e: youtube_connection.YouTubeConnectionError) -> HTTPException:
    return HTTPException(
        status_code=e.status_code, detail={"error": {"code": e.code, "message": e.message, "detail": {}}}
    )


@router.post("/clients/{client_id}/connections/youtube/start")
async def start_youtube_sign_in(
    client_id: uuid.UUID,
    body: YouTubeStartRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Where to send the person at Google, or None while the keys are missing."""
    _check_ownership(await get_client(db, client_id), _parse_user_id(current_user))
    if not youtube_connection.is_on():
        return {"authorize_url": None}
    return {"authorize_url": youtube_connection.authorize_url(body.state, body.code_challenge)}


@router.post("/clients/{client_id}/connections/youtube/callback", status_code=201)
@limiter.limit("10/minute", key_func=session_rate_limit_key)
async def youtube_callback(
    request: Request,
    client_id: uuid.UUID,
    body: YouTubeCallbackRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    mark_private()  # the body holds a sign-in code
    user_id = _parse_user_id(current_user)
    _check_ownership(await get_client(db, client_id), user_id)
    if not youtube_connection.is_on():
        raise _youtube_error(
            youtube_connection.YouTubeConnectionError(400, "YOUTUBE_NOT_AVAILABLE", youtube_connection.NOT_AVAILABLE)
        )
    try:
        return await youtube_connection.connect(db, user_id, client_id, body.code, body.code_verifier)
    except youtube_connection.YouTubeConnectionError as e:
        refused = _youtube_error(e)
    raise refused  # outside the except, so the error carries no frame that held a token


@router.patch("/clients/{client_id}/connections/youtube/settings")
async def patch_youtube_settings(
    client_id: uuid.UUID,
    body: YouTubeSettingsPatch,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    _check_ownership(await get_client(db, client_id), _parse_user_id(current_user))
    try:
        return await youtube_connection.set_made_for_kids(db, client_id, body.made_for_kids, body.channel_id)
    except youtube_connection.YouTubeConnectionError as e:
        raise _youtube_error(e) from None


def _installation_number(v: str) -> str:
    if not (v.isascii() and v.isdigit() and len(v) <= 20):
        raise ValueError("installation_id must be numeric")
    # One spelling per number: "0123" is the installation 123 and has to compare equal to it.
    return str(int(v))


class GitHubConnectRequest(BaseModel):
    installation_id: str
    # From the sign-in, when the person chose an account from the list.
    proof: Optional[str] = Field(default=None, max_length=2_000_000)
    # The person knows that the repository chosen before goes away.
    replace: bool = False

    @field_validator("installation_id")
    @classmethod
    def validate_numeric(cls, v: str) -> str:
        return _installation_number(v)


class GitHubSignInStartRequest(BaseModel):
    state: str = Field(pattern=r"^[A-Za-z0-9_-]{32,128}$")
    code_challenge: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    # The person wants another GitHub account, so GitHub asks which user to sign in as.
    choose: bool = False


class GitHubSignInCallbackRequest(BaseModel):
    code: str = Field(min_length=1, max_length=512)
    code_verifier: str = Field(min_length=43, max_length=128)
    # The person asked to pick an account, so show the list even when it has one entry.
    choose: bool = False
    # The installation they just came from. It comes from an address: a hint, never proof.
    installation_id: Optional[str] = None

    @field_validator("installation_id")
    @classmethod
    def validate_numeric(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else _installation_number(v)


class GitHubRepoPatchRequest(BaseModel):
    repo_full_name: str

    @field_validator("repo_full_name")
    @classmethod
    def validate_repo_format(cls, v: str) -> str:
        import re
        if not re.match(r"^[a-zA-Z0-9._-]+/[a-zA-Z0-9._\-]+$", v):
            raise ValueError("repo_full_name must be in 'owner/repo' format")
        return v


def _403_not_owner() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={"error": {"code": "FORBIDDEN", "message": "You do not own this client.", "detail": {}}},
    )


def _check_github_ownership(client, user_id: uuid.UUID) -> None:
    if not client or client.user_id != user_id:
        raise _403_not_owner()


@router.get("/connections/github/installation-id")
async def get_existing_github_installation_id(
    client_id: Optional[uuid.UUID] = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Return a GitHub App installation_id for this user.

    The installation this Client uses comes first, so a reconnect keeps its
    repository. Then the user-level field (survives client disconnects), then any
    active client connection. Used by the frontend to skip the GitHub install flow
    when the app is already installed on the user's account.
    """
    user_id = _parse_user_id(current_user)

    if client_id is not None:
        client = await get_client(db, client_id)
        _check_github_ownership(client, user_id)
        own = await _github_credential(db, client_id)
        if own and own.get("installation_id"):
            return {"installation_id": str(own["installation_id"])}

    # User-level field: populated on every successful GitHub connect and
    # preserved even after client connections are deleted.
    user_result = await db.execute(select(User.github_installation_id).where(User.id == user_id))
    user_installation_id = user_result.scalar_one_or_none()
    if user_installation_id:
        return {"installation_id": user_installation_id}

    # Fallback: scan active client connections (pre-migration rows).
    result = await db.execute(
        select(PlatformConnection.encrypted_credentials)
        .join(Client, PlatformConnection.client_id == Client.id)
        .where(Client.user_id == user_id, PlatformConnection.platform == "github_pages")
        .limit(1)
    )
    row = result.scalar_one_or_none()
    if row is None:
        return {"installation_id": None}
    try:
        cred = json.loads(decrypt_credential(row))
        installation_id = cred.get("installation_id")
        # Backfill the user-level field, but never over a number stored meanwhile.
        if installation_id:
            await db.execute(
                User.__table__.update()
                .where(User.id == user_id, User.github_installation_id.is_(None))
                .values(github_installation_id=str(installation_id), github_installation_proven_at=None)
            )
            await db.commit()
        return {"installation_id": installation_id}
    except Exception:
        logger.warning("Failed to decrypt GitHub credential for installation-id lookup", exc_info=True)
        return {"installation_id": None}


async def _belongs_to_somebody_else(db: AsyncSession, installation_id: str, user_id: uuid.UUID) -> bool:
    """Whether another account uses this GitHub installation.

    The number comes from the browser and our app's key opens every installation, so
    without this check a typed number would open another customer's repositories.
    """
    linked = await db.execute(
        select(User.id).where(User.github_installation_id == installation_id, User.id != user_id).limit(1)
    )
    if linked.scalar_one_or_none() is not None:
        return True
    # The account keeps only its latest installation; the connections know the others.
    others = await db.execute(
        select(PlatformConnection.encrypted_credentials)
        .join(Client, PlatformConnection.client_id == Client.id)
        .where(Client.user_id != user_id, PlatformConnection.platform == "github_pages")
    )
    for encrypted in others.scalars().all():
        try:
            used = json.loads(decrypt_credential(encrypted)).get("installation_id")
        except Exception:
            logger.warning("Unreadable GitHub credential skipped in the installation check")
            continue
        if str(used) == installation_id:
            return True
    return False


#: Without GitHub's sign-in, only an installation this fresh can be connected.
_NEW_INSTALLATION_MAX_AGE = timedelta(minutes=60)


#: What finding a repository's framework stores.
_GITHUB_DETECTION_FIELDS = ("detected_framework", "publish_path", "confidence", "signals", "candidates")


def _github_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": {"code": code, "message": message, "detail": {}}})


def _github_proof_required() -> HTTPException:
    return _github_error(
        403, "GITHUB_PROOF_REQUIRED", "Sign in to GitHub first, so we can see which repositories you can write to."
    )


def _github_installation_gone() -> HTTPException:
    return _github_error(
        409, "GITHUB_INSTALLATION_GONE",
        "PersonPress cannot open this GitHub account any more. The app was removed or suspended there. "
        "Try again from the GitHub Pages card.",
    )


async def _github_credential(db: AsyncSession, client_id: uuid.UUID) -> Optional[dict]:
    """The Client's stored GitHub credential, or None when there is no readable one."""
    connection = await get_connection(db, client_id, "github_pages")
    if connection is None:
        return None
    try:
        return json.loads(decrypt_credential(connection.encrypted_credentials))
    except Exception:
        logger.warning("Unreadable GitHub credential of client %s", client_id)
        return None


async def _github_installation_token(installation_id: str, failure_code: str) -> dict:
    """A new installation token. Tells a removed or suspended app apart from a failure that can pass."""
    gone = False
    try:
        return await github_integration.get_installation_token(installation_id)
    except PlatformError as e:
        logger.warning("No token for GitHub installation %s (%s)", installation_id, e.status_code)
        gone = e.status_code in (403, 404) and "rate limit" not in e.message.lower()
    except httpx.HTTPError as e:
        logger.warning("No token for GitHub installation %s (%s)", installation_id, type(e).__name__)
    if gone:
        raise _github_installation_gone()
    raise _github_error(400, failure_code, "GitHub did not answer as expected. Try again in a minute.")


async def _own_github_credentials(db: AsyncSession, user_id: uuid.UUID, installation_id: str) -> list[dict]:
    """The stored credentials of this person's connections to the installation."""
    rows = await db.execute(
        select(PlatformConnection.encrypted_credentials)
        .join(Client, PlatformConnection.client_id == Client.id)
        .where(Client.user_id == user_id, PlatformConnection.platform == "github_pages")
    )
    found = []
    for encrypted in rows.scalars().all():
        try:
            cred = json.loads(decrypt_credential(encrypted))
        except Exception:
            logger.warning("Unreadable GitHub credential skipped in the installation check")
            continue
        if str(cred.get("installation_id")) == installation_id:
            found.append(cred)
    return found


def _newest_github_proof(creds: list[dict]) -> Optional[github_sign_in.Proof]:
    """The list GitHub confirmed last. Not by updated_at: a token refresh changes that."""
    proofs = [
        github_sign_in.Proof(
            c["writable_repos"], github_sign_in.as_utc(datetime.fromisoformat(c["writable_at"])), c.get("account_login")
        )
        for c in creds
        if "writable_repos" in c and c.get("writable_at")
    ]
    return max(proofs, key=lambda p: p.at, default=None)


async def _stored_github_installation(
    db: AsyncSession, user_id: uuid.UUID
) -> tuple[Optional[str], Optional[datetime]]:
    """(the number the account keeps, when GitHub confirmed it for this person)."""
    result = await db.execute(
        select(User.github_installation_id, User.github_installation_proven_at).where(User.id == user_id)
    )
    row = result.one_or_none()
    return (row[0], row[1]) if row else (None, None)


async def _check_installation_without_sign_in(db: AsyncSession, user_id: uuid.UUID, installation_id: str) -> None:
    """The rule while GitHub's sign-in is off.

    A number that was confirmed for this person, or that one of their connections
    uses, passes. Any other number must be free and, when we never saw it, installed
    just now. Every refusal reads the same, so the answer says nothing about a number.
    """
    stored, proven_at = await _stored_github_installation(db, user_id)
    if stored == installation_id and proven_at is not None:
        return
    if await _own_github_credentials(db, user_id, installation_id):
        return
    reason = None
    if stored != installation_id:
        try:
            created_at = await github_integration.get_installation_created_at(installation_id)
            if datetime.now(timezone.utc) - created_at > _NEW_INSTALLATION_MAX_AGE:
                reason = f"installed {created_at.isoformat()}, more than {_NEW_INSTALLATION_MAX_AGE} ago"
        except PlatformError as e:
            reason = f"not readable ({e.status_code})"
    if await _belongs_to_somebody_else(db, installation_id, user_id):
        reason = "used by another account"
    if reason is None:
        return
    logger.warning(
        "GitHub installation %s refused for user %s: %s. "
        "Set GITHUB_APP_CLIENT_SECRET so people can prove access.", installation_id, user_id, reason,
    )
    raise _github_error(
        403, "GITHUB_INSTALLATION_NOT_ACCEPTED",
        "We could not confirm that this GitHub account is yours. Try again in a minute. If PersonPress was "
        "installed on it more than an hour ago, remove the app on GitHub and install it again. That cuts off "
        "every other connection that uses it. If it still does not work, write to support@personnapress.com.",
    )


def _keeps_github_repository(cred: Optional[dict], installation_id: str, writable: Optional[list]) -> bool:
    """Whether the repository chosen before is still allowed after connecting to the installation.

    ``writable`` None: there is no list, so the installation itself is the limit.
    """
    if not cred or not cred.get("repo_full_name") or str(cred.get("installation_id")) != installation_id:
        return False
    return writable is None or github_sign_in.RepositoryList(writable).has(
        cred.get("repo_id"), cred["repo_full_name"]
    )


async def _store_github_connection(
    db: AsyncSession,
    client_id: uuid.UUID,
    user_id: uuid.UUID,
    installation_id: str,
    *,
    proof: Optional[github_sign_in.Proof] = None,
    proven_now: bool = False,
    replace: bool = False,
) -> dict:
    """Connect the Client to an installation the caller has already checked.

    The same installation keeps the chosen repository and its settings while the
    repository is still allowed. A choice is dropped only with ``replace``.
    """
    token_data = await _github_installation_token(installation_id, "GITHUB_TOKEN_EXCHANGE_FAILED")

    old = await lock_github_credential(db, client_id)
    keeps = _keeps_github_repository(old, installation_id, proof.repositories if proof else None)
    if old and old.get("repo_full_name") and not keeps and not replace:
        await db.commit()  # ends the lock
        raise _github_error(
            409, "GITHUB_CHOICE_REQUIRED",
            f"This Client publishes to {old['repo_full_name']}. Choose the GitHub account to use from now on.",
        )

    cred = {
        **(old if keeps else {"repo_full_name": None}),
        "installation_id": installation_id,
        "installation_token": token_data["token"],
        "expires_at": token_data["expires_at"],
    }
    if proof is not None:
        # The user token is gone, so what it could write to is kept here, with its date.
        cred["writable_repos"] = proof.repositories
        cred["writable_at"] = proof.at.isoformat()
        if proof.login:
            cred["account_login"] = proof.login
    # GitHub installation tokens renew themselves; a connect clears any reconnect mark.
    await upsert_connection(
        db, client_id, "github_pages", encrypt_credential(json.dumps(cred)),
        token_expires_at=None,
        granted_scopes=None,
        clear_reconnect=True,
    )

    # Persist installation_id at user level so it survives client disconnects. The
    # proof belongs to one number: another number starts without it.
    proven_at = proof.at if proof and proven_now else case(
        (User.github_installation_id == installation_id, User.github_installation_proven_at), else_=None
    )
    await db.execute(
        User.__table__.update()
        .where(User.id == user_id)
        .values(github_installation_id=installation_id, github_installation_proven_at=proven_at)
    )
    await db.commit()

    return {"platform": "github_pages", "connected": True, "account_identifier": cred["repo_full_name"]}


@router.post("/clients/{client_id}/connections/github/start")
async def start_github_sign_in(
    client_id: uuid.UUID,
    body: GitHubSignInStartRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Where to send the person to sign in at GitHub, or None while the sign-in is off."""
    user_id = _parse_user_id(current_user)
    _check_github_ownership(await get_client(db, client_id), user_id)
    if not github_sign_in.is_on():
        return {"authorize_url": None}
    return {"authorize_url": github_sign_in.authorize_url(body.state, body.code_challenge, body.choose)}


@router.post("/clients/{client_id}/connections/github/callback")
@limiter.limit("10/minute", key_func=session_rate_limit_key)
async def github_sign_in_callback(
    request: Request,
    client_id: uuid.UUID,
    body: GitHubSignInCallbackRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Finish the sign-in: connected, a choice of accounts, or nothing installed yet."""
    mark_private()  # the body holds a sign-in code
    user_id = _parse_user_id(current_user)
    _check_github_ownership(await get_client(db, client_id), user_id)
    if not github_sign_in.is_on():
        raise _github_error(400, "GITHUB_SIGN_IN_OFF", "GitHub sign-in is not available. Try again from the GitHub Pages card.")

    accounts = None
    try:
        accounts = await github_sign_in.read_accounts(body.code, body.code_verifier)
    except PlatformError as e:
        logger.warning("GitHub sign-in failed (%s): %s", e.status_code, e.message)
    if accounts is None:  # outside the except, so the error carries no frame that held the token
        raise _github_error(
            502, "GITHUB_SIGN_IN_FAILED", "GitHub did not confirm your sign-in. Try again from the GitHub Pages card."
        )

    if not accounts:
        return {"status": "install"}

    current = await _github_credential(db, client_id)
    chosen_before = current.get("repo_full_name") if current else None
    keeps = {a.installation_id: _keeps_github_repository(current, a.installation_id, a.repositories) for a in accounts}
    usable = {a.installation_id for a in accounts if a.state == "ok"}
    only = accounts[0]
    if (
        len(accounts) == 1
        and only.state == "ok"
        and not body.choose
        and body.installation_id in (None, only.installation_id)
        and (not chosen_before or keeps[only.installation_id])
    ):
        connection = await _store_github_connection(
            db, client_id, user_id, only.installation_id,
            proof=github_sign_in.Proof(only.repositories, datetime.now(timezone.utc), only.login), proven_now=True,
        )
        return {"status": "connected", "account_identifier": connection["account_identifier"]}

    return {
        "status": "choose",
        "accounts": [
            {
                "installation_id": a.installation_id,
                "login": a.login,
                "type": a.type,
                "repositories": len(a.repositories),
                "state": a.state,
                "keeps_repository": keeps[a.installation_id],
                "in_use": current is not None and str(current.get("installation_id")) == a.installation_id,
            }
            for a in accounts
        ],
        "current_repository": chosen_before,
        "preselected": body.installation_id if body.installation_id in usable else None,
        # GitHub can take a moment to list an account the app was just installed on. The
        # page sends its number again with the next look, only so it can be preselected.
        "missing": body.installation_id if body.installation_id not in keeps else None,
        "proof": github_sign_in.create_choice_token(user_id, accounts),
    }


@router.post("/clients/{client_id}/connections/github", status_code=201)
@limiter.limit("10/minute", key_func=session_rate_limit_key)
async def connect_github_route(
    request: Request,
    client_id: uuid.UUID,
    body: GitHubConnectRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await connect_github(client_id, body, current_user, db)


async def connect_github(client_id: uuid.UUID, body: GitHubConnectRequest, current_user: dict, db: AsyncSession) -> dict:
    if body.proof is not None:
        mark_private()  # it names private repositories
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_github_ownership(client, user_id)

    if not github_sign_in.is_on():
        await _check_installation_without_sign_in(db, user_id, body.installation_id)
        # A list from the time the sign-in was on still limits the connection.
        known = _newest_github_proof(await _own_github_credentials(db, user_id, body.installation_id))
        return await _store_github_connection(
            db, client_id, user_id, body.installation_id, proof=known, replace=body.replace
        )

    if body.proof is not None:
        confirmed = github_sign_in.read_choice_token(body.proof, user_id)
        if confirmed is None:
            raise _github_proof_required()
        if body.installation_id not in confirmed:
            raise _github_error(
                403, "GITHUB_ACCOUNT_NOT_ALLOWED", "GitHub did not list this account for you. Choose another one."
            )
        return await _store_github_connection(
            db, client_id, user_id, body.installation_id,
            proof=confirmed[body.installation_id], proven_now=True, replace=True,
        )

    # Confirmed before: the list is on the person's other connections. A list older than
    # the last confirmation does not count, because GitHub may have said less since.
    stored, proven_at = await _stored_github_installation(db, user_id)
    if stored != body.installation_id or not github_sign_in.still_proven(proven_at):
        raise _github_proof_required()
    known = _newest_github_proof(await _own_github_credentials(db, user_id, body.installation_id))
    if known is None or known.at < github_sign_in.as_utc(proven_at):
        raise _github_proof_required()
    return await _store_github_connection(
        db, client_id, user_id, body.installation_id, proof=known, replace=body.replace
    )


def _allowed_repository_list(cred: dict) -> Optional[github_sign_in.RepositoryList]:
    """What the person could write to when GitHub confirmed it. None: no list, the installation is the limit.

    A stored list counts whether the sign-in is on or off. Without one, the sign-in
    must happen first when it is on.
    """
    if "writable_repos" in cred:
        return github_sign_in.RepositoryList(cred["writable_repos"])
    if github_sign_in.is_on():
        raise _github_proof_required()
    return None


def _github_list_refused(e: PlatformError) -> HTTPException:
    if getattr(e, "closed", False):
        return _github_installation_gone()
    return _github_error(400, "GITHUB_REPOS_FETCH_FAILED", "GitHub did not send your repositories. Try again in a minute.")


@router.patch("/clients/{client_id}/connections/github/repo", status_code=200)
async def select_github_repo(
    client_id: uuid.UUID,
    body: GitHubRepoPatchRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_github_ownership(client, user_id)

    connections = await get_connections_for_client(db, client_id)
    github_conn = next((c for c in connections if c.platform == "github_pages"), None)
    if not github_conn:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "GitHub connection not found.", "detail": {}}},
        )

    try:
        cred = json.loads(decrypt_credential(github_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CREDENTIAL_ERROR", "message": "Failed to read GitHub credentials.", "detail": {}}},
        )
    allowed = _allowed_repository_list(cred)
    cred = await _refresh_github_token_if_needed(cred, db, client_id)
    try:
        repository = await github_integration.find_installation_repository(
            cred["installation_token"], body.repo_full_name
        )
    except PlatformError as e:
        raise _github_list_refused(e)
    if repository is None or (allowed and not allowed.has(repository["id"], repository["full_name"])):
        raise _github_error(
            403, "GITHUB_REPO_NOT_ALLOWED", "You cannot publish to this repository. Choose one from the list."
        )
    saved = await change_github_credential(
        db, client_id, cred["installation_id"],
        {"repo_full_name": repository["full_name"], "repo_id": repository["id"]},
        first=lambda stored: _forget_another_repository(stored, repository),
    )
    if saved is None:
        raise _github_connection_changed()

    return {"platform": "github_pages", "connected": True, "account_identifier": repository["full_name"]}


def _forget_another_repository(cred: dict, repository: dict) -> None:
    """The framework, the folder and direct commits belong to one repository. A new name keeps them."""
    if not cred.get("repo_full_name"):
        return
    if cred.get("repo_id") is not None:
        same = cred["repo_id"] == repository["id"]
    else:
        same = cred["repo_full_name"].lower() == repository["full_name"].lower()
    if not same:
        for name in (*_GITHUB_DETECTION_FIELDS, "direct_commit_default"):
            cred.pop(name, None)


def _github_connection_changed() -> HTTPException:
    return _github_error(
        409, "GITHUB_CONNECTION_CHANGED", "This GitHub connection was changed in another window. Reload the page."
    )


async def _refresh_github_token_if_needed(cred: dict, db: AsyncSession, client_id: uuid.UUID) -> dict:
    """Refresh the GitHub installation token if within 5 minutes of expiry. Returns updated cred."""
    from datetime import datetime, timedelta, timezone

    expires_at = cred.get("expires_at", "")
    needs_refresh = True
    if expires_at:
        try:
            expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            needs_refresh = datetime.now(timezone.utc) >= expiry - timedelta(minutes=5)
        except ValueError:
            pass

    if needs_refresh:
        installation_id = cred.get("installation_id")
        if not installation_id:
            raise HTTPException(
                status_code=409,
                detail={"error": {"code": "INVALID_CREDENTIAL", "message": "GitHub connection is missing installation_id.", "detail": {}}},
            )
        token_data = await _github_installation_token(installation_id, "GITHUB_TOKEN_REFRESH_FAILED")
        saved = await change_github_credential(
            db, client_id, installation_id,
            {"installation_token": token_data["token"], "expires_at": token_data["expires_at"]},
        )
        if saved is None:
            raise _github_connection_changed()
        return saved

    return cred


@router.get("/clients/{client_id}/connections/github/repos")
async def list_github_repos(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_github_ownership(client, user_id)

    connections = await get_connections_for_client(db, client_id)
    github_conn = next((c for c in connections if c.platform == "github_pages"), None)
    if not github_conn:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "GitHub connection not found.", "detail": {}}},
        )

    try:
        cred = json.loads(decrypt_credential(github_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CREDENTIAL_ERROR", "message": "Failed to read GitHub credentials.", "detail": {}}},
        )

    if not cred.get("installation_id"):
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "INVALID_CREDENTIAL", "message": "GitHub connection is missing installation_id.", "detail": {}}},
        )

    allowed = _allowed_repository_list(cred)
    cred = await _refresh_github_token_if_needed(cred, db, client_id)
    try:
        repositories = await github_integration.get_installation_repositories(cred["installation_token"])
    except PlatformError as e:
        raise _github_list_refused(e)
    return {"repos": [
        {"full_name": r["full_name"], "private": r["private"]}
        for r in repositories
        if allowed is None or allowed.has(r["id"], r["full_name"])
    ]}


@router.post("/clients/{client_id}/connections/github/detect", status_code=200)
async def detect_github_framework(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_github_ownership(client, user_id)

    connections = await get_connections_for_client(db, client_id)
    github_conn = next((c for c in connections if c.platform == "github_pages"), None)
    if not github_conn:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "GitHub connection not found.", "detail": {}}},
        )

    try:
        cred = json.loads(decrypt_credential(github_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CREDENTIAL_ERROR", "message": "Failed to read GitHub credentials.", "detail": {}}},
        )

    repo_full_name = cred.get("repo_full_name")
    if not repo_full_name:
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "NO_REPO_SELECTED", "message": "No repository selected. Select a repository first.", "detail": {}}},
        )

    cred = await _refresh_github_token_if_needed(cred, db, client_id)

    if not cred.get("installation_token"):
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "INVALID_CREDENTIAL", "message": "GitHub connection is missing installation_token.", "detail": {}}},
        )

    try:
        result = await repo_detection.detect_framework(cred["installation_token"], repo_full_name)
    except PlatformError as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "GITHUB_DETECTION_FAILED", "message": e.message, "detail": {}}},
        )

    saved = await change_github_credential(
        db, client_id, cred.get("installation_id"), {key: result[key] for key in _GITHUB_DETECTION_FIELDS}
    )
    if saved is None:
        raise _github_connection_changed()

    return result


class FrameworkSelectRequest(BaseModel):
    detected_framework: str
    publish_path: str | None = None

    @field_validator("detected_framework")
    @classmethod
    def validate_framework(cls, v: str) -> str:
        from app.services.repo_detection import SELECTABLE_FRAMEWORKS
        if v not in SELECTABLE_FRAMEWORKS:
            raise ValueError(f"detected_framework must be one of {sorted(SELECTABLE_FRAMEWORKS)}")
        return v


@router.patch("/clients/{client_id}/connections/github/framework", status_code=200)
async def select_github_framework(
    client_id: uuid.UUID,
    body: FrameworkSelectRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_github_ownership(client, user_id)

    connections = await get_connections_for_client(db, client_id)
    github_conn = next((c for c in connections if c.platform == "github_pages"), None)
    if not github_conn:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "GitHub connection not found.", "detail": {}}},
        )

    try:
        cred = json.loads(decrypt_credential(github_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CREDENTIAL_ERROR", "message": "Failed to read GitHub credentials.", "detail": {}}},
        )

    if not cred.get("repo_full_name"):
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "NO_REPO_SELECTED", "message": "No repository selected. Select a repository first.", "detail": {}}},
        )

    from app.services.repo_detection import FRAMEWORK_PUBLISH_PATHS
    framework = body.detected_framework
    if body.publish_path is not None:
        if ".." in body.publish_path or body.publish_path.startswith("/"):
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "INVALID_PATH", "message": "publish_path must not contain '..' or a leading '/'.", "detail": {}}},
            )
    resolved_path = body.publish_path or FRAMEWORK_PUBLISH_PATHS[framework]
    cred["detected_framework"] = framework
    cred["publish_path"] = resolved_path
    cred["confidence"] = "high"
    cred["signals"] = []
    cred["candidates"] = []
    encrypted = encrypt_credential(json.dumps(cred))
    await upsert_connection(db, client_id, "github_pages", encrypted)

    return {
        "detected_framework": framework,
        "publish_path": resolved_path,
        "confidence": "high",
        "signals": [],
        "candidates": [],
    }


class GitHubPublishRequest(BaseModel):
    mode: str
    author: str | None = None
    categories: list[str] | None = None
    #: False: the commit does not put the hosted Blog live.
    with_blog: bool = True

    @field_validator("mode")
    @classmethod
    def validate_mode(cls, v: str) -> str:
        if v not in ("pr", "commit"):
            raise ValueError("mode must be 'pr' or 'commit'")
        return v

    @field_validator("author", mode="before")
    @classmethod
    def normalize_author(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v


@router.post("/campaigns/{campaign_id}/publish/github", status_code=202)
async def publish_campaign_github(
    campaign_id: uuid.UUID,
    body: GitHubPublishRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)

    campaign = await get_campaign(db, campaign_id)
    if not campaign:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        )

    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "FORBIDDEN", "message": "You do not own this campaign.", "detail": {}}},
        )

    if campaign.status != "approved":
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "INVALID_STATUS", "message": "Only approved campaigns can be published to GitHub.", "detail": {}}},
        )

    if body.mode == "pr" and campaign.github_pr_url:
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "PR_ALREADY_OPEN", "message": "A pull request is already open for this campaign.", "detail": {"pr_url": campaign.github_pr_url}}},
        )

    connections = await get_connections_for_client(db, campaign.client_id)
    github_conn = next((c for c in connections if c.platform == "github_pages"), None)
    if not github_conn:
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "NO_GITHUB_CONNECTION", "message": "No GitHub connection found for this client.", "detail": {}}},
        )

    try:
        cred = json.loads(decrypt_credential(github_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CREDENTIAL_ERROR", "message": "Failed to read GitHub credentials.", "detail": {}}},
        )

    if not cred.get("repo_full_name") or not cred.get("detected_framework"):
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "INCOMPLETE_GITHUB_SETUP", "message": "Repository and framework must be configured before publishing.", "detail": {}}},
        )

    job = await create_job(db, job_type="github_publish", status="pending", campaign_id=campaign_id)
    if not body.with_blog:
        set_with_blog(job, False)
    await db.commit()
    running_work.note_started(running_work.GITHUB_PUBLISH, campaign_id, job.id)

    background_tasks.add_task(detached(publish_github_job), job.id, campaign_id, body.mode, body.author, body.categories)

    return {"job_id": str(job.id)}


class GitHubSettingsRequest(BaseModel):
    direct_commit_default: bool


@router.patch("/clients/{client_id}/connections/github/settings", status_code=200)
async def update_github_settings(
    client_id: uuid.UUID,
    body: GitHubSettingsRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_github_ownership(client, user_id)

    connections = await get_connections_for_client(db, client_id)
    github_conn = next((c for c in connections if c.platform == "github_pages"), None)
    if not github_conn:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "GitHub connection not found.", "detail": {}}},
        )

    try:
        cred = json.loads(decrypt_credential(github_conn.encrypted_credentials))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CREDENTIAL_ERROR", "message": "Failed to read GitHub credentials.", "detail": {}}},
        )

    cred["direct_commit_default"] = body.direct_commit_default
    encrypted = encrypt_credential(json.dumps(cred))
    await upsert_connection(db, client_id, "github_pages", encrypted)

    return {"direct_commit_default": body.direct_commit_default}


def _raise_format_validation_failed(violations: list[dict]) -> None:
    """Raise a 422 FORMAT_VALIDATION_FAILED from aggregated Phase 1 violations.

    ``violations`` is the list of ``{platform, post_format, messages}`` returned
    by ``validate_campaign_for_publish``. The summary message is plain language
    naming each violation without em-dashes, double-dashes, or raw API codes.
    Two posts with the same problem say it once.
    """
    summary = " ".join(
        dict.fromkeys(message for violation in violations for message in violation["messages"])
    )
    deleted_video = all(violation.get("code") == MEDIA_VIDEO_REMOVED for violation in violations)
    raise HTTPException(
        status_code=422,
        detail={
            "error": {
                "code": MEDIA_VIDEO_REMOVED if deleted_video else "FORMAT_VALIDATION_FAILED",
                "message": summary,
                "violations": violations,
                "detail": {"platforms": list(dict.fromkeys(violation["platform"] for violation in violations))},
            }
        },
    )


async def _connected_names(db: AsyncSession, campaign, platforms: Optional[list[str]]) -> Optional[list[str]]:
    """The platforms of a request by the names they are stored with (``as_connected``)."""
    if not any(len(same_destination(platform)) > 1 for platform in platforms or ()):
        return platforms
    connections = await get_connections_for_client(db, campaign.client_id)
    return as_connected(platforms, {getattr(c.platform, "value", c.platform) for c in connections})


async def _refuse_if_nothing_included(db: AsyncSession, campaign, platforms) -> None:
    """422 when the Campaign's removed platforms leave this publish nowhere to go (Story 34-20)."""
    from app.services.publishing import nothing_left_to_publish

    if await nothing_left_to_publish(db, campaign, list(platforms or [])):
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "NO_PLATFORMS_INCLUDED", "message": NOTHING_INCLUDED_MESSAGE, "detail": {}}},
        )


_PUBLISH_RUNNING = {
    "error": {
        "code": "PUBLISH_IN_PROGRESS",
        "message": "This campaign is still being published. Refresh in a few minutes to see the result.",
        "detail": {},
    }
}


async def _locked_job(db: AsyncSession, job):
    """``job`` re-read under a row lock. Raises when it cannot be locked: nobody acts on a guess."""
    from app.db.repositories.models import Job

    result = await db.execute(
        select(Job).where(Job.id == job.id).with_for_update().execution_options(populate_existing=True)
    )
    locked = result.scalar_one_or_none()
    if locked is None and isinstance(job, Job):
        raise HTTPException(status_code=409, detail=_SCHEDULE_STARTED)  # its row is gone
    return locked if isinstance(locked, Job) else job


_PUBLISH_SCHEDULED = {
    "error": {
        "code": "PUBLISH_SCHEDULED",
        "message": "This campaign is scheduled. Cancel the schedule first to publish it now.",
        "detail": {},
    }
}


_SCHEDULE_STARTED = {
    "error": {
        "code": "PUBLISH_IN_PROGRESS",
        "message": "This scheduled publish has already started. Refresh in a few minutes to see the result.",
        "detail": {},
    }
}


async def _refuse_while_publishing(db: AsyncSession, campaign_id) -> None:
    """A second run while one is open or scheduled could post twice (not every publisher takes a claim).

    The campaign row is locked first and stays locked until the caller commits
    its new job, so two requests at once cannot both pass.
    """
    from app.db.repositories.models import Campaign, Job

    try:
        await db.execute(select(Campaign.id).where(Campaign.id == campaign_id).with_for_update())
    except Exception:
        logger.warning("could not lock campaign=%s before publishing", campaign_id, exc_info=True)
        raise
    open_job = await get_publish_job_for_campaign(db, campaign_id)
    if open_job is not None and getattr(open_job, "status", None) in ("pending", "in_progress"):
        raise HTTPException(status_code=409, detail=_PUBLISH_RUNNING)
    if open_job is not None and getattr(open_job, "status", None) == "scheduled":
        raise HTTPException(status_code=409, detail=_PUBLISH_SCHEDULED)


async def _unknown_results(db: AsyncSession, campaign_id: uuid.UUID) -> set[str]:
    """The platforms whose last post may already be live, as the Campaign page shows them."""
    return platforms_with_unknown_result(
        await list_campaign_posts_for_campaign(db, campaign_id), await get_last_publish_results(db, campaign_id)
    )


async def _refuse_unknown_outcome(db: AsyncSession, campaign, platforms) -> None:
    """409 when this publish includes a platform whose last post may already be live.

    Only the retry route sends such a post again, once the person has looked at
    their account (``post_again_anyway``).
    """
    from app.services.publishing import resolve_publish_targets

    waiting = await _unknown_results(db, campaign.id)
    if not waiting:
        return
    targets = await resolve_publish_targets(db, campaign, list(platforms or []))
    unknown = [name for platform in targets for name in same_destination(platform) if name in waiting]
    if unknown:
        raise _outcome_unknown(unknown, await list_campaign_posts_for_campaign(db, campaign.id))


def _outcome_unknown(platforms: list[str], legs) -> HTTPException:
    sent = {leg.platform for leg in legs if request_began(leg.meta)}
    return HTTPException(
        status_code=409,
        detail={
            "error": {
                "code": "OUTCOME_UNKNOWN",
                "message": " ".join(
                    publish_result_message(p, OUTCOME_UNKNOWN_RESULT, began=p in sent) for p in platforms
                ),
                "detail": {"platforms": platforms},
            }
        },
    )


async def _record_targets(db: AsyncSession, job, campaign, platforms) -> None:
    """Keep on the job the platforms this publish is for (crash recovery reads them)."""
    from app.services.publishing import resolve_publish_targets

    try:
        targets = await resolve_publish_targets(db, campaign, list(platforms or []))
        job.result = {**(job.result or {}), "targets": targets}
        db.add(job)
    except Exception:
        logger.warning("could not record the publish targets job=%s", getattr(job, "id", None), exc_info=True)


@router.post("/campaigns/{campaign_id}/publish", status_code=202)
async def publish_campaign_now(
    campaign_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Annotated[Optional[PublishRequest], Body()] = None,
) -> dict:
    user_id = _parse_user_id(current_user)

    campaign = await get_campaign(db, campaign_id)
    if not campaign:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        )

    # Ownership check via client
    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        )

    await check_trial_not_expired(user_id, db, "publish")

    # What is checked below stays true until the job is committed.
    await lock_status(db, campaign)
    if campaign.status not in ("approved", "published"):
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_STATUS_TRANSITION",
                    "message": "Only approved or published campaigns can be re-published.",
                    "detail": {},
                }
            },
        )

    connections = await connections_taking_part(
        db, campaign, await get_connections_for_client(db, campaign.client_id), request.platforms if request else None
    )
    if not connections:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "NO_PLATFORM_CONNECTIONS",
                    "message": "No platform connections found. Connect a platform first.",
                    "detail": {},
                }
            },
        )

    platforms = as_connected(
        (request.platforms or []) if request else [], {getattr(c.platform, "value", c.platform) for c in connections})
    await _refuse_if_nothing_included(db, campaign, platforms)

    # Pre-publish format validation (Story 27.8): the hard gate. Scope it to the
    # platforms actually being dispatched so a valid partial publish is not
    # blocked by an unrelated, unselected leg. On any Phase 1 violation raise 422
    # and dispatch nothing (no job created, no task added).
    violations = await validate_campaign_for_publish(
        db, campaign_id, platforms=platforms or None, excluded=excluded_platforms(campaign)
    )
    if violations:
        _raise_format_validation_failed(violations)

    await _refuse_while_publishing(db, campaign_id)
    await _refuse_unknown_outcome(db, campaign, platforms)

    # Create job record FIRST, then commit, then dispatch — critical invariant
    job = await create_job(db, job_type="publish", status="pending", campaign_id=campaign_id)
    await _record_targets(db, job, campaign, platforms)
    if request and not request.with_blog:
        set_with_blog(job, False)
    if campaign.status == "approved" and (unsettled := await campaign_schedule.unsettled_schedule(db, campaign_id)):
        campaign_schedule.join_schedule(job, unsettled)
    await db.commit()

    background_tasks.add_task(detached(run_publish), job.id, campaign_id, platforms, True)

    return {"job_id": str(job.id)}


async def _campaign_of(db: AsyncSession, campaign_id: uuid.UUID, user_id: uuid.UUID):
    """The Campaign, or 404 when there is none or it is somebody else's."""
    campaign = await get_campaign(db, campaign_id)
    client = await get_client(db, campaign.client_id) if campaign else None
    if not client or client.user_id != user_id:
        raise _schedule_error(404, "NOT_FOUND", "Campaign not found.")
    return campaign


def _with_timezone(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        raise ValueError("scheduled_at must include timezone information")
    return value


class ScheduleRunRequest(BaseModel):
    """These platforms at this time."""

    scheduled_at: datetime
    platforms: list[str] = Field(default_factory=list)

    _aware = field_validator("scheduled_at")(_with_timezone)


class ScheduleRequest(BaseModel):
    """One time for all the posts (``scheduled_at``, ``platforms``), or several times (``runs``, Story 36-6a)."""

    scheduled_at: Optional[datetime] = None
    platforms: Optional[list[str]] = None
    runs: Optional[list[ScheduleRunRequest]] = None
    #: False: the Blog does not go live with these posts. Moving a schedule without it keeps what was chosen.
    with_blog: bool = True

    _aware = field_validator("scheduled_at")(_with_timezone)


def _schedule_error(status_code: int, code: str, message: str, platforms: Optional[list[str]] = None) -> HTTPException:
    """``detail.platforms`` names the platforms it is about, so a screen can show it at their time."""
    detail = {"platforms": platforms} if platforms else {}
    return HTTPException(status_code=status_code, detail={"error": {"code": code, "message": message, "detail": detail}})


def _refuse_mixed_shapes(body: ScheduleRequest) -> None:
    """422 unless the request has one time or a list of times."""
    if body.runs is not None and (body.scheduled_at is not None or body.platforms is not None):
        raise _schedule_error(422, "INVALID_SCHEDULE", "Send one time for all posts or a list of times, not both.")
    if not body.runs and body.scheduled_at is None:
        raise _schedule_error(422, "INVALID_SCHEDULE", "Choose a time for the posts.")


_ALREADY_POSTED_TEXT = "The {name} post is already published, so it cannot be scheduled again."


async def _checked_runs(db: AsyncSession, campaign, asked: list[ScheduleRunRequest], open_job) -> list[Run]:
    """The runs somebody asks for, in time order, or the plain reason why they cannot be. Nothing is saved here."""
    connected = {
        getattr(c.platform, "value", c.platform)
        for c in await get_connections_for_client(db, campaign.client_id)
    }
    runs, seen, twice = [], set(), []
    for run in asked:
        platforms = as_connected([p.strip() for p in run.platforms if p.strip()], connected)
        if not platforms:
            raise _schedule_error(422, "INVALID_SCHEDULE", "Choose at least one platform for each time.")
        twice += [p for p in platforms if p in seen and p not in twice]
        seen.update(platforms)
        runs.append((run.scheduled_at, platforms))
    if twice:
        raise _about(422, "PLATFORM_SCHEDULED_TWICE", "{name} has more than one time. Choose one time for {name}.", twice)
    future = []
    for at, platforms in runs:
        try:
            future.append(Run(future_utc(at), platforms))
        except HTTPException as exc:
            exc.detail["error"]["detail"] = {"platforms": platforms}
            raise

    named = [p for run in future for p in run.platforms]
    if removed := [p for p in named if not is_platform_included(campaign, p)]:
        raise _about(422, "PLATFORM_NOT_INCLUDED", "{name} is not in this Campaign. Add it to publish there.", removed)
    if missing := [p for p in named if p not in connected]:
        raise _about(422, "PLATFORM_NOT_CONNECTED", "{name} is not connected. Connect {name}, or leave it out.", missing)
    going_out = _platforms_of_open(open_job)
    if busy := [p for p in named if p in going_out]:
        raise _about(409, "PUBLISH_IN_PROGRESS", "The {name} post is being published right now, so it cannot be scheduled.", busy)
    out = await get_published_platforms_for_campaign(db, campaign.id)
    if posted := [p for p in named if p in out]:
        raise _about(409, "ALREADY_POSTED", _ALREADY_POSTED_TEXT, posted)
    return campaign_schedule.merge_same_minute(future)


def _about(status_code: int, code: str, text: str, platforms: list[str]) -> HTTPException:
    message = " ".join(text.format(name=platform_display_name(p)) for p in platforms)
    return _schedule_error(status_code, code, message, platforms)


def _platforms_of_open(job) -> set[str]:
    """What a publish that is open right now is for."""
    if job is None:
        return set()
    targets = job.result.get("targets") if isinstance(job.result, dict) else None
    return {
        *(targets if isinstance(targets, list) else []),
        *(read_scheduled_platforms(job) or []),
        *campaign_schedule.results_of(job),
    }


async def _refuse_unfit_posts(db: AsyncSession, campaign, platforms: list[str]) -> None:
    """The hard gate of every schedule (Story 27.8, Epic 29 retro FN-6), for the platforms it is for only,
    so a valid partial schedule is not blocked by an unrelated leg."""
    await _refuse_if_nothing_included(db, campaign, platforms)
    violations = await validate_campaign_for_publish(
        db, campaign.id, platforms=platforms or None, excluded=excluded_platforms(campaign)
    )
    if violations:
        _raise_format_validation_failed(violations)


def _register_or_refuse(jobs: list) -> None:
    """Before the commit, so that nothing is saved when a trigger cannot be set."""
    try:
        campaign_schedule.register_all(jobs)
    except Exception as exc:
        logger.error("could not register the triggers of a schedule", exc_info=True)
        raise _schedule_error(500, "SCHEDULER_ERROR", "Failed to register scheduled job.") from exc


def _schedule_answer(jobs: list) -> dict:
    """``job_id`` and ``scheduled_at`` are those of the first run."""
    runs = [
        {"job_id": str(job.id), "scheduled_at": job.scheduled_at.isoformat() + "Z", "platforms": read_scheduled_platforms(job)}
        for job in jobs
    ]
    return {"job_id": runs[0]["job_id"], "scheduled_at": runs[0]["scheduled_at"], "runs": runs}


@router.post("/campaigns/{campaign_id}/publish/schedule", status_code=200)
async def schedule_campaign_publish(
    campaign_id: uuid.UUID,
    body: ScheduleRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Schedule the Campaign's social posts: all at one time, or each platform at its own (``runs``).

    A Campaign whose last publish is over can get a time for what is not out. It is Approved
    again until those posts went out, and cancelling them gives it back the status it had.
    """
    user_id = _parse_user_id(current_user)
    campaign = await _campaign_of(db, campaign_id, user_id)
    _refuse_mixed_shapes(body)

    await check_trial_not_expired(user_id, db, "schedule publishing")

    await lock_status(db, campaign)
    over = campaign.status in campaign_schedule.REOPENED_STATUSES
    if campaign.status != "approved" and not over:
        raise _schedule_error(400, "INVALID_STATUS_TRANSITION", "Only approved campaigns can be scheduled.")
    if campaign.scheduled_at is not None:
        raise _schedule_error(400, "ALREADY_SCHEDULED", "Campaign is already scheduled.")

    if body.runs:
        runs = await _checked_runs(db, campaign, body.runs, await campaign_schedule.open_publish(db, campaign_id))
    elif over:
        runs = await _rest_at_one_time(db, campaign, body)
    else:
        runs = [Run(future_utc(body.scheduled_at), await _connected_names(db, campaign, body.platforms) or [])]
    platforms = [p for run in runs for p in run.platforms]
    await _refuse_unfit_posts(db, campaign, platforms)
    await _refuse_while_publishing(db, campaign_id)
    await _refuse_unknown_outcome(db, campaign, platforms)

    if over:
        schedule_id, reopened = await campaign_schedule.reopen(db, campaign)
    else:
        schedule_id, reopened = await campaign_schedule.schedule_id_for(db, campaign), None
    jobs = [
        await campaign_schedule.add_run(
            db, campaign, run, schedule_id, with_blog=body.with_blog, reopened=reopened) for run in runs
    ]
    await campaign_schedule.set_next_time(db, campaign)
    _register_or_refuse(jobs)
    answer = _schedule_answer(jobs)
    await db.commit()
    return answer


@router.delete("/campaigns/{campaign_id}/publish/schedule", status_code=200)
async def cancel_scheduled_publish(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Cancel everything of this Campaign that waits for a time: all runs of its social posts and its Blog.

    A run that has started cannot be cancelled. When it was the only one that is a
    409. With others, those are cancelled and ``publishing`` says that one goes on.
    """
    user_id = _parse_user_id(current_user)
    campaign = await _campaign_of(db, campaign_id, user_id)

    # Under the lock no run can start: each one starts before this request, or finds its job gone.
    await lock_status(db, campaign)
    runs = await waiting_runs(db, campaign_id)
    publishing = await campaign_schedule.open_publish(db, campaign_id) is not None
    if publishing and not runs:
        raise HTTPException(status_code=409, detail=_SCHEDULE_STARTED)
    # A time without a job has nothing to send (a release before Story 36-1a left it).
    cancelled = bool(runs) or campaign.scheduled_at is not None
    trigger_ids, closed = [], None
    if runs:
        schedule_id, reopened = campaign_schedule.schedule_key(runs[0]), campaign_schedule.reopened_from(runs)
        trigger_ids = await campaign_schedule.cancel_runs(db, campaign, runs)
        closed = await campaign_schedule.settle_without_runs(
            db, campaign, schedule_id, with_blog=all(publishes_with_blog(job) for job in runs), reopened=reopened)
    elif cancelled:
        await campaign_schedule.set_next_time(db, campaign)

    # Only the Blog was waiting: somebody holds that Blog back, and so does who cancels while a
    # run goes on, or that run would put it live. Cancelled together with social posts it has
    # no reason, and goes live with them when they are scheduled or published again.
    reason = UnscheduledReason.by_hand if publishing or not runs else None
    blog_dropped = await drop_blog_schedule(db, campaign_id, reason)
    if not blog_dropped and not cancelled:
        raise _schedule_error(404, "NOT_FOUND", "Nothing is scheduled for this Campaign.")
    published = sorted(await get_published_platforms_for_campaign(db, campaign_id))
    # A Campaign held for review after an edit (Story 34-24) stays in Needs
    # review when its schedule is cancelled.
    status = getattr(campaign.status, "value", campaign.status)
    await db.commit()
    campaign_schedule.unregister(trigger_ids)
    if closed is not None and closed.blog_follows and not blog_dropped:
        await campaign_schedule.write_blog(db, campaign_id, closed.job_id, closed.with_blog)
    return {
        "campaign_id": str(campaign_id), "status": status, "publishing": publishing, "published_platforms": published,
    }


@router.put("/campaigns/{campaign_id}/publish/schedule", status_code=200)
async def reschedule_campaign_publish(
    campaign_id: uuid.UUID,
    body: ScheduleRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Change when the Campaign's waiting social posts go out. What went out already stays as it is.

    ``runs`` takes the place of every waiting run. One ``scheduled_at`` moves all
    waiting platforms to that time as one run. The Blog moves along when it had
    the time of a run. Without scheduled social posts ``scheduled_at`` moves the Blog.
    """
    user_id = _parse_user_id(current_user)
    campaign = await _campaign_of(db, campaign_id, user_id)
    _refuse_mixed_shapes(body)

    await lock_status(db, campaign)
    old_runs = await waiting_runs(db, campaign_id) if campaign.status == "approved" else []
    open_job = await campaign_schedule.open_publish(db, campaign_id)
    if not old_runs:
        if campaign.status == "approved" and open_job is not None:
            raise HTTPException(status_code=409, detail=_SCHEDULE_STARTED)
        return await _move_blog_only(db, campaign, body, user_id)

    if body.runs:
        jobs, old_ids = await _replace_runs(db, campaign, old_runs, body, open_job)
    else:
        jobs, old_ids = await _move_to_one_time(db, campaign, old_runs, body, open_job)
    answer = _schedule_answer(jobs)
    await db.commit()
    campaign_schedule.unregister(old_ids)
    return answer


async def _move_blog_only(db: AsyncSession, campaign, body: ScheduleRequest, user_id: uuid.UUID) -> dict:
    """Only the Blog may still wait: also when the social posts went out already."""
    article = None
    if not body.runs and campaign.status not in ("pending_approval", "rejected"):
        article = await lock_waiting_article(db, campaign.id)
    if article is None:
        raise _schedule_error(400, "NOT_SCHEDULED", "Campaign is not currently scheduled.")
    await check_trial_not_expired(user_id, db, "schedule publishing")
    at = future_utc(body.scheduled_at)
    await set_article_schedule(db, article, at)
    await db.commit()
    return {"job_id": None, "scheduled_at": at.isoformat() + "Z", "runs": []}


def _keeps_blog(body: ScheduleRequest, old_runs: list) -> bool:
    """Whether the Blog goes live with the posts: as this request says, else as it was chosen before."""
    return body.with_blog if "with_blog" in body.model_fields_set else all(publishes_with_blog(job) for job in old_runs)


async def _replace_runs(db: AsyncSession, campaign, old_runs: list, body: ScheduleRequest, open_job) -> tuple[list, list[str]]:
    """New runs in the place of all waiting ones. Returns the new jobs and the old trigger ids. Does not commit."""
    runs = await _checked_runs(db, campaign, body.runs, open_job)
    platforms = [p for run in runs for p in run.platforms]
    await _refuse_unfit_posts(db, campaign, platforms)
    await _refuse_unknown_outcome(db, campaign, platforms)

    schedule_id = await campaign_schedule.schedule_id_for(db, campaign)
    with_blog, reopened = _keeps_blog(body, old_runs), campaign_schedule.reopened_from(old_runs)
    before = [Run(job.scheduled_at or campaign.scheduled_at, campaign_schedule.platforms_of(job) or []) for job in old_runs]
    old_ids = await campaign_schedule.cancel_runs(db, campaign, old_runs)
    jobs = [
        await campaign_schedule.add_run(db, campaign, run, schedule_id, with_blog=with_blog, reopened=reopened)
        for run in runs
    ]
    await campaign_schedule.set_next_time(db, campaign)
    await _move_blog_along(db, campaign.id, before, runs)
    _register_or_refuse(jobs)
    return jobs, old_ids


async def _move_to_one_time(
    db: AsyncSession, campaign, old_runs: list, body: ScheduleRequest, open_job
) -> tuple[list, list[str]]:
    """All waiting platforms at one time, on the job of the next run. Returns it and the other trigger ids.

    The platforms are those of the request, else those that wait. When nobody knows the list any
    more (an old job without its trigger) it is not stored, so the page keeps showing the time
    only instead of a guessed "all connected". Does not commit.
    """
    at = future_utc(body.scheduled_at)
    platforms = await _connected_names(db, campaign, body.platforms)
    if platforms is None:
        lists = [campaign_schedule.platforms_of(job) for job in old_runs]
        if None not in lists:
            platforms = [] if [] in lists else list(dict.fromkeys(p for named in lists for p in named))
            platforms = await _connected_names(db, campaign, platforms)
    first, *others = old_runs
    if open_job is not None or await campaign_schedule.finished_runs(
        db, campaign.id, campaign_schedule.schedule_key(first)
    ):
        # Part of this schedule went out, or does so now. Only the rest can move, and it keeps its names.
        platforms = await _without_what_went_out(db, campaign, platforms or [], open_job)
    await _refuse_unfit_posts(db, campaign, platforms or [])
    await _refuse_unknown_outcome(db, campaign, platforms or [])

    with_blog = _keeps_blog(body, old_runs)
    before = [Run(job.scheduled_at or campaign.scheduled_at, []) for job in old_runs]
    first.scheduled_at = at
    if platforms is not None:
        set_scheduled_platforms(first, platforms)
    if with_blog != publishes_with_blog(first):
        set_with_blog(first, with_blog)
    db.add(first)
    old_ids = await campaign_schedule.cancel_runs(db, campaign, others)
    await _move_blog_along(db, campaign.id, before, [Run(at, platforms or [])])
    _register_or_refuse([first])
    return [first], old_ids


async def _without_what_went_out(db: AsyncSession, campaign, platforms: list[str], open_job) -> list[str]:
    from app.services.publishing import resolve_publish_targets

    going_out = _platforms_of_open(open_job)
    if not platforms:
        platforms = await resolve_publish_targets(db, campaign, None)
    out = await get_published_platforms_for_campaign(db, campaign.id)
    left = [p for p in dict.fromkeys(platforms) if p not in out and p not in going_out]
    if left:
        return left
    if going_out:
        raise HTTPException(status_code=409, detail=_SCHEDULE_STARTED)
    raise _about(409, "ALREADY_POSTED", _ALREADY_POSTED_TEXT, platforms or sorted(out))


async def _rest_at_one_time(db: AsyncSession, campaign, body: ScheduleRequest) -> list[Run]:
    """One time for a Campaign whose last publish is over: the posts it names, or all that can still go out."""
    from app.services.publishing import resolve_publish_targets

    open_job = await campaign_schedule.open_publish(db, campaign.id)
    if body.platforms:
        named = ScheduleRunRequest(scheduled_at=body.scheduled_at, platforms=body.platforms)
        return await _checked_runs(db, campaign, [named], open_job)
    at = future_utc(body.scheduled_at)
    await _refuse_if_nothing_included(db, campaign, [])
    if not (await resolve_publish_targets(db, campaign, None)
            or await get_published_platforms_for_campaign(db, campaign.id)):
        raise _schedule_error(400, "NO_PLATFORM_CONNECTIONS", "No platform connections found. Connect a platform first.")
    left = await _without_what_went_out(db, campaign, [], open_job)
    unknown = await _unknown_results(db, campaign.id)
    # With nothing else left, the unknown ones are named, and refused with their reason.
    return [Run(at, [p for p in left if not unknown & set(same_destination(p))] or left)]


async def _move_blog_along(db: AsyncSession, campaign_id: uuid.UUID, before: list[Run], after: list[Run]) -> None:
    """A Blog that had the time of a run moves with the posts of that run. With a time of its own it stays."""
    article = await lock_waiting_article(db, campaign_id)
    if article is None or any(run.at == article.scheduled_at for run in after):
        return
    was_with = next((run for run in before if run.at == article.scheduled_at), None)
    if was_with is None:
        return
    goes_with = next((run for run in after if set(run.platforms) & set(was_with.platforms)), after[0])
    await set_article_schedule(db, article, goes_with.at)


class RetryRequest(BaseModel):
    platform: str  # "wordpress" (also for WordPress.com) | "webflow" | "x" | "linkedin"
    # Explicit confirmation after an unknown outcome ("outcome_unknown"): the
    # user checked the platform and wants the post sent again. Clears the
    # engine's attempt marker so the final post step may run once more.
    post_again_anyway: bool = False


async def _failed_in_this_schedule(db: AsyncSession, campaign_id: uuid.UUID, names: tuple[str, ...]) -> bool:
    """The platform's post failed in a schedule whose other runs still wait, or were cancelled."""
    job = await _job_about(db, campaign_id, names)
    if job is None or not campaign_schedule.is_unsettled(job):
        return False
    last = await get_last_publish_results(db, campaign_id)
    return any(is_failed_result(last.get(name)) for name in names)


async def _job_about(db: AsyncSession, campaign_id: uuid.UUID, names: tuple[str, ...]):
    """The last finished publish that says something about this destination, under any of its names."""
    last = await get_last_publish_results(db, campaign_id) if len(names) > 1 else {}
    return await get_finished_publish_job(db, campaign_id, next((name for name in names if name in last), names[0]))


async def _forget_result(db: AsyncSession, campaign_id: uuid.UUID, job, results: dict, name: str) -> None:
    """Take what is known of ``name`` out of ``results`` (those of ``job``) and every other finished publish, unless
    its post is out. The caller commits."""
    if not is_reached_result(results.get(name)):
        results.pop(name, None)
    for other in await finished_publish_jobs(db, [campaign_id]):
        known = campaign_schedule.results_of(other)
        if other.id != job.id and name in known and not is_reached_result(known[name]):
            del known[name]
            other.error_details = json.dumps(known)
            db.add(other)


@router.post("/campaigns/{campaign_id}/publish/retry", status_code=202)
async def retry_platform_publish(
    campaign_id: uuid.UUID,
    body: RetryRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)

    campaign = await get_campaign(db, campaign_id)
    if not campaign:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        )

    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        )

    await check_trial_not_expired(user_id, db, "publish")

    if not is_platform_included(campaign, body.platform):
        # Story 34-20: a platform removed from the Campaign is never published.
        raise HTTPException(
            status_code=422,
            detail={"error": {
                "code": "PLATFORM_NOT_INCLUDED",
                "message": f"{platform_display_name(body.platform)} is not in this Campaign. Add it to publish there.",
                "detail": {},
            }},
        )

    # The Campaign first, as everywhere: a run that comes due now waits until this retry is on its way.
    await lock_status(db, campaign)
    [body.platform] = await _connected_names(db, campaign, [body.platform])
    # Its last result can be under the other name of WordPress, when the client switched since.
    names = same_destination(body.platform)
    waiting_for = {
        name for run in await waiting_runs(db, campaign_id)
        for name in campaign_schedule.platforms_of(run) or [body.platform]
    } & set(names)
    if campaign.status == "approved" and waiting_for:
        raise HTTPException(status_code=409, detail=_PUBLISH_SCHEDULED)
    # A partial publish offers a retry of each failed platform too. A Campaign whose blog went to
    # GitHub meanwhile counts as published, and may still have a post nobody knows the result of.
    # One that is still Approved because other runs wait has posts that failed already (Story 36-6a).
    if campaign.status not in ("failed", "partially_published") and not (
        campaign.status in ("approved", "published") and await _unknown_results(db, campaign_id) & set(names)
    ) and not (campaign.status == "approved" and await _failed_in_this_schedule(db, campaign_id, names)):
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_STATUS_TRANSITION",
                    "message": "Only failed or partially published campaigns can be retried.",
                    "detail": {},
                }
            },
        )

    job = await get_publish_job_for_campaign(db, campaign_id)
    if job is not None and job.status == "scheduled":
        if waiting_for:
            raise HTTPException(status_code=409, detail=_PUBLISH_SCHEDULED)
        # The other runs still wait, and stay as they are: this is about one that ended.
        job = await _job_about(db, campaign_id, names)
    if not job:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "No publish job found for this campaign.", "detail": {}}},
        )
    # Lock the job row: two retries at once must not both pass the checks below.
    job = await _locked_job(db, job)

    # Verify the platform is actually failed (not already published)
    error_details = json.loads(job.error_details or "{}")
    if job.status == "scheduled":
        raise HTTPException(status_code=409, detail=_PUBLISH_SCHEDULED)
    # Read again under the lock. This job may be about other platforms, so an older one counts too.
    last = await get_last_publish_results(db, campaign_id)
    platform_result = last.get(body.platform, error_details.get(body.platform))
    if job.status in ("pending", "in_progress") and not has_publish_continuation(error_details):
        # A retry or publish of this campaign is already running (or was cut
        # off and is not closed yet): a second run could post twice.
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "PUBLISH_IN_PROGRESS",
                    "message": "This campaign is still being published. Refresh in a few minutes to see the result.",
                    "detail": {},
                }
            },
        )
    if platform_result in ("success", "success_text_only", "already_published"):
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "PLATFORM_ALREADY_PUBLISHED",
                    "message": f"{platform_display_name(body.platform)} has already published successfully.",
                    "detail": {},
                }
            },
        )

    # Epic 29 retro FN-1: while ANY leg of the campaign is still uploading or
    # processing, the job is held for its continuation. A retry of any
    # platform (not only the same one) would merge into and close that job,
    # stranding the processing leg; refuse until it settles.
    legs = await list_campaign_posts_for_campaign(db, campaign_id)
    video_waits = has_publish_continuation(error_details)
    if video_waits or any(leg_publish_in_flight(leg) for leg in legs):
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "PUBLISH_IN_PROGRESS",
                    "message": VIDEO_STILL_PROCESSING_MESSAGE if video_waits else still_publishing_message(legs),
                    "detail": {},
                }
            },
        )

    if await uses_removed_video(db, campaign_id, [leg for leg in legs if leg.platform == body.platform]):
        # Story 36-9: refused before anything changes, "Post again anyway" too.
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": MEDIA_VIDEO_REMOVED, "message": VIDEO_REMOVED_MESSAGE, "detail": {}}},
        )

    refused = youtube_publish.refused_before(next((leg for leg in legs if leg.platform == body.platform), None))
    if refused:
        # YouTube has this video already (Story 32-5). Another video on the post can be sent.
        raise HTTPException(
            status_code=422, detail={"error": {"code": "VIDEO_REFUSED", "message": refused, "detail": {}}}
        )

    if job.attempt_count >= 3:
        message = f"Maximum retries reached for {platform_display_name(body.platform)}."
        if body.platform != youtube_publish.PLATFORM or platform_result in youtube_publish.RECONNECT_HELPS:
            message += " Reconnect the platform and try again."
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "MAX_RETRIES_REACHED",
                    "message": message,
                    "detail": {},
                }
            },
        )

    open_questions = platforms_with_unknown_result(legs, last)
    if platform_result == OUTCOME_UNKNOWN_RESULT:
        open_questions.add(body.platform)
    unknown = [name for name in names if name in open_questions]
    if unknown and not body.post_again_anyway:
        raise _outcome_unknown(unknown, legs)

    # Mark the job pending while the row lock is still held, and commit that
    # first: a second request then finds the job open and is refused, before
    # anything else (the attempt marker below) commits and frees the lock.
    for name in names[1:]:
        # This post takes the place of the one that did not get to the other WordPress. When that was
        # not known, the person has answered now.
        if name in last or name in error_details:
            await _forget_result(db, campaign_id, job, error_details, name)
    job.attempt_count = (job.attempt_count or 0) + 1
    error_details[body.platform] = "retrying"
    job.status = "pending"
    # When the retry was queued: a retry whose run never starts is closed later.
    job.started_at = utcnow()
    job.error_details = json.dumps(error_details)
    db.add(job)
    await db.commit()

    if body.post_again_anyway:
        # The only way past an unknown outcome: drop the
        # attempt marker on every leg of this platform (commits on its own).
        cleared = await clear_publish_attempt(db, campaign_id=campaign_id, platform=body.platform)
        logger.warning(
            "publish retry confirmed post again anyway campaign=%s platform=%s markers_cleared=%s",
            campaign_id, body.platform, cleared,
        )

    background_tasks.add_task(detached(run_publish_retry), job.id, campaign_id, body.platform)

    return {"job_id": str(job.id)}


class ConfirmLiveRequest(BaseModel):
    platform: str = Field(min_length=1, max_length=50)


@router.post("/campaigns/{campaign_id}/publish/confirm-live", status_code=200)
async def confirm_platform_live(
    campaign_id: uuid.UUID,
    body: ConfirmLiveRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """The person looked at the platform: the post with the unknown result is live there.

    The other way out of ``outcome_unknown`` is a retry with ``post_again_anyway``.
    This one sends nothing, so it asks for no active plan. AI agents have no tool
    for it: only a person can look.
    """
    user_id = _parse_user_id(current_user)
    not_found = HTTPException(
        status_code=404,
        detail={"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
    )
    campaign = await get_campaign(db, campaign_id)
    if not campaign:
        raise not_found
    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise not_found

    names = same_destination(body.platform)
    if len(names) > 1:  # the question is under the name the article was sent with
        unknown, last = await _unknown_results(db, campaign_id), await get_last_publish_results(db, campaign_id)
        body.platform = next((n for known in (unknown, last) for n in names if n in known), body.platform)
    try:
        status = await confirm_live(db, campaign, body.platform)
    except PublishRunsError:
        raise HTTPException(status_code=409, detail=_PUBLISH_RUNNING) from None
    except ResultKnownError:
        name = platform_display_name(body.platform)
        raise HTTPException(
            status_code=409,
            detail={"error": {
                "code": "RESULT_NOT_UNKNOWN",
                "message": f"There is nothing to confirm for {name}. Refresh the page to see its result.",
                "detail": {},
            }},
        ) from None
    return {"platform": body.platform, "result": CONFIRMED_RESULT, "campaign_status": status}


# Before the route for every platform: this one also ends the access at Google and says how that went.
@router.delete("/clients/{client_id}/connections/youtube")
async def delete_youtube_connection(
    client_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    _check_ownership(await get_client(db, client_id), user_id)
    google = await youtube_connection.disconnect(db, user_id, client_id)
    if google is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Connection not found.", "detail": {}}},
        )
    return {"google": google}


@router.delete("/clients/{client_id}/connections/{platform}", status_code=204)
async def delete_platform_connection(
    client_id: uuid.UUID,
    platform: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> None:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_ownership(client, user_id)

    deleted = await delete_connection(db, client_id, platform)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Connection not found.", "detail": {}}},
        )


@router.post("/campaigns/{campaign_id}/publish-headless", status_code=200)
async def publish_headless(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    request: Annotated[Optional[PublishHeadlessRequest], Body()] = None,
) -> dict:
    """Publish or schedule the Campaign's Blog: the article PersonPress serves.

    Without scheduled_at the article goes live now, one that was hidden or
    scheduled too, and the Campaign counts as published unless its social posts
    still have to go out. With scheduled_at the article stays hidden and waits
    for that time (``publish_articles``).
    """
    user_id = _parse_user_id(current_user)

    campaign = await get_campaign(db, campaign_id)
    if not campaign:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        )

    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        )

    # Trial guard — headless publish counts as a publish action
    await check_trial_not_expired(user_id, db, "publish")

    # Two requests at once must not both make an article.
    await lock_status(db, campaign)
    if campaign.status not in ("approved", "published"):
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_STATUS_TRANSITION",
                    "message": "Only approved or published campaigns can be published to the headless blog.",
                    "detail": {},
                }
            },
        )

    scheduled_at_utc = future_utc(request.scheduled_at) if request and request.scheduled_at else None
    no_blog = article_error(400, "NO_CONTENT", "Campaign has no blog content to publish.")
    if not has_content(campaign.blog_html):
        raise no_blog

    article = await create_or_update_article_from_campaign(
        db, campaign, status_override="hidden" if scheduled_at_utc else None
    )
    if article is None:
        raise no_blog
    # An article that was there already may be going out right now.
    await db.refresh(article, with_for_update={"key_share": True})
    if not is_published(article) and not await copy_campaign_text(db, article, campaign):
        raise no_blog

    if scheduled_at_utc:
        if is_published(article):
            raise article_error(409, "ALREADY_PUBLISHED", "The Blog of this Campaign is already published.")
        refuse_without_content(article.html)
        await set_article_schedule(db, article, scheduled_at_utc)
        await db.commit()
        return {
            "article_id": str(article.id), "slug": article.slug, "status": "scheduled", "campaign_status": campaign.status,
        }

    await publish_article(db, article, campaign)
    await db.commit()
    return {
        "article_id": str(article.id),
        "slug": article.slug,
        "status": ArticleStatus.published.value,
        "campaign_status": campaign.status,
    }
