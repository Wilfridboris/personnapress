import re
import uuid
from datetime import datetime
from typing import Annotated, Optional

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.core.html_sanitize import is_allowed_image_src

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _without_nul(value: str) -> str:
    """The database cannot store this character."""
    if "\x00" in value:
        raise ValueError("must not contain a NUL character")
    return value


Text = Annotated[str, AfterValidator(_without_nul)]


class ArticlePatch(BaseModel):
    title: Optional[Text] = Field(None, max_length=500)
    html: Optional[Text] = Field(None, max_length=500_000)
    excerpt: Optional[Text] = Field(None, max_length=1_000)
    meta_description: Optional[Text] = Field(None, max_length=500)
    tags: Optional[list[Text]] = None
    category: Optional[Text] = Field(None, max_length=200)
    author: Optional[Text] = Field(None, max_length=200)
    slug: Optional[str] = Field(None, max_length=60)
    status: Optional[str] = Field(None)
    featured_image_url: Optional[Text] = Field(None, max_length=1000)
    featured_image_alt: Optional[Text] = Field(None, max_length=500)
    #: The ``text_version`` of the text this save changes: 409 ARTICLE_CHANGED_ELSEWHERE when it is not
    #: the stored one any more. Without it nothing is compared.
    base_text_version: Optional[str] = Field(None, max_length=64)

    @field_validator("title", "excerpt", "meta_description", "category", "author", "featured_image_alt", mode="before")
    @classmethod
    def strip_text(cls, v: object) -> object:
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v

    @field_validator("slug", mode="before")
    @classmethod
    def strip_slug(cls, v: object) -> object:
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v

    @field_validator("slug", mode="after")
    @classmethod
    def validate_slug(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not _SLUG_RE.match(v):
            raise ValueError(
                "Slug must contain only lowercase letters, digits, and hyphens "
                "(no leading/trailing hyphens, no consecutive hyphens)."
            )
        return v

    @field_validator("status", mode="after")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in ("published", "hidden"):
            raise ValueError("status must be 'published' or 'hidden'.")
        return v

    @field_validator("featured_image_url", mode="after")
    @classmethod
    def validate_featured_image_url(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not is_allowed_image_src(v):
            raise ValueError("featured_image_url must be a URL from this application's storage.")
        return v


class ArticleCreate(BaseModel):
    """An article written directly in Blog."""

    client_id: uuid.UUID
    title: Text = Field(max_length=500)
    html: Optional[Text] = Field(None, max_length=500_000)

    @field_validator("title")
    @classmethod
    def title_not_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("title must not be empty")
        return v


class ArticleSchedule(BaseModel):
    scheduled_at: AwareDatetime


class ArticleListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    title: str
    status: str
    published_at: datetime
    updated_at: datetime
    # Story 36-1a: the time of a scheduled (hidden) article, and null until the
    # first publication. ``published_at`` is only a real date after that.
    scheduled_at: Optional[datetime] = None
    first_published_at: Optional[datetime] = None
    # Why it lost its time (``UnscheduledReason``), null when it did not.
    unscheduled_reason: Optional[str] = None
    origin: str
    campaign_id: Optional[uuid.UUID] = None
    # Story 34-25: the Blog list thumbnail.
    featured_image_url: Optional[str] = None
    featured_image_alt: Optional[str] = None


class ArticleListRow(ArticleListItem):
    """A Blog list row: the article plus its "View live" link (Story 34-25).

    ``live_url`` is the WordPress or WordPress.com URL recorded for the
    article's Campaign while the article is published, else None.
    ``campaign_status`` is None without a Campaign: a scheduled article waits
    while it is ``pending_approval``.
    """

    live_url: Optional[str] = None
    campaign_status: Optional[str] = None


class ArticleListResponse(BaseModel):
    items: list[ArticleListItem]
    total: int


class ArticleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    client_id: uuid.UUID
    campaign_id: Optional[uuid.UUID]
    slug: str
    title: str
    html: str
    excerpt: Optional[str]
    meta_description: Optional[str]
    featured_image_url: Optional[str]
    featured_image_alt: Optional[str]
    author: Optional[str]
    tags: Optional[list]
    category: Optional[str]
    status: str
    reading_time_minutes: int
    published_at: datetime
    scheduled_at: Optional[datetime] = None
    first_published_at: Optional[datetime] = None
    unscheduled_reason: Optional[str] = None
    origin: str
    created_at: datetime
    updated_at: datetime


class ArticleDetail(ArticleResponse):
    """One article in the app's own routes, with the status of its Campaign (None without one).

    ``text_version`` changes with the text and the featured image only (``articles.text_version``).
    """

    campaign_status: Optional[str] = None
    text_version: str


class RevisionListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    revision_number: int
    source: str
    created_at: datetime


class RevisionListResponse(BaseModel):
    items: list[RevisionListItem]


class RevisionDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    revision_number: int
    title: str
    html: str
    excerpt: Optional[str]
    meta_description: Optional[str]
    tags: Optional[list]
    category: Optional[str]
    author: Optional[str]
    source: str
    created_at: datetime


class PublishHeadlessResponse(BaseModel):
    article_id: uuid.UUID
    slug: str
    status: str
