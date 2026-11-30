"""Request and response models for clips and clip suggestions (Epic 31, Story 31.4)."""
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, computed_field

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
        """Length of the trim range (31.6 adds the effective length after pause cuts)."""
        return round(max(0.0, self.end_seconds - self.start_seconds), 6)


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
