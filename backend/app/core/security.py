import base64
import hashlib
import hmac
import os
import uuid
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from jose import jwt, JWTError
from jose.exceptions import ExpiredSignatureError

from app.core.config import settings

ALGORITHM = "HS256"
SESSION_EXPIRY_DAYS = 7
AGENT_SESSION_EXPIRY_SECONDS = 60
VERIFICATION_EXPIRY_HOURS = 24
PASSWORD_RESET_EXPIRY_MINUTES = 60
PASSWORD_RESET_TOKEN_TYPE = "password_reset"
#: Tells the browser that signed up apart from every other one that opens the link in the email.
SIGNUP_COOKIE_TYPE = "signup_browser"


def create_session_token(
    user_id: uuid.UUID,
    email: str,
    plan_tier: str,
    verified: bool,
    onboarding_completed: bool = False,
    onboarding_step: int | None = None,
    *,
    credential: str | None,
) -> str:
    """A session JWT.

    ``credential``: ``session_credential`` of the account as it is now when the
    person has just signed in. A route that only refreshes a session passes on
    the claim of the session it was called with, so an old one never becomes
    new. None (a session from before the claim existed) leaves it out.
    """
    payload: dict = {
        "user_id": str(user_id),
        "email": email,
        "plan_tier": plan_tier,
        "verified": verified,
        "onboarding_completed": onboarding_completed,
        "exp": datetime.now(timezone.utc) + timedelta(days=SESSION_EXPIRY_DAYS),
    }
    if onboarding_step is not None:
        payload["onboarding_step"] = onboarding_step
    if credential is not None:
        payload[CREDENTIAL_CLAIM] = credential
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


CREDENTIAL_CLAIM = "cred"
_CREDENTIAL_KEY_PURPOSE = b"session-credential-fingerprint-v1"


def session_credential(hashed_password: str | None) -> str:
    """Short HMAC of the password a session was made under (Story 35-2).

    It lives in the session JWT and tells a session from before a password
    change apart from a current one. It has its own subkey, so it is never the
    fingerprint a reset link carries. An account without a password (Google
    only) gets a fixed value, which no stored hash equals.
    """
    key = hmac.new(settings.JWT_SECRET.encode(), _CREDENTIAL_KEY_PURPOSE, hashlib.sha256).digest()
    return hmac.new(key, (hashed_password or "no-password").encode(), hashlib.sha256).hexdigest()[:16]


def session_credential_matches(session: dict, hashed_password: str | None) -> bool:
    """True when the decoded session was made under the account's current password."""
    claim = session.get(CREDENTIAL_CLAIM)
    return isinstance(claim, str) and hmac.compare_digest(claim.encode(), session_credential(hashed_password).encode())


