"""Request and response models for clips and clip suggestions (Epic 31, Stories 31.4 to 31.6)."""
import math
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from app.services.clipping.clip_time import effective_duration_seconds as _effective_duration
from app.services.clipping.clip_time import trim_duration_seconds
from app.services.clipping_limits import (
    PAUSE_THRESHOLD_DEFAULT_SECONDS,
    PAUSE_THRESHOLD_MAX_SECONDS,
    PAUSE_THRESHOLD_MIN_SECONDS,
)

#: Upper bound for any source time in a request (a day; recordings are at most 4 hours).
_MAX_SOURCE_SECONDS = 86_400.0

#: Keys of ``clips.export`` never sent to the browser (mirrors ``clip_export.INTERNAL_EXPORT_KEYS``).
_INTERNAL_EXPORT_KEYS = frozenset({"storage_bucket", "storage_path", "pending_delete_path", "declared_bytes"})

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

    @field_validator("export", mode="before")
    @classmethod
    def _public_export(cls, value):
        """Storage paths and bookkeeping stay on the server (31.9)."""
        if not isinstance(value, dict):
            return value
        return {k: v for k, v in value.items() if k not in _INTERNAL_EXPORT_KEYS}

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


class ClipRestoreRequest(BaseModel):
    """Optional body of restore (batch 14): the status a discarded clip returns to.

    ``accepted`` (default) is Restore, which keeps the clip. ``suggested`` is the
    Undo of a discard made from "To review"; it applies to an untouched
    suggestion only (``clip_review.is_untouched_suggestion``), any other clip
    comes back accepted.
    """

    model_config = ConfigDict(extra="forbid")

    to: Literal["suggested", "accepted"] = "accepted"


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


# ── Reframe (Story 31.7) ─────────────────────────────────────────────────────

#: Target width over height per aspect (``frontend/lib/clipping/reframe/cropPath.ts``).
CROP_ASPECT_RATIOS = {"9:16": 9 / 16, "1:1": 1.0, "16:9": 16 / 9}
#: Aspects within this relative difference count as equal (no crop).
CROP_ASPECT_TOLERANCE = 0.01


def round_half_up_6(value: float) -> float:
    """Six decimals, half up: ``floor(v * 1e6 + 0.5) / 1e6`` (same as the frontend; not ``round()``)."""
    return math.floor(value * 1_000_000 + 0.5) / 1_000_000


def crop_fit(width: int, height: int, aspect: str) -> str:
    """``fitFor`` mirror: "none" at the aspect (1 percent), "crop" when the target is narrower, else "pad"."""
    source = width / height
    target = CROP_ASPECT_RATIOS[aspect]
    if abs(source - target) / target <= CROP_ASPECT_TOLERANCE:
        return "none"
    return "crop" if target < source else "pad"


#: Most keyframes a stored crop path may hold (the frontend caps at the same value).
CROP_PATH_MAX_KEYFRAMES = 2000
#: Largest displayed source side accepted, pixels (8K is 7680).
CROP_MAX_SOURCE_SIDE = 16_384


class CropSource(BaseModel):
    """Displayed source size (rotation applied), pixels."""

    model_config = ConfigDict(extra="forbid")

    width: int = Field(ge=2, le=CROP_MAX_SOURCE_SIDE)
    height: int = Field(ge=2, le=CROP_MAX_SOURCE_SIDE)


