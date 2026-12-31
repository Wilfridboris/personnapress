import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, field_validator

#: A stored time (naive UTC) that says so in the answer: it ends in "Z".
UtcTime = Annotated[datetime, AfterValidator(lambda at: at if at.tzinfo else at.replace(tzinfo=timezone.utc))]


class PublishJobInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    attempt_count: int
    error_details: Optional[str]
    status: str


_BLOG_HTML_MAX = 200_000
_SOCIAL_POST_MAX = 5_000
_BLOG_TITLE_MAX = 300


class CampaignPatch(BaseModel):
    blog_html: Optional[str] = Field(None, max_length=_BLOG_HTML_MAX)
    x_post: Optional[str] = Field(None, max_length=_SOCIAL_POST_MAX)
    linkedin_post: Optional[str] = Field(None, max_length=_SOCIAL_POST_MAX)
    instagram_caption: Optional[str] = Field(None, max_length=_SOCIAL_POST_MAX)
    facebook_post: Optional[str] = Field(None, max_length=_SOCIAL_POST_MAX)
    threads_post: Optional[str] = Field(None, max_length=_SOCIAL_POST_MAX)
    # Rewrites the blog's first H1 (or inserts one); the router sanitises after.
    blog_title: Optional[str] = Field(None, max_length=_BLOG_TITLE_MAX)


class CampaignCreate(BaseModel):
    client_id: uuid.UUID
    brain_dump: str = Field(min_length=20, max_length=10000)
    target_keyword: Optional[str] = Field(default=None, max_length=200)
    target_audience: Optional[str] = Field(default=None, max_length=500)
    secondary_keywords: Optional[str] = Field(default=None, max_length=500)
    campaign_type: Literal["blog_full", "social_only"] = "blog_full"
    skip_image: bool = False
    target_word_count: Optional[Literal["300-500", "600-1000", "1500-2500"]] = None
    article_template: Optional[Literal["standard", "how-to", "listicle", "thought-leadership"]] = None
    generation_mode: Optional[Literal["generate", "assist"]] = None

    @field_validator("brain_dump", mode="before")
    @classmethod
    def strip_brain_dump(cls, v: str) -> str:
        return v.strip() if isinstance(v, str) else v

    @field_validator("target_keyword", "target_audience", "secondary_keywords", mode="before")
    @classmethod
    def strip_optional_text(cls, v: object) -> object:
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v


class CampaignListPost(BaseModel):
    """One post on a Content list row (Story 34-25).

    ``status`` is the stored post status. ``scheduled_at`` is the time of the
    scheduled run this post is in (Story 36-6a); ``published_at`` and
    ``permalink`` are set only once it is published. ``sent_at`` is set only for a
    platform in ``unknown_result_platforms``: when it was sent to the platform, which
    never answered. It is not a publish time.
    """

    platform: str
    post_format: str
    status: Literal["pending", "published", "failed"]
    permalink: Optional[str] = None
    published_at: Optional[datetime] = None
    scheduled_at: Optional[datetime] = None
    sent_at: Optional[UtcTime] = None


class CampaignThumbnail(BaseModel):
    """The row thumbnail: an image with its URL, or a video tile (no poster, its duration)."""

    kind: Literal["image", "video"]
    url: Optional[str] = None
    alt: Optional[str] = None
    duration_seconds: Optional[float] = None


class CampaignResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    client_id: uuid.UUID
    client_name: Optional[str] = None
    generation_job_status: Optional[str] = None
    published_platforms: list[str] = Field(default_factory=list)
    brain_dump: str
    blog_html: Optional[str]
    x_post: Optional[str]
    linkedin_post: Optional[str]
    instagram_caption: Optional[str] = None
    facebook_post: Optional[str] = None
    threads_post: Optional[str] = None
    image_url: Optional[str]
    image_alt: Optional[str] = None
    status: str
    voice_score: Optional[dict]
    rejection_reason: Optional[str]
    scheduled_at: Optional[datetime]
    image_regen_count: int
    campaign_type: Literal["blog_full", "social_only"] = "blog_full"
    skip_image: bool = False
    github_pr_url: Optional[str] = None
    roadmap_id: Optional[uuid.UUID] = None
    target_word_count: Optional[str] = None
    article_template: Optional[str] = None
    generation_mode: Optional[str] = None
    origin: Optional["CampaignOrigin"] = None
    # Connected social platforms the user removed from this Campaign (Story
    # 34-20); every publish path skips them. Empty means all included.
    excluded_platforms: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    @field_validator("excluded_platforms", mode="before")
    @classmethod
    def _excluded_list(cls, value):
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value if isinstance(item, str)]
        return []

    @field_validator("origin", mode="before")
    @classmethod
    def _origin_or_none(cls, value):
        # Only a stored origin object is shown; anything else (an unknown type,
        # a legacy value) reads as a normal Campaign.
        if isinstance(value, dict) and value.get("type") in ORIGIN_TYPES:
            return value
        if isinstance(value, BaseModel):
            return value
        return None


