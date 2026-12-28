import json
import logging
import uuid
from urllib.parse import quote
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

import httpx

logger = logging.getLogger(__name__)

from apscheduler.jobstores.base import JobLookupError
from apscheduler.triggers.date import DateTrigger
from app.db.repositories.campaign_posts import clear_publish_attempt, list_campaign_posts_for_campaign
from app.services.publishing import has_publish_continuation
from app.services.video_publish import leg_publish_in_flight
from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.exceptions import PlatformError
from app.core.security import decrypt_credential, encrypt_credential
from app.db.connection import get_session
from app.db.repositories.campaigns import get_campaign, update_campaign_scheduled_at
from app.db.repositories.clients import get_client
from app.db.repositories.models import Client, PlatformConnection, User, utcnow
from app.db.repositories.jobs import (
    create_job,
    get_publish_job_for_campaign,
    get_scheduled_job,
    read_scheduled_platforms,
    set_scheduled_platforms,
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
from app.services import repo_detection, running_work
from app.integrations import twitter as twitter_integration
from app.integrations import webflow as webflow_integration
from app.integrations import wordpress as wordpress_integration
from app.integrations import wordpress_com as wordpress_com_integration
from app.scheduler.scheduler import scheduler
from app.scheduler.job_ids import headless_job_id
from app.schemas.publishing import PublishRequest, PublishHeadlessRequest
from app.services.pre_publish_validation import validate_campaign_for_publish
from app.services.post_formats import (
    NOTHING_INCLUDED_MESSAGE,
    excluded_platforms,
    is_platform_included,
    platform_display_name,
)
from app.services.subscription_service import check_trial_not_expired
from app.workers.publish import publish_github_job, run_publish, run_publish_headless
from app.workers.publish_retry import run_publish_retry
from app.services.articles import create_or_update_article_from_campaign

router = APIRouter(prefix="", tags=["publishing"])

ALL_PLATFORMS = ["wordpress", "webflow", "x", "linkedin", "github_pages", "instagram", "facebook_page", "threads"]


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
        return data.get("handle") or data.get("name") or None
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
async def create_platform_connection(
    client_id: uuid.UUID,
    body: ConnectionCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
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


class GitHubConnectRequest(BaseModel):
    installation_id: str

    @field_validator("installation_id")
    @classmethod
    def validate_numeric(cls, v: str) -> str:
        if not (v.isascii() and v.isdigit() and len(v) <= 20):
            raise ValueError("installation_id must be numeric")
        # One spelling per number: "0123" is the installation 123 and has to compare equal to it.
        return str(int(v))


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
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Return a GitHub App installation_id for this user.

    Checks the user-level field first (survives client disconnects), then falls
    back to any active client connection. Used by the frontend to skip the
    GitHub install flow when the app is already installed on the user's account.
    """
    user_id = _parse_user_id(current_user)

    # User-level field — populated on every successful GitHub connect and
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
        # Backfill user-level field from active connection.
        if installation_id:
            await db.execute(
                User.__table__.update()
                .where(User.id == user_id)
                .values(github_installation_id=installation_id)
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


@router.post("/clients/{client_id}/connections/github", status_code=201)
async def connect_github(
    client_id: uuid.UUID,
    body: GitHubConnectRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> dict:
    user_id = _parse_user_id(current_user)
    client = await get_client(db, client_id)
    _check_github_ownership(client, user_id)

    if await _belongs_to_somebody_else(db, body.installation_id, user_id):
        raise HTTPException(
            status_code=409,
            detail={"error": {
                "code": "GITHUB_INSTALLATION_IN_USE",
                "message": "This GitHub account is already connected to another PersonPress account.",
                "detail": {},
            }},
        )

    try:
        token_data = await github_integration.get_installation_token(body.installation_id)
    except PlatformError as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "GITHUB_TOKEN_EXCHANGE_FAILED", "message": e.message, "detail": {}}},
        )

    cred_json = json.dumps({
        "installation_id": body.installation_id,
        "installation_token": token_data["token"],
        "expires_at": token_data["expires_at"],
        "repo_full_name": None,
    })
    encrypted = encrypt_credential(cred_json)
    # GitHub installation tokens renew themselves; a connect clears any reconnect mark.
    await upsert_connection(
        db, client_id, "github_pages", encrypted,
        token_expires_at=None,
        granted_scopes=None,
        clear_reconnect=True,
    )

    # Persist installation_id at user level so it survives client disconnects.
    await db.execute(
        User.__table__.update()
        .where(User.id == user_id)
        .values(github_installation_id=body.installation_id)
    )
    await db.commit()

    return {"platform": "github_pages", "connected": True, "account_identifier": None}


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
    cred["repo_full_name"] = body.repo_full_name
    encrypted = encrypt_credential(json.dumps(cred))
    await upsert_connection(db, client_id, "github_pages", encrypted)

    return {"platform": "github_pages", "connected": True, "account_identifier": body.repo_full_name}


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
        try:
            token_data = await github_integration.get_installation_token(installation_id)
        except PlatformError as e:
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "GITHUB_TOKEN_REFRESH_FAILED", "message": e.message, "detail": {}}},
            )
        cred["installation_token"] = token_data["token"]
        cred["expires_at"] = token_data["expires_at"]
        encrypted = encrypt_credential(json.dumps(cred))
        await upsert_connection(db, client_id, "github_pages", encrypted)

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

    cred = await _refresh_github_token_if_needed(cred, db, client_id)

    try:
        repos = await github_integration.get_installation_repositories(cred["installation_token"])
    except PlatformError as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "GITHUB_REPOS_FETCH_FAILED", "message": e.message, "detail": {}}},
        )

    return {"repos": repos}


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

    cred["detected_framework"] = result["detected_framework"]
    cred["publish_path"] = result["publish_path"]
    cred["confidence"] = result["confidence"]
    cred["signals"] = result["signals"]
    cred["candidates"] = result["candidates"]
    encrypted = encrypt_credential(json.dumps(cred))
    await upsert_connection(db, client_id, "github_pages", encrypted)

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
    await db.commit()
    running_work.note_started(running_work.GITHUB_PUBLISH, campaign_id, job.id)

    background_tasks.add_task(publish_github_job, job.id, campaign_id, body.mode, body.author, body.categories)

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
    """
    summary = " ".join(
        message for violation in violations for message in violation["messages"]
    )
    raise HTTPException(
        status_code=422,
        detail={
            "error": {
                "code": "FORMAT_VALIDATION_FAILED",
                "message": summary,
                "violations": violations,
            }
        },
    )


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
    """``job`` re-read under a row lock (the same object when it cannot be re-read)."""
    from app.db.repositories.models import Job

    try:
        result = await db.execute(
            select(Job).where(Job.id == job.id).with_for_update().execution_options(populate_existing=True)
        )
        locked = result.scalar_one_or_none()
    except Exception:
        return job
    return locked if isinstance(locked, Job) else job


_PUBLISH_SCHEDULED = {
    "error": {
        "code": "PUBLISH_SCHEDULED",
        "message": "This campaign is scheduled. Cancel the schedule first to publish it now.",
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

    connections = await get_connections_for_client(db, campaign.client_id)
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

    platforms = (request.platforms or []) if request else []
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

    # Create job record FIRST, then commit, then dispatch — critical invariant
    job = await create_job(db, job_type="publish", status="pending", campaign_id=campaign_id)
    await _record_targets(db, job, campaign, platforms)
    await db.commit()

    background_tasks.add_task(run_publish, job.id, campaign_id, platforms)

    return {"job_id": str(job.id)}


class ScheduleRequest(BaseModel):
    scheduled_at: datetime
    platforms: Optional[list[str]] = None

    @field_validator("scheduled_at")
    @classmethod
    def must_be_timezone_aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("scheduled_at must include timezone information")
        return v


@router.post("/campaigns/{campaign_id}/publish/schedule", status_code=200)
async def schedule_campaign_publish(
    campaign_id: uuid.UUID,
    body: ScheduleRequest,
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

    await check_trial_not_expired(user_id, db, "schedule publishing")

    if campaign.status != "approved":
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_STATUS_TRANSITION", "message": "Only approved campaigns can be scheduled.", "detail": {}}},
        )

    if campaign.scheduled_at is not None:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "ALREADY_SCHEDULED", "message": "Campaign is already scheduled.", "detail": {}}},
        )

    scheduled_at_utc = body.scheduled_at.astimezone(timezone.utc).replace(tzinfo=None)
    if scheduled_at_utc <= datetime.now(timezone.utc).replace(tzinfo=None):
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "SCHEDULED_TIME_IN_PAST", "message": "Scheduled time must be in the future.", "detail": {}}},
        )

    # Pre-publish format validation (Story 27.8): the hard gate. Scope it to the
    # platforms actually being scheduled so a valid partial publish is not blocked
    # by an unrelated, unselected leg. On any Phase 1 violation raise 422 and
    # schedule nothing (no job, no scheduler registration).
    await _refuse_if_nothing_included(db, campaign, body.platforms)
    violations = await validate_campaign_for_publish(
        db, campaign_id, platforms=body.platforms or None, excluded=excluded_platforms(campaign)
    )
    if violations:
        _raise_format_validation_failed(violations)

    await _refuse_while_publishing(db, campaign_id)
    job = await create_job(
        db,
        job_type="scheduled_publish",
        status="scheduled",
        campaign_id=campaign_id,
    )
    job.scheduled_at = scheduled_at_utc
    # Keep the platform list on the job so the Campaign page can show which
    # platforms will publish without asking APScheduler ([] means all connected).
    set_scheduled_platforms(job, body.platforms or [])
    await update_campaign_scheduled_at(db, campaign_id, scheduled_at_utc)

    # Register scheduler job before committing so DB rolls back if registration fails.
    try:
        scheduler.add_job(
            run_publish,
            trigger=DateTrigger(run_date=scheduled_at_utc, timezone=timezone.utc),
            args=[str(job.id), str(campaign_id), body.platforms or []],
            id=str(job.id),
            replace_existing=True,
            misfire_grace_time=3600,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "SCHEDULER_ERROR", "message": "Failed to register scheduled job.", "detail": {}}},
        ) from exc

    await db.commit()

    return {"job_id": str(job.id), "scheduled_at": scheduled_at_utc.isoformat() + "Z"}


