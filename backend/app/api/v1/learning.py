"""Learning API: proposals drawn from the user's edits, and their approval (docs/INTELLIGENCE.md §10).

The Writing DNA changes only through `POST /learning/{id}/approve`: that creates a preference with
`source = learned_approved` and a new Writing DNA version with `trigger = learning`. Rejecting a proposal records the
decision, and the same pattern is never proposed again.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Request

from app.api.deps import WorkspaceDb, client_info, current_user, require_verified_email
from app.api.v1.content import LearningEventOut, learning_event_out
from app.domain.accounts.service import CurrentUser
from app.domain.audit.service import record
from app.domain.learning import service as learning_service

router = APIRouter(prefix="/learning", tags=["learning"])


@router.get("", response_model=list[LearningEventOut])
async def list_learning(
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    status: Literal["proposed", "approved", "rejected", "applied"] | None = None,
) -> list[LearningEventOut]:
    return [learning_event_out(e) for e in await learning_service.list_events(db, status)]


async def _decide(
    event_id: uuid.UUID, approve: bool, request: Request, db: WorkspaceDb, user: CurrentUser
) -> LearningEventOut:
    event = await learning_service.get_event(db, event_id)
    if approve:
        event = await learning_service.approve(db, user.workspace_id, user.user_id, event)
    else:
        event = await learning_service.reject(db, user.user_id, event)
    await record(
        db,
        "learning.approved" if approve else "learning.rejected",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="learning_event",
        target_id=str(event.id),
        metadata={
            "pattern_key": event.pattern_key,
            "dna_version_id": str(event.resulting_dna_version_id) if event.resulting_dna_version_id else None,
        },
    )
    await db.refresh(event)
    return learning_event_out(event)


@router.post("/{event_id}/approve", response_model=LearningEventOut)
async def approve_learning(
    event_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(require_verified_email)
) -> LearningEventOut:
    return await _decide(event_id, True, request, db, user)


@router.post("/{event_id}/reject", response_model=LearningEventOut)
async def reject_learning(
    event_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(require_verified_email)
) -> LearningEventOut:
    return await _decide(event_id, False, request, db, user)