#: Origin types shown to the frontend: a clip (Story 31.10) or the user's own media (batch 10).
ORIGIN_TYPES = ("clip", "media")


class CampaignOrigin(BaseModel):
    """Where a Campaign came from: a clip (Story 31.10) or "Post my media" (batch 10)."""

    model_config = ConfigDict(extra="ignore")

    type: Literal["clip", "media"]
    clip_id: Optional[uuid.UUID] = None
    recording_id: Optional[uuid.UUID] = None
    title: Optional[str] = None
    copy_job_id: Optional[uuid.UUID] = None
    # The platforms that get a post (clip since 31.12, media) and, for media,
    # how many files were posted.
    platforms: Optional[list[str]] = None
    item_count: Optional[int] = None


CampaignResponse.model_rebuild()


class ScheduleRun(BaseModel):
    """One waiting run of a Campaign's schedule (Story 36-6a)."""

    scheduled_at: UtcTime
    # As ``scheduled_platforms``: [] means every connected platform, None not known.
    platforms: Optional[list[str]] = None


class CampaignDetailResponse(CampaignResponse):
    publish_job: Optional[PublishJobInfo] = None
    article_id: Optional[uuid.UUID] = None
    article_slug: Optional[str] = None
    # "published" or "hidden"; the time is set only while it waits to go out.
    # ``scheduled_at`` is the social posts' time (Story 36-1a).
    article_status: Optional[str] = None
    article_scheduled_at: Optional[datetime] = None
    # Why its Blog lost its time (``UnscheduledReason``), None when it did not.
    article_unscheduled_reason: Optional[str] = None
    # Platforms the waiting scheduled publishes will post to, over all of them; [] means
    # all connected platforms, None means not scheduled or not known.
    scheduled_platforms: Optional[list[str]] = None
    # Story 36-6a: every publish that waits for its time, the next one first. ``scheduled_at``
    # is the time of the first. Empty when nothing waits.
    schedule_runs: list[ScheduleRun] = Field(default_factory=list)
    # Story 36-6a: while a run waits, whether the Campaign's Blog goes live with the first post that
    # goes out. False: it stays out, because somebody chose so, it has a time of its own
    # (``article_scheduled_at``), it is live already or there is none. None: no post waits.
    with_blog: Optional[bool] = None
    # The platforms whose posts are being published right now, one whose video is processed or whose
    # retry has not run yet included. Empty when no publish is open.
    publishing_platforms: list[str] = Field(default_factory=list)
    # Story 34-23: the plain reason the last publish failed as a whole (the
    # job's ``general`` or ``error`` result, not one platform's); None otherwise.
    publish_failure_reason: Optional[str] = None
    # Story 36-8a: platforms whose last post may be live, over every finished
    # publish. The page offers both ways out for each: "It is live"
    # (publish/confirm-live) and "Post again anyway" (publish/retry). Empty while
    # a publish runs. One that was removed from the Campaign can be in it, and
    # can only be confirmed.
    unknown_result_platforms: list[str] = Field(default_factory=list)
    # The platforms that failed, also those of runs that ended while others wait (Story 36-6a).
    # Blog platforms too. None that is out, was removed, or may be live.
    failed_platforms: list[str] = Field(default_factory=list)


class CampaignListItem(CampaignResponse):
    """A GET /campaigns row (Story 34-25).

    The derived ``title``, its ``source``, the first publish time (never
    ``updated_at``), one entry per post the row shows, and the thumbnail.
    ``build_campaign_responses`` also feeds the Dashboard, whose schema
    declares plain ``CampaignResponse``, so these fields are not sent there.
    """

    title: str = ""
    source: Literal["clip", "plan", "media", "notes"] = "notes"
    published_at: Optional[datetime] = None
    posts: list[CampaignListPost] = Field(default_factory=list)
    thumbnail: Optional[CampaignThumbnail] = None
    # The Campaign's Blog article and its own time (Story 36-1a).
    article_id: Optional[uuid.UUID] = None
    article_status: Optional[str] = None
    article_scheduled_at: Optional[datetime] = None
    # Story 36-8a, as on the Campaign itself: a post of these platforms reads "failed" in
    # ``posts`` but may be live.
    unknown_result_platforms: list[str] = Field(default_factory=list)
    # As on the Campaign itself: ``posts`` has no blog platform, and no failure of a whole publish.
    failed_platforms: list[str] = Field(default_factory=list)
    publish_failure_reason: Optional[str] = None


