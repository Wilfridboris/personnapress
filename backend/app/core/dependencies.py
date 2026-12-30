import uuid

from fastapi import HTTPException, Request, Response
from jose import JWTError, jwt

from app.core.config import settings
from app.core.open_accounts import account_is_open


def _invalid(headers: dict[str, str] | None = None) -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={"error": {"code": "INVALID_TOKEN", "message": "Session expired. Please log in again.", "detail": {}}},
        headers=headers,
    )


def _forget_cookie() -> dict[str, str]:
    """The website reads the cookie too and would keep taking the person for signed in."""
    response = Response()
    response.delete_cookie(
        key="session", path="/", httponly=True, secure=True, samesite="lax", domain=settings.COOKIE_DOMAIN
    )
    return {"set-cookie": response.headers["set-cookie"]}


def _read_session(request: Request) -> dict:
    token = request.cookies.get("session")
    if not token:
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "UNAUTHENTICATED", "message": "Authentication required.", "detail": {}}},
        )
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        # Links in emails carry tokens signed with the same key: they name no ``user_id``.
        if not isinstance(payload.get("user_id"), str):
            raise JWTError("Not a session")
        return payload
    except JWTError:
        raise _invalid()


async def get_current_user(request: Request) -> dict:
    session = _read_session(request)
    try:
        user_id = uuid.UUID(session["user_id"])
    except ValueError:
        raise _invalid() from None
    if not await account_is_open(user_id):
        raise _invalid(_forget_cookie())
    return session
