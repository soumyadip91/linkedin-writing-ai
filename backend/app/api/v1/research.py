"""Research API (Research Studio): start runs, follow progress, read briefs, claims and sources, save sources.

Ownership is enforced by row-level security (the session is scoped to the caller's workspace), so another
workspace's IDs resolve to 404. Research never writes to Writing DNA or Professional Writing Mastery; a source
reaches the resource library only through the explicit save endpoint.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import WorkspaceDb, client_info, current_user, require_verified_email
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, ServiceUnavailable
from app.core.rate_limit import Limit, hit
from app.domain.accounts.service import CurrentUser
from app.domain.audit.service import record
from app.domain.jobs.service import dispatch, request_cancel
from app.domain.research import service
from app.domain.research.search import search_configured
from app.domain.resources import service as resource_service
from app.domain.resources.classify import ai_available
from app.domain.storage import get_storage
from app.models import BackgroundJob
from app.models.research import (
    ACTIVE_SESSION_STATUSES,
    CLAIM_STATUSES,
    CLAIM_TYPES,
    ResearchBrief,
    ResearchClaim,
    ResearchClaimSource,
    ResearchSession,
    ResearchSource,
)

router = APIRouter(prefix="/research", tags=["research"])

RUN_PER_USER = Limit("research_run", 5, 60)
SAVE_PER_USER = Limit("research_save", 60, 3600)
CONTEXT_CHARS = 160

Depth = Literal["quick", "standard", "deep"]
ClaimStatus = Literal["supported", "single_source", "conflicting", "unverified", "outdated"]
ClaimType = Literal["fact", "statistic", "quote", "interpretation", "hypothesis", "opinion"]
assert set(ClaimStatus.__args__) == set(CLAIM_STATUSES)  # type: ignore[attr-defined]
assert set(ClaimType.__args__) == set(CLAIM_TYPES)  # type: ignore[attr-defined]


# --------------------------------------------------------------------------------------------- schemas


class ResearchDepthOut(BaseModel):
    value: str
    label: str
    max_sources: int


class ResearchStatusOut(BaseModel):
    available: bool
    search_configured: bool
    ai_configured: bool
    missing: list[str]
    depths: list[ResearchDepthOut]
    runs_this_month: int
    monthly_limit: int
    active_runs: int
    active_limit: int


class ResearchRunIn(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    questions: list[str] = Field(default_factory=list, max_length=5)
    depth: Depth = "standard"
    recency_days: int | None = Field(default=None, ge=1, le=3650)


class ResearchSessionOut(BaseModel):
    id: uuid.UUID
    topic: str
    focus_questions: list[str]
    depth: str
    recency_days: int | None
    status: str
    stage_message: str | None
    error_code: str | None
    error_message: str | None
    progress_pct: int | None
    job_id: uuid.UUID | None
    search_provider: str | None
    search_calls: int
    search_cost_usd: Decimal
    query_plan: dict[str, Any] | None
    stats: dict[str, Any] | None
    rerun_of_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class ResearchBriefOut(BaseModel):
    generated_by: str
    model: str | None
    fallback_reason: str | None
    content: dict[str, Any]
    markdown: str
    created_at: datetime


class ResearchSessionDetailOut(ResearchSessionOut):
    brief: ResearchBriefOut | None


class ResearchSourceOut(BaseModel):
    id: uuid.UUID
    number: int | None
    url: str
    final_url: str | None
    title: str | None
    publisher: str | None
    author: str | None
    published_at: date | None
    retrieved_at: datetime | None
    owner_domain: str
    authority_tier: int
    tier_reason: str
    search_query: str | None
    search_rank: int | None
    snippet: str | None
    fetch_status: str
    fetch_error: str | None
    char_count: int | None
    claim_count: int
    saved_resource_id: uuid.UUID | None


class ResearchEvidenceOut(BaseModel):
    source_id: uuid.UUID
    source_number: int | None
    source_title: str | None
    source_url: str
    owner_domain: str
    authority_tier: int
    published_at: date | None
    stated_claim: str
    verbatim_quote: str
    quote_verified: bool
    context_before: str | None
    context_after: str | None
    value: float | None
    unit: str | None


class ResearchClaimOut(BaseModel):
    id: uuid.UUID
    ordinal: int
    statement: str
    claim_type: str
    status: str
    status_reason: str
    value: float | None
    unit: str | None
    as_of: str | None
    entities: list[str]
    flags: list[str]
    source_count: int
    verified_source_count: int
    evidence: list[ResearchEvidenceOut]


class SaveSourceIn(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    usage_classifications: list[str] | None = None


class SavedSourceOut(BaseModel):
    resource_id: uuid.UUID
    job_id: uuid.UUID


# --------------------------------------------------------------------------------------------- helpers


async def _dispatch_after_commit(jobs: list[tuple[uuid.UUID, str]]) -> None:
    await dispatch(jobs)


def _missing() -> list[str]:
    missing = []
    if not search_configured():
        missing.append("web search (TAVILY_API_KEY)")
    if not ai_available():
        missing.append("text generation (ANTHROPIC_API_KEY)")
    return missing


def _require_available() -> None:
    missing = _missing()
    if missing:
        raise ServiceUnavailable(
            "Research is not available on this server: " + " and ".join(missing) + " not configured.",
            code="research_unavailable",
        )


async def _session(db: WorkspaceDb, session_id: uuid.UUID) -> ResearchSession:
    research = await db.get(ResearchSession, session_id)
    if research is None:
        raise NotFound("Research session not found.", code="research_not_found")
    return research


async def _session_out(db: WorkspaceDb, r: ResearchSession) -> dict[str, Any]:
    await db.refresh(r)
    progress = None
    if r.background_job_id is not None:
        progress = await db.scalar(select(BackgroundJob.progress_pct).where(BackgroundJob.id == r.background_job_id))
    return {
        "id": r.id,
        "topic": r.topic,
        "focus_questions": list(r.focus_questions),
        "depth": r.depth,
        "recency_days": r.recency_days,
        "status": r.status,
        "stage_message": r.stage_message,
        "error_code": r.error_code,
        "error_message": r.error_message,
        "progress_pct": 100 if r.status == "completed" else progress,
        "job_id": r.background_job_id,
        "search_provider": r.search_provider,
        "search_calls": r.search_calls,
        "search_cost_usd": r.search_cost_usd,
        "query_plan": r.query_plan,
        "stats": r.stats,
        "rerun_of_id": r.rerun_of_id,
        "created_at": r.created_at,
        "started_at": r.started_at,
        "completed_at": r.completed_at,
    }


async def _brief(db: WorkspaceDb, session_id: uuid.UUID) -> ResearchBrief | None:
    return await db.scalar(select(ResearchBrief).where(ResearchBrief.session_id == session_id))


def _source_numbers(brief: ResearchBrief | None) -> dict[str, int]:
    numbers = (brief.content or {}).get("source_numbers") if brief else None
    return {str(k): int(v) for k, v in numbers.items()} if isinstance(numbers, dict) else {}


async def _delete_objects(keys: list[str]) -> None:
    storage = get_storage()
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # noqa: BLE001, S112 - an orphaned object is retried by the storage sweeper later
            continue


async def _start(
    db: WorkspaceDb,
    request: Request,
    background: BackgroundTasks,
    user: CurrentUser,
    *,
    topic: str,
    questions: list[str],
    depth: str,
    recency_days: int | None,
    rerun_of: uuid.UUID | None,
) -> dict[str, Any]:
    _require_available()
    await hit(RUN_PER_USER, str(user.user_id))
    research, job = await service.start_session(
        db,
        user.workspace_id,
        user.user_id,
        topic=topic,
        questions=questions,
        depth=depth,
        recency_days=recency_days,
        rerun_of=rerun_of,
    )
    await record(
        db,
        "research.started",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="research_session",
        target_id=str(research.id),
        metadata={"depth": depth, "rerun_of": str(rerun_of) if rerun_of else None},
    )
    background.add_task(_dispatch_after_commit, [job])
    return await _session_out(db, research)


# -------------------------------------------------------------------------------------------- endpoints


@router.get("/status", response_model=ResearchStatusOut)
async def research_status(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> ResearchStatusOut:
    s = get_settings()
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    used = await db.scalar(
        select(func.count()).select_from(ResearchSession).where(ResearchSession.created_at >= month_start)
    )
    active = await db.scalar(
        select(func.count()).select_from(ResearchSession).where(ResearchSession.status.in_(ACTIVE_SESSION_STATUSES))
    )
    missing = _missing()
    return ResearchStatusOut(
        available=not missing,
        search_configured=search_configured(),
        ai_configured=ai_available(),
        missing=missing,
        depths=[ResearchDepthOut(value=k, label=v.label, max_sources=v.max_sources) for k, v in service.DEPTHS.items()],
        runs_this_month=int(used or 0),
        monthly_limit=s.research_max_runs_per_month,
        active_runs=int(active or 0),
        active_limit=s.research_max_active_runs,
    )


@router.post("", response_model=ResearchSessionOut, status_code=status.HTTP_202_ACCEPTED)
async def start_research(
    body: ResearchRunIn,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> dict[str, Any]:
    return await _start(
        db,
        request,
        background,
        user,
        topic=body.topic,
        questions=body.questions,
        depth=body.depth,
        recency_days=body.recency_days,
        rerun_of=None,
    )


@router.get("", response_model=list[ResearchSessionOut])
async def list_research(
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(ResearchSession).order_by(ResearchSession.created_at.desc()).limit(limit).offset(offset)
    )
    return [await _session_out(db, r) for r in rows.all()]


@router.get("/{session_id}", response_model=ResearchSessionDetailOut)
async def get_research(session_id: uuid.UUID, db: WorkspaceDb) -> dict[str, Any]:
    research = await _session(db, session_id)
    out = await _session_out(db, research)
    brief = await _brief(db, session_id)
    out["brief"] = (
        ResearchBriefOut(
            generated_by=brief.generated_by,
            model=brief.model,
            fallback_reason=brief.fallback_reason,
            content=brief.content,
            markdown=brief.markdown,
            created_at=brief.created_at,
        )
        if brief
        else None
    )
    return out


@router.get("/{session_id}/sources", response_model=list[ResearchSourceOut])
async def list_sources(session_id: uuid.UUID, db: WorkspaceDb) -> list[ResearchSourceOut]:
    await _session(db, session_id)
    numbers = _source_numbers(await _brief(db, session_id))
    counts = dict(
        (
            await db.execute(
                select(ResearchClaimSource.source_id, func.count(func.distinct(ResearchClaimSource.claim_id)))
                .join(ResearchSource, ResearchSource.id == ResearchClaimSource.source_id)
                .where(ResearchSource.session_id == session_id)
                .group_by(ResearchClaimSource.source_id)
            )
        )
        .tuples()
        .all()
    )
    rows = (await db.scalars(select(ResearchSource).where(ResearchSource.session_id == session_id))).all()
    out = [
        ResearchSourceOut(
            id=s.id,
            number=numbers.get(str(s.id)),
            url=s.url,
            final_url=s.final_url,
            title=s.title,
            publisher=s.publisher,
            author=s.author,
            published_at=s.published_at,
            retrieved_at=s.retrieved_at,
            owner_domain=s.owner_domain,
            authority_tier=s.authority_tier,
            tier_reason=s.tier_reason,
            search_query=s.search_query,
            search_rank=s.search_rank,
            snippet=s.snippet,
            fetch_status=s.fetch_status,
            fetch_error=s.fetch_error,
            char_count=s.char_count,
            claim_count=int(counts.get(s.id, 0)),
            saved_resource_id=s.saved_resource_id,
        )
        for s in rows
    ]
    out.sort(key=lambda s: (s.number is None, s.number or 0, s.authority_tier, s.search_rank or 99))
    return out


@router.get("/{session_id}/claims", response_model=list[ResearchClaimOut])
async def list_claims(
    session_id: uuid.UUID,
    db: WorkspaceDb,
    claim_status: ClaimStatus | None = Query(None, alias="status"),
    claim_type: ClaimType | None = Query(None, alias="type"),
) -> list[ResearchClaimOut]:
    await _session(db, session_id)
    numbers = _source_numbers(await _brief(db, session_id))
    query = select(ResearchClaim).where(ResearchClaim.session_id == session_id)
    if claim_status:
        query = query.where(ResearchClaim.status == claim_status)
    if claim_type:
        query = query.where(ResearchClaim.claim_type == claim_type)
    claims = (await db.scalars(query.order_by(ResearchClaim.ordinal).limit(1000))).all()
    if not claims:
        return []
    evidence_rows = (
        await db.execute(
            select(ResearchClaimSource, ResearchSource)
            .join(ResearchSource, ResearchSource.id == ResearchClaimSource.source_id)
            .where(ResearchClaimSource.claim_id.in_([c.id for c in claims]))
        )
    ).all()
    texts: dict[uuid.UUID, str] = {}
    storage = get_storage()
    for _, src in evidence_rows:
        if src.id not in texts and src.text_key:
            try:
                texts[src.id] = (await storage.get(src.text_key)).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - context is optional; the quote itself is stored on the row
                texts[src.id] = ""
    by_claim: dict[uuid.UUID, list[ResearchEvidenceOut]] = {}
    for ev, src in evidence_rows:
        before = after = None
        body = texts.get(src.id, "")
        if ev.quote_verified and ev.char_start is not None and ev.char_end is not None and body:
            before = body[max(0, ev.char_start - CONTEXT_CHARS) : ev.char_start]
            after = body[ev.char_end : ev.char_end + CONTEXT_CHARS]
        by_claim.setdefault(ev.claim_id, []).append(
            ResearchEvidenceOut(
                source_id=src.id,
                source_number=numbers.get(str(src.id)),
                source_title=src.title,
                source_url=src.final_url or src.url,
                owner_domain=src.owner_domain,
                authority_tier=src.authority_tier,
                published_at=src.published_at,
                stated_claim=ev.stated_claim,
                verbatim_quote=ev.verbatim_quote,
                quote_verified=ev.quote_verified,
                context_before=before,
                context_after=after,
                value=ev.value,
                unit=ev.unit,
            )
        )
    return [
        ResearchClaimOut(
            id=c.id,
            ordinal=c.ordinal,
            statement=c.statement,
            claim_type=c.claim_type,
            status=c.status,
            status_reason=c.status_reason,
            value=c.value,
            unit=c.unit,
            as_of=c.as_of,
            entities=list(c.entities),
            flags=list(c.flags),
            source_count=c.source_count,
            verified_source_count=c.verified_source_count,
            evidence=sorted(
                by_claim.get(c.id, []), key=lambda e: (not e.quote_verified, e.authority_tier, e.source_number or 0)
            ),
        )
        for c in claims
    ]


@router.post("/{session_id}/cancel", response_model=ResearchSessionOut)
async def cancel_research(
    session_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> dict[str, Any]:
    research = await _session(db, session_id)
    if research.status not in ACTIVE_SESSION_STATUSES:
        raise Conflict("This research run has already finished.", code="research_not_active")
    job = await db.get(BackgroundJob, research.background_job_id) if research.background_job_id else None
    if job is not None:
        await request_cancel(db, job)
    if job is None or job.status == "cancelled":
        research.status = "cancelled"
        research.stage_message = "Research was cancelled."
        research.error_code = "cancelled"
        research.completed_at = datetime.now(UTC)
    else:
        research.stage_message = "Cancelling"
    await record(
        db,
        "research.cancelled",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="research_session",
        target_id=str(session_id),
    )
    await db.flush()
    return await _session_out(db, research)


@router.post("/{session_id}/rerun", response_model=ResearchSessionOut, status_code=status.HTTP_202_ACCEPTED)
async def rerun_research(
    session_id: uuid.UUID,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> dict[str, Any]:
    previous = await _session(db, session_id)
    return await _start(
        db,
        request,
        background,
        user,
        topic=previous.topic,
        questions=list(previous.focus_questions),
        depth=previous.depth,
        recency_days=previous.recency_days,
        rerun_of=previous.id,
    )


@router.post(
    "/{session_id}/sources/{source_id}/save", response_model=SavedSourceOut, status_code=status.HTTP_201_CREATED
)
async def save_source(
    session_id: uuid.UUID,
    source_id: uuid.UUID,
    body: SaveSourceIn,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> SavedSourceOut:
    await hit(SAVE_PER_USER, str(user.user_id))
    await _session(db, session_id)
    source = await db.get(ResearchSource, source_id)
    if source is None or source.session_id != session_id:
        raise NotFound("Source not found.", code="research_source_not_found")
    if source.saved_resource_id is not None:
        raise Conflict(
            "This source is already in your library.",
            code="duplicate_resource",
            extra={"resource_id": str(source.saved_resource_id)},
        )
    if source.fetch_status != "fetched" or not source.snapshot_key:
        raise Conflict("Only sources that were read successfully can be saved.", code="source_not_fetched")
    snapshot = await get_storage().get(source.snapshot_key)
    resource, job = await resource_service.create_from_snapshot(
        db,
        user.workspace_id,
        user.user_id,
        url=source.url,
        final_url=source.final_url,
        snapshot=snapshot,
        content_type=source.content_type or "text/html",
        http_status=source.http_status,
        retrieved_at=source.retrieved_at,
        robots_allowed=source.robots_allowed,
        fields=resource_service.CommonFields(
            title=body.title or source.title,
            description=f"Saved from research: {source.owner_domain}",
            usage_classifications=body.usage_classifications or ["research_reference"],
        ),
    )
    source.saved_resource_id = resource.id
    await record(
        db,
        "research.source_saved",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="resource",
        target_id=str(resource.id),
        metadata={"research_session_id": str(session_id), "research_source_id": str(source_id)},
    )
    background.add_task(_dispatch_after_commit, [job])
    return SavedSourceOut(resource_id=resource.id, job_id=job[0])


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_research(
    session_id: uuid.UUID,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(current_user),
) -> Response:
    research = await _session(db, session_id)
    if research.status in ACTIVE_SESSION_STATUSES:
        raise Conflict("Cancel this research run before deleting it.", code="research_active")
    keys = await service.storage_keys(db, session_id)
    await db.delete(research)  # sources, claims, evidence and brief cascade
    await record(
        db,
        "research.deleted",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="research_session",
        target_id=str(session_id),
    )
    background.add_task(_delete_objects, keys)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
