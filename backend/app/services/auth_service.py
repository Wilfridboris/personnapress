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
from sqlalchemy import func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.config import settings
from app.core.security import (
    clear_signup_cookie,
    create_password_reset_token,
    create_session_token,
    create_signup_cookie,
    create_verification_token,
    decode_password_reset_token,
    decode_signup_cookie,
    decode_verification_token,
    password_fingerprint_matches,
    session_credential,
    set_session_cookie,
    set_signup_cookie,
)
from app.core.throwaway_email import is_throwaway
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
    try:
        return _bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        # bcrypt refuses input over 72 bytes at once: not this account's password.
        # The time it takes must not say that the account exists.
        _dummy_verify()
        return False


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


def _user_by_email(email: str, *, password_first: bool = False):
    """The account of an address, without regard to case.

    Should two rows differ only by case, the one written as typed comes first,
    then a verified one. ``password_first`` puts accounts that have a password
    before all that: a login needs one. The database lowers both sides, since
    it may treat letters outside ASCII differently from Python.
    """
    email = email.strip()
    ranks = [(User.email == email).desc(), User.verified.desc(), User.created_at, User.id]
    if password_first:
        ranks.insert(0, User.hashed_password.is_not(None).desc())
    return (
        select(User)
        .where(or_(User.email == email, func.lower(User.email) == func.lower(email)))
        .order_by(*ranks)
        .limit(1)
    )


async def _send_verification(user_id: uuid.UUID, email: str) -> bool:
    """Send the link to the stored address. Never logs the token or the link."""
    try:
        token = create_verification_token(email, user_id)
        await asyncio.to_thread(send_verification_email, email, token)
        return True
    except Exception as exc:
        # As for the reset email: class name and provider status only.
        status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
        logger.warning(
            "Failed to send verification email for user %s: %s (provider status %s)",
            user_id,
            type(exc).__name__,
            status if status is not None else "unknown",
        )
        return False


def _schedule_verification_email(user_id: uuid.UUID, email: str, key: str) -> None:
    """Send the link again without awaiting it. A failure ends the cooldown of ``key``."""
    started = _verification_email_sent_at[key] = time.monotonic()

    async def _run() -> None:
        if not await _send_verification(user_id, email) and _verification_email_sent_at.get(key) == started:
            del _verification_email_sent_at[key]

    task = asyncio.create_task(_run())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def _email_taken(user: User | None) -> HTTPException:
    """``awaiting_confirmation``: nobody has opened the link yet, so a new one lets the owner of the address in."""
    refusal = _err("EMAIL_ALREADY_EXISTS", "An account with this email already exists.")
    if user is not None and not user.verified:
        refusal["error"]["detail"] = {"awaiting_confirmation": True}
    return HTTPException(status_code=400, detail=refusal)


async def _lock_sign_up(email: str, db: AsyncSession) -> None:
    """One sign-up at a time for an address, whatever its capitals, until the transaction ends."""
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"sign_up:{email.strip().lower()}"},
        )


async def register_user(email: str, password: str, db: AsyncSession) -> JSONResponse:
    if is_throwaway(email):
        raise HTTPException(status_code=400, detail=_err("THROWAWAY_EMAIL", "Please use a permanent email address."))
    await _lock_sign_up(email, db)
    existing = (await db.execute(_user_by_email(email))).scalar_one_or_none()
    if existing:
        raise _email_taken(existing)

    hashed = _hash_password(password)
    new_user = User(email=email, hashed_password=hashed, verified=False)
    db.add(new_user)
    try:
        await db.flush()
    except IntegrityError:
        # Another way in, such as Google, made the account in the meantime.
        await db.rollback()
        existing = (await db.execute(_user_by_email(email))).scalar_one_or_none()
        raise _email_taken(existing) from None

    await _new_subscription(new_user.id, db)
    await db.commit()

    await _send_verification(new_user.id, new_user.email)

    response = JSONResponse({"message": "Check your email to verify your account."})
    # This browser knows the password, so it may confirm with one click.
    set_signup_cookie(response, create_signup_cookie(new_user.id, hashed))
    return response


def _invalid_verification_link() -> HTTPException:
    return HTTPException(status_code=400, detail=_err("TOKEN_INVALID", "Invalid verification link."))


