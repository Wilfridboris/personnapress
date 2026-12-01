"""This month's clipping usage and limits for the signed-in user (Story 31.11).

``GET /clipping/usage``: plan, reset date, transcription minutes used, held by
running transcriptions and left, suggestion runs used and left, the longest
recording the plan takes, and a per-Client breakdown (only the user's own
Clients are named; usage of deleted Clients is one unnamed entry). Read only.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.services.clipping.usage_limits import NEAR_LIMIT_SHARE, clipping_usage_summary

router = APIRouter(prefix="/clipping", tags=["clipping"])


def _user_id(current_user: dict) -> uuid.UUID:
    try:
        return uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}},
        )


class TranscriptionUsageOut(BaseModel):
    limit_seconds: Optional[int] = None
    used_seconds: float
    reserved_seconds: float
    remaining_seconds: Optional[float] = None


class SuggestionUsageOut(BaseModel):
    limit_runs: Optional[int] = None
    used_runs: int
    remaining_runs: Optional[int] = None


class ClientUsageOut(BaseModel):
    client_id: Optional[str] = None
    client_name: Optional[str] = None
    transcribed_seconds: float
    recordings: int
    suggestion_runs: int


class ClippingUsageResponse(BaseModel):
    plan: str
    plan_label: str
    month: str
    resets_on: str
    max_recording_seconds: int
    near_limit_share: float
    transcription: TranscriptionUsageOut
    suggestions: SuggestionUsageOut
    clients: list[ClientUsageOut]
    upgrade_url: str


@router.get("/usage", response_model=ClippingUsageResponse)
async def get_clipping_usage(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClippingUsageResponse:
    summary = await clipping_usage_summary(db, _user_id(current_user))
    return ClippingUsageResponse(near_limit_share=NEAR_LIMIT_SHARE, **summary)
