"""Per-platform video constraint-map (Story 29.1, AD-9, resolves OQ-7).

This module is the single source of every video limit PersonPress enforces:
the upload-time validator (Story 29.2), any publish-time guard (Stories 29.4 to
29.10), and the upload control in the composer (through the ``video_limits``
payload) all read it. No other backend module may hardcode a video limit; a
guard test (``tests/test_video_constraints_guard.py``) fails when one does.

Every value below was read from the platform's current official documentation
on 2026-11-30 (no live API calls). Sources are attached to each entry. Where
the docs are silent the field is ``None`` (not enforced) and the gap is listed
under "Needs live account verification (Story 29.1)" in deferred-work.md.

Sizes use the strict decimal reading (1 MB = 1,000,000 bytes, 1 GB =
1,000,000,000 bytes), the same choice Story 28.9 made for LinkedIn Documents.

Keys are ``(platform, post_format)`` plain strings, so this module stays free
of ORM imports. ``story`` is shared by image and video Stories (Epic 28 design):
image Story rules live in ``platform_limits`` and the video Story rules live
here under the same key, told apart by the media type of the selected item.

Registered entries are the Epic 29 formats and YouTube Shorts (Story 32-5, read
on 2026-12-30). TikTok is recorded in ``PLANNED_VIDEO_CONSTRAINTS`` only
("planned, Epic 32"): it is not a format yet and ``video_constraints`` never
returns it.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional

# The facts docs are checked against. Bump with every re-verification.
VIDEO_CONSTRAINTS_CHECKED_ON = "2026-11-30"

_MB = 1_000_000
_GB = 1_000_000_000

# Aspect ratios are width divided by height. A format that names one exact
# ratio (Facebook 9:16) accepts videos within this relative tolerance of it,
# so 1080x1920 and 720x1280 pass and a 1:1 or 16:9 video does not.
ASPECT_RATIO_TOLERANCE = 0.01
# Ranged shapes (X 1:3 to 3:1, LinkedIn 9:16 to 16:9) get the same relative
# slack at each end, so an encoder's 1078x1920 still reads as 9:16.
# Frame rates get an absolute slack so NTSC rates (23.976, 29.97, 59.94) count
# as the whole rate the platforms name (24, 30, 60). Recorded on the live
# verification list: whether Facebook truly accepts 23.976 as "24".
FRAME_RATE_TOLERANCE = 0.03


class IngestMethod(str, Enum):
    """How the platform receives the file; decides the publish flow (29.3+)."""

    # The platform downloads our public Supabase CDN URL (container flows).
    PULL_URL = "pull_url"
    # We push the bytes in chunks or parts from our storage.
    PUSH_CHUNKS = "push_chunks"
    # A start / upload / finish session. The upload call takes either the bytes
    # or a hosted ``file_url`` header that the platform fetches.
    UPLOAD_SESSION = "upload_session"


# Fields a constraint entry must know before its format story may start
# (the Story 29.1 phase gate). The AC names duration, aspect ratio,
# dimensions, codec and container, and maximum file size.
REQUIRED_FIELDS: tuple[str, ...] = (
    "containers",
    "video_codecs",
    "max_duration_seconds",
    "aspect_ratio",
    "dimensions",
    "max_bytes",
)


@dataclass(frozen=True)
class DocSource:
    """One official page a value was read from."""

    url: str
    checked_on: str = VIDEO_CONSTRAINTS_CHECKED_ON
    page_date: Optional[str] = None


@dataclass(frozen=True)
class VideoConstraints:
    """Every known video rule for one ``(platform, post_format)``.

    ``None`` means the docs are silent and the rule is not enforced.
    ``missing`` names the REQUIRED_FIELDS the docs do not settle; an entry is
    complete only when ``missing`` is empty, and a format whose entry is
    incomplete stays blocked (``video_format_blocker``).
    """

    platform: str
    post_format: str
    label: str
    containers: frozenset[str]
    video_codecs: frozenset[str]
    audio_codecs: frozenset[str]
    min_duration_seconds: Optional[float]
    max_duration_seconds: Optional[float]
    min_aspect_ratio: Optional[float]
    max_aspect_ratio: Optional[float]
    recommended_aspect_ratio: Optional[tuple[int, int]]
    min_width: Optional[int]
    max_width: Optional[int]
    min_height: Optional[int]
    max_height: Optional[int]
    min_frame_rate: Optional[float]
    max_frame_rate: Optional[float]
    min_bytes: Optional[int]
    max_bytes: Optional[int]
    max_video_bitrate_bps: Optional[int]
    ingest: IngestMethod
    ingest_note: str
    required_scopes: tuple[str, ...]
    new_scopes: tuple[str, ...]
    status_check: str
    poll_interval_seconds: Optional[int]
    max_wait_seconds: Optional[int]
    sources: tuple[DocSource, ...]
    missing: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    planned_epic: Optional[int] = None
    # Where ``max_bytes`` comes from when the platform documents no maximum
    # (Story 29.6): None means the platform's own documented limit; otherwise
    # a plain note (``APP_UPLOAD_CAP_SOURCE``) saying the number is
    # PersonPress's own upload cap, so messages never pass it off as the
    # platform's rule.
    max_bytes_source: Optional[str] = None

    def __post_init__(self) -> None:
        pairs = (
            (self.min_duration_seconds, self.max_duration_seconds),
            (self.min_aspect_ratio, self.max_aspect_ratio),
            (self.min_width, self.max_width),
            (self.min_height, self.max_height),
            (self.min_frame_rate, self.max_frame_rate),
            (self.min_bytes, self.max_bytes),
        )
        for low, high in pairs:
            if low is not None and high is not None and low > high:
                raise ValueError(f"{self.platform}/{self.post_format}: minimum above maximum")
        for ratio in (self.min_aspect_ratio, self.max_aspect_ratio):
            if ratio is not None and not ratio > 0:
                raise ValueError(f"{self.platform}/{self.post_format}: aspect ratios must be positive")
        if self.recommended_aspect_ratio is not None and min(self.recommended_aspect_ratio) <= 0:
            raise ValueError(f"{self.platform}/{self.post_format}: recommended ratio must be positive")
        unknown = set(self.missing) - set(REQUIRED_FIELDS)
        if unknown:
            raise ValueError(f"unknown missing fields: {sorted(unknown)}")
        if not self.sources:
            raise ValueError("every entry cites at least one source")

    @property
    def complete(self) -> bool:
        return not self.missing

    @property
    def key(self) -> tuple[str, str]:
        return (self.platform, self.post_format)


@dataclass(frozen=True)
class VideoMetadata:
    """Probed facts about one video file (Story 29.2 fills it from a probe).

    ``width`` and ``height`` are the displayed size, after any rotation flag.
    ``container``, ``video_codec`` and ``audio_codec`` may be probe names;
    the validator normalizes them (``normalize_container``, ``normalize_codec``).
    A field left ``None`` could not be read and is reported plainly.
    """

    duration_seconds: Optional[float]
    width: Optional[int]
    height: Optional[int]
    container: Optional[str]
    video_codec: Optional[str]
    audio_codec: Optional[str]
    frame_rate: Optional[float]
    byte_size: Optional[int]
    has_audio: bool = True


# ---------------------------------------------------------------------------
# Shared sources and rule sets
# ---------------------------------------------------------------------------

_IG_MEDIA_REF = DocSource(
    "https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media",
    page_date="not shown; latest API v27.0",
)
_IG_PUBLISHING = DocSource(
    "https://developers.facebook.com/docs/instagram-platform/content-publishing",
    page_date="not shown",
)
_FB_REELS = DocSource(
    "https://developers.facebook.com/docs/video-api/guides/reels-publishing",
    page_date="not shown",
)
_FB_STORIES = DocSource("https://developers.facebook.com/docs/page-stories-api", page_date="not shown")
_X_BEST_PRACTICES = DocSource("https://docs.x.com/x-api/media/quickstart/best-practices", page_date="not shown")
_X_INTRO = DocSource("https://docs.x.com/x-api/media/introduction", page_date="not shown")
_X_CHUNKED = DocSource("https://docs.x.com/x-api/media/quickstart/media-upload-chunked", page_date="not shown")
_X_INITIALIZE = DocSource("https://docs.x.com/x-api/media/initialize-media-upload", page_date="not shown")
_LI_VIDEOS = DocSource(
    "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/videos-api",
    page_date="2026-03-02 (versions li-lms-2026-01 to 2026-11)",
)
_LI_AD_SPECS = DocSource(
    "https://www.linkedin.com/help/lms/answer/a424737/video-ads-advertising-specifications",
    page_date="not shown (linked from the Videos API page)",
)
_THREADS_OVERVIEW = DocSource("https://developers.facebook.com/docs/threads/overview", page_date="not shown")
_THREADS_POSTS = DocSource("https://developers.facebook.com/docs/threads/posts", page_date="not shown")
_THREADS_TROUBLESHOOTING = DocSource(
    "https://developers.facebook.com/docs/threads/troubleshooting", page_date="not shown"
)
_TIKTOK_TRANSFER = DocSource(
    "https://developers.tiktok.com/doc/content-posting-api-media-transfer-guide", page_date="2026-11-26"
)
_TIKTOK_DIRECT_POST = DocSource(
    "https://developers.tiktok.com/doc/content-posting-api-reference-direct-post", page_date="2026-11-25"
)
_TIKTOK_STATUS = DocSource(
    "https://developers.tiktok.com/doc/content-posting-api-reference-get-video-status", page_date="2026-11-26"
)
YOUTUBE_CHECKED_ON = "2026-12-30"


def _youtube_page(url: str) -> DocSource:
    return DocSource(url, checked_on=YOUTUBE_CHECKED_ON, page_date="not shown")


_YOUTUBE_INSERT = _youtube_page("https://developers.google.com/youtube/v3/docs/videos/insert")
_YOUTUBE_VIDEO = _youtube_page("https://developers.google.com/youtube/v3/docs/videos")
_YOUTUBE_RESUMABLE = _youtube_page("https://developers.google.com/youtube/v3/guides/using_resumable_upload_protocol")
_YOUTUBE_SHORTS = _youtube_page("https://support.google.com/youtube/answer/15424877")
_YOUTUBE_FILE_TYPES = _youtube_page("https://support.google.com/youtube/troubleshooter/2888402")
_YOUTUBE_ENCODING = _youtube_page("https://support.google.com/youtube/answer/1722171")
_YOUTUBE_REVISIONS = _youtube_page("https://developers.google.com/youtube/v3/revision_history")

# Meta's Instagram and Threads video spec: MOV or MP4 (no edit lists, moov atom
# at the front), HEVC or H.264 (progressive, closed GOP, 4:2:0), AAC at most
# 48 kHz, mono or stereo, 23 to 60 FPS, at most 1920 columns.
_META_CONTAINERS = frozenset({"mp4", "mov"})
_META_VIDEO_CODECS = frozenset({"h264", "hevc"})
_AAC = frozenset({"aac"})
# Instagram Reels, Instagram video Stories, and Threads videos.
META_VIDEO_MIN_FRAME_RATE = 23
META_VIDEO_MAX_FRAME_RATE = 60
META_VIDEO_MAX_WIDTH = 1920

# Facebook Page Reels and video Stories (Video API spec table).
_FACEBOOK_CONTAINERS = frozenset({"mp4"})
_FACEBOOK_VIDEO_CODECS = frozenset({"h264", "hevc", "vp9", "av1"})
FACEBOOK_VIDEO_MIN_WIDTH = 540
FACEBOOK_VIDEO_MIN_HEIGHT = 960
FACEBOOK_VIDEO_MIN_FRAME_RATE = 24
FACEBOOK_VIDEO_MAX_FRAME_RATE = 60
_NINE_SIXTEEN = 9 / 16

# Conservative default cap for one stored video when no setting overrides it.
# It covers Instagram Reels (300 MB), LinkedIn (500 MB) and Threads (1 GB);
# X allows 8 GB, which is far beyond what a small host should accept by default.
VIDEO_UPLOAD_DEFAULT_MAX_BYTES = 1 * _GB
# Story 29.6 (orchestrator decision): Meta documents NO maximum file size for
# Facebook Reels or video Stories. Their ``max_bytes`` is PersonPress's own
# default upload cap, so one real number is enforced, and the entry is marked
# complete with this source note. What is ENFORCED is ``effective_max_bytes``:
# the live upload cap (``video_upload_max_bytes`` with the
# ``VIDEO_UPLOAD_MAX_BYTES`` setting), so the upload and the Facebook fit
# check always agree on one number. Listed under "Needs live account verification".
APP_UPLOAD_CAP_SOURCE = (
    "PersonPress upload cap (VIDEO_UPLOAD_DEFAULT_MAX_BYTES); not documented by Meta"
)

_FACEBOOK_SCOPES = ("pages_manage_posts", "pages_read_engagement", "pages_show_list")
_INSTAGRAM_SCOPES = ("instagram_basic", "instagram_content_publish", "pages_read_engagement")
_THREADS_SCOPES = ("threads_basic", "threads_content_publish")

_IG_STATUS = (
    "GET /{container-id}?fields=status_code (FINISHED, IN_PROGRESS, ERROR, EXPIRED, PUBLISHED); "
    "containers expire after 24 hours"
)
_FB_STATUS = (
    "GET /{video-id}?fields=status: video_status plus uploading_phase, processing_phase "
    "(not_started, in_progress, completed, error) and publishing_phase; no polling cadence documented"
)
_THREADS_STATUS = (
    "GET /{container-id}?fields=status,error_message (IN_PROGRESS, FINISHED, PUBLISHED, ERROR, "
    "EXPIRED after 24 hours); wait about 30 seconds before publishing"
)

# ---------------------------------------------------------------------------
# Registered entries (Epic 29)
# ---------------------------------------------------------------------------

INSTAGRAM_REEL = VideoConstraints(
    platform="instagram",
    post_format="reel",
    label="Instagram Reels",
    containers=_META_CONTAINERS,
    video_codecs=_META_VIDEO_CODECS,
    audio_codecs=_AAC,
    min_duration_seconds=3,
    max_duration_seconds=15 * 60,
    min_aspect_ratio=0.01,
    max_aspect_ratio=10.0,
    recommended_aspect_ratio=(9, 16),
    min_width=None,
    max_width=META_VIDEO_MAX_WIDTH,
    min_height=None,
    max_height=None,
    min_frame_rate=META_VIDEO_MIN_FRAME_RATE,
    max_frame_rate=META_VIDEO_MAX_FRAME_RATE,
    min_bytes=None,
    max_bytes=300 * _MB,
    max_video_bitrate_bps=25_000_000,
    ingest=IngestMethod.PULL_URL,
    ingest_note=(
        "POST /{ig-user-id}/media with media_type=REELS and the public video_url; Meta fetches it. "
        "A resumable push (upload_type=resumable, then rupload.facebook.com/ig-api-upload) is "
        "also documented."
    ),
    required_scopes=_INSTAGRAM_SCOPES,
    new_scopes=(),
    status_check=_IG_STATUS,
    poll_interval_seconds=60,
    max_wait_seconds=300,
    sources=(_IG_MEDIA_REF, _IG_PUBLISHING),
    notes=(
        "Video bitrate VBR at most 25 Mbps and audio 128 kbps are recorded, not enforced.",
        "No minimum dimensions are documented.",
    ),
)

INSTAGRAM_VIDEO_STORY = VideoConstraints(
    platform="instagram",
    post_format="story",
    label="Instagram video Stories",
    containers=_META_CONTAINERS,
    video_codecs=_META_VIDEO_CODECS,
    audio_codecs=_AAC,
    min_duration_seconds=3,
    max_duration_seconds=60,
    min_aspect_ratio=0.1,
    max_aspect_ratio=10.0,
    recommended_aspect_ratio=(9, 16),
    min_width=None,
    max_width=META_VIDEO_MAX_WIDTH,
    min_height=None,
    max_height=None,
    min_frame_rate=META_VIDEO_MIN_FRAME_RATE,
    max_frame_rate=META_VIDEO_MAX_FRAME_RATE,
    min_bytes=None,
    max_bytes=100 * _MB,
    max_video_bitrate_bps=25_000_000,
    ingest=IngestMethod.PULL_URL,
    ingest_note=(
        "POST /{ig-user-id}/media with media_type=STORIES and the public video_url; Meta fetches it. "
        "A resumable push is also documented."
    ),
    required_scopes=_INSTAGRAM_SCOPES,
    new_scopes=(),
    status_check=_IG_STATUS,
    poll_interval_seconds=60,
    max_wait_seconds=300,
    sources=(_IG_MEDIA_REF, _IG_PUBLISHING),
    notes=("Same key as the image Story; the selected media item's type picks these rules.",),
)

FACEBOOK_REEL = VideoConstraints(
    platform="facebook_page",
    post_format="reel",
    label="Facebook Reels",
    containers=_FACEBOOK_CONTAINERS,
    video_codecs=_FACEBOOK_VIDEO_CODECS,
    audio_codecs=_AAC,
    min_duration_seconds=3,
    max_duration_seconds=90,
    min_aspect_ratio=_NINE_SIXTEEN,
    max_aspect_ratio=_NINE_SIXTEEN,
    recommended_aspect_ratio=(9, 16),
    min_width=FACEBOOK_VIDEO_MIN_WIDTH,
    max_width=None,
    min_height=FACEBOOK_VIDEO_MIN_HEIGHT,
    max_height=None,
    min_frame_rate=FACEBOOK_VIDEO_MIN_FRAME_RATE,
    max_frame_rate=FACEBOOK_VIDEO_MAX_FRAME_RATE,
    min_bytes=None,
    max_bytes=VIDEO_UPLOAD_DEFAULT_MAX_BYTES,
    max_video_bitrate_bps=None,
    ingest=IngestMethod.UPLOAD_SESSION,
    ingest_note=(
        "POST /{page-id}/video_reels upload_phase=start returns video_id; upload to "
        "rupload.facebook.com/video-upload/{video-id} with the bytes or a hosted file_url header "
        "(the host must allow facebookexternalhit); finish with video_state=PUBLISHED. "
        "Never video_state=SCHEDULED (AD-10). 30 API-published Reels per Page per 24 hours."
    ),
    required_scopes=_FACEBOOK_SCOPES,
    new_scopes=(),
    status_check=_FB_STATUS,
    poll_interval_seconds=None,
    max_wait_seconds=None,
    sources=(_FB_REELS,),
    max_bytes_source=APP_UPLOAD_CAP_SOURCE,
    notes=(
        "Meta's Reels spec table names no maximum file size (not documented by Meta, rechecked 2026-11-30); "
        "max_bytes is PersonPress's own upload cap (Story 29.6).",
        "MP4 is the documented (recommended) file type; AAC LC 48 kHz stereo; fixed frame rate; closed GOP of 2 to 5 seconds.",
    ),
)

FACEBOOK_VIDEO_STORY = VideoConstraints(
    platform="facebook_page",
    post_format="story",
    label="Facebook video Stories",
    containers=_FACEBOOK_CONTAINERS,
    video_codecs=_FACEBOOK_VIDEO_CODECS,
    audio_codecs=_AAC,
    min_duration_seconds=3,
    max_duration_seconds=60,
    min_aspect_ratio=_NINE_SIXTEEN,
    max_aspect_ratio=_NINE_SIXTEEN,
    recommended_aspect_ratio=(9, 16),
    min_width=FACEBOOK_VIDEO_MIN_WIDTH,
    max_width=None,
    min_height=FACEBOOK_VIDEO_MIN_HEIGHT,
    max_height=None,
    min_frame_rate=FACEBOOK_VIDEO_MIN_FRAME_RATE,
    max_frame_rate=FACEBOOK_VIDEO_MAX_FRAME_RATE,
    min_bytes=None,
    max_bytes=VIDEO_UPLOAD_DEFAULT_MAX_BYTES,
    max_video_bitrate_bps=None,
    ingest=IngestMethod.UPLOAD_SESSION,
    ingest_note=(
        "POST /{page-id}/video_stories upload_phase=start returns video_id and upload_url; upload "
        "the bytes or a hosted file_url; finish returns post_id."
    ),
    required_scopes=_FACEBOOK_SCOPES,
    new_scopes=(),
    status_check=_FB_STATUS,
    poll_interval_seconds=None,
    max_wait_seconds=None,
    sources=(_FB_STORIES,),
    max_bytes_source=APP_UPLOAD_CAP_SOURCE,
    notes=(
        "The 10 MB limit on that page applies to photo Stories only; no video file size is stated "
        "(not documented by Meta); max_bytes is PersonPress's own upload cap (Story 29.6). "
        "Selectable and publishable since Story 29.7 (the Page Stories guide also says a video "
        "already used in a published post cannot be used for a Story).",
    ),
)

# X APPEND segment size for pushed video (Story 29.8). The chunked upload guide
# says segments should be "at or below 5 MB" and the append reference allows up
# to 8 MB; 4 MiB stays under both, and the worker holds one segment at a time.
X_VIDEO_SEGMENT_BYTES = 4 * 1024 * 1024
# Media types the X initialize call accepts for the containers PersonPress
# uploads today (MP4 and MOV; WEBM and MPEG-TS are not accepted for upload yet).
X_VIDEO_MEDIA_TYPES = {"mp4": "video/mp4", "mov": "video/quicktime"}
# LinkedIn multipart video part size (Story 29.9). The Videos API documents the
# part layout: "The first entry is byte range: 0 - 4194303, the next one with
# 4194304 - 8388607 and so on", so part N covers [N * this, (N + 1) * this - 1]
# and the last part ends at the file size. The init step checks LinkedIn's
# instructions against this layout before any byte is sent.
LINKEDIN_VIDEO_PART_BYTES = 4_194_304

X_VIDEO = VideoConstraints(
    platform="x",
    post_format="video",
    label="X videos",
    containers=frozenset({"mp4", "mov", "webm", "ts"}),
    video_codecs=frozenset({"h264"}),
    audio_codecs=_AAC,
    min_duration_seconds=0.5,
    max_duration_seconds=20 * 60,
    min_aspect_ratio=1 / 3,
    max_aspect_ratio=3.0,
    recommended_aspect_ratio=None,
    min_width=32,
    max_width=None,
    min_height=32,
    max_height=None,
    min_frame_rate=None,
    max_frame_rate=60,
    min_bytes=None,
    max_bytes=8 * _GB,
    max_video_bitrate_bps=None,
    ingest=IngestMethod.PUSH_CHUNKS,
    ingest_note=(
        "POST /2/media/upload/initialize (media_category=tweet_video), append segments of at most "
        "5 MB (server maximum 8 MB; PersonPress sends 4 MiB), finalize; poll GET "
        "/2/media/upload?command=STATUS when finalize returns processing_info. Pushed by the "
        "29.3 push helper with the index protocol (Story 29.8)."
    ),
    required_scopes=("tweet.write", "media.write", "offline.access"),
    new_scopes=(),
    status_check=(
        "GET /2/media/upload?command=STATUS&media_id=...: processing_info.state pending, "
        "in_progress, succeeded, failed; wait check_after_secs between checks"
    ),
    poll_interval_seconds=None,
    max_wait_seconds=None,
    sources=(_X_BEST_PRACTICES, _X_INTRO, _X_CHUNKED, _X_INITIALIZE),
    notes=(
        "Limits are for a default account; X Premium or verified accounts get 125 minutes and 16 GB. "
        "The account tier is not known before posting, so the default is enforced.",
        "The docs list dimensions 32x32 to 1280x1024 but recommend 720x1280 portrait, which is "
        "taller than 1024; the maximum is not enforced until a live upload settles it.",
        "H.264 High Profile, YUV 4:2:0, progressive, no open GOP, AAC LC mono or stereo "
        "(HE-AAC refused). Container is not named; initialize accepts video/mp4, video/quicktime, "
        "video/webm, video/mp2t.",
    ),
)

LINKEDIN_VIDEO = VideoConstraints(
    platform="linkedin",
    post_format="video",
    label="LinkedIn videos",
    containers=frozenset({"mp4"}),
    video_codecs=frozenset({"h264", "vp8"}),
    audio_codecs=_AAC,
    min_duration_seconds=3,
    max_duration_seconds=30 * 60,
    min_aspect_ratio=9 / 16,
    max_aspect_ratio=16 / 9,
    recommended_aspect_ratio=None,
    min_width=360,
    max_width=1920,
    min_height=360,
    max_height=1920,
    min_frame_rate=None,
    max_frame_rate=None,
    min_bytes=75_000,
    max_bytes=500 * _MB,
    max_video_bitrate_bps=None,
    ingest=IngestMethod.PUSH_CHUNKS,
    ingest_note=(
        "POST /rest/videos?action=initializeUpload (owner, fileSizeBytes) returns uploadInstructions "
        "of 4,194,304 byte parts; PUT each part and keep its ETag; POST "
        "/rest/videos?action=finalizeUpload with uploadToken and uploadedPartIds in order; then "
        "POST /rest/posts with content.media.id = the video URN."
    ),
    required_scopes=("w_member_social", "w_organization_social"),
    new_scopes=(),
    status_check=(
        "GET /rest/videos/{urn}: status PROCESSING, PROCESSING_FAILED (processingFailureReason), "
        "AVAILABLE, WAITING_UPLOAD; no polling cadence documented"
    ),
    poll_interval_seconds=None,
    max_wait_seconds=None,
    sources=(_LI_VIDEOS, _LI_AD_SPECS),
    notes=(
        "Length 3 seconds to 30 minutes, 75 KB to 500 MB, MP4 from the Videos API page; the same "
        "page says initializeUpload allows up to 5 GB, so the stricter 500 MB is enforced.",
        "Shape (9:16 to 16:9), sizes (360 to 1920 pixels a side), codecs (H.264 or VP8, AAC) come "
        "from the Video Ads specification the Videos API page links to; organic posts may be looser.",
        "That spec says under 30 FPS, which would refuse common 30 FPS phone video; not enforced.",
        "Organization uploads need ADMIN or DSC on the Page (403 otherwise).",
    ),
)

THREADS_VIDEO = VideoConstraints(
    platform="threads",
    post_format="video",
    label="Threads videos",
    containers=_META_CONTAINERS,
    video_codecs=_META_VIDEO_CODECS,
    audio_codecs=_AAC,
    min_duration_seconds=None,
    max_duration_seconds=5 * 60,
    min_aspect_ratio=0.01,
    max_aspect_ratio=10.0,
    recommended_aspect_ratio=(9, 16),
    min_width=None,
    max_width=META_VIDEO_MAX_WIDTH,
    min_height=None,
    max_height=None,
    min_frame_rate=META_VIDEO_MIN_FRAME_RATE,
    max_frame_rate=META_VIDEO_MAX_FRAME_RATE,
    min_bytes=None,
    max_bytes=1 * _GB,
    max_video_bitrate_bps=100_000_000,
    ingest=IngestMethod.PULL_URL,
    ingest_note=(
        "POST /{threads-user-id}/threads with media_type=VIDEO and the public video_url, then "
        "POST /{threads-user-id}/threads_publish with creation_id."
    ),
    required_scopes=_THREADS_SCOPES,
    new_scopes=(),
    status_check=_THREADS_STATUS,
    poll_interval_seconds=60,
    max_wait_seconds=300,
    sources=(_THREADS_OVERVIEW, _THREADS_POSTS, _THREADS_TROUBLESHOOTING),
    notes=("The minimum length is 'more than 0 seconds'; any probed length above zero passes.",),
)

# A video inside a Threads carousel follows the Threads video rules; the item
# count (2 to 20, images and videos may be mixed) is THREADS_CAROUSEL_RANGE in
# platform_limits, which Story 29.10 adds to MEDIA_COUNT_RANGES with the format.
THREADS_CAROUSEL_VIDEO = dataclasses.replace(
    THREADS_VIDEO,
    post_format="carousel",
    label="videos in a Threads carousel",
    ingest_note=(
        "One item container per media (is_carousel_item=true, media_type=IMAGE or VIDEO with "
        "image_url or video_url), a parent with media_type=CAROUSEL and children, then threads_publish."
    ),
    notes=("Each video item follows the Threads video rules; 2 to 20 items, images and videos mixed.",),
)

# Story 32-5. Google has no Shorts flag: a square or vertical video of up to three minutes is one.
YOUTUBE_SHORT = VideoConstraints(
    platform="youtube",
    post_format="short",
    label="YouTube Shorts",
    containers=frozenset({"mp4", "mov", "webm"}),
    video_codecs=frozenset({"h264", "hevc", "vp8", "vp9"}),
    audio_codecs=frozenset(),
    min_duration_seconds=None,
    max_duration_seconds=3 * 60,
    min_aspect_ratio=None,
    max_aspect_ratio=1.0,
    recommended_aspect_ratio=(9, 16),
    min_width=None,
    max_width=None,
    min_height=None,
    max_height=None,
    min_frame_rate=None,
    max_frame_rate=None,
    min_bytes=None,
    max_bytes=256 * _GB,
    max_video_bitrate_bps=None,
    ingest=IngestMethod.PUSH_CHUNKS,
    ingest_note=(
        "videos.insert with uploadType=resumable: POST the title, description and choices, then PUT pieces "
        "in multiples of 256 KB with Content-Range. The answer to the last piece holds the video id."
    ),
    required_scopes=("https://www.googleapis.com/auth/youtube.upload",),
    new_scopes=(),
    status_check=(
        "videos.list part=status: uploadStatus uploaded, processed, failed (failureReason), rejected "
        "(rejectionReason) or deleted; no polling cadence documented"
    ),
    poll_interval_seconds=None,
    max_wait_seconds=None,
    sources=(
        _YOUTUBE_INSERT, _YOUTUBE_VIDEO, _YOUTUBE_RESUMABLE, _YOUTUBE_SHORTS, _YOUTUBE_FILE_TYPES, _YOUTUBE_ENCODING,
        _YOUTUBE_REVISIONS,
    ),
    notes=(
        "Google states no smallest or largest size in pixels and no limit on frames per second.",
        "Google lists more file types (AVI, WMV, FLV, 3GPP, MPEG-PS) than the upload here takes.",
        "The recommended sound is AAC or Opus; no format is refused, so none is enforced.",
        "videos.insert has its own limit of 100 uploads a day for the whole app, not for each channel.",
        "Since 2 November 2026 Google no longer makes the videos of an unverified project private (revision history).",
    ),
)

_REGISTERED: tuple[VideoConstraints, ...] = (
    INSTAGRAM_REEL,
    INSTAGRAM_VIDEO_STORY,
    FACEBOOK_REEL,
    FACEBOOK_VIDEO_STORY,
    X_VIDEO,
    LINKEDIN_VIDEO,
    THREADS_VIDEO,
    THREADS_CAROUSEL_VIDEO,
    YOUTUBE_SHORT,
)

# The constraint-map. Read through ``video_constraints``; never copy a value.
VIDEO_CONSTRAINTS: Mapping[tuple[str, str], VideoConstraints] = MappingProxyType(
    {c.key: c for c in _REGISTERED}
)

# ---------------------------------------------------------------------------
# Planned, Epic 32. Not a platform or format yet; never returned by
# ``video_constraints`` and never offered for selection.
# ---------------------------------------------------------------------------

TIKTOK_VIDEO = VideoConstraints(
    platform="tiktok",
    post_format="video",
    label="TikTok videos",
    containers=frozenset({"mp4", "webm", "mov"}),
    video_codecs=frozenset({"h264", "hevc", "vp8", "vp9"}),
    audio_codecs=frozenset(),
    min_duration_seconds=None,
    max_duration_seconds=10 * 60,
    min_aspect_ratio=None,
    max_aspect_ratio=None,
    recommended_aspect_ratio=None,
    min_width=360,
    max_width=4096,
    min_height=360,
    max_height=4096,
    min_frame_rate=23,
    max_frame_rate=60,
    min_bytes=None,
    max_bytes=4 * _GB,
    max_video_bitrate_bps=None,
    ingest=IngestMethod.PUSH_CHUNKS,
    ingest_note=(
        "POST /v2/post/publish/video/init/ with source FILE_UPLOAD, then PUT chunks of 5 MB to "
        "64 MB (last up to 128 MB, 1 to 1000 chunks, in order) with Content-Range. PULL_FROM_URL "
        "needs a verified domain or URL prefix, which a Supabase URL does not have."
    ),
    required_scopes=("video.publish",),
    new_scopes=("video.publish",),
    status_check=(
        "POST /v2/post/publish/status/fetch/: PROCESSING_UPLOAD, PROCESSING_DOWNLOAD, "
        "SEND_TO_USER_INBOX, PUBLISH_COMPLETE, FAILED (fail_reason); 30 requests per minute"
    ),
    poll_interval_seconds=None,
    max_wait_seconds=None,
    sources=(_TIKTOK_TRANSFER, _TIKTOK_DIRECT_POST, _TIKTOK_STATUS),
    missing=("aspect_ratio",),
    notes=(
        "Each creator may have a shorter limit (creator_info max_video_post_duration_sec: 3, 5 or 10 minutes).",
        "Unaudited clients post private only. Audio codec is not documented.",
    ),
    planned_epic=32,
)

PLANNED_VIDEO_CONSTRAINTS: Mapping[tuple[str, str], VideoConstraints] = MappingProxyType(
    {c.key: c for c in (TIKTOK_VIDEO,)}
)


# ---------------------------------------------------------------------------
# Lookup and the phase gate
# ---------------------------------------------------------------------------


def _fmt(value) -> str:
    return value.value if hasattr(value, "value") else str(value)


def video_constraints(platform, post_format) -> Optional[VideoConstraints]:
    """Return the video rules for a registered ``(platform, post_format)``, or None.

    Both arguments may be strings or str-valued enums.
    """
    return VIDEO_CONSTRAINTS.get((_fmt(platform), _fmt(post_format)))


def planned_video_constraints(platform, post_format) -> Optional[VideoConstraints]:
    """Return a planned (Epic 32) entry, or None. Not for validation or selection."""
    return PLANNED_VIDEO_CONSTRAINTS.get((_fmt(platform), _fmt(post_format)))


def video_constraints_complete(platform, post_format) -> bool:
    """True when the pair has a registered entry whose required fields are all known."""
    entry = video_constraints(platform, post_format)
    return entry is not None and entry.complete


def video_format_blocker(platform, post_format) -> Optional[str]:
    """The Story 29.1 phase gate: None when a video format may proceed.

    Every video format story (29.4 to 29.10) must see None here before it adds
    its pair to ``PUBLISHABLE_FORMATS_BY_PLATFORM``; a test over that map
    fails otherwise. ``validate_video`` also reports this sentence, so an
    incomplete format never reads as "fits". Returns a plain sentence.
    """
    entry = video_constraints(platform, post_format)
    if entry is None:
        return "Video rules for this format are not recorded yet, so it cannot be published."
    return _blocker_for(entry)


def _blocker_for(entry: VideoConstraints) -> Optional[str]:
    if entry.complete:
        return None
    missing = ", ".join(_MISSING_LABELS[name] for name in entry.missing)
    return (
        f"The video rules for {entry.label} are not complete yet (missing: {missing}), "
        "so this format cannot be published."
    )


_MISSING_LABELS = {
    "containers": "accepted file types",
    "video_codecs": "accepted video formats",
    "max_duration_seconds": "maximum length",
    "aspect_ratio": "accepted shape",
    "dimensions": "accepted size in pixels",
    "max_bytes": "maximum file size",
}


# ---------------------------------------------------------------------------
# Normalizing probe names
# ---------------------------------------------------------------------------

# ffprobe reports the whole ISO family as one name (mov,mp4,m4a,3gp,3g2,mj2),
# read here as MP4. It cannot tell a MOV from an MP4, so Story 29.2 must pass
# the file's major brand (``qt`` is MOV; ``isom``, ``mp41``, ``mp42`` are MP4)
# whenever the probe gives one; the family name is the fallback only.
_CONTAINER_ALIASES = {
    "mov,mp4,m4a,3gp,3g2,mj2": "mp4",
    "mpeg4": "mp4",
    "m4v": "mp4",
    "isom": "mp4",
    "iso2": "mp4",
    "iso4": "mp4",
    "iso5": "mp4",
    "iso6": "mp4",
    "mp41": "mp4",
    "mp42": "mp4",
    "avc1": "mp4",
    "dash": "mp4",
    "quicktime": "mov",
    "qt": "mov",
    "matroska,webm": "webm",
    "mpegts": "ts",
    "mp2t": "ts",
    "3gp4": "3gp",
    "3gp5": "3gp",
    "3gp6": "3gp",
}
_CODEC_ALIASES = {
    "avc": "h264",
    "avc1": "h264",
    "h.264": "h264",
    "h265": "hevc",
    "h.265": "hevc",
    "hvc1": "hevc",
    "hev1": "hevc",
    "vp08": "vp8",
    "vp09": "vp9",
    "av01": "av1",
    "mp4a": "aac",
}


def _clean(name: str) -> str:
    """Lowercase, drop MIME parameters (``video/mp4; codecs=...``) and surrounding space."""
    return name.split(";", 1)[0].strip().lower()


def normalize_container(name: Optional[str]) -> Optional[str]:
    if not name or not name.strip():
        return None
    value = _clean(name)
    if value.startswith("video/"):
        value = value[len("video/"):]
    return _CONTAINER_ALIASES.get(value, value) or None


def normalize_codec(name: Optional[str]) -> Optional[str]:
    if not name or not name.strip():
        return None
    value = _clean(name)
    return _CODEC_ALIASES.get(value, value) or None


def _normalized(values: frozenset[str]) -> frozenset[str]:
    return frozenset(normalize_codec(v) or v for v in values)


# ---------------------------------------------------------------------------
# Plain-language wording
# ---------------------------------------------------------------------------

_CONTAINER_LABELS = {"mp4": "MP4", "mov": "MOV", "webm": "WEBM", "ts": "MPEG-TS", "3gp": "3GP"}
_CODEC_LABELS = {
    "h264": "H.264",
    "hevc": "HEVC (H.265)",
    "vp8": "VP8",
    "vp9": "VP9",
    "av1": "AV1",
    "aac": "AAC",
}


def _join_or(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " or " + items[-1]


def _codec_label(value: str) -> str:
    return _CODEC_LABELS.get(value, value.upper())


def _codec_labels(values: frozenset[str]) -> str:
    return _join_or(sorted((_codec_label(v) for v in _normalized(values))))


def _container_label(value: str) -> str:
    return _CONTAINER_LABELS.get(value, value.upper())


def _container_labels(values: frozenset[str]) -> str:
    order = ["mp4", "mov", "webm", "ts"]
    ordered = sorted(values, key=lambda v: (order.index(v) if v in order else len(order), v))
    return _join_or([_container_label(v) for v in ordered])


def _a(word: str) -> str:
    """'a' or 'an' by how the label is said: 'an MP4', 'an MPEG-TS', 'a MOV', 'a WEBM'."""
    if word in {"MOV", "WEBM"}:
        return f"a {word}"
    return ("an " if word[:1].upper() in "AEFHILMNORSX" else "a ") + word


def _number(value: float, places: int = 1) -> str:
    """Whole numbers plainly ('15'), others with up to ``places`` decimals ('0.5', '23.976')."""
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    text = f"{value:,.{places}f}".rstrip("0").rstrip(".")
    return text


def format_duration(seconds: float, *, round_up: bool = False) -> str:
    """'3 minutes 20 seconds', '45 seconds', '0.5 seconds', '1 hour 5 minutes'.

    Whole seconds are rounded down unless ``round_up`` (used for a video over a
    maximum, so "15 minutes 1 second" never reads as the 15 minute limit).
    """
    if seconds < 1:
        text = _number(seconds, 2)
        return f"{text} second" + ("" if text == "1" else "s")
    total = int(math.ceil(seconds - 1e-9) if round_up else math.floor(seconds + 1e-9))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour" + ("s" if hours != 1 else ""))
    if minutes:
        parts.append(f"{minutes} minute" + ("s" if minutes != 1 else ""))
    if secs or not parts:
        parts.append(f"{secs} second" + ("s" if secs != 1 else ""))
    return " ".join(parts)


def clock(seconds: float, *, round_up: bool = False) -> str:
    """A length as a clock: "6:10", "0:20", "1:02:05" (rounded up for a length over a maximum)."""
    total = int(math.ceil(seconds - 1e-9) if round_up else math.floor(seconds + 1e-9))
    hours, rest = divmod(max(0, total), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def format_bytes(byte_size: int) -> str:
    """Decimal units, matching how platforms state their limits ('300 MB', '1 GB', '75 KB')."""
    if byte_size >= _GB:
        return f"{_number(byte_size / _GB)} GB"
    if byte_size >= _MB:
        return f"{_number(byte_size / _MB)} MB"
    if byte_size >= 1000:
        return f"{_number(byte_size / 1000)} KB"
    return f"{byte_size:,} bytes"


def _size_beyond(size: int, limit: int) -> str:
    """The file size worded so it never reads the same as the limit it breaks."""
    text = format_bytes(size)
    return text if text != format_bytes(limit) else f"{size:,} bytes"


def _ratio_words(ratio: float) -> str:
    """Describe a width-to-height ratio the way an editor would ('9:16', '1:3', '2.4:1')."""
    for (w, h) in ((9, 16), (16, 9), (1, 1), (4, 5), (3, 4), (4, 3), (1, 3), (3, 1), (1, 10), (10, 1)):
        if abs(ratio - w / h) <= ASPECT_RATIO_TOLERANCE * (w / h):
            return f"{w}:{h}"
    if ratio >= 1:
        return f"{_number(ratio, 2)}:1"
    return f"1:{_number(1 / ratio, 2)}"


def _shape(ratio: float) -> str:
    if abs(ratio - 1) <= ASPECT_RATIO_TOLERANCE:
        return "square"
    return "vertical" if ratio < 1 else "landscape"


def _pixel_line(entry: VideoConstraints) -> Optional[str]:
    parts = []
    if entry.min_width is not None and entry.min_height is not None:
        parts.append(f"at least {entry.min_width:,} by {entry.min_height:,} pixels")
    elif entry.min_width is not None:
        parts.append(f"at least {entry.min_width:,} pixels wide")
    elif entry.min_height is not None:
        parts.append(f"at least {entry.min_height:,} pixels tall")
    if entry.max_width is not None and entry.max_height is not None:
        parts.append(f"at most {entry.max_width:,} by {entry.max_height:,} pixels")
    elif entry.max_width is not None:
        parts.append(f"at most {entry.max_width:,} pixels wide")
    elif entry.max_height is not None:
        parts.append(f"at most {entry.max_height:,} pixels tall")
    if not parts:
        return None
    text = " and ".join(parts)
    return text[0].upper() + text[1:]


def requirements_summary(entry: VideoConstraints) -> list[str]:
    """Short plain lines the upload control shows before a file is chosen (Story 29.2).

    One line per enforced rule family, so nothing the validator refuses is hidden.
    """
    lines: list[str] = []
    if entry.containers:
        lines.append(f"{_container_labels(entry.containers)} file")
    if entry.video_codecs:
        sound = f" with {_codec_labels(entry.audio_codecs)} sound" if entry.audio_codecs else ""
        lines.append(f"{_codec_labels(entry.video_codecs)} video{sound}")
    max_bytes = effective_max_bytes(entry)
    suffix = " (the PersonPress limit)" if entry.max_bytes_source else ""
    if max_bytes is not None and entry.min_bytes is not None:
        lines.append(f"{format_bytes(entry.min_bytes)} to {format_bytes(max_bytes)}{suffix}")
    elif max_bytes is not None:
        lines.append(f"Up to {format_bytes(max_bytes)}{suffix}")
    elif entry.min_bytes is not None:
        lines.append(f"At least {format_bytes(entry.min_bytes)}")
    low_d, high_d = entry.min_duration_seconds, entry.max_duration_seconds
    if high_d is not None and low_d:
        lines.append(f"{format_duration(low_d)} to {format_duration(high_d)} long")
    elif high_d is not None:
        lines.append(f"Up to {format_duration(high_d)} long")
    elif low_d:
        lines.append(f"At least {format_duration(low_d)} long")
    low_a, high_a = entry.min_aspect_ratio, entry.max_aspect_ratio
    if low_a is not None and low_a == high_a:
        lines.append(f"{_shape(low_a).capitalize()} {_ratio_words(low_a)} shape")
    else:
        if low_a is not None and high_a is not None:
            lines.append(f"Shapes from {_ratio_words(low_a)} to {_ratio_words(high_a)} (width to height)")
        elif high_a is not None:
            lines.append(f"Shapes up to {_ratio_words(high_a)} (width to height)")
        elif low_a is not None:
            lines.append(f"Shapes from {_ratio_words(low_a)} (width to height)")
        if entry.recommended_aspect_ratio:
            w, h = entry.recommended_aspect_ratio
            lines.append(f"{_shape(w / h).capitalize()} {w}:{h} works best")
    pixels = _pixel_line(entry)
    if pixels:
        lines.append(pixels)
    low_f, high_f = entry.min_frame_rate, entry.max_frame_rate
    if low_f is not None and high_f is not None:
        lines.append(f"{_number(low_f)} to {_number(high_f)} frames per second")
    elif high_f is not None:
        lines.append(f"Up to {_number(high_f)} frames per second")
    elif low_f is not None:
        lines.append(f"At least {_number(low_f)} frames per second")
    return lines


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _readable(value) -> bool:
    """A probed number that can be compared: present, finite, above zero."""
    if value is None or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value) and value > 0
    except TypeError:
        return False


def validate_video(platform, post_format, metadata: VideoMetadata) -> list[str]:
    """Return plain messages for every rule the video breaks; empty means it fits.

    Pure: no I/O. Only enforced rules are checked (a ``None`` rule is not).
    For a format whose rules are incomplete, the ``video_format_blocker``
    sentence is added, so an empty list always means "publishable as far as
    the known rules go". The wording names the value and the limit with no
    technical terms beyond file type and video format names.
    """
    entry = video_constraints(platform, post_format)
    if entry is None:
        return ["This video cannot be checked for this format yet, so it cannot be published here."]
    messages = check_video(entry, metadata)
    blocker = _blocker_for(entry)
    if blocker:
        messages.append(blocker)
    return messages


def check_video(entry: VideoConstraints, metadata: VideoMetadata) -> list[str]:
    """Check a video against an explicit entry's known rules only (no completeness check)."""
    label = entry.label
    messages: list[str] = []

    # File type.
    container = normalize_container(metadata.container)
    if entry.containers:
        accepted = _container_labels(entry.containers)
        if container is None:
            messages.append(f"We could not tell what type of file this video is. {label} accept {accepted} files.")
        elif container not in entry.containers:
            messages.append(
                f"This video is {_a(_container_label(container))} file. {label} accept {accepted} files."
            )

    # Video format.
    codec = normalize_codec(metadata.video_codec)
    if entry.video_codecs:
        accepted = _codec_labels(entry.video_codecs)
        if codec is None:
            messages.append(f"We could not read the video format of this file. {label} accept {accepted} video.")
        elif codec not in _normalized(entry.video_codecs):
            messages.append(
                f"This video uses the {_codec_label(codec)} video format. "
                f"{label} accept {accepted} video, so export it again in one of those formats."
            )

    # Sound. A silent video (has_audio False) has nothing to check.
    if metadata.has_audio and entry.audio_codecs:
        audio = normalize_codec(metadata.audio_codec)
        accepted = _codec_labels(entry.audio_codecs)
        if audio is None:
            messages.append(f"We could not read the sound format of this video. {label} accept {accepted} sound.")
        elif audio not in _normalized(entry.audio_codecs):
            messages.append(
                f"The sound in this video uses the {_codec_label(audio)} format. "
                f"{label} accept {accepted} sound, so export it again with {accepted} sound."
            )

    # Length.
    duration = metadata.duration_seconds
    low, high = entry.min_duration_seconds, entry.max_duration_seconds
    if low is not None or high is not None:
        if not _readable(duration):
            messages.append(f"We could not read how long this video is. {label} need a video with a known length.")
        else:
            if high is not None and duration > high + 1e-6:
                messages.append(
                    f"This video is {format_duration(duration, round_up=True)} long. "
                    f"{label} can be at most {format_duration(high)} long."
                )
            if low is not None and duration < low - 1e-6:
                messages.append(
                    f"This video is {format_duration(duration)} long. "
                    f"{label} must be at least {format_duration(low)} long."
                )

    # File size.
    size = metadata.byte_size
    max_bytes = effective_max_bytes(entry)
    if max_bytes is not None or entry.min_bytes is not None:
        if not _readable(size):
            messages.append(f"We could not read the size of this video file. {label} need a file with a known size.")
        else:
            if max_bytes is not None and size > max_bytes:
                if entry.max_bytes_source:
                    # The platform states no limit; the number is PersonPress's own cap.
                    limit_sentence = f"PersonPress accepts {label} files up to {format_bytes(max_bytes)}."
                else:
                    limit_sentence = f"{label} accept files up to {format_bytes(max_bytes)}."
                messages.append(f"This video file is {_size_beyond(size, max_bytes)}. {limit_sentence}")
            if entry.min_bytes is not None and size < entry.min_bytes:
                messages.append(
                    f"This video file is {_size_beyond(size, entry.min_bytes)}. "
                    f"{label} need a file of at least {format_bytes(entry.min_bytes)}."
                )

    # Shape and size in pixels.
    width, height = metadata.width, metadata.height
    has_pixel_rules = any(
        v is not None
        for v in (
            entry.min_aspect_ratio, entry.max_aspect_ratio, entry.min_width,
            entry.max_width, entry.min_height, entry.max_height,
        )
    )
    if has_pixel_rules:
        if not _readable(width) or not _readable(height):
            messages.append(f"We could not read the size of this video in pixels. {label} need a video with a known size.")
        else:
            messages.extend(_shape_messages(entry, int(width), int(height)))

    # Frame rate.
    fps = metadata.frame_rate
    low_f, high_f = entry.min_frame_rate, entry.max_frame_rate
    if low_f is not None or high_f is not None:
        if not _readable(fps):
            messages.append(f"We could not read the frame rate of this video. {label} need a video with a known frame rate.")
        else:
            too_low = low_f is not None and fps < low_f - FRAME_RATE_TOLERANCE
            too_high = high_f is not None and fps > high_f + FRAME_RATE_TOLERANCE
            if too_low or too_high:
                if low_f is not None and high_f is not None:
                    allowed = f"{_number(low_f)} to {_number(high_f)} frames per second"
                elif high_f is not None:
                    allowed = f"at most {_number(high_f)} frames per second"
                else:
                    allowed = f"at least {_number(low_f)} frames per second"
                messages.append(f"This video plays at {_number(fps, 3)} frames per second. {label} need {allowed}.")
    return messages


