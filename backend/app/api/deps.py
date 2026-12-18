"""FastAPI dependencies: authentication, authorization and database sessions."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_sessionmaker, set_system_context, set_workspace_context, system_session
from app.core.errors import Forbidden, Unauthorized
from app.core.rate_limit import GENERAL_PER_USER, client_ip, hit
from app.domain.accounts.service import AccountService, CurrentUser
from app.domain.audit.service import ClientInfo
from app.domain.email.sender import get_email_sender
from app.intelligence.professional_mastery.service import has_permission


def client_info(request: Request) -> ClientInfo:
    return ClientInfo(ip=client_ip(request), user_agent=request.headers.get("user-agent"))


async def system_db() -> AsyncIterator[AsyncSession]:
    """Cross-workspace session for authentication and identity endpoints only.

    Commits when the endpoint succeeds, rolls back on error. Endpoints that must persist state
    while failing (e.g. failed-login counters) commit explicitly before raising.
    """
    async with get_sessionmaker()() as session:
        await set_system_context(session)
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


# scope="function": commit before the response is sent, so clients never observe stale state.
SystemDb = Annotated[AsyncSession, Depends(system_db, scope="function")]


def account_service(request: Request, db: SystemDb) -> AccountService:
    return AccountService(db, get_email_sender(), client_info(request))


async def current_user(request: Request) -> CurrentUser:
    token = request.cookies.get(get_settings().access_cookie_name)
    if not token:
        raise Unauthorized("Authentication required.")
    async with system_session() as db:
        user = await AccountService(db, get_email_sender()).authenticate(token)
    await hit(GENERAL_PER_USER, str(user.user_id))
    request.state.user_id = user.user_id
    return user


async def workspace_db(user: CurrentUser = Depends(current_user)) -> AsyncIterator[AsyncSession]:
    """Transaction scoped to the caller's workspace; Row-Level Security applies."""
    async with get_sessionmaker()() as session:
        await set_workspace_context(session, user.workspace_id)
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


WorkspaceDb = Annotated[AsyncSession, Depends(workspace_db, scope="function")]


def require_role(*roles: str) -> Callable[[CurrentUser], Awaitable[CurrentUser]]:
    async def dependency(user: CurrentUser = Depends(current_user)) -> CurrentUser:
        if not any(user.has_role(r) for r in roles):
            raise Forbidden("You do not have permission to perform this action.")
        return user

    return dependency


async def require_verified_email(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    if not user.email_verified:
        raise Forbidden("Confirm your email address to use this feature.", code="email_not_verified")
    return user


def require_permission(code: str) -> Callable[..., Awaitable[CurrentUser]]:
    """Check the permission against the database, not the token, so a revoked role takes effect at once."""

    async def dependency(user: CurrentUser = Depends(require_verified_email)) -> CurrentUser:
        async with system_session() as db:
            allowed = await has_permission(db, user.user_id, code)
        if not allowed:
            raise Forbidden("You do not have permission to perform this action.", code="permission_denied")
        return user

    return dependency