@router.delete("/campaigns/{campaign_id}/publish/schedule", status_code=200)
async def cancel_scheduled_publish(
    campaign_id: uuid.UUID,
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

    job = await get_scheduled_job(db, campaign_id)
    if not job:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "No scheduled publish job found.", "detail": {}}},
        )
    # Lock it and check again: a schedule that has just fired is publishing and
    # cannot be cancelled any more (its run checks the same row before it starts).
    job = await _locked_job(db, job)
    if getattr(job, "status", "scheduled") != "scheduled":
        raise HTTPException(
            status_code=409,
            detail={"error": {
                "code": "PUBLISH_IN_PROGRESS",
                "message": "This scheduled publish has already started. Refresh in a few minutes to see the result.",
                "detail": {},
            }},
        )

    try:
        scheduler.remove_job(str(job.id))
    except JobLookupError:
        pass

    await db.delete(job)
    await update_campaign_scheduled_at(db, campaign_id, None)
    await db.commit()

    # A Campaign held for review after an edit (Story 34-24) stays in Needs
    # review when its schedule is cancelled.
    status = getattr(campaign, "status", None)
    status = status.value if hasattr(status, "value") else status
    return {"campaign_id": str(campaign_id), "status": status if isinstance(status, str) else "approved"}


@router.put("/campaigns/{campaign_id}/publish/schedule", status_code=200)
async def reschedule_campaign_publish(
    campaign_id: uuid.UUID,
    body: ScheduleRequest,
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

    if campaign.status != "approved" or campaign.scheduled_at is None:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "NOT_SCHEDULED", "message": "Campaign is not currently scheduled.", "detail": {}}},
        )

    scheduled_at_utc = body.scheduled_at.astimezone(timezone.utc).replace(tzinfo=None)
    if scheduled_at_utc <= datetime.now(timezone.utc).replace(tzinfo=None):
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "SCHEDULED_TIME_IN_PAST", "message": "Scheduled time must be in the future.", "detail": {}}},
        )

    job = await get_scheduled_job(db, campaign_id)
    if not job:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "No scheduled publish job found.", "detail": {}}},
        )

    # Preserve the platforms filter of the original schedule: the list stored on
    # the job first, then (for a job scheduled before it was stored) the
    # APScheduler args, which are a list: [job_id, campaign_id, platforms].
    # When neither is known the list is not stored, so the page keeps showing
    # the date only instead of a guessed "all connected".
    existing_platforms = read_scheduled_platforms(job)
    platforms_known = existing_platforms is not None
    if existing_platforms is None:
        try:
            existing_job = scheduler.get_job(str(job.id))
            if existing_job is not None and len(existing_job.args) > 2:
                existing_platforms = existing_job.args[2] or []
                platforms_known = True
        except Exception:
            logger.warning("reschedule: could not read existing job args for job %s", job.id)
        if existing_platforms is None:
            existing_platforms = []

    platforms_to_use = body.platforms if body.platforms is not None else existing_platforms
    if body.platforms is not None:
        platforms_known = True

    # Epic 29 retro FN-6: the same hard gate as schedule, for the platforms
    # this publish will run with (a new platform list was never gated).
    await _refuse_if_nothing_included(db, campaign, platforms_to_use)
    violations = await validate_campaign_for_publish(
        db, campaign_id, platforms=platforms_to_use or None, excluded=excluded_platforms(campaign)
    )
    if violations:
        _raise_format_validation_failed(violations)

    try:
        scheduler.reschedule_job(
            str(job.id),
            trigger=DateTrigger(run_date=scheduled_at_utc, timezone=timezone.utc),
        )
        # reschedule_job only updates the trigger; preserve the grace window
        # explicitly, and carry a changed platform list into the job args.
        scheduler.modify_job(
            str(job.id), misfire_grace_time=3600,
            args=[str(job.id), str(campaign_id), platforms_to_use or []],
        )
    except JobLookupError:
        # If APScheduler lost the job, re-register it to avoid orphan DB row.
        scheduler.add_job(
            run_publish,
            trigger=DateTrigger(run_date=scheduled_at_utc, timezone=timezone.utc),
            args=[str(job.id), str(campaign_id), platforms_to_use or []],
            id=str(job.id),
            replace_existing=True,
            misfire_grace_time=3600,
        )

    job.scheduled_at = scheduled_at_utc
    if platforms_known:
        set_scheduled_platforms(job, platforms_to_use or [])
    await update_campaign_scheduled_at(db, campaign_id, scheduled_at_utc)
    await db.commit()

    return {"job_id": str(job.id), "scheduled_at": scheduled_at_utc.isoformat() + "Z"}