def _shape_messages(entry: VideoConstraints, width: int, height: int) -> list[str]:
    label = entry.label
    messages: list[str] = []
    ratio = width / height
    size = f"{width:,} by {height:,} pixels"
    low, high = entry.min_aspect_ratio, entry.max_aspect_ratio
    if low is not None and high is not None and low == high:
        if abs(ratio - low) > ASPECT_RATIO_TOLERANCE * low:
            messages.append(
                f"This video is {size}, a {_shape(ratio)} {_ratio_words(ratio)} shape. "
                f"{label} need a {_shape(low)} {_ratio_words(low)} video."
            )
    else:
        if high is not None and ratio > high * (1 + ASPECT_RATIO_TOLERANCE):
            messages.append(
                f"This video is {size}, too wide for {label}. "
                f"They accept shapes up to {_ratio_words(high)} (width to height)."
            )
        if low is not None and ratio < low * (1 - ASPECT_RATIO_TOLERANCE):
            messages.append(
                f"This video is {size}, too tall for {label}. "
                f"They accept shapes down to {_ratio_words(low)} (width to height)."
            )
    if entry.min_width is not None and width < entry.min_width:
        messages.append(f"This video is {width:,} pixels wide. {label} need at least {entry.min_width:,} pixels wide.")
    if entry.max_width is not None and width > entry.max_width:
        messages.append(f"This video is {width:,} pixels wide. {label} accept at most {entry.max_width:,} pixels wide.")
    if entry.min_height is not None and height < entry.min_height:
        messages.append(f"This video is {height:,} pixels tall. {label} need at least {entry.min_height:,} pixels tall.")
    if entry.max_height is not None and height > entry.max_height:
        messages.append(f"This video is {height:,} pixels tall. {label} accept at most {entry.max_height:,} pixels tall.")
    return messages