class CropAnalysis(BaseModel):
    """How the auto path was made (informational)."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["faces", "no_faces", "detector_unavailable", "not_needed"]
    detector: Optional[str] = Field(default=None, max_length=80)


class ClipCropRequest(BaseModel):
    """The clip's crop, version 1 (Story 31.7). See ``frontend/lib/clipping/reframe/cropPath.ts``.

    ``path`` keyframes are ``[t, x]``: ``t`` SOURCE seconds (strictly ascending),
    ``x`` the crop window centre as a fraction of the displayed source width.
    Manual mode needs ``manual_x``; it wins at export.
    """

    model_config = ConfigDict(extra="forbid")

    v: Literal[1] = 1
    aspect: Literal["9:16", "1:1", "16:9"]
    fit: Literal["crop", "pad", "none"]
    mode: Literal["auto", "manual"]
    source: CropSource
    path: list[tuple[float, float]] = Field(default_factory=list, max_length=CROP_PATH_MAX_KEYFRAMES)
    manual_x: Optional[float] = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    analysis: Optional[CropAnalysis] = None

    @model_validator(mode="after")
    def _check(self) -> "ClipCropRequest":
        previous = -1.0
        for t, x in self.path:
            if not (math.isfinite(t) and math.isfinite(x)):
                raise ValueError("Crop path values must be finite.")
            if not (0.0 <= t <= _MAX_SOURCE_SECONDS) or not (0.0 <= x <= 1.0):
                raise ValueError("Crop path value out of range.")
            # Checked on the stored (rounded) value, so stored times stay strictly ascending.
            if round_half_up_6(t) <= previous:
                raise ValueError("Crop path times must be strictly ascending.")
            previous = round_half_up_6(t)
        if self.fit != crop_fit(self.source.width, self.source.height, self.aspect):
            raise ValueError("The fit does not match the source size and aspect.")
        if self.mode == "manual" and self.manual_x is None:
            raise ValueError("Manual mode needs a position.")
        if self.fit != "crop" and (self.path or self.mode == "manual" or self.manual_x is not None):
            raise ValueError("Only a crop fit has a path or a manual position.")
        return self

    def stored(self) -> dict:
        """The JSON stored in ``clips.crop`` (times to microseconds, positions to six decimals)."""
        return {
            "v": 1,
            "aspect": self.aspect,
            "fit": self.fit,
            "mode": self.mode,
            "source": {"width": self.source.width, "height": self.source.height},
            "path": [[round_half_up_6(t), round_half_up_6(x)] for t, x in self.path],
            "manual_x": None if self.manual_x is None else round_half_up_6(self.manual_x),
            "analysis": None if self.analysis is None else self.analysis.model_dump(),
        }


# ── Captions (Story 31.8) ────────────────────────────────────────────────────

#: Built-in caption style ids (``frontend/lib/clipping/captions/styles.ts``; same order).
CAPTION_STYLE_IDS = ("clean", "bold_outline", "boxed", "karaoke", "pop_pill", "high_contrast")
CaptionStyleId = Literal["clean", "bold_outline", "boxed", "karaoke", "pop_pill", "high_contrast"]
#: Most corrected words stored on one clip (a 90 s clip has about 300 words).
CAPTION_MAX_CORRECTIONS = 1000
#: Longest replacement text for one word, characters after cleaning.
CAPTION_MAX_CORRECTION_CHARS = 40
_CAPTION_MAX_WORD_INDEX = 10_000_000


def clean_caption_text(text: str) -> str:
    """Drop control and bidi-override characters, collapse whitespace, trim.

    Kept: letters, digits, punctuation, symbols and emoji (with zero-width
    joiners and variation selectors), so a correction is shown as typed.
    """
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in "\t\n\r\v\f":
            out.append(" ")
            continue
        if code < 0x20 or 0x7F <= code <= 0x9F:
            continue  # C0 and C1 controls
        if 0xD800 <= code <= 0xDFFF:
            continue  # lone surrogate halves (not storable as JSONB text)
        if 0x202A <= code <= 0x202E or 0x2066 <= code <= 0x2069 or code in (0x200E, 0x200F, 0x061C):
            continue  # bidi embedding, override, isolate and marks
        if code in (0xFEFF, 0x2028, 0x2029):
            out.append(" " if code != 0xFEFF else "")
            continue
        out.append(ch)
    return " ".join("".join(out).split())


class ClipCaptionsRequest(BaseModel):
    """The clip's captions, version 1 (Story 31.8). See ``frontend/lib/clipping/captions/model.ts``.

    ``corrections`` maps a transcript word index (``TranscriptWord.i``, as a
    string key in JSON) to its replacement display text; an empty string hides
    the word. Timing never changes and the transcript is never modified. Every
    index must lie inside the clip's trim range (checked by the route).
    """

    model_config = ConfigDict(extra="forbid")

    v: Literal[1] = 1
    enabled: bool
    style: CaptionStyleId
    position: Literal["top", "middle", "bottom"] = "bottom"
    size: Literal["small", "medium", "large"] = "medium"
    uppercase: bool = False
    corrections: dict[int, str] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _bounded(cls, data: Any) -> Any:
        if isinstance(data, dict):
            corrections = data.get("corrections")
            if isinstance(corrections, dict) and len(corrections) > CAPTION_MAX_CORRECTIONS:
                raise ValueError(f"At most {CAPTION_MAX_CORRECTIONS} corrected words.")
            if isinstance(corrections, dict):
                for key, value in corrections.items():
                    if not isinstance(value, str) or len(value) > CAPTION_MAX_CORRECTION_CHARS * 4:
                        raise ValueError("A correction must be short text.")
                    text_key = str(key)
                    if (
                        isinstance(key, bool)
                        or not text_key.isascii()
                        or not text_key.isdigit()
                        or (len(text_key) > 1 and text_key.startswith("0"))
                    ):
                        raise ValueError("Correction keys are word indexes.")
        return data

    @model_validator(mode="after")
    def _check(self) -> "ClipCaptionsRequest":
        cleaned: dict[int, str] = {}
        for index, text in self.corrections.items():
            if not (0 <= index <= _CAPTION_MAX_WORD_INDEX):
                raise ValueError("Word index out of range.")
            value = clean_caption_text(text)
            if len(value) > CAPTION_MAX_CORRECTION_CHARS:
                raise ValueError(f"A correction is at most {CAPTION_MAX_CORRECTION_CHARS} characters.")
            cleaned[index] = value
        self.corrections = cleaned
        return self

    def stored(self) -> dict:
        """The JSON stored in ``clips.captions`` (keys as decimal strings, ascending, no leading zeros)."""
        return {
            "v": 1,
            "enabled": self.enabled,
            "style": self.style,
            "position": self.position,
            "size": self.size,
            "uppercase": self.uppercase,
            "corrections": {str(i): self.corrections[i] for i in sorted(self.corrections)},
        }


# ── Export (Story 31.9) ──────────────────────────────────────────────────────

ExportQualityValue = Literal["1080p", "720p"]
#: Codes the browser may report when an export fails.
ExportFailCode = Literal[
    "encoder_lost", "out_of_memory", "cannot_encode", "aborted", "upload_failed", "check_failed", "unknown"
]


class ClipExportStartRequest(BaseModel):
    """Start an export of a finished file (local target: the browser rendered it already)."""

    model_config = ConfigDict(extra="forbid")

    #: ``cloud`` is Story 31.13.
    target: Literal["local"] = "local"
    quality: ExportQualityValue = "1080p"
    #: Size of the rendered file in bytes; the confirm step checks the stored object against it.
    byte_size: int = Field(gt=0, le=10 * 1024 * 1024 * 1024)
    encoder: Optional[Literal["hardware", "software"]] = None
    duration_seconds: Optional[float] = Field(default=None, ge=0, le=_MAX_SOURCE_SECONDS, allow_inf_nan=False)
    width: Optional[int] = Field(default=None, ge=1, le=8192)
    height: Optional[int] = Field(default=None, ge=1, le=8192)
    frames: Optional[int] = Field(default=None, ge=0, le=10_000_000)
    elapsed_seconds: Optional[float] = Field(default=None, ge=0, le=_MAX_SOURCE_SECONDS, allow_inf_nan=False)
    realtime_factor: Optional[float] = Field(default=None, ge=0, le=1000, allow_inf_nan=False)

    #: The edit the browser rendered (range, keep-segments, crop, captions), so an
    #: edit made while rendering marks the export stale. The clip is used when absent.
    rendered_edit: Optional["ClipRenderedEdit"] = None

    def render_facts(self) -> dict:
        return self.model_dump(
            include={"encoder", "duration_seconds", "width", "height", "frames", "elapsed_seconds", "realtime_factor"}
        )


class ClipRenderedEdit(BaseModel):
    """The output-relevant fields of the clip as the browser rendered them (only fingerprinted)."""

    model_config = ConfigDict(extra="forbid")

    start_seconds: float = Field(ge=0, le=_MAX_SOURCE_SECONDS, allow_inf_nan=False)
    end_seconds: float = Field(ge=0, le=_MAX_SOURCE_SECONDS, allow_inf_nan=False)
    keep_segments: Optional[list[list[float]]] = Field(default=None, max_length=10_000)
    crop: Optional[dict] = None
    captions: Optional[dict] = None


ClipExportStartRequest.model_rebuild()


class ClipExportUpload(BaseModel):
    """A signed resumable (TUS) upload for exactly one server-chosen object."""

    endpoint: str
    bucket: str
    object_name: str
    token: str
    content_type: str
    chunk_size: int
    expires_at: datetime
    api_key: Optional[str] = None


class ClipExportStartResponse(BaseModel):
    export_id: uuid.UUID
    clip: ClipResponse
    upload: ClipExportUpload


class ClipExportRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    export_id: uuid.UUID


class ClipExportFailRequest(ClipExportRef):
    code: ExportFailCode = "unknown"
    #: A plain reason shown to the user; control characters are removed and it is cut to 300 characters.
    reason: Optional[str] = Field(default=None, max_length=2000)


class ClipExportFit(BaseModel):
    platform: str
    post_format: str
    label: str
    fits: bool
    messages: list[str]
    blocker: Optional[Any] = None


class ClipExportResponse(BaseModel):
    """The clip with its export record, and the per-format fit of a confirmed export."""

    clip: ClipResponse
    fits: list[ClipExportFit] = []


# ── Clip to Campaign (Story 31.10) ───────────────────────────────────────────


class ClipCampaignPlatform(BaseModel):
    """A connected platform that gets the clip's video, and the format chosen for it."""

    platform: str
    post_format: str
    label: str


