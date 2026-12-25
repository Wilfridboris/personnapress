import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

from app.services.oauth_apps import RedirectPlace

ConsentState = Literal[
    "ready",
    "invalid",
    "expired",
    "connected",
    "signed_out",
    "sign_in_again",
    "verify_email",
    "finish_setup",
]


class ClaimResponse(BaseModel):
    #: What this browser keeps in its cookie from now on.
    key: Annotated[str, Field(repr=False)]


class ConsentRequest(BaseModel):
    """What the consent page shows. The app and the account are set only when ``state`` is ready."""

    state: ConsentState
    #: Which request this is about, so a page never shows what became of another one.
    request_id: Optional[uuid.UUID] = None
    #: Seconds until an open request ends.
    expires_in: Optional[int] = None
    app_name: Optional[str] = None
    redirect: Optional[RedirectPlace] = None
    #: Also with ``verify_email``.
    email: Optional[str] = None


class AllowRequest(BaseModel):
    """The person's yes, with what the page showed, so a page left open answers for nothing else."""

    request_id: uuid.UUID
    email: Annotated[str, Field(max_length=320)]
    level: Literal["draft", "full"]


class CancelRequest(BaseModel):
    request_id: uuid.UUID


class DecisionResponse(BaseModel):
    #: The app's address with our answer. It holds the code.
    redirect_to: Annotated[str, Field(repr=False)]


class ConnectedAppResponse(BaseModel):
    id: uuid.UUID
    name: Optional[str] = None
    redirect: RedirectPlace
    scope: str
    created_at: datetime
    last_used_at: Optional[datetime] = None
    #: Not used for 90 days, so it has no access.
    expired: bool


class ConnectedAppListResponse(BaseModel):
    items: list[ConnectedAppResponse]