def create_agent_session_token(user_id: uuid.UUID) -> str:
    """A session for one in-process call an AI agent's tool makes (Story 35-2).

    It lives about a minute and carries only ``user_id``, the one claim the
    routes read. It never leaves this process.
    """
    payload = {
        "user_id": str(user_id),
        "exp": datetime.now(timezone.utc) + timedelta(seconds=AGENT_SESSION_EXPIRY_SECONDS),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def decode_session_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    except ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Session expired.")
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid session token.")


def create_verification_token(email: str, user_id: uuid.UUID) -> str:
    """The token of the link in the verification email.

    The id is under ``uid``, never ``user_id``: that is the claim a session is
    read by, and this token must not pass for one.
    """
    payload = {
        "sub": email,
        "uid": str(user_id),
        "type": "email_verification",
        "exp": datetime.now(timezone.utc) + timedelta(hours=VERIFICATION_EXPIRY_HOURS),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def decode_verification_token(token: str) -> tuple[str, uuid.UUID | None]:
    """Return (email, user id). The id is None in a link sent before it was added.

    Raises ExpiredSignatureError when expired, JWTError for any other problem.
    """
    payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    if payload.get("type") != "email_verification":
        raise JWTError("Invalid token type")
    sub: str | None = payload.get("sub")
    if not sub:
        raise JWTError("Missing subject")
    if "uid" not in payload:
        return sub, None
    try:
        return sub, uuid.UUID(payload["uid"])
    except (ValueError, TypeError, AttributeError):
        raise JWTError("Invalid user id")


_FINGERPRINT_KEY_PURPOSE = b"password-reset-fingerprint-v1"


def _fingerprint_key() -> bytes:
    """Purpose-bound subkey so the fingerprint never uses JWT_SECRET directly."""
    return hmac.new(settings.JWT_SECRET.encode(), _FINGERPRINT_KEY_PURPOSE, hashlib.sha256).digest()


def password_fingerprint(hashed_password: str) -> str:
    """Short HMAC of the stored password hash.

    Embedded in reset tokens so a token dies as soon as the password changes:
    single use without any token storage.
    """
    digest = hmac.new(_fingerprint_key(), hashed_password.encode(), hashlib.sha256).hexdigest()
    return digest[:16]


def create_password_reset_token(user_id: uuid.UUID, hashed_password: str) -> str:
    payload = {
        "sub": str(user_id),
        "type": PASSWORD_RESET_TOKEN_TYPE,
        "pwf": password_fingerprint(hashed_password),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=PASSWORD_RESET_EXPIRY_MINUTES),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def decode_password_reset_token(token: str) -> tuple[str, str]:
    """Return (user_id, password fingerprint).

    Raises ExpiredSignatureError when expired, JWTError for any other problem
    (bad signature, wrong type, missing claims).
    """
    payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    if payload.get("type") != PASSWORD_RESET_TOKEN_TYPE:
        raise JWTError("Invalid token type")
    sub = payload.get("sub")
    pwf = payload.get("pwf")
    if not isinstance(sub, str) or not sub or not isinstance(pwf, str) or not pwf:
        raise JWTError("Missing claims")
    return sub, pwf


def password_fingerprint_matches(hashed_password: str, pwf: str) -> bool:
    return hmac.compare_digest(password_fingerprint(hashed_password), pwf)


def create_signup_cookie(user_id: uuid.UUID, hashed_password: str) -> str:
    """What the browser that signed up keeps: which account, and under which password."""
    payload = {
        "sub": str(user_id),
        "type": SIGNUP_COOKIE_TYPE,
        "pwf": password_fingerprint(hashed_password),
        "exp": datetime.now(timezone.utc) + timedelta(hours=VERIFICATION_EXPIRY_HOURS),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def decode_signup_cookie(value: str | None) -> tuple[str, str] | None:
    """Return (user id, password fingerprint), or None for no cookie and for any that is not valid."""
    if not value:
        return None
    try:
        payload = jwt.decode(value, settings.JWT_SECRET, algorithms=[ALGORITHM])
    except JWTError:
        return None
    sub, pwf = payload.get("sub"), payload.get("pwf")
    if payload.get("type") != SIGNUP_COOKIE_TYPE or not isinstance(sub, str) or not isinstance(pwf, str):
        return None
    return sub, pwf


def _signup_cookie_is_secure() -> bool:
    return settings.APP_URL.startswith("https://")


def signup_cookie_name() -> str:
    """``__Host-`` makes the browser refuse this cookie from any other host, a sibling subdomain included.

    It needs https, so on http the name is plain.
    """
    return "__Host-signup_browser" if _signup_cookie_is_secure() else "signup_browser"


def _signup_cookie_options() -> dict:
    # No domain: only the API's own host reads it.
    return {
        "key": signup_cookie_name(),
        "path": "/",
        "httponly": True,
        "secure": _signup_cookie_is_secure(),
        "samesite": "lax",
    }


def set_signup_cookie(response: JSONResponse, value: str) -> None:
    response.set_cookie(value=value, max_age=60 * 60 * VERIFICATION_EXPIRY_HOURS, **_signup_cookie_options())


def clear_signup_cookie(response: JSONResponse) -> None:
    response.delete_cookie(**_signup_cookie_options())


def set_session_cookie(response: JSONResponse, token: str) -> None:
    response.set_cookie(
        key="session",
        value=token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=60 * 60 * 24 * SESSION_EXPIRY_DAYS,
        path="/",
        domain=settings.COOKIE_DOMAIN,
    )


def _get_key() -> bytes:
    key = settings.CREDENTIAL_ENCRYPTION_KEY.encode()
    return key[:32].ljust(32, b"\x00")


def encrypt_credential(plaintext: str) -> str:
    key = _get_key()
    nonce = os.urandom(12)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode(), None)
    return base64.b64encode(nonce + ciphertext).decode()


def decrypt_credential(encoded: str) -> str:
    key = _get_key()
    data = base64.b64decode(encoded)
    nonce, ciphertext = data[:12], data[12:]
    aesgcm = AESGCM(key)
    return aesgcm.decrypt(nonce, ciphertext, None).decode()
