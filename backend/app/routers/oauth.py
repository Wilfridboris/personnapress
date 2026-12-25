"""A person's side of sign-in for AI apps (Story 35-5): the consent page and the connected apps.

Loaded only while ``MCP_ENABLED`` is on. The app's side is ``app.mcp.oauth``.

The web app's server calls the consent routes. It passes on the browser's
session and ``Origin``, and the request's secret from an httpOnly cookie as a
header: neither is ever in an address. Allow and Cancel need both the browser
that opened the app's link and a page of ours.
"""
import hashlib
import re
import uuid
from typing import AsyncGenerator, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.rate_limit import limiter
from app.core.security import session_credential_matches
from app.core.sentry import mark_private
from app.db.connection import get_session
from app.db.repositories import oauth as store
from app.db.repositories.models import OAuthConnection, OAuthRequest, User, utcnow
from app.mcp.auth import SlidingWindow, client_address
from app.routers.account import _user_id, get_remote_address, session_rate_limit_key
from app.schemas.oauth import (
    AllowRequest,
    CancelRequest,
    ClaimResponse,
    ConnectedAppListResponse,
    ConnectedAppResponse,
    ConsentRequest,
    DecisionResponse,
)
from app.services.oauth_apps import redirect_place, with_answer

TICKET_HEADER = "X-OAuth-Ticket"
KEY_HEADER = "X-OAuth-Key"
_SECRET = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)

#: Keys and tickets nobody was given, per address and minute. All these calls come from the web app's servers,
#: where one address stands for many people: so the request is looked up first, and one we know is never counted.
_unknown = SlidingWindow(600)


