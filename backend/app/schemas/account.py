from typing import Annotated, Optional

from pydantic import BaseModel, EmailStr, Field


class DeleteAccountRequest(BaseModel):
    email: EmailStr
    # None for an account without a password (Google sign-in only).
    password: Optional[Annotated[str, Field(max_length=128)]] = None


class AccountMeResponse(BaseModel):
    email: str
    has_password: bool


class DeleteAccountResponse(BaseModel):
    redirect_url: str