class CampaignListResponse(BaseModel):
    items: list[CampaignListItem]
    total: int


class CampaignCreateResponse(BaseModel):
    campaign_id: uuid.UUID
    job_id: uuid.UUID


class SetPostFormatRequest(BaseModel):
    post_format: str


class PostValidation(BaseModel):
    """Phase 1 pre-publish validation result for one post leg (Story 27.8).

    ``valid`` is True when the leg has no business-rule violations; ``messages``
    lists plain-language violations when it is False.
    """
    valid: bool
    messages: list[str]
    # Non-blocking notes (FN-8): shown on the readiness panel, never block
    # publishing and never change ``valid``.
    warnings: list[str] = []


class MediaLimits(BaseModel):
    """Inclusive media count range for a media format (Story 28.2).

    Read from ``platform_limits.media_count_range``; the frontend renders the
    count indicator from this and never hardcodes a range.
    """
    min_items: int
    max_items: int
    # Per-image text limit and note (Story 28.3). Instagram Carousel publishes
    # per-image text as alt text capped at 1,000 characters; other formats use
    # the platform text limit and carry no note.
    slide_caption_max_chars: Optional[int] = None
    slide_caption_hint: Optional[str] = None
    # Image-only formats (Stories, Story 28.6): the platform shows no caption
    # and no per-image text. The editor shows ``text_note`` instead of the text
    # fields and validation reports any stored text rather than dropping it.
    text_supported: bool = True
    text_note: Optional[str] = None


class VideoLimits(BaseModel):
    """Video rules for a leg's format (Story 29.1), from the constraint-map.

    Built by ``video_constraints.video_limits_payload``; the upload control
    (Story 29.2) shows ``summary`` and the numbers up front and never keeps its
    own copy. ``complete`` is False while the format's rules are not all known
    (the format stays blocked until they are). ``None`` numbers are not enforced.
    """
    label: str
    containers: list[str]
    container_summary: str
    video_codecs: list[str]
    audio_codecs: list[str]
    min_duration_seconds: Optional[float] = None
    max_duration_seconds: Optional[float] = None
    min_bytes: Optional[int] = None
    max_bytes: Optional[int] = None
    min_aspect_ratio: Optional[float] = None
    max_aspect_ratio: Optional[float] = None
    recommended_aspect_ratio: Optional[str] = None
    min_width: Optional[int] = None
    max_width: Optional[int] = None
    min_height: Optional[int] = None
    max_height: Optional[int] = None
    min_frame_rate: Optional[float] = None
    max_frame_rate: Optional[float] = None
    complete: bool
    summary: list[str]


class DocumentRenderInfo(BaseModel):
    """The rendered LinkedIn Document PDF for a document leg (Story 28.9).

    ``status`` is ``rendering`` (a job is drafting or rendering it), ``ready``
    (``url`` opens the PDF), or ``failed`` (``error`` says why, plainly; the
    user can try again). ``stale`` is True when the slides changed after the
    PDF was made. ``replaced_characters`` counts characters the slide font
    cannot draw, which appear as a question mark.

    Story 28.10: ``published`` is True once the Document post is live on
    LinkedIn, with ``permalink`` its LinkedIn link; ``publish_error`` is the
    plain reason the last publish failed (None otherwise).
    """
    status: str
    url: Optional[str] = None
    page_count: Optional[int] = None
    slide_count: Optional[int] = None
    byte_size: Optional[int] = None
    rendered_at: Optional[str] = None
    error: Optional[str] = None
    stale: bool = False
    # Story 28.11: the plain sentence to show when ``stale`` is True, so the
    # Approval Gate reads it from the API instead of keeping its own copy.
    stale_message: Optional[str] = None
    replaced_characters: int = 0
    # The Client name drawn on the PDF's cover and footer, or None (an older
    # PDF, or a name the font cannot draw), so the slide preview matches it.
    client_name: Optional[str] = None
    published: bool = False
    permalink: Optional[str] = None
    publish_error: Optional[str] = None


class RegenerateDocumentRequest(BaseModel):
    """``redraft`` True drafts new slides first; False re-renders the current slides."""
    redraft: bool = False