# ---------------------------------------------------------------------------
# API payload (delivered like media_limits, on the post-format state)
# ---------------------------------------------------------------------------


def video_limits_payload(platform, post_format) -> Optional[dict]:
    """The ``video_limits`` payload for a leg, or None when the pair takes no video.

    Numbers come straight from the map so the frontend never copies them;
    codec names are normalized; ``summary`` is the plain wording the upload
    control shows up front (one line per enforced rule family).
    """
    entry = video_constraints(platform, post_format)
    if entry is None:
        return None
    return {
        "label": entry.label,
        "containers": sorted(entry.containers),
        "container_summary": _container_labels(entry.containers),
        "video_codecs": sorted(_normalized(entry.video_codecs)),
        "audio_codecs": sorted(_normalized(entry.audio_codecs)),
        "min_duration_seconds": entry.min_duration_seconds,
        "max_duration_seconds": entry.max_duration_seconds,
        "min_bytes": entry.min_bytes,
        "max_bytes": effective_max_bytes(entry),
        "min_aspect_ratio": entry.min_aspect_ratio,
        "max_aspect_ratio": entry.max_aspect_ratio,
        "recommended_aspect_ratio": (
            f"{entry.recommended_aspect_ratio[0]}:{entry.recommended_aspect_ratio[1]}"
            if entry.recommended_aspect_ratio
            else None
        ),
        "min_width": entry.min_width,
        "max_width": entry.max_width,
        "min_height": entry.min_height,
        "max_height": entry.max_height,
        "min_frame_rate": entry.min_frame_rate,
        "max_frame_rate": entry.max_frame_rate,
        "complete": entry.complete,
        "summary": requirements_summary(entry),
    }