class ClipCampaignSkipped(BaseModel):
    """A connected platform that does not get the video, with the plain reason."""

    platform: str
    label: str
    reason: str
    #: Story 31.12: whether it may still be chosen to get the post text alone.
    text_only: bool = False


class ClipCampaignCreateRequest(BaseModel):
    """Story 31.12: the platforms the user ticked. Omitted keeps the default (every platform the video fits)."""

    model_config = ConfigDict(extra="forbid")

    platforms: Optional[list[str]] = Field(default=None, max_length=20)

    @field_validator("platforms")
    @classmethod
    def _known_platforms(cls, value):
        # An unknown name is a bad request, not "not connected".
        from app.services.post_formats import VALID_FORMATS_BY_PLATFORM

        if value is not None:
            unknown = [p for p in value if p not in VALID_FORMATS_BY_PLATFORM]
            if unknown:
                raise ValueError("Unknown platform.")
        return value


class ClipCampaignRefusal(BaseModel):
    code: str
    message: str


class ClipCampaignPreviewResponse(BaseModel):
    """What "Create Campaign" would do now (``GET .../campaign``)."""

    campaign_id: Optional[uuid.UUID] = None
    can_create: bool
    refusal: Optional[ClipCampaignRefusal] = None
    platforms: list[ClipCampaignPlatform] = []
    skipped: list[ClipCampaignSkipped] = []
    clip: Optional[ClipResponse] = None


class ClipCampaignCreateResponse(BaseModel):
    """The new Campaign, its post text job, and which platforms got the video."""

    campaign_id: uuid.UUID
    job_id: uuid.UUID
    platforms: list[ClipCampaignPlatform] = []
    #: Story 31.12: chosen platforms that get the post text without the video.
    text_only: list[ClipCampaignSkipped] = []
    skipped: list[ClipCampaignSkipped] = []
    clip: ClipResponse
