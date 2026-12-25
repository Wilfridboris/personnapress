import asyncio
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from jose import JWTError
from jose.exceptions import ExpiredSignatureError
import bcrypt as _bcrypt
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.config import settings
from app.core.security import (
    create_password_reset_token,
    create_session_token,
    create_verification_token,
    decode_password_reset_token,
    decode_verification_token,
    password_fingerprint_matches,
    session_credential,
    set_session_cookie,
)
from app.db.repositories.agent_tokens import revoke_user_agent_tokens
from app.db.repositories.oauth import end_user_connections
from app.db.repositories.models import Subscription, User
from app.integrations.google_identity import (
    GoogleIdentityInvalid,
    GoogleIdentityUnavailable,
    verify_google_id_token,
)
from app.integrations.email import (
    add_contact_to_audience,
    send_password_reset_email,
    send_password_reset_google_email,
    send_verification_email,
    send_welcome_email,
)

logger = logging.getLogger(__name__)

_DUMMY_HASH = _bcrypt.hashpw(b"dummy", _bcrypt.gensalt())


def _hash_password(password: str) -> str:
    return _bcrypt.hashpw(password.encode(), _bcrypt.gensalt()).decode()


def _verify_password(password: str, hashed: str) -> bool:
    return _bcrypt.checkpw(password.encode(), hashed.encode())


def _dummy_verify() -> None:
    _bcrypt.checkpw(b"dummy", _DUMMY_HASH)


def _schedule_add_contact(email: str, source: str) -> None:
    """Schedule add_contact_to_audience as a true fire-and-forget task."""
    async def _run() -> None:
        try:
            await asyncio.to_thread(add_contact_to_audience, email, source)
        except Exception:
            logger.warning("Failed to add user to Resend audience: %s", email)
    asyncio.create_task(_run())


def _schedule_welcome_email(email: str) -> None:
    async def _run() -> None:
        try:
            await asyncio.to_thread(send_welcome_email, email, None)
        except Exception:
            logger.warning("Failed to send welcome email to %s", email, exc_info=True)
    asyncio.create_task(_run())


# Strong references so fire-and-forget tasks are not garbage collected mid-flight.
_background_tasks: set[asyncio.Task] = set()


def _schedule_password_reset_email(user_id: uuid.UUID, email: str, token: str | None) -> None:
    """Send the reset email (or the Google-only notice when token is None) without awaiting it.

    Never logs the token or the reset URL.
    """
    async def _run() -> None:
        try:
            if token is None:
                await asyncio.to_thread(send_password_reset_google_email, email)
            else:
                await asyncio.to_thread(send_password_reset_email, email, token)
        except Exception as exc:
            # Class name and provider status only: never the token, the URL or the message.
            status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
            logger.warning(
                "Failed to send password reset email for user %s: %s (provider status %s)",
                user_id,
                type(exc).__name__,
                status if status is not None else "unknown",
            )
    task = asyncio.create_task(_run())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def _err(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "detail": {}}}


def clear_session_cookie(response: JSONResponse) -> JSONResponse:
    response.delete_cookie(
        key="session",
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
        domain=settings.COOKIE_DOMAIN,
    )
    return response


def logout_user() -> JSONResponse:
    return clear_session_cookie(JSONResponse({"success": True}))


async def _new_subscription(user_id: uuid.UUID, db: AsyncSession) -> None:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    sub = Subscription(
        user_id=user_id,
        plan_tier="growth",
        status="trialing",
        campaigns_used=0,
        clients_count=0,
        image_gen_used=0,
        billing_cycle_start=now,
        billing_cycle_end=now + timedelta(days=settings.TRIAL_DAYS),
    )
    db.add(sub)


async def session_token_for(user: User, db: AsyncSession) -> str:
    """A fresh session JWT for this user, carrying the current plan and onboarding state."""
    result_sub = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result_sub.scalar_one_or_none()
    plan_tier = sub.plan_tier if sub else "growth"
    return create_session_token(
        user.id,
        user.email,
        plan_tier,
        verified=bool(user.verified),
        onboarding_completed=bool(user.onboarding_completed),
        onboarding_step=user.onboarding_step,
        credential=session_credential(user.hashed_password),
    )


async def _issue_session(user: User, db: AsyncSession) -> JSONResponse:
    token = await session_token_for(user, db)
    redirect = "/dashboard" if user.onboarding_completed else "/onboarding"
    response = JSONResponse({"redirect_url": redirect})
    set_session_cookie(response, token)
    return response


async def register_user(email: str, password: str, db: AsyncSession) -> JSONResponse:
    result = await db.execute(select(User).where(User.email == email))
    if result.scalar_one_or_none():
        raise HTTPException(
            status_code=400,
            detail=_err("EMAIL_ALREADY_EXISTS", "An account with this email already exists."),
        )

    hashed = _hash_password(password)
    new_user = User(email=email, hashed_password=hashed, verified=False)
    db.add(new_user)
    await db.flush()

    await _new_subscription(new_user.id, db)
    await db.commit()

    verification_token = create_verification_token(email)
    try:
        await asyncio.to_thread(send_verification_email, email, verification_token)
    except Exception:
        logger.exception("Failed to send verification email to %s", email)

    return JSONResponse({"message": "Check your email to verify your account."})


