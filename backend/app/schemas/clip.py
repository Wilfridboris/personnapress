"""Request and response models for clips and clip suggestions (Epic 31, Stories 31.4 to 31.6)."""
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from app.services.clipping.clip_time import effective_duration_seconds as _effective_duration
from app.services.clipping.clip_time import trim_duration_seconds
from app.services.clipping_limits import (
    PAUSE_THRESHOLD_DEFAULT_SECONDS,
    PAUSE_THRESHOLD_MAX_SECONDS,
    PAUSE_THRESHOLD_MIN_SECONDS,
)

#: Upper bound for any source time in a request (a day; recordings are at most 4 hours).
_MAX_SOURCE_SECONDS = 86_400.0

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


class ClipRangeRequest(BaseModel):
    """New trim range in source seconds (Story 31.5); the server snaps it to whole words."""

    model_config = ConfigDict(extra="forbid")

    start_seconds: float = Field(ge=0, le=_MAX_SOURCE_SECONDS, allow_inf_nan=False)
    end_seconds: float = Field(gt=0, le=_MAX_SOURCE_SECONDS, allow_inf_nan=False)


class ClipTextRequest(BaseModel):
    """Title and/or hook edit (Story 31.5). An omitted field is unchanged; an empty hook clears it."""

    model_config = ConfigDict(extra="forbid")

    # Generous bounds against runaway input; the stored text is sanitised and capped (80 and 160).
    title: Optional[str] = Field(default=None, max_length=2000)
    hook: Optional[str] = Field(default=None, max_length=2000)


class ManualClipRequest(BaseModel):
    """A clip made from the transcript (Story 31.5): a word index range or a time range."""

    model_config = ConfigDict(extra="forbid")

    #: Inclusive word indexes in the whole transcript (``TranscriptWord.i``).
    first_word: Optional[int] = Field(default=None, ge=0)
    last_word: Optional[int] = Field(default=None, ge=0)
    start_seconds: Optional[float] = Field(default=None, ge=0, le=_MAX_SOURCE_SECONDS, allow_inf_nan=False)
    end_seconds: Optional[float] = Field(default=None, gt=0, le=_MAX_SOURCE_SECONDS, allow_inf_nan=False)
    title: Optional[str] = Field(default=None, max_length=2000)
    hook: Optional[str] = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _one_range(self) -> "ManualClipRequest":
        by_words = self.first_word is not None or self.last_word is not None
        by_time = self.start_seconds is not None or self.end_seconds is not None
        if by_words == by_time:
            raise ValueError("Give either first_word and last_word, or start_seconds and end_seconds.")
        if by_words and (self.first_word is None or self.last_word is None):
            raise ValueError("Give both first_word and last_word.")
        if by_time and (self.start_seconds is None or self.end_seconds is None):
            raise ValueError("Give both start_seconds and end_seconds.")
        return self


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
