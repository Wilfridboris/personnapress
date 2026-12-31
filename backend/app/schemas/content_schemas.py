"""Per-format content-schema registry (Story 27.3).

The single versioned source of truth for what a Campaign post's ``content``
JSONB looks like per Post Format. One Pydantic v2 model per format (``feed``,
``thread``, ``poll``, and from Story 28.2 the shared carousel/multi-image
shape), keyed by the canonical ``PostFormat`` enum.

Producers call ``validate_content`` on write (parse through the model, return a
JSONB-safe dict). Readers call ``parse_content`` to recover the typed model.
Adding a field is a ``CONTENT_SCHEMA_VERSION`` bump plus a model edit, never an
ad-hoc key on ``content``.

Scope (per spec): these models enforce SHAPE and types only, plus basic
non-empty structural integrity. User-facing business rules (poll 2-to-4 option
count, duration bounds, per-post character limits) are Story 27.8's pre-publish
validation framework and are intentionally NOT enforced here.
"""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, StrictBool, field_validator, model_serializer

from app.db.repositories.models import PostFormat

# Bump this when a field is added to any content schema below. A field addition
# is a version bump plus a model edit, never an ad-hoc key on ``content``.
# Version history: 1 = feed, thread, poll (Story 27.3); 2 = carousel and
# multi_image share ``CarouselContent`` (Story 28.2); 3 = story uses
# ``StoryContent`` (Story 28.6).
CONTENT_SCHEMA_VERSION: int = 8
# 4 = document uses ``DocumentContent`` (Story 28.9): the AD-13 ``title, text``
# shape plus ordered ``slides`` rendered into the LinkedIn Document PDF.
# 5 = reel uses ``ReelContent`` (Story 29.4): a caption plus ``share_to_feed``.
# 6 = video uses ``VideoContent`` (Story 29.8): the Reel shape, post text in ``caption``.
# 7 = reel and video may hold a cover and reel a trial (Story 36-8a): see
# ``COVER_AND_TRIAL_KEYS``. The three keys are stored only when they are set.
# 8 = short uses ``ShortContent`` (Story 32-5): a title, a description and three choices.

# The optional keys of Story 36-8a. A post without a cover and a trial is stored
# exactly as version 6 stored it: old rows, seeds and new rows stay equal.
COVER_AND_TRIAL_KEYS: tuple[str, ...] = ("cover_media_id", "cover_offset_ms", "trial")


class UnsupportedFormatError(Exception):
    """Raised when a PostFormat has no registered content schema."""

    def __init__(self, post_format: PostFormat):
        self.post_format = post_format
        super().__init__(f"No content schema registered for post format {post_format.value}")


class FeedContent(BaseModel):
    """Feed post: a single body of text with an optional caption."""

    model_config = ConfigDict(extra="forbid")

    text: str
    caption: Optional[str] = None

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("text must not be empty")
        return v


class ThreadPost(BaseModel):
    """A single post within a thread."""

    model_config = ConfigDict(extra="forbid")

    text: str

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("text must not be empty")
        return v


class ThreadContent(BaseModel):
    """Thread: an ordered list of posts."""

    model_config = ConfigDict(extra="forbid")

    posts: list[ThreadPost]

    @field_validator("posts")
    @classmethod
    def posts_not_empty(cls, v: list[ThreadPost]) -> list[ThreadPost]:
        if not v:
            raise ValueError("posts must not be empty")
        return v


