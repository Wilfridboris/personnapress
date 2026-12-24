"""Routes of /account (app/routers/account.py) through the ASGI stack."""
import importlib
import sys
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from httpx import ASGITransport

from app.core.dependencies import get_current_user
from app.db.connection import get_session
# Import app.main now, while slowapi is still the conftest stub: importing it
# inside the fixture would decorate every router with the real limiter.
from app.main import rate_limit_handler

USER_ID = uuid.uuid4()


def _result(value):
    r = MagicMock()
    r.scalar_one_or_none.return_value = value
    return r


@pytest.fixture
def account_app():
    """A real slowapi limiter on a fresh copy of the account router.

    tests/routers/conftest.py swaps slowapi for a no-op stub; load the real
    package, rebuild the router with it, and put everything back afterwards
    (same approach as the password reset rate-limit tests).
    """
    saved = {k: v for k, v in sys.modules.items() if k == "slowapi" or k.startswith("slowapi.")}
    stubbed = any(getattr(v, "__file__", None) is None for v in saved.values())
    if stubbed:
        for k in saved:
            del sys.modules[k]

    import app.core.rate_limit as rate_limit_mod
    import app.routers.account as account_mod

    db = AsyncMock()
    try:
        from slowapi.errors import RateLimitExceeded

        rate_limit_mod = importlib.reload(rate_limit_mod)
        account_mod = importlib.reload(account_mod)
        limiter = rate_limit_mod.limiter
        limiter.enabled = True
        limiter.reset()

        test_app = FastAPI()
        test_app.state.limiter = limiter

        @test_app.exception_handler(RateLimitExceeded)
        async def _handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
            return await rate_limit_handler(request, exc)

        async def _db():
            yield db

        test_app.dependency_overrides[get_session] = _db
        test_app.dependency_overrides[get_current_user] = lambda: {"user_id": str(USER_ID)}
        test_app.include_router(account_mod.router, prefix="/api/v1")
        yield SimpleNamespace(app=test_app, mod=account_mod, db=db)
        limiter.reset()
    finally:
        if stubbed:
            for k in [k for k in sys.modules if k == "slowapi" or k.startswith("slowapi.")]:
                del sys.modules[k]
            sys.modules.update(saved)
        importlib.reload(rate_limit_mod)
        importlib.reload(account_mod)


def _client(test_app):
    return httpx.AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test")


BODY = {"email": "owner@example.com", "password": "secret-password"}
PASSWORD_BODY = {"current_password": "old-password", "new_password": "new-password"}


# ── GET /account/me ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("hashed, has_password", [("$2b$hash", True), (None, False)])
async def test_me_returns_email_and_has_password(account_app, hashed, has_password):
    account_app.db.execute = AsyncMock(
        return_value=_result(SimpleNamespace(email="owner@example.com", hashed_password=hashed))
    )
    async with _client(account_app.app) as client:
        resp = await client.get("/api/v1/account/me")
    assert resp.status_code == 200
    assert resp.json() == {"email": "owner@example.com", "has_password": has_password}


async def test_me_unknown_user_is_404(account_app):
    account_app.db.execute = AsyncMock(return_value=_result(None))
    async with _client(account_app.app) as client:
        resp = await client.get("/api/v1/account/me")
    assert resp.status_code == 404


async def test_me_requires_a_session():
    """Without the override, the real dependency refuses a request with no cookie."""
    from app.routers import account as account_mod

    test_app = FastAPI()
    test_app.include_router(account_mod.router, prefix="/api/v1")
    async with _client(test_app) as client:
        resp = await client.get("/api/v1/account/me")
        resp_delete = await client.post("/api/v1/account/delete", json=BODY)
        resp_export = await client.get("/api/v1/account/export")
        resp_password = await client.post("/api/v1/account/password", json=PASSWORD_BODY)
    assert resp.status_code == 401
    assert resp_password.status_code == 401
    assert resp_delete.status_code == 401
    assert resp_export.status_code == 401