class PublishActivity(BaseModel):
    """Where a leg's durable video publish stands (Story 29.3).

    ``phase``: uploading, processing, published, failed, or timed_out.
    ``percent`` is set while uploading (and while processing when the platform
    reports one); ``reason`` is the plain failure reason; ``next_check_at`` is
    when the processing check runs next (UTC ISO). ``in_flight`` is true while
    uploading or processing, the only states the UI polls for.
    """

    phase: Literal["uploading", "processing", "published", "failed", "timed_out"]
    in_flight: bool = False
    percent: Optional[int] = None
    reason: Optional[str] = None
    next_check_at: Optional[str] = None


class CampaignPostFormatState(BaseModel):
    platform: str
    post_format: str
    available_formats: list[str]
    locked: bool
    # Rich-format drafting (Story 27.7). ``content`` is the validated per-format
    # shape (ThreadContent/PollContent) once drafted, ``status`` the leg status,
    # and ``job_id`` the in-flight format_generation job to poll, when one exists.
    content: Optional[dict] = None
    status: Optional[str] = None
    job_id: Optional[uuid.UUID] = None
    # Pre-publish format validation (Story 27.8). Additive and non-destructive:
    # the Approval Gate reads it for inline feedback; publish is the hard gate.
    validation: Optional[PostValidation] = None
    # Ordered media selection (Story 28.2): media_item id strings in post order,
    # the count range for a media format (None otherwise), and whether the
    # dispatcher can publish this format yet.
    media_refs: list[str] = Field(default_factory=list)
    media_limits: Optional[MediaLimits] = None
    # Video rules for the active format (Story 29.1): set for every pair in the
    # video constraint-map (today the Instagram and Facebook Story legs, which
    # may take a video; Reel and Video legs once selectable), None otherwise.
    # On a Story leg it applies only when the selected item is a video: an
    # image Story keeps the image rules in media_limits and ignores this field.
    video_limits: Optional[VideoLimits] = None
    publish_ready: bool = True
    # Formats the dispatcher can publish today for this platform (a subset of
    # available_formats), so the UI can mark the others "Publishing soon".
    publishable_formats: list[str] = Field(default_factory=list)
    # LinkedIn Document PDF state (Story 28.9); None for every other format.
    document: Optional[DocumentRenderInfo] = None
    # Durable video publish state (Story 29.3); None when nothing to report.
    publish_activity: Optional[PublishActivity] = None
    # The media title a LinkedIn Video leg will send (Story 29.11), for the
    # Approval Gate preview; None for every other leg.
    video_title: Optional[str] = None
    # Story 34-20: False when the user removed this platform from the
    # Campaign (every publish path skips it).
    included: bool = True
    # Story 34-20: the limits of every publishable format of this platform,
    # so the destination card builds each format's hint from the backend.
    format_limits: list["FormatLimits"] = Field(default_factory=list)
    # Story 34-23: where the published post lives and when it went out
    # (from the leg), and the plain reason the last publish of this post
    # failed (the leg's recorded reason, or the last publish job's result in
    # plain copy); None when the post did not fail.
    permalink: Optional[str] = None
    published_at: Optional[datetime] = None
    publish_error: Optional[str] = None
    # Story 34-24: the Campaign status after this request. A content edit to
    # an Approved Campaign returns it to ``pending_approval`` (Decision D5).
    campaign_status: Optional[str] = None
    # Story 36-8a: the cover image of the video (a pool image id), the frame it
    # came from, and the Trial Reel choice; whether this platform and format
    # take a cover; and whether the published post went out without its cover.
    cover_media_id: Optional[str] = None
    cover_offset_ms: Optional[int] = None
    trial: Optional[Literal["manual", "auto"]] = None
    takes_cover: bool = False
    cover_left_out: bool = False
    # Story 32-5: published on YouTube, which was still processing the video when we stopped asking.
    still_processing: bool = False
    # Story 32-6, YouTube only. What YouTube was told about children, once the Short is out or its outcome is
    # unknown. And a video that YouTube refused: the one on the post now, or the one the last failure is about.
    sent_made_for_kids: Optional[bool] = None
    refused_video: Optional["RefusedVideo"] = None


class RefusedVideo(BaseModel):
    """YouTube took this video and will not show it, so it cannot be sent again (Story 32-6)."""
    reason: str
    # False: the video was removed from the post or replaced since.
    on_post: bool


