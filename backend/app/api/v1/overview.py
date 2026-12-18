"""Workspace overview: the dashboard summary and the unified Library (FR-APP-1, FR-APP-2, FR-APP-6).

Both endpoints read under the caller's Row-Level Security context, so they only ever see the caller's workspace.
Deleting from the Library uses each item's own endpoint (`DELETE /content/{id}`, `/content/projects/{id}`,
`/research/{id}`), which keeps one audited delete path per kind of record.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Select, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import WorkspaceDb, current_user
from app.api.v1.account import AccountUsageOut, usage_out
from app.core.config import get_settings
from app.domain.account_data.usage import usage_summary
from app.domain.accounts.service import CurrentUser
from app.models import (
    ContentProject,
    DraftVersion,
    GeneratedDraft,
    LearningEvent,
    Resource,
    User,
    WritingDnaProfile,
    WritingDnaVersion,
    WritingExample,
)
from app.models.research import ResearchSession

router = APIRouter(tags=["overview"])

ItemType = Literal["draft", "project", "research"]


class LibraryItemOut(BaseModel):
    id: uuid.UUID
    type: ItemType
    title: str
    status: str
    content_type: str | None
    excerpt: str | None
    created_at: datetime
    updated_at: datetime


class LibraryPageOut(BaseModel):
    items: list[LibraryItemOut]
    total: int
    limit: int
    offset: int


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _drafts(q: str | None, status: str | None) -> Select:  # type: ignore[type-arg]
    stmt = (
        select(
            GeneratedDraft.id.label("id"),
            literal("draft").label("type"),
            GeneratedDraft.title.label("title"),
            GeneratedDraft.status.label("status"),
            GeneratedDraft.content_type.label("content_type"),
            func.left(DraftVersion.plain_text, 220).label("excerpt"),
            GeneratedDraft.created_at.label("created_at"),
            GeneratedDraft.updated_at.label("updated_at"),
        )
        .outerjoin(DraftVersion, DraftVersion.id == GeneratedDraft.current_version_id)
        .where(GeneratedDraft.deleted_at.is_(None))
    )
    if q:
        stmt = stmt.where(
            or_(GeneratedDraft.title.ilike(_like(q), escape="\\"), DraftVersion.plain_text.ilike(_like(q), escape="\\"))
        )
    if status:
        stmt = stmt.where(GeneratedDraft.status == status)
    return stmt


def _projects(q: str | None, status: str | None) -> Select:  # type: ignore[type-arg]
    stmt = select(
        ContentProject.id.label("id"),
        literal("project").label("type"),
        ContentProject.title.label("title"),
        ContentProject.status.label("status"),
        ContentProject.content_type.label("content_type"),
        func.left(ContentProject.description, 220).label("excerpt"),
        ContentProject.created_at.label("created_at"),
        ContentProject.updated_at.label("updated_at"),
    ).where(ContentProject.deleted_at.is_(None))
    if q:
        stmt = stmt.where(
            or_(
                ContentProject.title.ilike(_like(q), escape="\\"),
                ContentProject.description.ilike(_like(q), escape="\\"),
            )
        )
    if status:
        stmt = stmt.where(ContentProject.status == status)
    return stmt


def _research(q: str | None, status: str | None) -> Select:  # type: ignore[type-arg]
    stmt = select(
        ResearchSession.id.label("id"),
        literal("research").label("type"),
        func.left(ResearchSession.topic, 300).label("title"),
        ResearchSession.status.label("status"),
        literal(None).label("content_type"),
        ResearchSession.stage_message.label("excerpt"),
        ResearchSession.created_at.label("created_at"),
        ResearchSession.updated_at.label("updated_at"),
    )
    if q:
        stmt = stmt.where(ResearchSession.topic.ilike(_like(q), escape="\\"))
    if status:
        stmt = stmt.where(ResearchSession.status == status)
    return stmt


async def library_page(
    db: AsyncSession,
    *,
    types: set[str],
    q: str | None = None,
    status: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = 30,
    offset: int = 0,
) -> LibraryPageOut:
    builders = {"draft": _drafts, "project": _projects, "research": _research}
    parts = [builders[t](q, status) for t in ("draft", "project", "research") if t in types]
    if not parts:
        return LibraryPageOut(items=[], total=0, limit=limit, offset=offset)
    union = union_all(*parts).subquery("library")
    filtered = select(union)
    if date_from is not None:
        filtered = filtered.where(union.c.updated_at >= date_from)
    if date_to is not None:
        filtered = filtered.where(union.c.updated_at <= date_to)
    total = await db.scalar(select(func.count()).select_from(filtered.subquery()))
    rows = await db.execute(filtered.order_by(union.c.updated_at.desc(), union.c.id).limit(limit).offset(offset))
    items = [LibraryItemOut.model_validate(dict(r._mapping)) for r in rows]
    return LibraryPageOut(items=items, total=int(total or 0), limit=limit, offset=offset)


@router.get("/library", response_model=LibraryPageOut)
async def library(
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    item_type: ItemType | None = Query(None, alias="type"),
    q: str | None = Query(None, max_length=200),
    status: str | None = Query(None, max_length=32),
    date_from: datetime | None = Query(None, alias="from"),
    date_to: datetime | None = Query(None, alias="to"),
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> LibraryPageOut:
    """Drafts, projects and research runs in one list, newest activity first."""
    types: set[str] = {item_type} if item_type else {"draft", "project", "research"}
    return await library_page(
        db,
        types=types,
        q=(q or "").strip() or None,
        status=status,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------------------------- dashboard


class OnboardingStepOut(BaseModel):
    key: Literal["verify_email", "add_samples", "build_dna", "add_resource", "first_draft"]
    label: str
    done: bool
    href: str


class DnaSummaryOut(BaseModel):
    status: Literal["insufficient", "provisional", "established"]
    analysis_state: str
    samples: int
    words: int
    min_samples: int
    version_number: int | None
    last_analyzed_at: datetime | None


class ResourceSummaryOut(BaseModel):
    total: int
    ready: int
    processing: int
    failed: int


class DashboardOut(BaseModel):
    display_name: str
    onboarding: list[OnboardingStepOut]
    onboarding_complete: bool
    dna: DnaSummaryOut
    resources: ResourceSummaryOut
    learning_pending: int
    recent_drafts: list[LibraryItemOut]
    recent_research: list[LibraryItemOut]
    usage: AccountUsageOut


@router.get("/dashboard", response_model=DashboardOut)
async def dashboard(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> DashboardOut:
    s = get_settings()
    account = await db.get(User, user.user_id)
    display_name = account.profile.display_name if account and account.profile else user.email

    sample_row = (
        await db.execute(
            select(func.count(), func.coalesce(func.sum(WritingExample.own_word_count), 0)).where(
                WritingExample.included_in_analysis.is_(True)
            )
        )
    ).one()
    profile = await db.scalar(select(WritingDnaProfile).where(WritingDnaProfile.workspace_id == user.workspace_id))
    version_number = None
    if profile is not None and profile.current_version_id is not None:
        version_number = await db.scalar(
            select(WritingDnaVersion.version_number).where(WritingDnaVersion.id == profile.current_version_id)
        )
    dna = DnaSummaryOut(
        status=(profile.status if profile else "insufficient"),
        analysis_state=profile.analysis_state if profile else "idle",
        samples=int(sample_row[0] or 0),
        words=int(sample_row[1] or 0),
        min_samples=s.dna_min_samples,
        version_number=version_number,
        last_analyzed_at=profile.last_analyzed_at if profile else None,
    )

    res = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(Resource.processing_status == "ready"),
                func.count().filter(Resource.processing_status == "failed"),
            ).where(Resource.deleted_at.is_(None))
        )
    ).one()
    resources = ResourceSummaryOut(
        total=int(res[0]), ready=int(res[1]), failed=int(res[2]), processing=int(res[0]) - int(res[1]) - int(res[2])
    )
    learning_pending = int(
        await db.scalar(select(func.count()).select_from(LearningEvent).where(LearningEvent.status == "proposed")) or 0
    )
    drafts = await library_page(db, types={"draft"}, limit=5)
    research = await library_page(db, types={"research"}, limit=5)
    any_draft = drafts.total > 0

    steps = [
        OnboardingStepOut(
            key="verify_email", label="Confirm your email address", done=user.email_verified, href="/settings"
        ),
        OnboardingStepOut(
            key="add_samples",
            label=f"Add at least {s.dna_min_samples} samples of your own writing",
            done=dna.samples >= s.dna_min_samples,
            href="/dna/samples",
        ),
        OnboardingStepOut(
            key="build_dna", label="Build your Writing DNA", done=version_number is not None, href="/dna"
        ),
        OnboardingStepOut(
            key="add_resource",
            label="Add a resource to your library (optional)",
            done=resources.total > 0,
            href="/resources",
        ),
        OnboardingStepOut(key="first_draft", label="Write your first draft", done=any_draft, href="/studio"),
    ]
    required = [st for st in steps if st.key != "add_resource"]
    return DashboardOut(
        display_name=display_name,
        onboarding=steps,
        onboarding_complete=all(st.done for st in required),
        dna=dna,
        resources=resources,
        learning_pending=learning_pending,
        recent_drafts=drafts.items,
        recent_research=research.items,
        usage=usage_out(await usage_summary(db, user.workspace_id)),
    )