# ---------------------------------------------------------------------------
# Upload rules for a user-provided Video Asset (Story 29.2)
# ---------------------------------------------------------------------------
#
# The upload accepts what the server can verify from byte ranges without
# processing: MP4 and MOV (ISO BMFF / QuickTime). WEBM and MPEG-TS are allowed
# by X only and are not accepted for upload in this story. A format's own
# rules (containers, codecs, size, length) are still checked per format by
# ``validate_video``; these are only the gate for storing a file at all.

VIDEO_UPLOAD_CONTAINERS = frozenset({"mp4", "mov"})
# MIME type the browser reports -> the container it names.
VIDEO_UPLOAD_MIME_TYPES: Mapping[str, str] = MappingProxyType(
    {"video/mp4": "mp4", "video/quicktime": "mov"}
)
VIDEO_UPLOAD_EXTENSIONS: Mapping[str, str] = MappingProxyType(
    {".mp4": "mp4", ".mov": "mov"}
)
# Videos (pending plus ready) one Campaign may hold at a time.
VIDEO_ASSETS_MAX_PER_CAMPAIGN = 5


def largest_complete_max_bytes() -> Optional[int]:
    """The largest ``max_bytes`` among complete registered entries, or None."""
    # An app-cap entry (Story 29.6) never inflates the upload cap it was derived from.
    sizes = [
        c.max_bytes for c in VIDEO_CONSTRAINTS.values()
        if c.complete and c.max_bytes and not c.max_bytes_source
    ]
    return max(sizes) if sizes else None