async def verify_email(
    token: str,
    db: AsyncSession,
    *,
    password: str | None = None,
    new_password: str | None = None,
    signup_cookie: str | None = None,
) -> JSONResponse:
    """Verify an address, and make sure the password that works afterwards is its owner's.

    The link proves that the person reads the inbox, not that they chose the
    password: anybody can sign up with somebody else's address. So it takes one
    of three more things: a new password, the password itself, or the cookie of
    the browser that signed up. A verified account is never changed nor signed in.
    """
    try:
        email, user_id = decode_verification_token(token)
    except ExpiredSignatureError:
        raise HTTPException(
            status_code=400,
            detail=_err("TOKEN_EXPIRED", "Verification link expired. Request a new one."),
        )
    except JWTError:
        raise _invalid_verification_link()

    # Before the row is locked, and in a thread: bcrypt is slow on purpose.
    new_hash = await asyncio.to_thread(_hash_password, new_password) if new_password is not None else None

    # Links sent before the id was added name the address only.
    stmt = select(User).where(User.id == user_id) if user_id else _user_by_email(email)
    # Row lock: a second click waits for the first to commit, then sees a verified account.
    result = await db.execute(stmt.with_for_update().execution_options(populate_existing=True))
    user = result.scalar_one_or_none()
    if user is None or user.email.lower() != email.lower():
        raise _invalid_verification_link()

    signup = decode_signup_cookie(signup_cookie)
    if signup is not None and signup[0] != str(user.id):
        signup = None  # another account's sign-up, which stays as it is

    if user.verified:
        response = JSONResponse({"status": "already_verified"})
        if signup is not None:
            clear_signup_cookie(response)
        return response

    if new_hash is not None:
        user.hashed_password = new_hash
        # As after a password reset: nothing given to an AI app under the old password stays.
        await revoke_user_agent_tokens(db, user.id)
        await end_user_connections(db, user.id)
    elif password is not None:
        if not user.hashed_password or not await asyncio.to_thread(
            _verify_password, password, user.hashed_password
        ):
            raise HTTPException(
                status_code=401,
                detail=_err("INVALID_CREDENTIALS", "This is not the password chosen at sign-up."),
            )
    elif (
        signup is None
        or not user.hashed_password
        or not password_fingerprint_matches(user.hashed_password, signup[1])
    ):
        refusal = _err("PASSWORD_REQUIRED", "Enter the password you chose, or set a new one.")
        # The link names the address already; the page shows whose password it asks for.
        refusal["error"]["detail"] = {"email": user.email}
        raise HTTPException(status_code=403, detail=refusal)

    user.verified = True
    await db.commit()
    await db.refresh(user)
    _schedule_add_contact(user.email, "signup")
    _schedule_welcome_email(user.email)
    response = await _issue_session(user, db)
    if signup is not None:
        clear_signup_cookie(response)
    return response


async def resend_verification(email: str, db: AsyncSession) -> JSONResponse:
    """Always the same body, in the same time: the email goes out in a task that is never awaited."""
    result = await db.execute(_user_by_email(email).where(User.verified.is_(False)))
    user = result.scalar_one_or_none()
    key = email.strip().lower()
    if user is not None and not _cooling_down(_verification_email_sent_at, key):
        _schedule_verification_email(user.id, user.email, key)
    return JSONResponse({"message": "If that address is registered and unverified, a new email is on its way."})


PASSWORD_RESET_REQUEST_MESSAGE = "If an account uses that email, a reset link is on its way."
RESET_LINK_EXPIRED_MESSAGE = "This reset link has expired. Request a new one."
RESET_LINK_INVALID_MESSAGE = "This reset link no longer works. Request a new one."


# One reset (or Google notice) email, and one repeated verification email, per
# address per minute, per process.
EMAIL_COOLDOWN_SECONDS = 60
_reset_email_sent_at: dict[str, float] = {}
_verification_email_sent_at: dict[str, float] = {}


def _cooling_down(sent_at_by_address: dict[str, float], key: str) -> bool:
    """True when an email went to this address in the last cooldown window.

    Prunes expired entries on every call so the dict stays small.
    """
    now = time.monotonic()
    for k, sent_at in list(sent_at_by_address.items()):
        if now - sent_at >= EMAIL_COOLDOWN_SECONDS:
            del sent_at_by_address[k]
    return key in sent_at_by_address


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
    cooling_down = _cooling_down(_reset_email_sent_at, key)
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
        # Same side effects as verify_email: the reset proved inbox ownership.
        _schedule_add_contact(user.email, "signup")
        _schedule_welcome_email(user.email)
    return await _issue_session(user, db)


async def login_user(email: str, password: str, db: AsyncSession) -> JSONResponse:
    result = await db.execute(_user_by_email(email, password_first=True))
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