class RetryRequest(BaseModel):
    platform: str  # "wordpress" | "webflow" | "x" | "linkedin"
    # Explicit confirmation after an unknown outcome ("outcome_unknown"): the
    # user checked the platform and wants the post sent again. Clears the
    # engine's attempt marker so the final post step may run once more.
    post_again_anyway: bool = False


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

    # A partial publish offers a retry of each failed platform too.
    if campaign.status not in ("failed", "partially_published"):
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
    if not job:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "No publish job found for this campaign.", "detail": {}}},
        )
    # Lock the job row: two retries at once must not both pass the checks below.
    job = await _locked_job(db, job)

    # Verify the platform is actually failed (not already published)
    error_details = json.loads(job.error_details or "{}")
    platform_result = error_details.get(body.platform)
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
                    "message": f"{body.platform.capitalize()} has already published successfully.",
                    "detail": {},
                }
            },
        )

    # Epic 29 retro FN-1: while ANY leg of the campaign is still uploading or
    # processing, the job is held for its continuation. A retry of any
    # platform (not only the same one) would merge into and close that job,
    # stranding the processing leg; refuse until it settles.
    legs = await list_campaign_posts_for_campaign(db, campaign_id)
    if has_publish_continuation(error_details) or any(leg_publish_in_flight(leg) for leg in legs):
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "PUBLISH_IN_PROGRESS",
                    "message": "A video is still being processed. Try again when it finishes.",
                    "detail": {},
                }
            },
        )

    if job.attempt_count >= 3:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "MAX_RETRIES_REACHED",
                    "message": f"Maximum retries reached for {body.platform.capitalize()}. Reconnect the platform and try again.",
                    "detail": {},
                }
            },
        )

    # Mark the job pending while the row lock is still held, and commit that
    # first: a second request then finds the job open and is refused, before
    # anything else (the attempt marker below) commits and frees the lock.
    job.attempt_count = (job.attempt_count or 0) + 1
    error_details[body.platform] = "retrying"
    job.status = "pending"
    # When the retry was queued: a retry whose run never starts is closed later.
    job.started_at = utcnow()
    job.error_details = json.dumps(error_details)
    db.add(job)
    await db.commit()

    if body.post_again_anyway:
        # The only way past an unknown outcome without a reconcile: drop the
        # attempt marker on every leg of this platform (commits on its own).
        cleared = await clear_publish_attempt(db, campaign_id=campaign_id, platform=body.platform)
        logger.warning(
            "publish retry confirmed post again anyway campaign=%s platform=%s markers_cleared=%s",
            campaign_id, body.platform, cleared,
        )

    background_tasks.add_task(run_publish_retry, job.id, campaign_id, body.platform)

    return {"job_id": str(job.id)}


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
    """Create or update the headless article for a campaign.

    Without scheduled_at: publishes immediately, marks campaign published.
    With scheduled_at: creates article as hidden, registers APScheduler job to flip it.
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

    if request and request.scheduled_at:
        scheduled_at_utc = request.scheduled_at.astimezone(timezone.utc).replace(tzinfo=None)
        if scheduled_at_utc <= datetime.now(timezone.utc).replace(tzinfo=None):
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "SCHEDULED_TIME_IN_PAST", "message": "Scheduled time must be in the future.", "detail": {}}},
            )
        # Create article as hidden — campaign stays approved; APScheduler flips it at scheduled time
        article = await create_or_update_article_from_campaign(db, campaign, status_override="hidden")
        if article is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": {
                        "code": "NO_CONTENT",
                        "message": "Campaign has no blog content to publish.",
                        "detail": {},
                    }
                },
            )
        await update_campaign_scheduled_at(db, campaign_id, scheduled_at_utc)

        # Register scheduler job before committing so DB rolls back if registration fails.
        try:
            scheduler.add_job(
                run_publish_headless,
                trigger=DateTrigger(run_date=scheduled_at_utc, timezone=timezone.utc),
                args=[str(campaign_id)],
                id=headless_job_id(campaign_id),
                replace_existing=True,
                misfire_grace_time=3600,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={"error": {"code": "SCHEDULER_ERROR", "message": "Failed to register scheduled headless job.", "detail": {}}},
            ) from exc

        await db.commit()
        await db.refresh(article)

        return {
            "article_id": str(article.id),
            "slug": article.slug,
            "status": "scheduled",
        }
    else:
        # Existing behavior: publish immediately, mark campaign published
        article = await create_or_update_article_from_campaign(db, campaign)
        if article is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": {
                        "code": "NO_CONTENT",
                        "message": "Campaign has no blog content to publish.",
                        "detail": {},
                    }
                },
            )

        # Mark campaign published if it was only approved
        if campaign.status == "approved":
            campaign.status = "published"
            db.add(campaign)

        await db.commit()
        await db.refresh(article)

        return {
            "article_id": str(article.id),
            "slug": article.slug,
            "status": str(article.status.value if hasattr(article.status, "value") else article.status),
        }
