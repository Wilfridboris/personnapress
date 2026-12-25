from typing import Annotated

from pydantic import BaseModel, EmailStr, Field, field_validator


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class RegisterResponse(BaseModel):
    message: str


class ResendVerificationRequest(BaseModel):
    email: EmailStr


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


BCRYPT_MAX_BYTES = 72


class ResetPasswordRequest(BaseModel):
    token: Annotated[str, Field(min_length=1, max_length=2048)]
    password: Annotated[str, Field(min_length=8, max_length=128)]

    @field_validator("password")
    @classmethod
    def password_fits_bcrypt(cls, v: str) -> str:
        # bcrypt rejects input over 72 bytes; refuse it here as a 422, never a 500.
        if len(v.encode("utf-8")) > BCRYPT_MAX_BYTES:
            raise ValueError("password_too_long")
        return v


class LoginRequest(BaseModel):
    email: EmailStr
    password: Annotated[str, Field(min_length=1, max_length=128)]


class GoogleCallbackRequest(BaseModel):
    """Only what Google signed. A name or address next to it is ignored, never believed."""

    id_token: Annotated[str, Field(min_length=1, max_length=8192)]