# ── POST /account/delete ─────────────────────────────────────────────────────

async def test_delete_success_clears_cookie_and_redirects(account_app):
    with patch.object(account_app.mod, "delete_account", AsyncMock()) as svc:
        async with _client(account_app.app) as client:
            client.cookies.set("session", "token")
            resp = await client.post("/api/v1/account/delete", json=BODY)
    assert resp.status_code == 200
    assert resp.json() == {"redirect_url": "/login?deleted=1"}
    svc.assert_awaited_once_with(USER_ID, "owner@example.com", "secret-password", account_app.db)
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith("session=")
    assert "Max-Age=0" in cookie or "expires=" in cookie.lower()


async def test_delete_google_only_without_password(account_app):
    with patch.object(account_app.mod, "delete_account", AsyncMock()) as svc:
        async with _client(account_app.app) as client:
            resp = await client.post("/api/v1/account/delete", json={"email": "owner@example.com"})
    assert resp.status_code == 200
    svc.assert_awaited_once_with(USER_ID, "owner@example.com", None, account_app.db)


@pytest.mark.parametrize("status, code", [(400, "CONFIRMATION_FAILED"), (502, "BILLING_CANCEL_FAILED")])
async def test_delete_errors_pass_through_without_clearing_the_cookie(account_app, status, code):
    error = HTTPException(status_code=status, detail={"error": {"code": code, "message": "m", "detail": {}}})
    with patch.object(account_app.mod, "delete_account", AsyncMock(side_effect=error)):
        async with _client(account_app.app) as client:
            resp = await client.post("/api/v1/account/delete", json=BODY)
    assert resp.status_code == status
    assert resp.json()["detail"]["error"]["code"] == code
    assert "set-cookie" not in resp.headers


async def test_delete_password_over_128_is_422(account_app):
    with patch.object(account_app.mod, "delete_account", AsyncMock()) as svc:
        async with _client(account_app.app) as client:
            resp = await client.post(
                "/api/v1/account/delete", json={"email": "owner@example.com", "password": "x" * 129}
            )
    assert resp.status_code == 422
    svc.assert_not_awaited()


async def test_delete_sixth_attempt_in_a_minute_is_429(account_app):
    error = HTTPException(status_code=400, detail={"error": {"code": "CONFIRMATION_FAILED", "message": "m", "detail": {}}})
    with patch.object(account_app.mod, "delete_account", AsyncMock(side_effect=error)):
        statuses = []
        async with _client(account_app.app) as client:
            for _ in range(6):
                last = await client.post("/api/v1/account/delete", json=BODY)
                statuses.append(last.status_code)
    assert statuses[:5] == [400] * 5
    assert statuses[5] == 429
    assert last.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"


# ── GET /account/export ──────────────────────────────────────────────────────

EXPORT = {"format_version": 1, "account": {"email": "owner@example.com"}, "clients": []}


async def test_export_is_a_json_attachment(account_app):
    import json
    from datetime import datetime, timezone

    import app.services.account_export as export_mod

    fixed = datetime(2026, 12, 2, 23, 59, 59, tzinfo=timezone.utc)
    real_filename = export_mod.export_filename
    with (
        patch.object(account_app.mod, "export_account", AsyncMock(return_value=EXPORT)) as svc,
        # Frozen clock: a run across midnight cannot change the expected date.
        patch.object(account_app.mod, "export_filename", lambda: real_filename(fixed)),
    ):
        async with _client(account_app.app) as client:
            resp = await client.get("/api/v1/account/export")
    assert resp.status_code == 200
    svc.assert_awaited_once_with(account_app.db, USER_ID)
    today = "2026-12-02"
    assert resp.headers["content-disposition"] == f'attachment; filename="personnapress-export-{today}.json"'
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["content-type"].startswith("application/json")
    assert json.loads(resp.content) == EXPORT


async def test_export_unknown_user_is_404(account_app):
    with patch.object(account_app.mod, "export_account", AsyncMock(return_value=None)):
        async with _client(account_app.app) as client:
            resp = await client.get("/api/v1/account/export")
    assert resp.status_code == 404