class _PrivateRoute(APIRoute):
    """Marked before anything reads the request: its headers hold the secret."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def _private(request: Request) -> Response:
            mark_private()
            return await handler(request)

        return _private


router = APIRouter(tags=["oauth"], route_class=_PrivateRoute)


def _err(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "detail": {}}}


def _refuse(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=_err(code, message), headers={"Cache-Control": "no-store"})


def _expired() -> HTTPException:
    return _refuse(410, "REQUEST_EXPIRED", "This request has expired. Go back to your AI app and connect again.")


def _invalid() -> HTTPException:
    return _refuse(404, "REQUEST_NOT_VALID", "This request is not valid.")


def _secret_limit_key(request: Request) -> str:
    """Count per sign-in, and per address when no secret of the right form was sent."""
    for header in (KEY_HEADER, TICKET_HEADER):
        value = request.headers.get(header, "")
        if _SECRET.fullmatch(value):
            return f"oauth:{hashlib.sha256(value.encode()).hexdigest()}"
    return get_remote_address(request)


def _our_page(request: Request) -> None:
    """Only a page of the web app may answer. A browser always sends ``Origin`` with a POST."""
    if request.headers.get("origin") != settings.APP_URL.rstrip("/"):
        raise _refuse(403, "WRONG_ORIGIN", "Open PersonPress and try again.")


async def _session_or_none(request: Request) -> Optional[dict]:
    try:
        return await get_current_user(request)
    except HTTPException:
        return None


async def _no_store(response: Response) -> AsyncGenerator[None, None]:
    response.headers["Cache-Control"] = "no-store"
    yield


def _count_unknown(request: Request) -> None:
    address = client_address(request.scope)
    wait = _unknown.wait(address)
    if wait:
        raise HTTPException(
            status_code=429, detail=_err("RATE_LIMIT_EXCEEDED", "Too many requests"),
            headers={"Cache-Control": "no-store", "Retry-After": str(wait)},
        )
    _unknown.add(address)


async def _asked(
    request: Request, db: AsyncSession, key: Optional[str], *, lock: bool = False
) -> Optional[OAuthRequest]:
    if not key or not _SECRET.fullmatch(key):
        return None
    asked = await store.request_of_browser(db, key, lock=lock)
    if asked is None:
        _count_unknown(request)
    return asked


def _account_state(session: Optional[dict], user: Optional[User]) -> Optional[str]:
    """What stands between this person and an answer, or None."""
    if session is None or not store.may_sign_in(user):
        return "signed_out"
    # A browser session outlives a password reset. Access given from it would
    # bring back what the reset took away.
    if not session_credential_matches(session, user.hashed_password):
        return "sign_in_again"
    if not user.verified:
        return "verify_email"
    if not user.onboarding_completed:
        return "finish_setup"
    return None


# ── Consent ──────────────────────────────────────────────────────────────────


@router.post("/oauth/claim", response_model=ClaimResponse, dependencies=[Depends(_no_store)])
@limiter.limit("20/minute", key_func=_secret_limit_key)
async def claim_request(
    request: Request,
    response: Response,
    ticket: str = Header(default="", alias=TICKET_HEADER),
    key: Optional[str] = Header(default=None, alias=KEY_HEADER),
    db: AsyncSession = Depends(get_session),
) -> ClaimResponse:
    """Give the request to the browser that opened its link, once."""
    if not _SECRET.fullmatch(ticket):
        raise _invalid()
    outcome, browser_key = await store.claim_request(db, ticket, key)
    await db.commit()
    if outcome == "invalid":
        _count_unknown(request)
        raise _invalid()
    if browser_key is None:
        raise _expired()
    return ClaimResponse(key=browser_key)


@router.get("/oauth/request", response_model=ConsentRequest, dependencies=[Depends(_no_store)])
@limiter.limit("60/minute", key_func=_secret_limit_key)
async def read_request(
    request: Request,
    response: Response,
    key: Optional[str] = Header(default=None, alias=KEY_HEADER),
    db: AsyncSession = Depends(get_session),
) -> ConsentRequest:
    """The request of this browser and what the page should show. The app is named only to a person who can answer."""
    asked = await _asked(request, db, key)
    if asked is None:
        return ConsentRequest(state="invalid")
    made = await db.get(OAuthConnection, asked.connection_id) if asked.connection_id else None
    if made is not None and made.ended_at is None:
        return ConsentRequest(state="connected", request_id=asked.id)
    if not store.is_open(asked):
        return ConsentRequest(state="expired", request_id=asked.id)
    left = max(1, int((asked.created_at + store.REQUEST_LIFETIME - utcnow()).total_seconds()))
    session = await _session_or_none(request)
    user = await db.get(User, _user_id(session)) if session else None
    waiting = _account_state(session, user)
    if waiting:
        return ConsentRequest(
            state=waiting, request_id=asked.id, expires_in=left,
            email=user.email if waiting == "verify_email" else None,
        )
    app = await store.get_app(db, asked.app_id)
    return ConsentRequest(
        state="ready", request_id=asked.id, app_name=app.name, redirect=redirect_place(asked.redirect_uri),
        email=user.email, expires_in=left,
    )


@router.post("/oauth/allow", response_model=DecisionResponse, dependencies=[Depends(_our_page), Depends(_no_store)])
@limiter.limit("10/minute", key_func=session_rate_limit_key)
async def allow_request(
    request: Request,
    response: Response,
    body: AllowRequest,
    key: Optional[str] = Header(default=None, alias=KEY_HEADER),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> DecisionResponse:
    """The person lets the app in at the level they chose. The answer holds the code."""
    # The user row first, as everywhere: a password reset running now is seen before or after, never in between.
    user = await store.lock_user(db, _user_id(current_user))
    asked = await _asked(request, db, key, lock=True)
    if asked is None:
        raise _invalid()
    if not store.is_open(asked):
        raise _expired()
    waiting = _account_state(current_user, user)
    if waiting:
        raise _refuse(403, waiting.upper(), "Sign in and finish setting up PersonPress, then connect again.")
    if asked.id != body.request_id or user.email != body.email:
        raise _refuse(409, "PAGE_OUT_OF_DATE", "Something changed since this page was opened. Check it again.")
    if await store.count_connections(db, user.id) >= store.MAX_CONNECTED_APPS:
        raise _refuse(
            409, "APP_LIMIT_REACHED",
            f"You already have {store.MAX_CONNECTED_APPS} connected apps. Disconnect one, then allow this app.",
        )
    code = await store.allow_request(db, asked, user.id, body.level)
    answer = with_answer(asked.redirect_uri, code=code, state=asked.state)
    await db.commit()
    return DecisionResponse(redirect_to=answer)


@router.post("/oauth/cancel", response_model=DecisionResponse, dependencies=[Depends(_our_page), Depends(_no_store)])
@limiter.limit("20/minute", key_func=_secret_limit_key)
async def cancel_request(
    request: Request,
    response: Response,
    body: CancelRequest,
    key: Optional[str] = Header(default=None, alias=KEY_HEADER),
    db: AsyncSession = Depends(get_session),
) -> DecisionResponse:
    """The person says no. The app is told so, and nothing is made."""
    asked = await _asked(request, db, key, lock=True)
    if asked is None:
        raise _invalid()
    if not store.is_open(asked):
        raise _expired()
    if asked.id != body.request_id:
        raise _refuse(409, "PAGE_OUT_OF_DATE", "Something changed since this page was opened. Check it again.")
    await store.cancel_request(db, asked)
    answer = with_answer(asked.redirect_uri, error="access_denied", state=asked.state)
    await db.commit()
    return DecisionResponse(redirect_to=answer)


# ── Connected apps ───────────────────────────────────────────────────────────


@router.get("/account/connected-apps", response_model=ConnectedAppListResponse)
async def list_connected_apps(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ConnectedAppListResponse:
    """Every app this person let in and has not disconnected, newest first, expired ones included."""
    connections = await store.list_connections(db, _user_id(current_user))
    return ConnectedAppListResponse(items=[
        ConnectedAppResponse(
            id=c.id, name=c.name, redirect=redirect_place(c.redirect_uri), scope=c.scope, created_at=c.created_at,
            last_used_at=c.last_used_at, expired=store.is_expired(c),
        ) for c in connections
    ])


@router.delete("/account/connected-apps/{connection_id}", status_code=204)
async def disconnect_app(
    connection_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Take an app's access away at once. Doing it again changes nothing."""
    if not await store.end_connection(db, connection_id, _user_id(current_user)):
        raise HTTPException(status_code=404, detail=_err("APP_NOT_FOUND", "Connected app not found."))
    await db.commit()
    return Response(status_code=204)
