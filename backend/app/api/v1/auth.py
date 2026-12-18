from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select

from app.api.deps import SystemDb, account_service, current_user
from app.core.config import get_settings
from app.core.errors import NotFound, Unauthorized
from app.core.rate_limit import (
    LOGIN_PER_IP,
    LOGIN_PER_IP_HOURLY,
    PASSWORD_RESET_PER_IP,
    REFRESH_PER_IP,
    REGISTER_PER_IP,
    by_ip,
)
from app.core.security import new_opaque_token
from app.domain.accounts.service import AccountService, CurrentUser, IssuedTokens
from app.models import User, Workspace, WorkspaceMember
from app.schemas.auth import (
    CsrfResponse,
    EmailRequest,
    LoginRequest,
    MeResponse,
    MessageResponse,
    ProfileOut,
    RegisterRequest,
    ResetPasswordRequest,
    SessionInfo,
    TokenRequest,
    WorkspaceOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])

REGISTER_MESSAGE = "If this email can be registered, we have sent a confirmation link to it."
RESET_MESSAGE = "If an account exists for this email, we have sent a password reset link."
REFRESH_PATH = "/api/v1/auth"


def _set_session_cookies(response: Response, tokens: IssuedTokens) -> None:
    s = get_settings()
    response.set_cookie(
        s.access_cookie_name,
        tokens.access_token,
        expires=tokens.access_expires_at,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path="/",
        domain=s.cookie_domain,
    )
    response.set_cookie(
        s.refresh_cookie_name,
        tokens.refresh_token,
        expires=tokens.refresh_expires_at,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path=REFRESH_PATH,
        domain=s.cookie_domain,
    )


def _clear_session_cookies(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(
        s.access_cookie_name, path="/", domain=s.cookie_domain, secure=s.cookie_secure, httponly=True
    )
    response.delete_cookie(
        s.refresh_cookie_name, path=REFRESH_PATH, domain=s.cookie_domain, secure=s.cookie_secure, httponly=True
    )


@router.get("/csrf", response_model=CsrfResponse)
async def csrf(request: Request, response: Response) -> CsrfResponse:
    """Issue (or re-issue) the double-submit CSRF token. Send it back as X-CSRF-Token."""
    s = get_settings()
    token = request.cookies.get(s.csrf_cookie_name) or new_opaque_token()
    response.set_cookie(
        s.csrf_cookie_name,
        token,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path="/",
        domain=s.cookie_domain,
        max_age=s.refresh_token_absolute_ttl_seconds,
    )
    return CsrfResponse(csrf_token=token)


@router.post(
    "/register",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
    dependencies=[Depends(by_ip(REGISTER_PER_IP))],
)
async def register(body: RegisterRequest, svc: AccountService = Depends(account_service)) -> MessageResponse:
    await svc.register(body.email, body.password, body.display_name)
    return MessageResponse(message=REGISTER_MESSAGE)


@router.post("/verify-email", response_model=MessageResponse)
async def verify_email(body: TokenRequest, svc: AccountService = Depends(account_service)) -> MessageResponse:
    await svc.verify_email(body.token)
    return MessageResponse(message="Your email address is confirmed.")


@router.post(
    "/verify-email/resend",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
    dependencies=[Depends(by_ip(PASSWORD_RESET_PER_IP))],
)
async def resend_verification(body: EmailRequest, svc: AccountService = Depends(account_service)) -> MessageResponse:
    await svc.resend_verification(body.email)
    return MessageResponse(message="If this email needs confirming, we have sent a new link.")


@router.post(
    "/login",
    response_model=SessionInfo,
    dependencies=[Depends(by_ip(LOGIN_PER_IP)), Depends(by_ip(LOGIN_PER_IP_HOURLY))],
)
async def login(body: LoginRequest, response: Response, svc: AccountService = Depends(account_service)) -> SessionInfo:
    try:
        tokens = await svc.login(body.email, body.password)
    except Unauthorized:
        # Failed-attempt counters and audit records must persist even though the request fails.
        await svc.db.commit()
        raise
    _set_session_cookies(response, tokens)
    return SessionInfo(expires_at=tokens.refresh_expires_at, access_expires_at=tokens.access_expires_at)


@router.post("/refresh", response_model=SessionInfo, dependencies=[Depends(by_ip(REFRESH_PER_IP))])
async def refresh(request: Request, response: Response, svc: AccountService = Depends(account_service)) -> SessionInfo:
    token = request.cookies.get(get_settings().refresh_cookie_name)
    if not token:
        raise Unauthorized("Session expired. Sign in again.", code="session_expired")
    try:
        tokens = await svc.refresh(token)
    except Unauthorized as exc:
        await svc.db.commit()  # persist family revocation on reuse detection
        if exc.code == "session_expired":
            _clear_session_cookies(response)
            raise Unauthorized(exc.detail, code=exc.code) from None
        raise
    _set_session_cookies(response, tokens)
    return SessionInfo(expires_at=tokens.refresh_expires_at, access_expires_at=tokens.access_expires_at)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    user: CurrentUser = Depends(current_user),
    svc: AccountService = Depends(account_service),
) -> Response:
    await svc.logout(user.session_id, user.user_id)
    _clear_session_cookies(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=MeResponse)
async def me(db: SystemDb, user: CurrentUser = Depends(current_user)) -> MeResponse:
    record = await db.get(User, user.user_id)
    row = (
        await db.execute(
            select(Workspace, WorkspaceMember.role)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(Workspace.id == user.workspace_id, WorkspaceMember.user_id == user.user_id)
        )
    ).first()
    if record is None or row is None:
        raise NotFound("Account not found.")
    workspace, role = row
    p = record.profile
    return MeResponse(
        id=record.id,
        email=record.email,
        email_verified=record.email_verified_at is not None,
        roles=sorted(r.name for r in record.roles),
        permissions=sorted({perm.code for r in record.roles for perm in r.permissions}),
        created_at=record.created_at,
        profile=ProfileOut(
            display_name=p.display_name,
            headline=p.headline,
            industry=p.industry,
            timezone=p.timezone,
            ai_training_opt_in=p.ai_training_opt_in,
            default_content_type=p.default_content_type,
            default_mode=p.default_mode,
            default_audience=p.default_audience,
        ),
        workspace=WorkspaceOut(
            id=workspace.id, name=workspace.name, kind=workspace.kind, plan=workspace.plan, role=role
        ),
    )


@router.post(
    "/password/forgot",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
    dependencies=[Depends(by_ip(PASSWORD_RESET_PER_IP))],
)
async def forgot_password(body: EmailRequest, svc: AccountService = Depends(account_service)) -> MessageResponse:
    await svc.forgot_password(body.email)
    return MessageResponse(message=RESET_MESSAGE)


@router.post("/password/reset", response_model=MessageResponse, dependencies=[Depends(by_ip(PASSWORD_RESET_PER_IP))])
async def reset_password(
    body: ResetPasswordRequest, response: Response, svc: AccountService = Depends(account_service)
) -> MessageResponse:
    await svc.reset_password(body.token, body.new_password)
    _clear_session_cookies(response)
    return MessageResponse(message="Your password has been reset. Sign in with your new password.")


__all__ = ["datetime", "router"]
