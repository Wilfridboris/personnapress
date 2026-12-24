"""Access tokens a user gives to AI agents (Story 35-2).

Cookie session only: a token cannot manage tokens, because no agent tool calls
these routes and a token is not a session.
"""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.core.rate_limit import limiter
from app.core.security import session_credential_matches
from app.db.connection import get_session
from app.db.repositories.agent_tokens import (
    MAX_ACTIVE_TOKENS,
    count_active_agent_tokens,
    create_agent_token,
    get_user_agent_token,
    list_agent_tokens,
    revoke_agent_token,
)
from app.db.repositories.models import User, utcnow
from app.routers.account import _NOT_FOUND, _user_id, session_rate_limit_key
from app.schemas.agent_token import (
    AgentTokenCreate,
    AgentTokenCreateResponse,
    AgentTokenListResponse,
    AgentTokenResponse,
)

router = APIRouter(prefix="/account/agent-tokens", tags=["account"])


def _err(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "detail": {}}}


@router.get("", response_model=AgentTokenListResponse)
async def list_tokens(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> AgentTokenListResponse:
    """Every access token of the account, newest first, expired and revoked ones included."""
    tokens = await list_agent_tokens(db, _user_id(current_user))
    return AgentTokenListResponse(items=[AgentTokenResponse.model_validate(t) for t in tokens])


@router.post("", response_model=AgentTokenCreateResponse, status_code=201)
@limiter.limit("10/minute", key_func=session_rate_limit_key)
async def create_token(
    request: Request,
    response: Response,
    body: AgentTokenCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> AgentTokenCreateResponse:
    """Create an access token. The raw token is in this response and nowhere else."""
    user_id = _user_id(current_user)
    # Row lock: two requests at once cannot both take the last free place, and a
    # password reset running now is seen before or after, never in between.
    user = (
        await db.execute(select(User).where(User.id == user_id).with_for_update())
    ).scalar_one_or_none()
    # A deleted account keeps an anonymized row with no way to sign in.
    if user is None or not (user.hashed_password or user.google_sub):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    # A browser session outlives a password reset by up to seven days. A token
    # made from it would bring back the access the reset took away.
    if not session_credential_matches(current_user, user.hashed_password):
        raise HTTPException(status_code=403, detail=_err("SIGN_IN_AGAIN", "Sign in again to create a token."))
    if not user.verified:
        raise HTTPException(
            status_code=403,
            detail=_err("EMAIL_NOT_VERIFIED", "Verify your email before you create a token."),
        )
    if await count_active_agent_tokens(db, user_id) >= MAX_ACTIVE_TOKENS:
        raise HTTPException(
            status_code=409,
            detail=_err(
                "TOKEN_LIMIT_REACHED",
                f"You already have {MAX_ACTIVE_TOKENS} active tokens. Revoke one, then create a new one.",
            ),
        )
    expires_at = utcnow() + timedelta(days=body.expires_in_days) if body.expires_in_days else None
    record, token = await create_agent_token(db, user_id, body.name, body.scope, expires_at)
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    return AgentTokenCreateResponse(
        **AgentTokenResponse.model_validate(record).model_dump(), token=token
    )


@router.delete("/{token_id}", status_code=204)
async def revoke_token(
    token_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Revoke a token at once. Revoking it again changes nothing."""
    record = await get_user_agent_token(db, _user_id(current_user), token_id)
    if record is None:
        raise HTTPException(status_code=404, detail=_err("TOKEN_NOT_FOUND", "Access token not found."))
    await revoke_agent_token(db, record)
    await db.commit()
    return Response(status_code=204)
