import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from jose import JWTError, jwt
from slowapi.util import get_remote_address
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.rate_limit import limiter
from app.core.security import set_session_cookie
from app.db.connection import get_session
from app.db.repositories.models import User
from app.schemas.account import (
    AccountMeResponse,
    ChangePasswordRequest,
    ChangePasswordResponse,
    DeleteAccountRequest,
    DeleteAccountResponse,
)
from app.services.account_export import export_account, export_filename, render_export
from app.services.account_service import change_password, delete_account
from app.services.auth_service import clear_session_cookie

router = APIRouter(prefix="/account", tags=["account"])

_INVALID_SESSION = {"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}}
_NOT_FOUND = {"error": {"code": "USER_NOT_FOUND", "message": "User not found.", "detail": {}}}

DELETED_REDIRECT_URL = "/login?deleted=1"


def session_rate_limit_key(request: Request) -> str:
    """Rate-limit key: the signed-in user id, or the client IP when there is no valid session.

    Keyed by user so a stolen session cannot spread password guesses over many IPs.
    """
    token = request.cookies.get("session")
    if token:
        try:
            payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
            user_id = payload.get("user_id")
            if user_id:
                return f"user:{user_id}"
        except JWTError:
            pass
    return get_remote_address(request)


def _user_id(current_user: dict) -> uuid.UUID:
    try:
        return uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)


@router.get("/me", response_model=AccountMeResponse)
async def get_account_me(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> AccountMeResponse:
    user_id = _user_id(current_user)
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return AccountMeResponse(email=user.email, has_password=bool(user.hashed_password))


@router.post("/password", response_model=ChangePasswordResponse)
@limiter.limit("5/minute", key_func=session_rate_limit_key)
async def change_password_endpoint(
    request: Request,
    body: ChangePasswordRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> JSONResponse:
    """Change the signed-in user's password and re-issue this browser's session cookie."""
    user_id = _user_id(current_user)
    token = await change_password(user_id, body.current_password, body.new_password, db)
    response = JSONResponse(ChangePasswordResponse(message="Password changed.").model_dump())
    set_session_cookie(response, token)
    return response


@router.post("/delete", response_model=DeleteAccountResponse)
@limiter.limit("5/minute", key_func=session_rate_limit_key)
async def delete_account_endpoint(
    request: Request,
    body: DeleteAccountRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> JSONResponse:
    user_id = _user_id(current_user)
    await delete_account(user_id, body.email, body.password, db)
    payload = DeleteAccountResponse(redirect_url=DELETED_REDIRECT_URL)
    # Same cookie deletion as logout.
    return clear_session_cookie(JSONResponse(payload.model_dump()))


@router.get("/export")
@limiter.limit("5/hour", key_func=session_rate_limit_key)
async def export_account_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Download everything the signed-in user owns as one JSON file."""
    user_id = _user_id(current_user)
    data = await export_account(db, user_id)
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    body = render_export(data, user_id)
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{export_filename()}"',
            "Cache-Control": "no-store",
        },
    )