async def verify_email_token(token: str, db: AsyncSession) -> JSONResponse:
    try:
        email = decode_verification_token(token)
    except ExpiredSignatureError:
        raise HTTPException(
            status_code=400,
            detail=_err("TOKEN_EXPIRED", "Verification link expired. Request a new one."),
        )
    except JWTError:
        raise HTTPException(
            status_code=400,
            detail=_err("TOKEN_INVALID", "Invalid verification link."),
        )

    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=400,
            detail=_err("TOKEN_INVALID", "Invalid verification link."),
        )

    if user.verified:
        return await _issue_session(user, db)

    user.verified = True
    await db.commit()
    await db.refresh(user)
    _schedule_add_contact(user.email, "signup")
    _schedule_welcome_email(user.email)
    return await _issue_session(user, db)


async def resend_verification(email: str, db: AsyncSession) -> JSONResponse:
    result = await db.execute(select(User).where(User.email == email, User.verified == False))  # noqa: E712
    user = result.scalar_one_or_none()
    if user:
        verification_token = create_verification_token(email)
        try:
            await asyncio.to_thread(send_verification_email, email, verification_token)
        except Exception:
            logger.exception("Failed to resend verification email to %s", email)
    return JSONResponse({"message": "If that address is registered and unverified, a new email is on its way."})


PASSWORD_RESET_REQUEST_MESSAGE = "If an account uses that email, a reset link is on its way."
RESET_LINK_EXPIRED_MESSAGE = "This reset link has expired. Request a new one."
RESET_LINK_INVALID_MESSAGE = "This reset link no longer works. Request a new one."


# One reset (or Google notice) email per address per minute, per process.
PASSWORD_RESET_EMAIL_COOLDOWN_SECONDS = 60
_reset_email_sent_at: dict[str, float] = {}


def _reset_email_cooling_down(key: str) -> bool:
    """True when an email went to this address in the last cooldown window.

    Prunes expired entries on every call so the dict stays small.
    """
    now = time.monotonic()
    for k, sent_at in list(_reset_email_sent_at.items()):
        if now - sent_at >= PASSWORD_RESET_EMAIL_COOLDOWN_SECONDS:
            del _reset_email_sent_at[k]
    return key in _reset_email_sent_at


async def request_password_reset(email: str, db: AsyncSession) -> JSONResponse:
    """Always the same 200 body. The email goes out in a task that is never awaited,
    so known, unknown and Google-only addresses answer in the same time."""
    key = email.strip().lower()
    stmt = (
        select(User)
        .where(func.lower(User.email) == key)
        # Prefer the exact-case row should two rows differ only by case.
        .order_by((User.email == email).desc())
        .limit(1)
    )
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    cooling_down = _reset_email_cooling_down(key)
    if user is not None and not cooling_down:
        _reset_email_sent_at[key] = time.monotonic()
        if user.hashed_password:
            token = create_password_reset_token(user.id, user.hashed_password)
            _schedule_password_reset_email(user.id, user.email, token)
        else:
            _schedule_password_reset_email(user.id, user.email, None)
    return JSONResponse({"message": PASSWORD_RESET_REQUEST_MESSAGE})


def _invalid_reset_link() -> HTTPException:
    return HTTPException(status_code=400, detail=_err("TOKEN_INVALID", RESET_LINK_INVALID_MESSAGE))


