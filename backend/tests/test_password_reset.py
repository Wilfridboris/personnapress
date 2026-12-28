"""Password reset by email: token helpers, email builders, service and routes."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import bcrypt
import pytest
from fastapi import HTTPException
from jose import JWTError, jwt
from jose.exceptions import ExpiredSignatureError
from pydantic import ValidationError

from app.core.config import settings
from app.core.security import (
    ALGORITHM,
    PASSWORD_RESET_EXPIRY_MINUTES,
    create_password_reset_token,
    create_verification_token,
    decode_password_reset_token,
    password_fingerprint,
    password_fingerprint_matches,
)
from app.integrations.email import send_password_reset_email, send_password_reset_google_email
from app.schemas.auth import ForgotPasswordRequest, ResetPasswordRequest
from app.services.auth_service import (
    PASSWORD_RESET_REQUEST_MESSAGE,
    login_user,
    request_password_reset,
    reset_password,
)


# ── Helpers ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _clear_reset_cooldown():
    from app.services import auth_service
    auth_service._reset_email_sent_at.clear()
    yield
    auth_service._reset_email_sent_at.clear()


def _hash(pw: str) -> str:
    # Low cost keeps the suite fast; checkpw reads the cost from the hash.
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=4)).decode()


class _User:
    def __init__(
        self,
        email: str = "a@b.com",
        hashed_password: str | None = None,
        verified: bool = True,
        onboarding_completed: bool = True,
    ):
        self.id = uuid.uuid4()
        self.email = email
        self.hashed_password = hashed_password
        self.verified = verified
        self.onboarding_completed = onboarding_completed
        self.onboarding_step = None
        self.google_sub = None


class _Sub:
    plan_tier = "growth"


def _db_result(value):
    r = MagicMock()
    r.scalar_one_or_none.return_value = value
    return r


def _db_for(user, sub=None):
    """A mock session whose first lookup returns the user and any later one the subscription."""
    db = AsyncMock()

    async def _execute(stmt, *args, **kwargs):
        if "subscription" in str(stmt).lower():
            return _db_result(sub or _Sub())
        return _db_result(user)

    db.execute.side_effect = _execute
    return db


def _error(exc: HTTPException) -> dict:
    return exc.detail["error"]


# ── Token helpers ─────────────────────────────────────────────────────────────

def test_fingerprint_is_16_hex_chars_and_keyed():
    fp = password_fingerprint("$2b$12$somehash")
    assert len(fp) == 16
    int(fp, 16)
    with patch.object(settings, "JWT_SECRET", "another-secret"):
        assert password_fingerprint("$2b$12$somehash") != fp


def test_fingerprint_changes_with_hash():
    assert password_fingerprint("hash-one") != password_fingerprint("hash-two")
    assert password_fingerprint_matches("hash-one", password_fingerprint("hash-one"))
    assert not password_fingerprint_matches("hash-two", password_fingerprint("hash-one"))


def test_reset_token_round_trip_and_claims():
    user_id = uuid.uuid4()
    token = create_password_reset_token(user_id, "stored-hash")
    sub, pwf = decode_password_reset_token(token)
    assert sub == str(user_id)
    assert pwf == password_fingerprint("stored-hash")

    claims = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    assert claims["type"] == "password_reset"
    exp = datetime.fromtimestamp(claims["exp"], tz=timezone.utc)
    expected = datetime.now(timezone.utc) + timedelta(minutes=PASSWORD_RESET_EXPIRY_MINUTES)
    assert abs((exp - expected).total_seconds()) < 10
    assert PASSWORD_RESET_EXPIRY_MINUTES == 60


def test_decode_rejects_verification_token():
    with pytest.raises(JWTError):
        decode_password_reset_token(create_verification_token("a@b.com", uuid.uuid4()))


@pytest.mark.parametrize("missing", ["sub", "pwf"])
def test_decode_rejects_missing_claims(missing):
    payload = {
        "sub": str(uuid.uuid4()),
        "type": "password_reset",
        "pwf": "0123456789abcdef",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    del payload[missing]
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)
    with pytest.raises(JWTError):
        decode_password_reset_token(token)


def test_decode_rejects_expired():
    payload = {
        "sub": str(uuid.uuid4()),
        "type": "password_reset",
        "pwf": "0123456789abcdef",
        "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
    }
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)
    with pytest.raises(ExpiredSignatureError):
        decode_password_reset_token(token)


def test_decode_rejects_wrong_signature():
    payload = {
        "sub": str(uuid.uuid4()),
        "type": "password_reset",
        "pwf": "0123456789abcdef",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    token = jwt.encode(payload, "not-the-secret", algorithm=ALGORITHM)
    with pytest.raises(JWTError):
        decode_password_reset_token(token)


# ── Schemas ───────────────────────────────────────────────────────────────────

def test_reset_schema_password_bounds():
    ResetPasswordRequest(token="t", password="x" * 8)
    ResetPasswordRequest(token="t", password="x" * 72)
    with pytest.raises(ValidationError):
        ResetPasswordRequest(token="t", password="x" * 7)
    with pytest.raises(ValidationError):
        ResetPasswordRequest(token="t", password="x" * 129)


def test_reset_schema_token_bounds():
    with pytest.raises(ValidationError):
        ResetPasswordRequest(token="", password="x" * 8)
    with pytest.raises(ValidationError):
        ResetPasswordRequest(token="t" * 2049, password="x" * 8)


def test_forgot_schema_requires_email():
    with pytest.raises(ValidationError):
        ForgotPasswordRequest(email="not-an-email")


# ── Email builders ────────────────────────────────────────────────────────────

def _assert_clean_copy(text: str):
    assert "—" not in text
    assert "--" not in text.replace("<!--", "").replace("-->", "")
    lowered = text.lower()
    assert "please" not in lowered
    assert "successfully" not in lowered


@patch("app.integrations.email.resend.Emails.send")
def test_reset_email_payload(mock_send):
    send_password_reset_email("user@example.com", "tok.en.value")

    payload = mock_send.call_args[0][0]
    assert payload["to"] == ["user@example.com"]
    assert payload["subject"] == "Reset your PersonPress password"
    html = payload["html"]
    assert f"{settings.APP_URL}/reset-password?token=tok.en.value" in html
    assert "Choose a new password" in html
    assert "Reset your password" in html
    assert "works once and expires in 60 minutes" in html
    assert "If you did not ask for this, ignore this email. Your password stays the same." in html
    _assert_clean_copy(payload["subject"] + html)


@patch("app.integrations.email.resend.Emails.send")
def test_google_only_email_payload(mock_send):
    send_password_reset_google_email("g@example.com")

    payload = mock_send.call_args[0][0]
    assert payload["to"] == ["g@example.com"]
    assert payload["subject"] == "How to sign in to PersonPress"
    html = payload["html"]
    assert "there is no password to reset" in html
    assert "Go to log in" in html
    assert f"{settings.APP_URL}/login" in html
    assert "reset-password" not in html
    assert "If you did not ask for this, ignore this email." in html
    _assert_clean_copy(payload["subject"] + html)


# ── request_password_reset ───────────────────────────────────────────────────

@patch("app.services.auth_service._schedule_password_reset_email")
async def test_forgot_known_email_schedules_reset_link(mock_schedule):
    user = _User(hashed_password="stored-hash")
    db = AsyncMock()
    db.execute.return_value = _db_result(user)

    resp = await request_password_reset(user.email, db)

    assert resp.status_code == 200
    assert json.loads(resp.body) == {"message": PASSWORD_RESET_REQUEST_MESSAGE}
    mock_schedule.assert_called_once()
    uid, email, token = mock_schedule.call_args[0]
    assert uid == user.id and email == user.email
    assert decode_password_reset_token(token) == (str(user.id), password_fingerprint("stored-hash"))


@patch("app.services.auth_service._schedule_password_reset_email")
async def test_forgot_unknown_email_sends_nothing(mock_schedule):
    db = AsyncMock()
    db.execute.return_value = _db_result(None)

    resp = await request_password_reset("nobody@example.com", db)

    assert resp.status_code == 200
    assert json.loads(resp.body) == {"message": PASSWORD_RESET_REQUEST_MESSAGE}
    mock_schedule.assert_not_called()


@patch("app.services.auth_service._schedule_password_reset_email")
async def test_forgot_google_only_sends_google_notice(mock_schedule):
    user = _User(hashed_password=None)
    db = AsyncMock()
    db.execute.return_value = _db_result(user)

    resp = await request_password_reset(user.email, db)

    assert resp.status_code == 200
    mock_schedule.assert_called_once_with(user.id, user.email, None)


async def test_forgot_bodies_identical_across_cases():
    bodies = []
    with patch("app.services.auth_service._schedule_password_reset_email"):
        for user in (_User(hashed_password="h"), None, _User(hashed_password=None)):
            db = AsyncMock()
            db.execute.return_value = _db_result(user)
            resp = await request_password_reset("x@example.com", db)
            bodies.append((resp.status_code, resp.body, resp.headers.get("set-cookie")))
    assert bodies[0] == bodies[1] == bodies[2]


@patch("app.services.auth_service.send_password_reset_email", side_effect=RuntimeError("resend down"))
async def test_forgot_send_failure_does_not_change_response(mock_send, caplog):
    import asyncio

    user = _User(hashed_password="stored-hash")
    db = AsyncMock()
    db.execute.return_value = _db_result(user)

    resp = await request_password_reset(user.email, db)
    assert resp.status_code == 200
    assert json.loads(resp.body) == {"message": PASSWORD_RESET_REQUEST_MESSAGE}

    from app.services import auth_service
    pending = list(auth_service._background_tasks)
    await asyncio.gather(*pending)
    mock_send.assert_called_once()
    token = mock_send.call_args[0][1]
    assert token not in caplog.text
    assert "reset-password" not in caplog.text


async def test_forgot_does_not_await_send():
    """The send runs in a task; the handler returns before it finishes."""
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()

    async def _slow_to_thread(fn, *args):
        started.set()
        await release.wait()

    user = _User(hashed_password="stored-hash")
    db = AsyncMock()
    db.execute.return_value = _db_result(user)
    with patch("app.services.auth_service.asyncio.to_thread", side_effect=_slow_to_thread):
        resp = await asyncio.wait_for(request_password_reset(user.email, db), timeout=1)
        assert resp.status_code == 200
        release.set()
        from app.services import auth_service
        await asyncio.gather(*list(auth_service._background_tasks))


# ── reset_password ────────────────────────────────────────────────────────────

@patch("app.services.auth_service._schedule_welcome_email")
@patch("app.services.auth_service._schedule_add_contact")
async def test_reset_valid_token_updates_password_and_signs_in(mock_contact, mock_welcome):
    user = _User(hashed_password=_hash("old-password"), verified=True, onboarding_completed=True)
    token = create_password_reset_token(user.id, user.hashed_password)
    db = _db_for(user)

    resp = await reset_password(token, "new-password-1", db)

    assert resp.status_code == 200
    assert json.loads(resp.body) == {"redirect_url": "/dashboard"}
    assert "session=" in resp.headers.get("set-cookie", "")
    assert bcrypt.checkpw(b"new-password-1", user.hashed_password.encode())
    assert user.verified is True
    db.commit.assert_awaited()
    mock_welcome.assert_not_called()
    mock_contact.assert_not_called()


@patch("app.services.auth_service._schedule_welcome_email")
@patch("app.services.auth_service._schedule_add_contact")
async def test_reset_verifies_unverified_account_and_lands_on_onboarding(mock_contact, mock_welcome):
    user = _User(hashed_password=_hash("old-password"), verified=False, onboarding_completed=False)
    token = create_password_reset_token(user.id, user.hashed_password)
    db = _db_for(user)

    resp = await reset_password(token, "new-password-1", db)

    assert json.loads(resp.body) == {"redirect_url": "/onboarding"}
    assert user.verified is True
    assert "session=" in resp.headers.get("set-cookie", "")
    mock_contact.assert_called_once_with(user.email, "signup")
    mock_welcome.assert_called_once_with(user.email)


async def test_reset_expired_token():
    payload = {
        "sub": str(uuid.uuid4()),
        "type": "password_reset",
        "pwf": "0123456789abcdef",
        "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
    }
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)
    with pytest.raises(HTTPException) as exc:
        await reset_password(token, "new-password-1", AsyncMock())
    assert exc.value.status_code == 400
    assert _error(exc.value) == {
        "code": "TOKEN_EXPIRED",
        "message": "This reset link has expired. Request a new one.",
        "detail": {},
    }


@pytest.mark.parametrize(
    "token",
    [
        "garbage",
        create_verification_token("a@b.com", uuid.uuid4()),
        jwt.encode(
            {"sub": "not-a-uuid", "type": "password_reset", "pwf": "0123456789abcdef",
             "exp": datetime.now(timezone.utc) + timedelta(days=1)},
            settings.JWT_SECRET,
            algorithm=ALGORITHM,
        ),
    ],
)
async def test_reset_bad_token(token):
    with pytest.raises(HTTPException) as exc:
        await reset_password(token, "new-password-1", AsyncMock())
    assert exc.value.status_code == 400
    assert _error(exc.value)["code"] == "TOKEN_INVALID"
    assert _error(exc.value)["message"] == "This reset link no longer works. Request a new one."


async def test_reset_unknown_user():
    token = create_password_reset_token(uuid.uuid4(), "some-hash")
    db = AsyncMock()
    db.execute.return_value = _db_result(None)
    with pytest.raises(HTTPException) as exc:
        await reset_password(token, "new-password-1", db)
    assert _error(exc.value)["code"] == "TOKEN_INVALID"


async def test_reset_google_only_account_cannot_set_password():
    user = _User(hashed_password=None)
    token = create_password_reset_token(user.id, "whatever")
    db = AsyncMock()
    db.execute.return_value = _db_result(user)
    with pytest.raises(HTTPException) as exc:
        await reset_password(token, "new-password-1", db)
    assert _error(exc.value)["code"] == "TOKEN_INVALID"
    assert user.hashed_password is None
    db.commit.assert_not_called()


async def test_reset_link_works_once():
    user = _User(hashed_password=_hash("old-password"))
    token = create_password_reset_token(user.id, user.hashed_password)
    db = _db_for(user)

    await reset_password(token, "new-password-1", db)
    with pytest.raises(HTTPException) as exc:
        await reset_password(token, "new-password-2", db)
    assert _error(exc.value)["code"] == "TOKEN_INVALID"
    assert bcrypt.checkpw(b"new-password-1", user.hashed_password.encode())


async def test_using_one_link_kills_the_other():
    user = _User(hashed_password=_hash("old-password"))
    first = create_password_reset_token(user.id, user.hashed_password)
    second = create_password_reset_token(user.id, user.hashed_password)
    db = _db_for(user)

    await reset_password(second, "new-password-1", db)
    with pytest.raises(HTTPException) as exc:
        await reset_password(first, "new-password-2", db)
    assert _error(exc.value)["code"] == "TOKEN_INVALID"


async def test_old_password_fails_and_new_password_works_after_reset():
    user = _User(hashed_password=_hash("old-password"))
    token = create_password_reset_token(user.id, user.hashed_password)
    await reset_password(token, "new-password-1", _db_for(user))

    old = await login_user(user.email, "old-password", _db_for(user))
    assert old.status_code == 401

    new = await login_user(user.email, "new-password-1", _db_for(user))
    assert new.status_code == 200
    assert "session=" in new.headers.get("set-cookie", "")


# ── Routes ────────────────────────────────────────────────────────────────────

async def test_routes_delegate_to_service():
    from app.core.rate_limit import limiter
    import app.routers.auth as mod

    previous = getattr(limiter, "enabled", True)
    limiter.enabled = False
    try:
        with patch.object(mod, "request_password_reset", new=AsyncMock(return_value="forgot")) as f, \
             patch.object(mod, "reset_password", new=AsyncMock(return_value="reset")) as r:
            req = MagicMock()
            db = AsyncMock()
            assert await mod.forgot_password(req, ForgotPasswordRequest(email="a@b.com"), db) == "forgot"
            f.assert_awaited_once_with("a@b.com", db)
            body = ResetPasswordRequest(token="t", password="x" * 8)
            assert await mod.reset_password_endpoint(req, body, db) == "reset"
            r.assert_awaited_once_with("t", "x" * 8, db)
    finally:
        limiter.enabled = previous


# ── Review fixes ──────────────────────────────────────────────────────────────

def _compiled(stmt) -> tuple[str, dict]:
    from sqlalchemy.dialects import postgresql
    c = stmt.compile(dialect=postgresql.dialect())
    return str(c), c.params


def test_fingerprint_uses_purpose_subkey_not_jwt_secret():
    import hashlib
    import hmac as _hmac

    stored = "$2b$12$somehash"
    direct = _hmac.new(settings.JWT_SECRET.encode(), stored.encode(), hashlib.sha256).hexdigest()[:16]
    subkey = _hmac.new(settings.JWT_SECRET.encode(), b"password-reset-fingerprint-v1", hashlib.sha256).digest()
    expected = _hmac.new(subkey, stored.encode(), hashlib.sha256).hexdigest()[:16]
    assert password_fingerprint(stored) == expected
    assert password_fingerprint(stored) != direct


@pytest.mark.parametrize(
    "password",
    ["a" * 72, "é" * 36, "€" * 24],
)
def test_reset_schema_accepts_72_bytes(password):
    assert len(password.encode("utf-8")) == 72
    ResetPasswordRequest(token="t", password=password)


@pytest.mark.parametrize(
    "password",
    ["a" * 73, "é" * 36 + "a", "€" * 24 + "a"],
)
def test_reset_schema_rejects_73_bytes(password):
    assert len(password.encode("utf-8")) == 73
    with pytest.raises(ValidationError):
        ResetPasswordRequest(token="t", password=password)


async def test_reset_locks_the_user_row():
    user = _User(hashed_password=_hash("old-password"))
    token = create_password_reset_token(user.id, user.hashed_password)
    db = _db_for(user)

    await reset_password(token, "new-password-1", db)

    first_stmt = db.execute.call_args_list[0][0][0]
    sql, _ = _compiled(first_stmt)
    assert "FOR UPDATE" in sql
    assert "users" in sql


async def test_second_submission_after_first_commit_is_invalid():
    """Simulates two submissions racing: the second reads the row only after the first commit."""
    user = _User(hashed_password=_hash("old-password"))
    token = create_password_reset_token(user.id, user.hashed_password)
    committed = []
    db = _db_for(user)
    db.commit.side_effect = lambda: committed.append(user.hashed_password)

    await reset_password(token, "new-password-1", db)
    assert committed, "first submission must commit"
    with pytest.raises(HTTPException) as exc:
        await reset_password(token, "new-password-2", db)
    assert _error(exc.value)["code"] == "TOKEN_INVALID"
    assert len(committed) == 1


@patch("app.services.auth_service._schedule_password_reset_email")
async def test_forgot_lookup_is_case_insensitive(mock_schedule):
    user = _User(email="me@example.com", hashed_password="stored-hash")
    db = AsyncMock()
    db.execute.return_value = _db_result(user)

    resp = await request_password_reset("Me@Example.COM", db)

    assert resp.status_code == 200
    sql, params = _compiled(db.execute.call_args[0][0])
    assert "lower(users.email)" in sql
    assert "me@example.com" in params.values()
    mock_schedule.assert_called_once()
    assert mock_schedule.call_args[0][1] == "me@example.com"


@patch("app.services.auth_service._schedule_password_reset_email")
async def test_forgot_cooldown_per_address(mock_schedule):
    user = _User(email="me@example.com", hashed_password="stored-hash")
    db = AsyncMock()
    db.execute.return_value = _db_result(user)

    with patch("app.services.auth_service.time.monotonic", return_value=1000.0):
        first = await request_password_reset("me@example.com", db)
    with patch("app.services.auth_service.time.monotonic", return_value=1030.0):
        second = await request_password_reset("ME@example.com", db)

    assert mock_schedule.call_count == 1
    assert first.status_code == second.status_code == 200
    assert first.body == second.body

    with patch("app.services.auth_service.time.monotonic", return_value=1061.0):
        await request_password_reset("me@example.com", db)
    assert mock_schedule.call_count == 2


@patch("app.services.auth_service._schedule_password_reset_email")
async def test_forgot_cooldown_applies_to_google_notice(mock_schedule):
    user = _User(email="g@example.com", hashed_password=None)
    db = AsyncMock()
    db.execute.return_value = _db_result(user)

    with patch("app.services.auth_service.time.monotonic", return_value=50.0):
        await request_password_reset("g@example.com", db)
        await request_password_reset("g@example.com", db)
    mock_schedule.assert_called_once_with(user.id, user.email, None)


@patch("app.services.auth_service._schedule_password_reset_email")
async def test_forgot_cooldown_prunes_expired_entries(mock_schedule):
    from app.services import auth_service

    db = AsyncMock()
    db.execute.return_value = _db_result(None)
    auth_service._reset_email_sent_at["old@example.com"] = 0.0
    with patch("app.services.auth_service.time.monotonic", return_value=500.0):
        await request_password_reset("someone@example.com", db)
    assert "old@example.com" not in auth_service._reset_email_sent_at


@patch("app.integrations.email.resend.Emails.send")
def test_reset_email_expiry_comes_from_constant(mock_send):
    with patch("app.integrations.email.PASSWORD_RESET_EXPIRY_MINUTES", 45):
        send_password_reset_email("user@example.com", "tok")
    html = mock_send.call_args[0][0]["html"]
    assert "expires in 45 minutes" in html


@patch("app.integrations.email.resend.Emails.send")
def test_google_only_email_has_heading(mock_send):
    send_password_reset_google_email("g@example.com")
    html = mock_send.call_args[0][0]["html"]
    assert "How to sign in" in html
    assert "<h2" in html


class _ProviderError(Exception):
    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


async def test_send_failure_log_names_class_and_status_only(caplog):
    import asyncio
    import logging
    from app.services import auth_service

    user = _User(hashed_password="stored-hash")
    db = AsyncMock()
    db.execute.return_value = _db_result(user)

    def _boom(to, token):
        raise _ProviderError(f"failed for {settings.APP_URL}/reset-password?token={token}", 503)

    caplog.set_level(logging.WARNING, logger="app.services.auth_service")
    with patch("app.services.auth_service.send_password_reset_email", side_effect=_boom) as mock_send:
        await request_password_reset(user.email, db)
        await asyncio.gather(*list(auth_service._background_tasks))

    token = mock_send.call_args[0][1]
    assert "_ProviderError" in caplog.text
    assert "503" in caplog.text
    assert token not in caplog.text
    assert "reset-password" not in caplog.text


async def test_google_only_path_through_real_dispatcher():
    import asyncio
    from app.services import auth_service

    user = _User(email="g@example.com", hashed_password=None)
    db = AsyncMock()
    db.execute.return_value = _db_result(user)

    with patch("app.services.auth_service.send_password_reset_google_email") as google_send, \
         patch("app.services.auth_service.send_password_reset_email") as token_send:
        resp = await request_password_reset(user.email, db)
        await asyncio.gather(*list(auth_service._background_tasks))

    assert resp.status_code == 200
    google_send.assert_called_once_with("g@example.com")
    token_send.assert_not_called()


# ── Rate limits through the real ASGI stack ──────────────────────────────────

@pytest.fixture
def rate_limited_app():
    """A real slowapi limiter on a fresh copy of the auth router.

    Several router tests swap slowapi for a no-op stub in sys.modules, so
    the auth routes may carry no limits in a full run. Load the real package,
    rebuild the router with it, and put everything back afterwards.
    """
    import importlib
    import sys

    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    saved = {k: v for k, v in sys.modules.items() if k == "slowapi" or k.startswith("slowapi.")}
    # Stubs come as MagicMock (routers/conftest.py) or bare ModuleType (some
    # router tests); neither has a __file__, the real package does.
    stubbed = any(getattr(v, "__file__", None) is None for v in saved.values())
    if stubbed:
        for k in saved:
            del sys.modules[k]

    import app.core.rate_limit as rate_limit_mod
    import app.routers.auth as auth_mod

    try:
        from slowapi.errors import RateLimitExceeded

        rate_limit_mod = importlib.reload(rate_limit_mod)
        auth_mod = importlib.reload(auth_mod)
        limiter = rate_limit_mod.limiter
        limiter.enabled = True
        limiter.reset()

        test_app = FastAPI()
        test_app.state.limiter = limiter

        @test_app.exception_handler(RateLimitExceeded)
        async def _handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
            from app.main import rate_limit_handler
            return await rate_limit_handler(request, exc)

        from app.db.connection import get_session

        async def _no_db():
            yield AsyncMock()

        test_app.dependency_overrides[get_session] = _no_db
        test_app.include_router(auth_mod.router, prefix="/api/v1")
        yield test_app, auth_mod, limiter
        limiter.reset()
    finally:
        if stubbed:
            for k in [k for k in sys.modules if k == "slowapi" or k.startswith("slowapi.")]:
                del sys.modules[k]
            sys.modules.update(saved)
        importlib.reload(rate_limit_mod)
        importlib.reload(auth_mod)


async def _post_n(test_app, path: str, body: dict, n: int):
    import httpx
    from httpx import ASGITransport

    statuses = []
    last = None
    async with httpx.AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        for _ in range(n):
            last = await client.post(path, json=body)
            statuses.append(last.status_code)
    return statuses, last


async def test_forgot_password_sixth_request_in_a_minute_is_429(rate_limited_app):
    from fastapi.responses import JSONResponse

    test_app, auth_mod, _ = rate_limited_app
    with patch.object(auth_mod, "request_password_reset", new=AsyncMock(return_value=JSONResponse({"message": "ok"}))):
        statuses, last = await _post_n(test_app, "/api/v1/auth/forgot-password", {"email": "a@b.com"}, 6)

    assert statuses[:5] == [200] * 5
    assert statuses[5] == 429
    assert last.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"


async def test_reset_password_eleventh_request_in_a_minute_is_429(rate_limited_app):
    from fastapi.responses import JSONResponse

    test_app, auth_mod, _ = rate_limited_app
    with patch.object(auth_mod, "reset_password", new=AsyncMock(return_value=JSONResponse({"redirect_url": "/dashboard"}))):
        statuses, last = await _post_n(
            test_app, "/api/v1/auth/reset-password", {"token": "t", "password": "long-enough-1"}, 11
        )

    assert statuses[:10] == [200] * 10
    assert statuses[10] == 429
    assert last.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"


async def test_verify_email_eleventh_request_in_a_minute_is_429(rate_limited_app):
    from fastapi.responses import JSONResponse

    test_app, auth_mod, _ = rate_limited_app
    with patch.object(auth_mod, "verify_email", new=AsyncMock(return_value=JSONResponse({"redirect_url": "/dashboard"}))):
        statuses, last = await _post_n(test_app, "/api/v1/auth/verify-email", {"token": "t"}, 11)

    assert statuses == [200] * 10 + [429]
    assert last.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"


async def test_reset_password_over_72_bytes_is_422_through_the_route(rate_limited_app):
    test_app, auth_mod, _ = rate_limited_app
    with patch.object(auth_mod, "reset_password", new=AsyncMock()) as svc:
        statuses, last = await _post_n(
            test_app, "/api/v1/auth/reset-password", {"token": "t", "password": "é" * 37}, 1
        )
    assert statuses == [422]
    svc.assert_not_called()