def video_upload_max_bytes(configured: Optional[int] = None) -> int:
    """The server-side cap on one uploaded video.

    Derived from the largest complete constraint, bounded by the configured
    setting (``VIDEO_UPLOAD_MAX_BYTES``) or ``VIDEO_UPLOAD_DEFAULT_MAX_BYTES``.
    """
    bound = configured if configured and configured > 0 else VIDEO_UPLOAD_DEFAULT_MAX_BYTES
    largest = largest_complete_max_bytes()
    return min(bound, largest) if largest else bound


def effective_max_bytes(entry: VideoConstraints) -> Optional[int]:
    """The file size limit actually enforced for ``entry`` (Story 29.6).

    The platform's documented ``max_bytes``; for an app-cap entry (Meta states
    no maximum for Facebook Reels or video Stories) the live upload cap, so the
    upload and the fit check use one number whatever ``VIDEO_UPLOAD_MAX_BYTES`` says.
    """
    if not entry.max_bytes_source:
        return entry.max_bytes
    try:
        from app.core.config import settings  # lazy: this module stays import-light

        configured = getattr(settings, "VIDEO_UPLOAD_MAX_BYTES", None)
    except Exception:  # pragma: no cover - settings unavailable
        configured = None
    return video_upload_max_bytes(configured)


def upload_container_summary() -> str:
    """Plain wording for the accepted upload file types ("MP4 or MOV file")."""
    return _container_labels(VIDEO_UPLOAD_CONTAINERS)


def video_metadata_from_meta(meta: Optional[dict]) -> Optional[VideoMetadata]:
    """Rebuild ``VideoMetadata`` from a ready video ``media_items.meta`` (Story 29.2), else None.

    Stories 29.3 to 29.11 call this, then ``validate_video``, in the review
    state and in the publish and schedule gate, never at fire time, so the
    stored facts are the ones that were verified.
    """
    if not isinstance(meta, dict) or meta.get("status") != "ready":
        return None
    return VideoMetadata(
        duration_seconds=meta.get("duration_seconds"),
        width=meta.get("width"),
        height=meta.get("height"),
        container=meta.get("container"),
        video_codec=meta.get("video_codec"),
        audio_codec=meta.get("audio_codec"),
        frame_rate=meta.get("frame_rate"),
        byte_size=meta.get("byte_size"),
        has_audio=bool(meta.get("has_audio", False)),
    )