async def reset_password(token: str, password: str, db: AsyncSession) -> JSONResponse:
    try:
        user_id_str, pwf = decode_password_reset_token(token)
    except ExpiredSignatureError:
        raise HTTPException(status_code=400, detail=_err("TOKEN_EXPIRED", RESET_LINK_EXPIRED_MESSAGE))
    except JWTError:
        raise _invalid_reset_link()

    try:
        user_id = uuid.UUID(user_id_str)
    except ValueError:
        raise _invalid_reset_link()

    # Row lock: a second submission of the same link waits for this one to
    # commit, then sees the new hash and fails the fingerprint check.
    result = await db.execute(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    user = result.scalar_one_or_none()
    # Google-only accounts never get a password through this flow, and a
    # fingerprint mismatch means the password changed since the link was issued.
    if user is None or not user.hashed_password:
        raise _invalid_reset_link()
    if not password_fingerprint_matches(user.hashed_password, pwf):
        raise _invalid_reset_link()

    newly_verified = not user.verified
    user.hashed_password = _hash_password(password)
    user.verified = True
    # A reset turns off every access token and every connected AI app, in the same
    # transaction: someone who lost control of the account gets it back whole.
    await revoke_user_agent_tokens(db, user.id)
    await end_user_connections(db, user.id)
    await db.commit()
    await db.refresh(user)
    if newly_verified:
        # Same side effects as verify_email_token: the reset proved inbox ownership.
        _schedule_add_contact(user.email, "signup")
        _schedule_welcome_email(user.email)
    return await _issue_session(user, db)


async def login_user(email: str, password: str, db: AsyncSession) -> JSONResponse:
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    # Always run bcrypt to prevent timing-based email enumeration
    if user and user.hashed_password:
        password_ok = _verify_password(password, user.hashed_password)
    else:
        _dummy_verify()
        password_ok = False

    if not password_ok:
        return JSONResponse(
            status_code=401,
            content=_err("INVALID_CREDENTIALS", "Invalid email or password."),
        )

    if not user.verified:
        return JSONResponse(
            status_code=403,
            content=_err("EMAIL_NOT_VERIFIED", "Please verify your email before logging in."),
        )

    result_sub = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result_sub.scalar_one_or_none()
    plan_tier = sub.plan_tier if sub else "growth"
    token = create_session_token(
        user.id,
        user.email,
        plan_tier,
        verified=bool(user.verified),
        onboarding_completed=bool(user.onboarding_completed),
        onboarding_step=user.onboarding_step,
        credential=session_credential(user.hashed_password),
    )
    response = JSONResponse({"success": True})
    set_session_cookie(response, token)
    return response


async def auth_google(id_token: str, db: AsyncSession) -> JSONResponse:
    try:
        identity = await verify_google_id_token(id_token)
    except GoogleIdentityInvalid:
        raise HTTPException(
            status_code=401,
            detail=_err("GOOGLE_SIGN_IN_INVALID", "This Google sign-in could not be confirmed. Try again."),
        )
    except GoogleIdentityUnavailable:
        raise HTTPException(
            status_code=503,
            detail=_err("GOOGLE_SIGN_IN_UNAVAILABLE", "Google sign-in is not available right now. Try again in a minute."),
        )
    google_sub, email = identity.sub, identity.email
    if not identity.email_verified:
        raise HTTPException(
            status_code=400,
            detail=_err("EMAIL_NOT_VERIFIED", "Google account email is not verified."),
        )

    result = await db.execute(select(User).where(User.google_sub == google_sub))
    user = result.scalar_one_or_none()

    if not user:
        result_by_email = await db.execute(select(User).where(User.email == email))
        user = result_by_email.scalar_one_or_none()

    if user is None:
        user = User(email=email, google_sub=google_sub, verified=True)
        db.add(user)
        await db.flush()
        await _new_subscription(user.id, db)
        await db.commit()
        await db.refresh(user)
        _schedule_add_contact(email, "google_signup")
        _schedule_welcome_email(email)
    else:
        # Found by its email address, which Google just confirmed: that account is the right one now.
        user.google_sub = google_sub
        if not user.verified:
            # Nobody has shown that the password came from the owner of this address:
            # somebody else may have registered it and be waiting for the owner to verify it.
            user.hashed_password = None
            user.verified = True
            # Nor any access given to an AI app, as after a password reset.
            await revoke_user_agent_tokens(db, user.id)
            await end_user_connections(db, user.id)
        await db.commit()
        await db.refresh(user)

    return await _issue_session(user, db)


async def complete_onboarding(
    user_id: uuid.UUID, db: AsyncSession, credential: str | None = None
) -> JSONResponse:
    """``credential``: the claim of the calling session, passed on as it is (see create_session_token)."""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail=_err("NOT_FOUND", "User not found."))

    user.onboarding_completed = True
    user.onboarding_step = None  # clear step persistence on completion
    await db.commit()

    result_sub = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result_sub.scalar_one_or_none()
    plan_tier = sub.plan_tier if sub else "growth"
    token = create_session_token(
        user.id,
        user.email,
        plan_tier,
        verified=bool(user.verified),
        onboarding_completed=True,
        credential=credential,
    )
    response = JSONResponse({"status": "ok"})
    set_session_cookie(response, token)
    return response


async def patch_onboarding_step(
    user_id: uuid.UUID, step: int, db: AsyncSession, credential: str | None = None
) -> JSONResponse:
    """Persist the onboarding step the user is entering, so a return visit resumes there.

    Refreshes the session cookie so the JWT immediately carries the new step value,
    enabling the frontend to read it from the cookie payload on next page load.
    ``credential`` is the claim of the calling session, passed on as it is.
    """
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail=_err("NOT_FOUND", "User not found."))

    # The frontend fires this without awaiting, so a step PATCH can land after
    # complete-onboarding. Never resurrect a step once onboarding is complete.
    if user.onboarding_completed:
        step = None
    else:
        user.onboarding_step = step
        await db.commit()

    # Refresh the session token so the JWT payload carries the updated onboarding_step.
    result_sub = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result_sub.scalar_one_or_none()
    plan_tier = sub.plan_tier if sub else "growth"
    token = create_session_token(
        user.id,
        user.email,
        plan_tier,
        verified=bool(user.verified),
        onboarding_completed=bool(user.onboarding_completed),
        onboarding_step=step,
        credential=credential,
    )
    response = JSONResponse({"status": "ok", "onboarding_step": step})
    set_session_cookie(response, token)
    return response
