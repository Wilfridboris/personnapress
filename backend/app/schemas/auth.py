from typing import Annotated

from pydantic import AfterValidator, BaseModel, EmailStr, Field


BCRYPT_MAX_BYTES = 72


def _fits_bcrypt(v: str) -> str:
    # bcrypt rejects input over 72 bytes; refuse it here as a 422, never a 500.
    if len(v.encode("utf-8")) > BCRYPT_MAX_BYTES:
        raise ValueError("password_too_long")
    return v


#: The one rule for a password somebody chooses: sign-up, reset and email verification.
NewPassword = Annotated[str, Field(min_length=8, max_length=128), AfterValidator(_fits_bcrypt)]


class RegisterRequest(BaseModel):
    email: EmailStr
    password: NewPassword


class RegisterResponse(BaseModel):
    message: str


class VerifyEmailRequest(BaseModel):
    """``password``: the one chosen at sign-up. ``new_password``: one to put in its place, which wins."""

    token: Annotated[str, Field(min_length=1, max_length=2048)]
    password: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    new_password: NewPassword | None = None


class ResendVerificationRequest(BaseModel):
    email: EmailStr


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: Annotated[str, Field(min_length=1, max_length=2048)]
    password: NewPassword


class LoginRequest(BaseModel):
    email: EmailStr
    password: Annotated[str, Field(min_length=1, max_length=128)]


class GoogleCallbackRequest(BaseModel):
    """Only what Google signed. A name or address next to it is ignored, never believed."""

    id_token: Annotated[str, Field(min_length=1, max_length=8192)]