class PollLimitsInfo(BaseModel):
    """A platform's poll rules (from ``platform_limits.POLL_LIMITS``)."""
    min_options: int
    max_options: int
    max_question_chars: int
    max_option_chars: int
    # The duration a poll gets when the user gives none, in minutes.
    default_duration_minutes: int


class FormatLimits(BaseModel):
    """One publishable format's limits for the destination card hint (Story 34-20)."""
    post_format: str
    media_limits: Optional[MediaLimits] = None
    video_limits: Optional[VideoLimits] = None
    poll: Optional[PollLimitsInfo] = None
    # The most parts a Thread may have; None for every other format.
    max_parts: Optional[int] = None


CampaignPostFormatState.model_rebuild()


class SetInclusionRequest(BaseModel):
    """Add a connected platform to, or remove it from, a Campaign (Story 34-20)."""
    included: bool


class SetPostContentRequest(BaseModel):
    """Thread or Poll content written by the user (Story 34-20).

    The shape is checked by the format's content schema and the platform
    limits in the route, so the messages name the field plainly.
    """
    content: dict


class CampaignPostFormatsResponse(BaseModel):
    posts: list[CampaignPostFormatState]


class MediaItemResponse(BaseModel):
    """One Campaign media pool item (Story 28.2)."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    alt: Optional[str] = None
    media_type: str
    position: int
    created_at: datetime
    # Story 34-24: set by the alt text PATCH, the Campaign status after the
    # change (an alt text edit on an image a post uses sends an Approved
    # Campaign back to Needs review); None elsewhere.
    campaign_status: Optional[str] = None
    # Story 36-8a: set by the pool list, True for an image that only serves as
    # a video's cover (``video_cover.cover_only_ids``); None elsewhere.
    cover_only: Optional[bool] = None


class MediaItemListResponse(BaseModel):
    items: list[MediaItemResponse]


class MediaItemAltPatch(BaseModel):
    """Alt text for one Campaign pool image (Story 34-19). Empty clears it."""
    alt: str = Field(..., max_length=500)

    @field_validator("alt", mode="before")
    @classmethod
    def _strip_alt(cls, value):
        # Strip before the 500 limit runs, so surrounding spaces never count.
        return value.strip() if isinstance(value, str) else value


# Upper bound on one selection payload; every platform range is far below it.
_MEDIA_SELECTION_MAX_ITEMS = 50
_SLIDE_CAPTION_MAX = 5_000
_MEDIA_CAPTION_MAX = 70_000


class MediaSelectionItem(BaseModel):
    media_item_id: str = Field(..., min_length=1, max_length=64)
    caption: Optional[str] = Field(None, max_length=_SLIDE_CAPTION_MAX)


class SetMediaSelectionRequest(BaseModel):
    """Ordered media selection for one post (Story 28.2).

    ``items`` is the full ordered selection (it replaces the previous one).
    ``caption`` replaces the post caption when present; omitted keeps it.
    ``share_to_feed`` (Story 29.4, Reel legs only) replaces the Reel's choice to
    also show in the Feed; omitted keeps it. Ignored for every other format,
    but refused for a YouTube Short, as is a ``caption`` on its video.

    Story 36-8a, single-video posts only: ``cover_media_id`` (a JPEG of the
    Campaign's images), ``cover_offset_ms`` (the frame it came from) and
    ``trial`` (Instagram Reel). A field left out keeps its value, null clears
    it, and another video clears the cover. Another cover, or null, also clears
    a frame that is not sent with it.

    Story 32-5, YouTube Shorts only, where ``caption`` is the description:
    ``title``, ``visibility``, ``made_for_kids`` and ``altered_content``. A
    field left out keeps its value; null for ``made_for_kids`` takes the
    channel's own answer again. ``items`` left out keeps the video as it is, and
    nothing about it is checked (Story 32-6).
    """
    items: list[MediaSelectionItem] = Field(default_factory=list, max_length=_MEDIA_SELECTION_MAX_ITEMS)
    caption: Optional[str] = Field(None, max_length=_MEDIA_CAPTION_MAX)
    share_to_feed: Optional[bool] = None
    cover_media_id: Optional[str] = Field(None, max_length=64)
    # No bound here: the route answers with a plain sentence.
    cover_offset_ms: Optional[int] = None
    trial: Optional[Literal["manual", "auto"]] = None
    title: Optional[str] = Field(None, max_length=_MEDIA_CAPTION_MAX)
    visibility: Optional[Literal["public", "unlisted", "private"]] = None
    made_for_kids: Optional[StrictBool] = None
    altered_content: Optional[StrictBool] = None
