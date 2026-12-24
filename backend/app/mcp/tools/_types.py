"""Argument types several tools share."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.mcp.caller import ApiError

ClientId = Annotated[UUID, Field(description="The Client's id, from list_clients.")]
CampaignId = Annotated[UUID, Field(description="The Campaign's id.")]
ArticleId = Annotated[UUID, Field(description="The Article's id, from list_articles.")]

SocialPlatform = Literal["x", "linkedin", "instagram", "facebook_page", "threads"]
#: What publish and schedule accept. GitHub Pages has its own route (publish_blog).
PublishPlatform = Literal[
    "x", "linkedin", "instagram", "facebook_page", "threads", "wordpress", "wordpress-com", "webflow"
]
Social = Annotated[SocialPlatform, Field(description="Which platform's post.")]
Page = Annotated[int, Field(ge=1, le=1000, description="Page number, from 1.")]
PageSize = Annotated[int, Field(ge=1, le=50, description="Items per page, 50 at most.")]
WaitSeconds = Annotated[
    int, Field(ge=0, le=25, description="Wait up to this many seconds for it to finish before answering. 25 at most.")
]

WAIT_FOR_JOB = "Call get_job with this job_id and wait_seconds 25, and repeat until it is complete or failed."


def require_timezone(value: datetime) -> str:
    if value.tzinfo is None:
        raise ApiError(
            "INVALID_INPUT", "Give the time with its timezone, such as 2027-01-15T09:00:00+01:00.", status=422
        )
    return value.isoformat()
