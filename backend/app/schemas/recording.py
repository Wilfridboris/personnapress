"""Request and response models for source recordings (Epic 31, Story 31.2)."""
import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: "v1:<byte size>:<sha256 hex of the sampled bytes>"; see frontend/lib/clipping/fingerprint.ts.
FINGERPRINT_PATTERN = r"^v1:[0-9]{1,20}:[0-9a-f]{64}$"

AudioFormatId = Literal["opus-webm", "wav-pcm16"]


class RecordingCreate(BaseModel):
    """Probed metadata of a local recording. Nothing else leaves the browser."""

    file_name: str = Field(min_length=1, max_length=255)
    byte_size: int = Field(gt=0, le=1_000_000_000_000)
    duration_seconds: float = Field(gt=0, le=1_000_000)
    width: int = Field(gt=0, le=16_384)
    height: int = Field(gt=0, le=16_384)
    frame_rate: Optional[float] = Field(default=None, gt=0, le=1_000)
    container: Literal["mp4", "mov", "webm", "mkv", "other"]
    video_codec: Optional[str] = Field(default=None, max_length=64)
    audio_codec: Optional[str] = Field(default=None, max_length=64)
    has_audio: bool
    fingerprint: str = Field(pattern=FINGERPRINT_PATTERN)

    @field_validator("file_name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = "".join(ch for ch in value if ch.isprintable()).strip()
        if not cleaned:
            raise ValueError("file_name is empty")
        return cleaned


class AudioPartSpec(BaseModel):
    index: int = Field(ge=0)
    start_seconds: float = Field(ge=0)
    duration_seconds: float = Field(gt=0)
    byte_size: int = Field(gt=0)


class AudioUploadPlan(BaseModel):
    """The full list of extracted audio parts, declared before uploading."""

    format: AudioFormatId
    sample_rate: int
    parts: list[AudioPartSpec] = Field(min_length=1, max_length=1000)


class AudioPartResponse(BaseModel):
    index: int
    start_seconds: float
    duration_seconds: float
    byte_size: int
    confirmed: bool


class RecordingCampaignLink(BaseModel):
    """A Campaign a recording's clips are in: its id and derived title."""

    id: uuid.UUID
    title: str


class RecordingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    client_id: uuid.UUID
    file_name: str
    byte_size: int
    duration_seconds: float
    width: int
    height: int
    frame_rate: Optional[float] = None
    container: str
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    has_audio: bool
    fingerprint: str
    status: str
    failure_reason: Optional[str] = None
    audio_format: Optional[str] = None
    audio_sample_rate: Optional[int] = None
    audio_part_count: Optional[int] = None
    audio_parts: list[AudioPartResponse] = Field(default_factory=list)
    audio_ready_at: Optional[datetime] = None
    audio_deleted_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    #: Story 31.11: set on create when the recording needs more transcription
    #: than is left this month (a warning; the upload is not blocked).
    usage_notice: Optional[str] = None
    #: Story 31.12: on the list only, clip counts ``{suggested, accepted, exported, in_campaign}``
    #: (discarded clips not counted). Null on every other response.
    clip_counts: Optional[dict[str, int]] = None
    #: Story 34-25: on the list only, the Campaigns this recording's clips are
    #: in (newest first, at most 3) and how many there are in all.
    campaigns: Optional[list["RecordingCampaignLink"]] = None
    campaign_count: Optional[int] = None

    @field_validator("audio_parts", mode="before")
    @classmethod
    def _public_parts(cls, value):
        # Object paths stay on the server.
        parts = value or []
        return [
            {
                "index": p.get("index"),
                "start_seconds": p.get("start_seconds"),
                "duration_seconds": p.get("duration_seconds"),
                "byte_size": p.get("byte_size"),
                "confirmed": bool(p.get("confirmed_at")),
            }
            for p in parts
            if isinstance(p, dict)
        ]


class RecordingListResponse(BaseModel):
    items: list[RecordingResponse]


class RecordingMatchResponse(BaseModel):
    """Fingerprint lookup for a re-selected file.

    ``recording`` is the exact match; ``same_name`` lists recordings with the
    same file name but different content, so the UI can explain a mismatch.
    """

    recording: Optional[RecordingResponse] = None
    same_name: list[RecordingResponse] = Field(default_factory=list)


class RecordingLimitsResponse(BaseModel):
    max_recording_seconds: int
    max_audio_part_bytes: int
    max_audio_parts: int
    max_audio_part_seconds: int
    sample_rate: int


class UploadTarget(BaseModel):
    index: int
    upload_url: str
    content_type: str


class UploadTargetsResponse(BaseModel):
    recording: RecordingResponse
    targets: list[UploadTarget]


# ── Transcription (Story 31.3) ───────────────────────────────────────────────


class TranscriptionStartRequest(BaseModel):
    #: Optional ISO-639-1 language hint ("en"); improves accuracy and latency.
    language: Optional[str] = Field(default=None, pattern=r"^[a-z]{2}$")


class TranscriptionStatusResponse(BaseModel):
    recording_id: uuid.UUID
    #: The recording status (``transcribing``, ``transcribed``, ``transcription_failed``, ...).
    recording_status: str
    job_id: Optional[uuid.UUID] = None
    #: ``pending``, ``in_progress``, ``complete``, ``failed``, or None before any run.
    job_status: Optional[str] = None
    parts_done: int = 0
    parts_total: int = 0
    failure_code: Optional[str] = None
    #: Plain-language reason, safe to show.
    failure_message: Optional[str] = None
    transcript_available: bool = False
    word_count: Optional[int] = None
    language: Optional[str] = None


class TranscriptWord(BaseModel):
    #: Position in the whole transcript (stable; use it to page and to select ranges).
    i: int
    start: float
    end: float
    #: Display form with punctuation and casing.
    text: str
    #: Provider token (no punctuation).
    raw: str


class TranscriptSegmentResponse(BaseModel):
    start: float
    end: float
    text: str
    first_word: int


class TranscriptResponse(BaseModel):
    recording_id: uuid.UUID
    provider: str
    model: str
    language: Optional[str] = None
    duration_seconds: float
    word_count: int
    #: Index of the first word returned and of the next page (None at the end).
    offset: int
    next_offset: Optional[int] = None
    words: list[TranscriptWord]
    segments: list[TranscriptSegmentResponse]
