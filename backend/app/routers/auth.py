import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.core.rate_limit import limiter
from app.core.security import CREDENTIAL_CLAIM, signup_cookie_name
from app.core.sentry import mark_private
from app.db.connection import get_session
from app.schemas.auth import (
    ForgotPasswordRequest,
    GoogleCallbackRequest,
    LoginRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    VerifyEmailRequest,
)
from app.services.auth_service import (
    auth_google,
    complete_onboarding,
    login_user,
    logout_user,
    patch_onboarding_step,
    register_user,
    request_password_reset,
    resend_verification,
    reset_password,
    verify_email,
)

router = APIRouter(prefix="/auth", tags=["auth"])


async def _private() -> None:
    """Runs before everything else of a route: the body's token and passwords must be in no error report."""
    mark_private()


@router.post("/register", response_model=None, dependencies=[Depends(_private)])
@limiter.limit("10/minute")
async def register(request: Request, body: RegisterRequest, db: AsyncSession = Depends(get_session)) -> JSONResponse:
    return await register_user(body.email, body.password, db)


# For a page opened before the website was updated. It reads nothing and changes
# nothing: mail scanners open links too.
@router.get("/verify-email", response_model=None)
async def verify_email_by_address() -> JSONResponse:
    raise HTTPException(
        status_code=410,
        detail={"error": {"code": "GONE", "message": "Reload this page in a minute.", "detail": {}}},
    )


@router.post("/verify-email", response_model=None, dependencies=[Depends(_private)])
@limiter.limit("10/minute")
async def verify_email_endpoint(
    request: Request,
    body: VerifyEmailRequest,
    db: AsyncSession = Depends(get_session),
) -> JSONResponse:
    return await verify_email(
        body.token,
        db,
        password=body.password,
        new_password=body.new_password,
        signup_cookie=request.cookies.get(signup_cookie_name()),
    )


@router.post("/resend-verification", response_model=None, dependencies=[Depends(_private)])
@limiter.limit("5/minute")
async def resend_verification_email(
    request: Request, body: ResendVerificationRequest, db: AsyncSession = Depends(get_session)
) -> JSONResponse:
    return await resend_verification(body.email, db)


@router.post("/forgot-password", response_model=None, dependencies=[Depends(_private)])
@limiter.limit("5/minute")
async def forgot_password(
    request: Request, body: ForgotPasswordRequest, db: AsyncSession = Depends(get_session)
) -> JSONResponse:
    return await request_password_reset(body.email, db)


@router.post("/reset-password", response_model=None, dependencies=[Depends(_private)])
@limiter.limit("10/minute")
async def reset_password_endpoint(
    request: Request, body: ResetPasswordRequest, db: AsyncSession = Depends(get_session)
) -> JSONResponse:
    return await reset_password(body.token, body.password, db)


@router.post("/login", response_model=None, dependencies=[Depends(_private)])
@limiter.limit("10/minute")
async def login(request: Request, body: LoginRequest, db: AsyncSession = Depends(get_session)) -> JSONResponse:
    return await login_user(body.email, body.password, db)


@router.post("/logout", response_model=None)
async def logout() -> JSONResponse:
    return logout_user()


@router.post("/google", response_model=None, dependencies=[Depends(_private)])
@limiter.limit("20/minute")
async def google_auth(
    request: Request, body: GoogleCallbackRequest, db: AsyncSession = Depends(get_session)
) -> JSONResponse:
    return await auth_google(body.id_token, db)


@router.post("/complete-onboarding", response_model=None)
async def complete_onboarding_endpoint(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> JSONResponse:
    user_id = uuid.UUID(current_user["user_id"])
    return await complete_onboarding(user_id, db, current_user.get(CREDENTIAL_CLAIM))


class OnboardingStepRequest(BaseModel):
    step: int = Field(ge=1, le=4)


@router.patch("/onboarding-step", response_model=None)
async def patch_onboarding_step_endpoint(
    body: OnboardingStepRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> JSONResponse:
    """Persist the onboarding step the user is on (1-4), where a return visit resumes.

    Fire-and-forget from the frontend: failure never blocks the UI.
    """
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail={"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}})
    return await patch_onboarding_step(user_id, body.step, db, current_user.get(CREDENTIAL_CLAIM))
