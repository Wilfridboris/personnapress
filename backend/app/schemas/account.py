from typing import Annotated, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.auth import BCRYPT_MAX_BYTES


class DeleteAccountRequest(BaseModel):
    email: EmailStr
    # None for an account without a password (Google sign-in only).
    password: Optional[Annotated[str, Field(max_length=128)]] = None


class AccountMeResponse(BaseModel):
    email: str
    has_password: bool


class DeleteAccountResponse(BaseModel):
    redirect_url: str


class ChangePasswordRequest(BaseModel):
    current_password: Annotated[str, Field(min_length=1, max_length=128)]
    new_password: Annotated[str, Field(min_length=8, max_length=128)]

    @field_validator("new_password")
    @classmethod
    def password_fits_bcrypt(cls, v: str) -> str:
        # Same rule as ResetPasswordRequest: bcrypt rejects input over 72 bytes,
        # so refuse it here as a 422, never a 500.
        if len(v.encode("utf-8")) > BCRYPT_MAX_BYTES:
            raise ValueError("password_too_long")
        return v


class ChangePasswordResponse(BaseModel):
    message: str
