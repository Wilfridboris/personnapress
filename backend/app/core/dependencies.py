from fastapi import HTTPException, Request
from jose import JWTError, jwt

from app.core.config import settings


async def get_current_user(request: Request) -> dict:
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
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "INVALID_TOKEN", "message": "Session expired. Please log in again.", "detail": {}}},
        )
