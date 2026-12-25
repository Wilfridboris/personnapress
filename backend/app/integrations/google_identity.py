"""Who somebody is, according to Google: checks the ID token of a Google sign-in.

The sign-in route is public. The signature is the only thing that tells a real
sign-in from somebody typing another person's email address, so nothing in the
request is believed before it has been checked here.
"""

import asyncio
import http.client
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import jwt
from jwt import PyJWKClient
from pydantic import EmailStr, TypeAdapter, ValidationError

from app.core.config import settings

logger = logging.getLogger(__name__)

_KEYS_URL = "https://www.googleapis.com/oauth2/v3/certs"
_ISSUERS = ["https://accounts.google.com", "accounts.google.com"]
_CLOCK_LEEWAY_SECONDS = 60

# Google's public keys, kept for an hour, so a key that Google withdraws stops working here too.
# PyJWKClient fetches them again for a key id it does not know, and anybody can invent key ids:
# the threads of its own keep slow fetches away from the pool that other work shares.
_keys = PyJWKClient(_KEYS_URL, lifespan=3600, timeout=10)
_threads = ThreadPoolExecutor(max_workers=2, thread_name_prefix="google-identity")
_email = TypeAdapter(EmailStr)


class GoogleIdentityInvalid(Exception):
    """The token does not prove a Google sign-in to this app."""


class GoogleIdentityUnavailable(Exception):
    """The token could not be checked: Google's keys are out of reach, or the client id is not set."""


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    email_verified: bool


def _check(id_token: str) -> GoogleIdentity:
    if not settings.GOOGLE_CLIENT_ID:
        logger.error("GOOGLE_CLIENT_ID is not set: Google sign-in is off")
        raise GoogleIdentityUnavailable
    try:
        key = _keys.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            key.key,
            algorithms=["RS256"],
            audience=settings.GOOGLE_CLIENT_ID,
            issuer=_ISSUERS,
            leeway=_CLOCK_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub", "email"]},
        )
    except (jwt.PyJWKClientConnectionError, OSError, http.client.HTTPException) as exc:
        logger.warning("Google's sign-in keys could not be fetched: %s", type(exc).__name__)
        raise GoogleIdentityUnavailable from None
    except (jwt.PyJWTError, ValueError) as exc:
        # The class only: the message can hold parts of the token.
        logger.warning("Google sign-in refused: %s", type(exc).__name__)
        raise GoogleIdentityInvalid from None

    sub = claims["sub"]
    if not isinstance(sub, str) or not sub.strip():
        raise GoogleIdentityInvalid
    try:
        email = _email.validate_python(claims["email"])
    except ValidationError:
        raise GoogleIdentityInvalid from None
    # Google documents a boolean and has also sent the word.
    verified = claims.get("email_verified")
    return GoogleIdentity(sub, email, verified is True or verified == "true")


async def verify_google_id_token(id_token: str) -> GoogleIdentity:
    return await asyncio.get_running_loop().run_in_executor(_threads, _check, id_token)