async def test_export_sixth_call_in_an_hour_is_429(account_app):
    with patch.object(account_app.mod, "export_account", AsyncMock(return_value=EXPORT)):
        statuses = []
        async with _client(account_app.app) as client:
            for _ in range(6):
                last = await client.get("/api/v1/account/export")
                statuses.append(last.status_code)
    assert statuses == [200] * 5 + [429]
    assert last.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"


def test_export_filename_uses_the_utc_date():
    from datetime import datetime, timedelta, timezone

    from app.services.account_export import export_filename

    late = datetime(2026, 12, 2, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert export_filename(late) == "personnapress-export-2026-12-03.json"


# ── Mounting and rate-limit key ──────────────────────────────────────────────

def test_routes_are_registered():
    # app.main is imported at the top of this module, with the stubbed slowapi.
    from app.main import app

    routes = {(r.path, frozenset(getattr(r, "methods", None) or ())) for r in app.routes}
    assert ("/api/v1/account/me", frozenset({"GET"})) in routes
    assert ("/api/v1/account/delete", frozenset({"POST"})) in routes
    assert ("/api/v1/account/export", frozenset({"GET"})) in routes
    assert ("/api/v1/account/password", frozenset({"POST"})) in routes


def _request(cookie: str | None = None, ip: str = "203.0.113.7") -> Request:
    headers = [(b"cookie", f"session={cookie}".encode())] if cookie else []
    return Request({"type": "http", "headers": headers, "client": (ip, 1234), "method": "POST", "path": "/"})


def test_rate_limit_key_is_the_signed_in_user():
    from app.core.security import create_session_token
    from app.routers.account import session_rate_limit_key

    token = create_session_token(USER_ID, "owner@example.com", "growth", verified=True,
                                 onboarding_completed=True, onboarding_step=None, credential=None)
    # Same user from two IPs shares one key.
    assert session_rate_limit_key(_request(token, "203.0.113.7")) == f"user:{USER_ID}"
    assert session_rate_limit_key(_request(token, "198.51.100.9")) == f"user:{USER_ID}"


def test_rate_limit_key_falls_back_to_the_ip():
    import app.routers.account as account_mod

    with patch.object(account_mod, "get_remote_address", lambda request: request.client.host):
        assert account_mod.session_rate_limit_key(_request(None)) == "203.0.113.7"
        assert account_mod.session_rate_limit_key(_request("not-a-jwt")) == "203.0.113.7"


async def test_delete_limit_follows_the_session_not_the_ip(account_app):
    """Five attempts with one session use up its allowance, whatever the client address."""
    from app.core.security import create_session_token

    token = create_session_token(USER_ID, "owner@example.com", "growth", verified=True,
                                 onboarding_completed=True, onboarding_step=None, credential=None)
    error = HTTPException(status_code=400, detail={"error": {"code": "CONFIRMATION_FAILED", "message": "m", "detail": {}}})
    statuses = []
    with patch.object(account_app.mod, "delete_account", AsyncMock(side_effect=error)):
        for i in range(6):
            transport = ASGITransport(app=account_app.app, client=(f"198.51.100.{i + 1}", 1234))
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                client.cookies.set("session", token)
                statuses.append((await client.post("/api/v1/account/delete", json=BODY)).status_code)
    assert statuses == [400] * 5 + [429]


# ── POST /account/password ───────────────────────────────────────────────────

async def test_password_change_reissues_the_session_cookie(account_app):
    with patch.object(account_app.mod, "change_password", AsyncMock(return_value="new-session-token")) as svc:
        async with _client(account_app.app) as client:
            client.cookies.set("session", "old-token")
            resp = await client.post("/api/v1/account/password", json=PASSWORD_BODY)
    assert resp.status_code == 200
    assert resp.json() == {"message": "Password changed."}
    svc.assert_awaited_once_with(USER_ID, "old-password", "new-password", account_app.db)
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith("session=new-session-token")
    assert "httponly" in cookie.lower()


@pytest.mark.parametrize(
    "code", ["CURRENT_PASSWORD_INCORRECT", "PASSWORD_NOT_SET", "PASSWORD_UNCHANGED"]
)
async def test_password_errors_pass_through_without_a_cookie(account_app, code):
    error = HTTPException(status_code=400, detail={"error": {"code": code, "message": "m", "detail": {}}})
    with patch.object(account_app.mod, "change_password", AsyncMock(side_effect=error)):
        async with _client(account_app.app) as client:
            resp = await client.post("/api/v1/account/password", json=PASSWORD_BODY)
    assert resp.status_code == 400
    assert resp.json()["detail"]["error"]["code"] == code
    assert "set-cookie" not in resp.headers


@pytest.mark.parametrize(
    "body",
    [
        {"current_password": "", "new_password": "new-password"},
        {"current_password": "x" * 129, "new_password": "new-password"},
        {"current_password": "old-password", "new_password": "short"},
        {"current_password": "old-password", "new_password": "y" * 129},
        {"current_password": "old-password"},
    ],
)
async def test_password_body_limits_are_422(account_app, body):
    with patch.object(account_app.mod, "change_password", AsyncMock()) as svc:
        async with _client(account_app.app) as client:
            resp = await client.post("/api/v1/account/password", json=body)
    assert resp.status_code == 422
    svc.assert_not_awaited()


async def test_password_new_of_exactly_8_and_72_bytes_is_accepted(account_app):
    with patch.object(account_app.mod, "change_password", AsyncMock(return_value="t")) as svc:
        async with _client(account_app.app) as client:
            r8 = await client.post("/api/v1/account/password", json={"current_password": "a", "new_password": "b" * 8})
            r72 = await client.post(
                "/api/v1/account/password", json={"current_password": "a" * 128, "new_password": "é" * 36}
            )
    assert r8.status_code == 200
    assert r72.status_code == 200
    assert svc.await_count == 2


@pytest.mark.parametrize("new_password", ["b" * 73, "é" * 37, "密" * 25])
async def test_password_new_over_72_bytes_is_422(account_app, new_password):
    """Same bcrypt rule as reset: over 72 UTF-8 bytes is refused before the service runs."""
    with patch.object(account_app.mod, "change_password", AsyncMock()) as svc:
        async with _client(account_app.app) as client:
            resp = await client.post(
                "/api/v1/account/password", json={"current_password": "a", "new_password": new_password}
            )
    assert resp.status_code == 422
    svc.assert_not_awaited()


async def test_password_sixth_attempt_in_a_minute_is_429(account_app):
    error = HTTPException(
        status_code=400, detail={"error": {"code": "CURRENT_PASSWORD_INCORRECT", "message": "m", "detail": {}}}
    )
    statuses = []
    with patch.object(account_app.mod, "change_password", AsyncMock(side_effect=error)):
        async with _client(account_app.app) as client:
            for _ in range(6):
                last = await client.post("/api/v1/account/password", json=PASSWORD_BODY)
                statuses.append(last.status_code)
    assert statuses == [400] * 5 + [429]
    assert last.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"


async def test_password_limit_follows_the_session_not_the_ip(account_app):
    from app.core.security import create_session_token

    token = create_session_token(USER_ID, "owner@example.com", "growth", verified=True,
                                 onboarding_completed=True, onboarding_step=None, credential=None)
    error = HTTPException(
        status_code=400, detail={"error": {"code": "CURRENT_PASSWORD_INCORRECT", "message": "m", "detail": {}}}
    )
    statuses = []
    with patch.object(account_app.mod, "change_password", AsyncMock(side_effect=error)):
        for i in range(6):
            transport = ASGITransport(app=account_app.app, client=(f"198.51.100.{i + 1}", 1234))
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                client.cookies.set("session", token)
                statuses.append((await client.post("/api/v1/account/password", json=PASSWORD_BODY)).status_code)
    assert statuses == [400] * 5 + [429]