class PollContent(BaseModel):
    """Poll: a question, a list of option strings, and a duration in minutes."""

    model_config = ConfigDict(extra="forbid")

    question: str
    options: list[str]
    duration_minutes: int

    @field_validator("question")
    @classmethod
    def question_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("question must not be empty")
        return v

    @field_validator("options")
    @classmethod
    def options_not_empty(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("options must not be empty")
        for option in v:
            if not option or not option.strip():
                raise ValueError("options must not contain empty values")
        return v


class CarouselSlide(BaseModel):
    """One slide of a carousel or multi-image post.

    Index-aligned with the post's ``campaign_posts.media_refs``: slide ``i``
    describes media item ``media_refs[i]``. ``caption`` is optional.
    """

    model_config = ConfigDict(extra="forbid")

    caption: Optional[str] = None


class CarouselContent(BaseModel):
    """Carousel (Instagram) and multi-image (X, LinkedIn) post content.

    ``caption`` is the post text and may be empty (an image-only post).
    ``slides`` holds optional per-image captions, index-aligned with
    ``media_refs``. The ordered media selection itself lives in ``media_refs``,
    never in ``content``.
    """

    model_config = ConfigDict(extra="forbid")

    caption: str = ""
    slides: Optional[list[CarouselSlide]] = None


class StoryContent(CarouselContent):
    """Story content (Story 28.6), shared by every Story publisher.

    One key, ``story``, serves the Instagram image Story (28.6), the Facebook
    image Story (28.7), and later video Stories (Epic 29): the media itself
    lives in ``media_refs`` (exactly one item), never in ``content``.

    Stories publish the media only, so ``caption`` and ``slides[i].caption``
    must be empty to publish. They stay in the shape (inherited from
    ``CarouselContent``, so the media selection route and editor work
    unchanged) so any text a user wrote is reported by pre-publish validation
    ("Stories do not show a caption") instead of being silently dropped.
    """


class ReelContent(CarouselContent):
    """Reel content (Story 29.4, AD-13 ``text, caption?``), key ``reel``.

    ``caption`` is the Reel caption (Instagram: up to 2,200 characters, from
    ``platform_limits.HARD_LIMITS``) and may be empty. ``share_to_feed`` True
    (the default) shows the Reel in the Feed and Reels tabs, False only in the
    Reels tab. The one video lives in ``media_refs``, never in ``content``.
    ``slides`` is inherited so the shared media selection route works; a Reel
    stores none and publishes no per-item text. Facebook Reels (29.6) reuse
    this model.

    Story 36-8a: ``cover_media_id`` is a JPEG of the Campaign's image pool,
    ``cover_offset_ms`` the video frame it came from, and ``trial`` shares the
    Reel as an Instagram Trial Reel. Which platform takes them is the media
    selection route's business; a value of None is left out of the stored dict.
    """

    share_to_feed: bool = True
    cover_media_id: Optional[str] = None
    cover_offset_ms: Optional[int] = None
    trial: Optional[Literal["manual", "auto"]] = None

    @field_validator("cover_media_id", mode="before")
    @classmethod
    def _usable_cover_id(cls, v):
        # A stored cover value nobody can use never blocks the post: it reads
        # as no cover. A trial is different: a wrong one is refused, so a
        # Trial Reel never goes out as a normal one.
        return v if isinstance(v, str) and v else None

    @field_validator("cover_offset_ms", mode="before")
    @classmethod
    def _usable_cover_offset(cls, v):
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None

    @model_serializer(mode="wrap")
    def _leave_out_unset_choices(self, handler) -> dict:
        data = handler(self)
        for key in COVER_AND_TRIAL_KEYS:
            if data.get(key) is None:
                data.pop(key, None)
        return data


class VideoContent(ReelContent):
    """Video-with-text content (Story 29.8, AD-13 ``text, caption?``), key ``video``.

    The X Video post (and later the LinkedIn Native Video, 29.9) is one video
    plus the post text, which lives in ``caption`` (X: up to
    ``platform_limits.HARD_LIMITS["x"]`` characters, counted the X way). It
    reuses the Reel shape so the shared media selection route, the format
    switch seed and the leg video picker work unchanged; ``share_to_feed`` is
    stored as the unused default and never sent. It may hold a cover (X and
    LinkedIn), never a trial.
    """

    @field_validator("trial")
    @classmethod
    def trial_is_for_reels(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            raise ValueError("only a Reel can be a trial")
        return v


class ShortContent(CarouselContent):
    """A YouTube Short (Story 32-5), key ``short``.

    ``caption`` is the description, so the shared media selection route and the caption writer work
    unchanged; ``slides`` is inherited for the same reason and stays empty. The one video lives in
    ``media_refs``, never here.

    A draft may be incomplete: whether the title and the two texts fit YouTube, and whether the children's
    question has an answer, is ``pre_publish_validation``'s business. ``made_for_kids`` is None until the
    person answers it for this post; the channel's own answer stands in for it and is never copied here.
    """

    title: str = ""
    visibility: Literal["public", "unlisted", "private"] = "public"
    made_for_kids: Optional[StrictBool] = None
    altered_content: StrictBool = False


class DocumentSlide(BaseModel):
    """One slide of a LinkedIn Document (Story 28.9): a heading and its body."""

    model_config = ConfigDict(extra="forbid")

    title: str
    body: str = ""

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("slide title must not be empty")
        return v


class DocumentContent(BaseModel):
    """LinkedIn Document content (Story 28.9), key ``(linkedin, document)`` per AD-14.

    ``title`` is the document title (the cover page, and the ``content.media.title``
    LinkedIn shows on the post); ``text`` is the post commentary above the
    document; ``slides`` are rendered in order, one page each after the cover.
    The rendered PDF itself is never in ``content``: it is a ``media_items`` row
    (``media_type="document"``) referenced by the leg's ``media_refs``.
    """

    model_config = ConfigDict(extra="forbid")

    title: str
    text: str = ""
    slides: list[DocumentSlide]

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("title must not be empty")
        return v

    @field_validator("slides")
    @classmethod
    def slides_not_empty(cls, v: list[DocumentSlide]) -> list[DocumentSlide]:
        if not v:
            raise ValueError("slides must not be empty")
        return v


# The registry: canonical PostFormat -> its content model.
CONTENT_SCHEMAS: dict[PostFormat, type[BaseModel]] = {
    PostFormat.document: DocumentContent,
    PostFormat.feed: FeedContent,
    PostFormat.thread: ThreadContent,
    PostFormat.poll: PollContent,
    PostFormat.carousel: CarouselContent,
    PostFormat.multi_image: CarouselContent,
    PostFormat.story: StoryContent,
    PostFormat.reel: ReelContent,
    PostFormat.video: VideoContent,
    PostFormat.short: ShortContent,
}


def _model_for(post_format: PostFormat) -> type[BaseModel]:
    model = CONTENT_SCHEMAS.get(post_format)
    if model is None:
        raise UnsupportedFormatError(post_format)
    return model


def validate_content(post_format: PostFormat, data: dict) -> dict:
    """Validate ``data`` against the format's model and return a JSONB-safe dict.

    Raises ``UnsupportedFormatError`` for a format with no registered schema and
    lets Pydantic ``ValidationError`` propagate for shape/type violations.
    """
    model = _model_for(post_format)
    return model.model_validate(data).model_dump(mode="json")


def parse_content(post_format: PostFormat, data: dict) -> BaseModel:
    """Parse stored ``data`` back into the typed content model instance.

    Raises ``UnsupportedFormatError`` for a format with no registered schema and
    lets Pydantic ``ValidationError`` propagate for shape/type violations.
    """
    model = _model_for(post_format)
    return model.model_validate(data)
