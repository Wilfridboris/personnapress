"""Request and response models for clips and clip suggestions (Epic 31, Story 31.4)."""
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.services.clipping.clip_time import effective_duration_seconds as _effective_duration
from app.services.clipping.clip_time import trim_duration_seconds
from app.services.clipping_limits import (
    PAUSE_THRESHOLD_DEFAULT_SECONDS,
    PAUSE_THRESHOLD_MAX_SECONDS,
    PAUSE_THRESHOLD_MIN_SECONDS,
)

ClipStatusValue = Literal["suggested", "accepted", "discarded"]
ClipOriginValue = Literal["suggested", "manual"]


class ClipResponse(BaseModel):
    """One clip. Times are source seconds, snapped to word boundaries."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recording_id: uuid.UUID
    status: str
    origin: str
    start_seconds: float
    end_seconds: float
    title: str
    hook: Optional[str] = None
    score: Optional[int] = None
    reason: Optional[str] = None
    #: ``[[start, end], ...]`` source seconds kept inside the range (31.6), or None for continuous.
    keep_segments: Optional[list[Any]] = None
    pause_threshold: Optional[float] = None
    crop: Optional[dict] = None
    captions: Optional[dict] = None
    export_state: Optional[str] = None
    export_stale: bool = False
    export: Optional[dict] = None
    video_media_item_id: Optional[uuid.UUID] = None
    campaign_id: Optional[uuid.UUID] = None
    created_at: datetime
    updated_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duration_seconds(self) -> float:
        """Length of the trim range."""
        return round(max(0.0, self.end_seconds - self.start_seconds), 6)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def effective_duration_seconds(self) -> float:
        """Length after pause cuts (31.6); the trim length when cleanup is off."""
        return _effective_duration(self.start_seconds, self.end_seconds, self.keep_segments)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def removed_seconds(self) -> float:
        """Pause time removed by cleanup (31.6); 0 when cleanup is off."""
        trim = trim_duration_seconds(self.start_seconds, self.end_seconds)
        return round(max(0.0, trim - self.effective_duration_seconds), 6)


class PauseCleanupRequest(BaseModel):
    """Turn pause cleanup on, or change its threshold (Story 31.6)."""

    #: Silences longer than this many seconds are removed.
    threshold_seconds: float = Field(
        default=PAUSE_THRESHOLD_DEFAULT_SECONDS,
        ge=PAUSE_THRESHOLD_MIN_SECONDS,
        le=PAUSE_THRESHOLD_MAX_SECONDS,
        allow_inf_nan=False,
    )


class ClipListResponse(BaseModel):
    recording_id: uuid.UUID
    clips: list[ClipResponse]


class SuggestionStatusResponse(BaseModel):
    recording_id: uuid.UUID
    #: True once the recording has a transcript (suggestions can start).
    transcript_available: bool
    #: True when a run can start: a transcript exists and the LLM provider is configured.
    suggestions_available: bool = False
    job_id: Optional[uuid.UUID] = None
    #: ``pending``, ``in_progress``, ``complete``, ``failed``, or None before any run.
    job_status: Optional[str] = None
    windows_done: int = 0
    windows_total: int = 0
    #: Clips still waiting for review (``suggested``) on this recording.
    suggested_count: int = 0
    failure_code: Optional[str] = None
    #: Plain-language reason, safe to show.
    failure_message: Optional[str] = None
    #: Runs started this month and the monthly limit (None is unlimited).
    runs_used: int = 0
    runs_limit: Optional[int] = None
