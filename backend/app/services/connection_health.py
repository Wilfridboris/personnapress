"""Connection health (Story 34-33): token expiry, granted permissions, reconnect marks.

One place decides what a connection's health is, so the Connections list and
any later reader agree:

- ``reconnect_needed`` when a reconnect mark is stored (``expired``,
  ``refresh_failed``, ``signed_out``) or the stored token is past
  ``token_expires_at``. It wins over a missing permission.
- ``missing_permission`` when the provider reported the granted scopes and a
  required one is absent. Unknown scopes (NULL) are never judged missing.
- ``connected`` otherwise.

Only X, LinkedIn, Threads and YouTube have required permissions; Meta, WordPress,
WordPress.com, Webflow and GitHub store no scopes and are never judged missing.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Literal, Optional

ConnectionHealth = Literal["connected", "reconnect_needed", "missing_permission"]
ReconnectReason = Literal["expired", "refresh_failed", "signed_out"]

RECONNECT_EXPIRED: ReconnectReason = "expired"
RECONNECT_REFRESH_FAILED: ReconnectReason = "refresh_failed"
RECONNECT_SIGNED_OUT: ReconnectReason = "signed_out"
RECONNECT_REASONS: frozenset[str] = frozenset(
    {RECONNECT_EXPIRED, RECONNECT_REFRESH_FAILED, RECONNECT_SIGNED_OUT}
)

YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"

# Plain names for every permission PersonPress requires, shown in the UI.
PERMISSION_NAMES: dict[str, dict[str, str]] = {
    "x": {
        "tweet.write": "Post to X",
        "users.read": "Read your X profile",
        "offline.access": "Stay signed in to X",
        "media.write": "Upload media to X",
    },
    "linkedin": {
        "w_member_social": "Post to LinkedIn",
        "w_organization_social": "Post to your LinkedIn Company Page",
    },
    "threads": {
        "threads_basic": "Read your Threads profile",
        "threads_content_publish": "Post to Threads",
    },
    "youtube": {
        YOUTUBE_UPLOAD_SCOPE: "upload videos to YouTube",
        YOUTUBE_READ_SCOPE: "see your YouTube channel",
    },
}

# Required permissions per platform (Boris, 2026-12-11). LinkedIn adds
# ``w_organization_social`` only when the target is a Company Page and Company
# Page posting is enabled (``LINKEDIN_ORG_POSTING_ENABLED``).
REQUIRED_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "x": ("tweet.write", "users.read", "offline.access", "media.write"),
    "linkedin": ("w_member_social",),
    "threads": ("threads_basic", "threads_content_publish"),
    "youtube": (YOUTUBE_UPLOAD_SCOPE, YOUTUBE_READ_SCOPE),
}
LINKEDIN_ORG_PERMISSION = "w_organization_social"

# A Threads long-lived token lasts 60 days from when it was acquired or renewed.
THREADS_TOKEN_LIFETIME = timedelta(days=60)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_scopes(scope_value) -> Optional[list[str]]:
    """The granted scopes as a list, or None when the provider gave none.

    LinkedIn separates scopes with commas, X with spaces; a list passes
    through. An empty or missing value is unknown (None), never an empty grant.
    """
    if scope_value is None:
        return None
    if isinstance(scope_value, (list, tuple)):
        items = [str(s).strip() for s in scope_value]
    elif isinstance(scope_value, str):
        items = [s.strip() for s in re.split(r"[\s,]+", scope_value)]
    else:
        return None
    scopes = [s for s in items if s]
    if not scopes:
        return None
    # De-duplicate, keep provider order.
    return list(dict.fromkeys(scopes))


def expiry_from_expires_in(expires_in, *, now: Optional[datetime] = None) -> Optional[datetime]:
    """``now + expires_in`` seconds, or None when the lifetime is unknown or invalid."""
    try:
        seconds = int(expires_in)
    except (TypeError, ValueError):
        return None
    if seconds <= 0:
        return None
    return (now or now_utc()) + timedelta(seconds=seconds)


def x_token_expiry(tokens: dict, *, now: Optional[datetime] = None) -> Optional[datetime]:
    """X: a token with a refresh token renews itself, so it stores no blocking expiry."""
    if tokens.get("refresh_token"):
        return None
    return expiry_from_expires_in(tokens.get("expires_in"), now=now)


def threads_token_expiry(token_acquired_at) -> Optional[datetime]:
    """Threads: ``token_acquired_at`` plus 60 days (ISO string or datetime)."""
    if isinstance(token_acquired_at, datetime):
        acquired = token_acquired_at
    elif isinstance(token_acquired_at, str) and token_acquired_at:
        try:
            acquired = datetime.fromisoformat(token_acquired_at)
        except ValueError:
            return None
    else:
        return None
    if acquired.tzinfo is None:
        acquired = acquired.replace(tzinfo=timezone.utc)
    return acquired + THREADS_TOKEN_LIFETIME


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def is_expired(token_expires_at: Optional[datetime], *, now: Optional[datetime] = None) -> bool:
    expiry = _aware(token_expires_at)
    return expiry is not None and expiry <= (now or now_utc())


def required_permissions(
    platform: str,
    *,
    linkedin_target: Optional[str] = None,
    linkedin_org_enabled: bool = False,
) -> tuple[str, ...]:
    required = REQUIRED_PERMISSIONS.get(platform, ())
    if platform == "linkedin" and linkedin_target == "organization" and linkedin_org_enabled:
        required = required + (LINKEDIN_ORG_PERMISSION,)
    return required


def missing_permissions(
    platform: str,
    granted_scopes: Optional[Iterable[str]],
    *,
    linkedin_target: Optional[str] = None,
    linkedin_org_enabled: bool = False,
) -> list[str]:
    """Plain names of the required permissions absent from the granted scopes.

    Unknown scopes (None) and platforms without required permissions are never
    missing anything.
    """
    if granted_scopes is None:
        return []
    required = required_permissions(
        platform, linkedin_target=linkedin_target, linkedin_org_enabled=linkedin_org_enabled
    )
    if not required:
        return []
    granted = set(parse_scopes(list(granted_scopes)) or [])
    names = PERMISSION_NAMES.get(platform, {})
    return [names.get(scope, scope) for scope in required if scope not in granted]


def effective_reconnect_reason(
    reconnect_reason: Optional[str],
    token_expires_at: Optional[datetime],
    *,
    now: Optional[datetime] = None,
) -> Optional[str]:
    """The stored reconnect mark, else ``expired`` when the token is past its expiry."""
    if reconnect_reason in RECONNECT_REASONS:
        return reconnect_reason
    if is_expired(token_expires_at, now=now):
        return RECONNECT_EXPIRED
    return None


def connection_health(
    platform: str,
    *,
    granted_scopes: Optional[Iterable[str]],
    token_expires_at: Optional[datetime],
    reconnect_reason: Optional[str],
    linkedin_target: Optional[str] = None,
    linkedin_org_enabled: bool = False,
    now: Optional[datetime] = None,
) -> dict:
    """The status-API health fields for one connected item.

    Returns ``{"health", "reconnect_reason", "token_expires_at",
    "missing_permissions"}``; reconnect wins over a missing permission.
    ``token_expires_at`` is an ISO-8601 UTC string or None.
    """
    reason = effective_reconnect_reason(reconnect_reason, token_expires_at, now=now)
    missing = missing_permissions(
        platform, granted_scopes, linkedin_target=linkedin_target, linkedin_org_enabled=linkedin_org_enabled
    )
    if reason is not None:
        health: ConnectionHealth = "reconnect_needed"
    elif missing:
        health = "missing_permission"
    else:
        health = "connected"
    expiry = _aware(token_expires_at)
    return {
        "health": health,
        "reconnect_reason": reason,
        "token_expires_at": expiry.isoformat() if expiry is not None else None,
        "missing_permissions": missing,
    }


# Graph OAuthException code for an expired or revoked token (Meta returns it
# with HTTP 400 as well as 401).
GRAPH_TOKEN_ERROR_CODE = 190


def is_signed_out_error(exc: Exception) -> bool:
    """True when a platform refused a call as signed out.

    HTTP 401 from any platform, or a Meta (Instagram, Facebook, Threads) error
    carrying Graph code 190 whatever its HTTP status.
    """
    from app.core.exceptions import PlatformError

    if not isinstance(exc, PlatformError):
        return False
    if exc.status_code == 401:
        return True
    return getattr(exc, "graph_code", None) == GRAPH_TOKEN_ERROR_CODE


def is_refresh_refused(exc: Exception) -> bool:
    """True when the provider refused a token refresh (400, 401 or 403).

    A rate limit (429), a network or outage error (0, 5xx) or a malformed 200
    answer is never a reason to ask for a new sign-in.
    """
    from app.core.exceptions import PlatformError

    return isinstance(exc, PlatformError) and exc.status_code in (400, 401, 403)
