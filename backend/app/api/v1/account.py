from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import SystemDb, account_service, current_user
from app.core.errors import NotFound
from app.domain.accounts.service import AccountService, CurrentUser
from app.domain.audit import service as audit
from app.models import UserProfile
from app.schemas.auth import ChangePasswordRequest, MessageResponse, ProfileOut, ProfileUpdate, SessionOut

router = APIRouter(prefix="/account", tags=["account"])


@router.get("/profile", response_model=ProfileOut)
async def get_profile(db: SystemDb, user: CurrentUser = Depends(current_user)) -> ProfileOut:
    p = await db.get(UserProfile, user.user_id)
    if p is None:
        raise NotFound("Profile not found.")
    return ProfileOut.model_validate(p, from_attributes=True)


@router.put("/profile", response_model=ProfileOut)
async def update_profile(body: ProfileUpdate, db: SystemDb, user: CurrentUser = Depends(current_user)) -> ProfileOut:
    p = await db.get(UserProfile, user.user_id)
    if p is None:
        raise NotFound("Profile not found.")
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        if field == "display_name" and value is None:
            continue
        setattr(p, field, value)
    if "ai_training_opt_in" in changes:
        await audit.record(
            db,
            "account.ai_training_preference_changed",
            actor_user_id=user.user_id,
            workspace_id=user.workspace_id,
            metadata={"opt_in": bool(changes["ai_training_opt_in"])},
        )
    await db.flush()
    return ProfileOut.model_validate(p, from_attributes=True)


@router.put("/password", response_model=MessageResponse)
async def change_password(
    body: ChangePasswordRequest,
    user: CurrentUser = Depends(current_user),
    svc: AccountService = Depends(account_service),
) -> MessageResponse:
    await svc.change_password(user, body.current_password, body.new_password)
    return MessageResponse(message="Password changed. Other sessions were signed out.")


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(
    user: CurrentUser = Depends(current_user), svc: AccountService = Depends(account_service)
) -> list[SessionOut]:
    rows = await svc.list_sessions(user.user_id)
    return [
        SessionOut(
            id=r.id,
            created_at=r.created_at,
            last_used_at=r.last_used_at,
            expires_at=r.expires_at,
            ip=str(r.ip) if r.ip else None,
            user_agent=r.user_agent,
            current=r.id == user.session_id,
        )
        for r in rows
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    svc: AccountService = Depends(account_service),
) -> Response:
    if not await svc.revoke_session(user.user_id, session_id):
        raise NotFound("Session not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
