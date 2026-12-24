import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints


class AgentTokenCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    scope: Literal["draft", "full"] = "draft"
    #: Days until the token stops working; null means no expiry.
    expires_in_days: Optional[Literal[30, 90, 365]] = 90


class AgentTokenResponse(BaseModel):
    """One access token. The hash and the raw token are never part of it."""

    id: uuid.UUID
    name: str
    token_prefix: str
    scope: str
    expires_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    last_used_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class AgentTokenCreateResponse(AgentTokenResponse):
    #: The raw token, returned only by the create call.
    token: Annotated[str, Field(repr=False)]


class AgentTokenListResponse(BaseModel):
    items: list[AgentTokenResponse]
