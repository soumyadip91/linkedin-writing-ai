"""Content API: writing projects, generation runs, drafts, versions and provenance (docs/API.md §2.7).

Generation is asynchronous: `POST /content/generate` returns 202 with the run, its job, the estimated cost and the
quota left. Progress, and the draft text as it is written (`token` events), arrive on `GET /jobs/{job_id}/events`.
Every route runs in the caller's workspace (row-level security), so another workspace's runs and drafts are
invisible and answer 404.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update

from app.ai.metering import CallScope, generate_metered
from app.ai.types import AIError, Message
from app.api.deps import WorkspaceDb, client_info, current_user, require_verified_email
from app.core.config import get_settings
from app.core.errors import Conflict, ServiceUnavailable, ValidationFailed
from app.core.rate_limit import Limit, hit
from app.core.redis import get_redis
from app.domain.accounts.service import CurrentUser
from app.domain.audit.service import record
from app.domain.evaluation import service as evaluation_service
from app.domain.generation import citations, context, intent, prompts
from app.domain.generation import service as gen
from app.domain.generation.pipeline import partial_key
from app.domain.jobs.service import dispatch
from app.domain.learning import service as learning_service
from app.domain.research.search import search_configured
from app.domain.resources.classify import ai_available
from app.models.content import (
    ContentProject,
    DraftClaimReference,
    DraftVersion,
    GeneratedDraft,
    GenerationRun,
    ResourceGenerationReference,
    ResourcePermissionProject,
)
from app.models.dna import CONTENT_TYPES
from app.models.evaluation import EvaluationFinding, LearningEvent, UserFeedback, WritingEvaluation
from app.models.mastery import WritingMode
from app.models.research import ResearchSession

router = APIRouter(prefix="/content", tags=["content"])

GENERATE_PER_USER = Limit("content_generate", 30, 3600)
RECOMMEND_PER_USER = Limit("content_recommend", 120, 3600)
EDIT_PER_USER = Limit("content_edit", 600, 3600)
RECOMMEND_TIMEOUT_S = 8.0

ContentType = Literal["linkedin_post", "linkedin_article", "newsletter", "blog_post", "email", "other"]
assert set(ContentType.__args__) == set(CONTENT_TYPES)  # type: ignore[attr-defined]

# --------------------------------------------------------------------------------------------- schemas


class ContentProjectIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(None, max_length=2000)
    content_type: ContentType = "linkedin_post"
    mode: str | None = Field(None, max_length=64)
    audience: str | None = Field(None, max_length=300)


class ContentProjectPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = Field(None, max_length=2000)
    content_type: ContentType | None = None
    mode: str | None = Field(None, max_length=64)
    audience: str | None = Field(None, max_length=300)
    status: Literal["active", "archived"] | None = None


class ContentProjectOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    content_type: str
    mode: str | None
    audience: str | None
    status: str
    draft_count: int
    created_at: datetime
    updated_at: datetime


class ContentModeOut(BaseModel):
    slug: str
    name: str
    purpose: str
    structures: list[dict[str, Any]]


class ContentStatusOut(BaseModel):
    available: bool
    missing: list[str]
    research_available: bool
    runs_this_month: int
    monthly_limit: int
    active_runs: int
    active_limit: int
    estimates: dict[str, dict[str, Decimal]]


class RecommendModeIn(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    content_type: ContentType = "linkedin_post"
    objective: str | None = Field(None, max_length=500)
    audience: str | None = Field(None, max_length=300)
    notes: str | None = Field(None, max_length=2000)


class RecommendModeOut(BaseModel):
    mode: str
    name: str
    rationale: str
    source: Literal["ai", "heuristic"]
    research_need: str | None = None


class GenerateResearchIn(BaseModel):
    enabled: bool = False
    depth: Literal["quick", "standard", "deep"] = "standard"
    session_id: uuid.UUID | None = None
    questions: list[str] = Field(default_factory=list, max_length=5)
    recency_days: int | None = Field(None, ge=1, le=3650)


class GenerateIn(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    content_type: ContentType = "linkedin_post"
    mode: str | None = Field(None, max_length=64)
    project_id: uuid.UUID | None = None
    title: str | None = Field(None, max_length=300)
    audience: str | None = Field(None, max_length=300)
    objective: str | None = Field(None, max_length=500)
    tone: str | None = Field(None, max_length=120)
    notes: str | None = Field(None, max_length=4000)
    research: GenerateResearchIn = Field(default_factory=GenerateResearchIn)
    resource_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    collection_id: uuid.UUID | None = None
    angles_first: bool = False
    # Critique always runs; refinement cycles run while they improve the draft (docs/INTELLIGENCE.md §9.4).
    max_refinement_cycles: int = Field(1, ge=0, le=3)


class GenerationStepOut(BaseModel):
    step_key: str
    ordinal: int
    status: str
    model: str | None
    cost_usd: Decimal
    tokens: dict[str, Any]
    latency_ms: int | None
    attempts: int
    error_code: str | None
    started_at: datetime
    finished_at: datetime | None


class GenerationRunOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    kind: str
    status: str
    current_step: str | None
    stage_message: str | None
    content_type: str
    mode: str | None
    topic: str
    mode_selection: dict[str, Any] | None
    intent: dict[str, Any] | None
    angles: list[dict[str, Any]] | None
    selected_angle: int | None
    angles_first: bool
    research_session_id: uuid.UUID | None
    research_status: str | None
    warnings: list[str]
    error_code: str | None
    error_message: str | None
    estimated_cost_usd: Decimal
    cost_usd: Decimal
    tokens_in: int
    tokens_out: int
    job_id: uuid.UUID | None
    draft_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class GenerationRunDetailOut(GenerationRunOut):
    steps: list[GenerationStepOut]
    budget: dict[str, Any] | None
    partial_text: str | None


class GenerateOut(BaseModel):
    run: GenerationRunOut
    job_id: uuid.UUID | None
    research_job_id: uuid.UUID | None
    estimated_cost_usd: Decimal
    max_cost_usd: Decimal
    quota_remaining: int


class SelectAngleIn(BaseModel):
    index: int = Field(ge=0, le=2)


class DraftVersionOut(BaseModel):
    id: uuid.UUID
    version_number: int
    origin: str
    word_count: int
    note: str | None
    generation_run_id: uuid.UUID | None
    parent_version_id: uuid.UUID | None
    created_at: datetime


class DraftVersionDetailOut(DraftVersionOut):
    text: str
    doc: dict[str, Any]
    markers: list[str]


class DraftOut(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    content_type: str
    mode: str | None
    project_id: uuid.UUID | None
    representative: bool
    word_count: int
    version_count: int
    created_at: datetime
    updated_at: datetime


class DraftDetailOut(DraftOut):
    current_version: DraftVersionDetailOut | None
    run_id: uuid.UUID | None


class DraftPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    status: Literal["draft", "final"] | None = None


class DraftSaveIn(BaseModel):
    text: str = Field(min_length=1, max_length=60_000)
    base_version_id: uuid.UUID
    note: str | None = Field(None, max_length=300)


class LearningEventOut(BaseModel):
    id: uuid.UUID
    event_type: str
    pattern_key: str
    status: str
    title: str
    description: str
    payload: dict[str, Any]
    source_feedback_id: uuid.UUID | None
    decided_at: datetime | None
    resulting_preference_id: uuid.UUID | None
    resulting_dna_version_id: uuid.UUID | None
    created_at: datetime


class DraftSaveOut(BaseModel):
    version: DraftVersionDetailOut
    unreferenced_markers: list[str]
    # Patterns in the user's edits that are now proposed as preferences; nothing changes until they approve one.
    learning_proposals: list[LearningEventOut] = Field(default_factory=list)


class FindingOut(BaseModel):
    id: uuid.UUID
    ordinal: int
    source: str
    type: str
    criterion_key: str | None
    verdict: str
    severity: str
    blocking: bool
    span_start: int | None
    span_end: int | None
    excerpt: str | None
    explanation: str
    direction: str | None
    data: dict[str, Any]
    resolved_in_version_id: uuid.UUID | None
    # The user's own response to this finding, when they gave one.
    user_response: Literal["accepted", "dismissed"] | None


class EvaluationOut(BaseModel):
    id: uuid.UUID
    draft_version_id: uuid.UUID
    version_number: int
    generation_run_id: uuid.UUID | None
    revision_status: str
    result: dict[str, Any]
    critic_model: str | None
    critic_available: bool
    created_at: datetime
    findings: list[FindingOut]


class DraftEvaluationOut(BaseModel):
    evaluation: EvaluationOut | None
    rating: int | None
    thumbs: Literal["up", "down"] | None


class ReviewIn(BaseModel):
    version_id: uuid.UUID | None = None
    refine: bool = False
    max_refinement_cycles: int = Field(1, ge=1, le=3)


class ReviewOut(BaseModel):
    run: GenerationRunOut
    job_id: uuid.UUID | None
    estimated_cost_usd: Decimal
    max_cost_usd: Decimal
    quota_remaining: int


class FeedbackIn(BaseModel):
    kind: Literal["rating", "thumbs", "comment", "suggestion_accepted", "suggestion_rejected"]
    version_id: uuid.UUID | None = None
    rating: int | None = Field(None, ge=1, le=5)
    thumbs: Literal["up", "down"] | None = None
    comment: str | None = Field(None, max_length=2000)
    finding_id: uuid.UUID | None = None


class FeedbackOut(BaseModel):
    id: uuid.UUID
    kind: str
    target_type: str
    target_id: uuid.UUID | None
    draft_version_id: uuid.UUID | None
    created_at: datetime


# --------------------------------------------------------------------------------------------- helpers


def learning_event_out(e: LearningEvent) -> LearningEventOut:
    return LearningEventOut(
        id=e.id,
        event_type=e.event_type,
        pattern_key=e.pattern_key,
        status=e.status,
        title=e.title,
        description=e.description,
        payload=e.payload,
        source_feedback_id=e.source_feedback_id,
        decided_at=e.decided_at,
        resulting_preference_id=e.resulting_preference_id,
        resulting_dna_version_id=e.resulting_dna_version_id,
        created_at=e.created_at,
    )


def _missing() -> list[str]:
    return [] if ai_available() else ["text generation (ANTHROPIC_API_KEY)"]


def _require_available() -> None:
    if not ai_available():
        raise ServiceUnavailable(
            "Drafting is not available on this server: text generation (ANTHROPIC_API_KEY) is not configured.",
            code="generation_unavailable",
        )


async def _dispatch_after_commit(jobs: list[tuple[uuid.UUID, str]]) -> None:
    await dispatch(jobs)


async def _mode_slug(db: WorkspaceDb, mode_id: uuid.UUID | None) -> str | None:
    if mode_id is None:
        return None
    mode = await db.get(WritingMode, mode_id)
    return mode.slug if mode else None


async def _project_out(db: WorkspaceDb, p: ContentProject) -> ContentProjectOut:
    count = await db.scalar(
        select(func.count())
        .select_from(GeneratedDraft)
        .where(GeneratedDraft.project_id == p.id, GeneratedDraft.deleted_at.is_(None))
    )
    return ContentProjectOut(
        id=p.id,
        title=p.title,
        description=p.description,
        content_type=p.content_type,
        mode=await _mode_slug(db, p.mode_id),
        audience=(p.audience or {}).get("description"),
        status=p.status,
        draft_count=int(count or 0),
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


async def _run_out(db: WorkspaceDb, run: GenerationRun) -> dict[str, Any]:
    research = await db.get(ResearchSession, run.research_session_id) if run.research_session_id else None
    req = run.request or {}
    return {
        "id": run.id,
        "project_id": run.project_id,
        "kind": run.kind,
        "status": run.status,
        "current_step": run.current_step,
        "stage_message": run.stage_message,
        "content_type": run.content_type,
        "mode": run.mode_slug,
        "topic": str(req.get("topic") or ""),
        "mode_selection": run.mode_selection,
        "intent": run.intent,
        "angles": run.angles,
        "selected_angle": run.selected_angle,
        "angles_first": bool(req.get("angles_first")),
        "research_session_id": run.research_session_id,
        "research_status": research.status if research else None,
        "warnings": list(run.warnings or []),
        "error_code": run.error_code,
        "error_message": run.error_message,
        "estimated_cost_usd": run.estimated_cost_usd,
        "cost_usd": run.cost_usd,
        "tokens_in": run.tokens_in,
        "tokens_out": run.tokens_out,
        "job_id": run.background_job_id,
        "draft_id": run.draft_id,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
    }


def _version_out(v: DraftVersion) -> DraftVersionOut:
    return DraftVersionOut(
        id=v.id,
        version_number=v.version_number,
        origin=v.origin,
        word_count=v.word_count,
        note=v.note,
        generation_run_id=v.generation_run_id,
        parent_version_id=v.parent_version_id,
        created_at=v.created_at,
    )


async def _version_detail(db: WorkspaceDb, v: DraftVersion) -> DraftVersionDetailOut:
    claim_markers = await db.scalars(
        select(DraftClaimReference.marker).where(DraftClaimReference.draft_version_id == v.id)
    )
    res_markers = await db.scalars(
        select(ResourceGenerationReference.marker).where(ResourceGenerationReference.draft_version_id == v.id)
    )
    return DraftVersionDetailOut(
        **_version_out(v).model_dump(),
        text=v.plain_text,
        doc=v.doc,
        markers=sorted([*claim_markers, *res_markers]),
    )


async def _draft_out(db: WorkspaceDb, d: GeneratedDraft) -> DraftOut:
    current = await db.get(DraftVersion, d.current_version_id) if d.current_version_id else None
    count = await db.scalar(select(func.count()).select_from(DraftVersion).where(DraftVersion.draft_id == d.id))
    return DraftOut(
        id=d.id,
        title=d.title,
        status=d.status,
        content_type=d.content_type,
        mode=d.mode_slug,
        project_id=d.project_id,
        representative=d.representative,
        word_count=current.word_count if current else 0,
        version_count=int(count or 0),
        created_at=d.created_at,
        updated_at=d.updated_at,
    )


async def _resume_if_stale(db: WorkspaceDb, run: GenerationRun, background: BackgroundTasks) -> None:
    """A run still waiting on research that has ended is queued now (the research job normally does this)."""
    if run.status != "waiting_research" or run.research_session_id is None:
        return
    jobs = await gen.resume_waiting_runs(db, run.research_session_id)
    if jobs:
        await db.flush()
        background.add_task(_dispatch_after_commit, jobs)


# ---------------------------------------------------------------------------------------- reference data


@router.get("/status", response_model=ContentStatusOut)
async def content_status(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> ContentStatusOut:
    s = get_settings()
    used, active = await gen.usage(db, user.workspace_id)
    estimates = {}
    for ct in CONTENT_TYPES:
        typical, worst = gen.estimate_cost(ct)
        estimates[ct] = {"typical_usd": typical, "max_usd": worst}
    missing = _missing()
    return ContentStatusOut(
        available=not missing,
        missing=missing,
        research_available=search_configured() and not missing,
        runs_this_month=used,
        monthly_limit=s.generation_max_runs_per_month,
        active_runs=active,
        active_limit=s.generation_max_active_runs,
        estimates=estimates,
    )


@router.get("/modes", response_model=list[ContentModeOut])
async def list_modes(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> list[ContentModeOut]:
    return [
        ContentModeOut(slug=m.slug, name=m.name, purpose=m.purpose, structures=list(m.structures or []))
        for m in await context.active_modes(db)
    ]


@router.post("/recommend-mode", response_model=RecommendModeOut)
async def recommend_mode(
    body: RecommendModeIn, db: WorkspaceDb, user: CurrentUser = Depends(require_verified_email)
) -> RecommendModeOut:
    """Suggest a writing mode with a one-sentence rationale (fast model, falling back to keyword cues)."""
    await hit(RECOMMEND_PER_USER, str(user.user_id))
    modes = await context.active_modes(db)
    if not modes:
        raise ServiceUnavailable("No writing modes are configured.", code="no_modes")
    slugs = [m.slug for m in modes]
    names = {m.slug: m.name for m in modes}
    request = body.model_dump()
    if ai_available():
        try:
            result = await asyncio.wait_for(
                generate_metered(
                    db,
                    CallScope(workspace_id=user.workspace_id, user_id=user.user_id, step_key="recommend_mode"),
                    "classify_intent",
                    [
                        Message(
                            "user",
                            prompts.INTENT_PROMPT.format(
                                **intent.intent_prompt_values(request),
                                modes=intent.modes_list([(m.slug, m.purpose) for m in modes]),
                            ),
                        )
                    ],
                    system=prompts.INTENT_SYSTEM,
                    json_schema=prompts.intent_schema(slugs),
                ),
                timeout=RECOMMEND_TIMEOUT_S,
            )
            parsed = intent.parse_intent(result.text, slugs)
            if parsed is not None:
                return RecommendModeOut(
                    mode=parsed["suggested_mode"],
                    name=names[parsed["suggested_mode"]],
                    rationale=parsed["mode_rationale"],
                    source="ai",
                    research_need=parsed["research_need"],
                )
        except (AIError, TimeoutError):
            pass
    text = " ".join(str(request.get(k) or "") for k in ("topic", "objective", "notes"))
    slug, rationale = intent.heuristic_mode(text, slugs)
    return RecommendModeOut(mode=slug, name=names[slug], rationale=rationale, source="heuristic")


# -------------------------------------------------------------------------------------------- projects


@router.post("/projects", response_model=ContentProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ContentProjectIn, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(require_verified_email)
) -> ContentProjectOut:
    await hit(EDIT_PER_USER, str(user.user_id))
    mode_id = (await gen.mode_by_slug(db, body.mode)).id if body.mode else None
    project = ContentProject(
        workspace_id=user.workspace_id,
        created_by=user.user_id,
        title=body.title.strip(),
        description=(body.description or "").strip() or None,
        content_type=body.content_type,
        mode_id=mode_id,
        audience={"description": body.audience.strip()} if body.audience and body.audience.strip() else {},
    )
    db.add(project)
    await db.flush()
    await record(
        db,
        "content.project_created",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="content_project",
        target_id=str(project.id),
    )
    await db.refresh(project)
    return await _project_out(db, project)


@router.get("/projects", response_model=list[ContentProjectOut])
async def list_projects(
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    include_archived: bool = False,
) -> list[ContentProjectOut]:
    q = select(ContentProject).where(ContentProject.deleted_at.is_(None))
    if not include_archived:
        q = q.where(ContentProject.status == "active")
    rows = await db.scalars(q.order_by(ContentProject.updated_at.desc()).limit(200))
    return [await _project_out(db, p) for p in rows]


@router.get("/projects/{project_id}", response_model=ContentProjectOut)
async def get_project(
    project_id: uuid.UUID, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> ContentProjectOut:
    return await _project_out(db, await gen.get_project(db, project_id))


@router.patch("/projects/{project_id}", response_model=ContentProjectOut)
async def update_project(
    project_id: uuid.UUID,
    body: ContentProjectPatch,
    request: Request,
    db: WorkspaceDb,
    user: CurrentUser = Depends(require_verified_email),
) -> ContentProjectOut:
    await hit(EDIT_PER_USER, str(user.user_id))
    project = await gen.get_project(db, project_id)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("title"):
        project.title = changes["title"].strip()
    if "description" in changes:
        project.description = (changes["description"] or "").strip() or None
    if changes.get("content_type"):
        project.content_type = changes["content_type"]
    if "mode" in changes:
        project.mode_id = (await gen.mode_by_slug(db, changes["mode"])).id if changes["mode"] else None
    if "audience" in changes:
        value = (changes["audience"] or "").strip()
        project.audience = {"description": value} if value else {}
    if changes.get("status"):
        project.status = changes["status"]
    await db.flush()
    await record(
        db,
        "content.project_updated",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="content_project",
        target_id=str(project.id),
        metadata={"fields": sorted(changes)},
    )
    await db.refresh(project)
    return await _project_out(db, project)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(require_verified_email)
) -> Response:
    """Soft-delete the project. Its drafts stay in the library, no longer attached to a project."""
    project = await gen.get_project(db, project_id)
    project.deleted_at = gen._now()
    project.status = "archived"
    await db.execute(update(GeneratedDraft).where(GeneratedDraft.project_id == project.id).values(project_id=None))
    await db.execute(delete(ResourcePermissionProject).where(ResourcePermissionProject.project_id == project.id))
    await record(
        db,
        "content.project_deleted",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="content_project",
        target_id=str(project.id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------------------------------- generation


@router.post("/generate", response_model=GenerateOut, status_code=status.HTTP_202_ACCEPTED)
async def generate(
    body: GenerateIn,
    request: Request,
    background: BackgroundTasks,
    db: WorkspaceDb,
    user: CurrentUser = Depends(require_verified_email),
) -> GenerateOut:
    _require_available()
    if body.research.enabled and body.research.session_id is None and not search_configured():
        raise ServiceUnavailable(
            "Research is not available on this server: web search (TAVILY_API_KEY) is not configured.",
            code="research_unavailable",
        )
    await hit(GENERATE_PER_USER, str(user.user_id))
    payload = body.model_dump()
    payload["topic"] = body.topic.strip()
    payload["research"]["questions"] = [q.strip() for q in body.research.questions if q.strip()]
    run, jobs, remaining = await gen.start_run(db, user.workspace_id, user.user_id, payload)
    typical, worst = gen.estimate_cost(body.content_type, body.max_refinement_cycles)
    await record(
        db,
        "content.generation_started",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generation_run",
        target_id=str(run.id),
        metadata={
            "content_type": body.content_type,
            "mode": body.mode,
            "research": "new" if run.status == "waiting_research" else ("reuse" if body.research.session_id else None),
            "resource_ids": len(body.resource_ids),
        },
    )
    background.add_task(_dispatch_after_commit, jobs)
    await db.refresh(run)
    research_job = next((jid for jid, queue in jobs if queue == "research"), None)
    return GenerateOut(
        run=GenerationRunOut(**await _run_out(db, run)),
        job_id=run.background_job_id,
        research_job_id=research_job,
        estimated_cost_usd=typical,
        max_cost_usd=worst,
        quota_remaining=max(0, remaining),
    )


@router.get("/history", response_model=list[GenerationRunOut])
async def history(
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    project_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[GenerationRunOut]:
    q = select(GenerationRun)
    if project_id:
        q = q.where(GenerationRun.project_id == project_id)
    rows = await db.scalars(q.order_by(GenerationRun.created_at.desc()).limit(limit).offset(offset))
    return [GenerationRunOut(**await _run_out(db, r)) for r in rows]


@router.get("/runs/{run_id}", response_model=GenerationRunDetailOut)
async def get_run(
    run_id: uuid.UUID, background: BackgroundTasks, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> GenerationRunDetailOut:
    run = await gen.get_run(db, run_id)
    await _resume_if_stale(db, run, background)
    partial = None
    if run.status == "running" and run.current_step == "draft":
        try:
            raw = await get_redis().get(partial_key(run.id))
            partial = raw.decode() if isinstance(raw, bytes) else raw
        except Exception:  # noqa: BLE001 - the stream is a convenience; the saved draft is the record
            partial = None
    steps = await gen.run_steps(db, run.id)
    return GenerationRunDetailOut(
        **await _run_out(db, run),
        steps=[
            GenerationStepOut(
                step_key=s.step_key,
                ordinal=s.ordinal,
                status=s.status,
                model=s.model,
                cost_usd=s.cost_usd,
                tokens=s.tokens,
                latency_ms=s.latency_ms,
                attempts=s.attempts,
                error_code=s.error_code,
                started_at=s.started_at,
                finished_at=s.finished_at,
            )
            for s in steps
        ],
        budget=run.context_budget_report,
        partial_text=partial,
    )


@router.post("/runs/{run_id}/select-angle", response_model=GenerationRunOut)
async def select_angle(
    run_id: uuid.UUID,
    body: SelectAngleIn,
    request: Request,
    background: BackgroundTasks,
    db: WorkspaceDb,
    user: CurrentUser = Depends(require_verified_email),
) -> GenerationRunOut:
    _require_available()
    run = await gen.get_run(db, run_id)
    job = await gen.select_angle(db, run, body.index)
    await record(
        db,
        "content.angle_selected",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generation_run",
        target_id=str(run.id),
        metadata={"index": body.index},
    )
    background.add_task(_dispatch_after_commit, [job])
    await db.flush()
    await db.refresh(run)
    return GenerationRunOut(**await _run_out(db, run))


@router.post("/runs/{run_id}/cancel", response_model=GenerationRunOut)
async def cancel_run(
    run_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(require_verified_email)
) -> GenerationRunOut:
    run = await gen.get_run(db, run_id)
    await gen.cancel_run(db, run)
    await record(
        db,
        "content.run_cancelled",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generation_run",
        target_id=str(run.id),
    )
    await db.flush()
    await db.refresh(run)
    return GenerationRunOut(**await _run_out(db, run))


# ---------------------------------------------------------------------------------------------- drafts


@router.get("/drafts", response_model=list[DraftOut])
async def list_drafts(
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    project_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[DraftOut]:
    q = select(GeneratedDraft).where(GeneratedDraft.deleted_at.is_(None))
    if project_id:
        q = q.where(GeneratedDraft.project_id == project_id)
    rows = await db.scalars(q.order_by(GeneratedDraft.updated_at.desc()).limit(limit).offset(offset))
    return [await _draft_out(db, d) for d in rows]


@router.get("/{draft_id}", response_model=DraftDetailOut)
async def get_draft(draft_id: uuid.UUID, db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> DraftDetailOut:
    draft = await gen.get_draft(db, draft_id)
    current = await db.get(DraftVersion, draft.current_version_id) if draft.current_version_id else None
    run_id = await db.scalar(
        select(GenerationRun.id).where(GenerationRun.draft_id == draft.id).order_by(GenerationRun.created_at).limit(1)
    )
    return DraftDetailOut(
        **(await _draft_out(db, draft)).model_dump(),
        current_version=await _version_detail(db, current) if current else None,
        run_id=run_id,
    )


@router.patch("/{draft_id}", response_model=DraftOut)
async def update_draft(
    draft_id: uuid.UUID,
    body: DraftPatch,
    request: Request,
    db: WorkspaceDb,
    user: CurrentUser = Depends(require_verified_email),
) -> DraftOut:
    draft = await gen.get_draft(db, draft_id)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("title"):
        draft.title = changes["title"].strip()
    if changes.get("status"):
        draft.status = changes["status"]
    draft.updated_at = gen._now()
    await db.flush()
    await record(
        db,
        "content.draft_updated",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generated_draft",
        target_id=str(draft.id),
        metadata={"fields": sorted(changes)},
    )
    await db.refresh(draft)
    return await _draft_out(db, draft)


@router.delete("/{draft_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_draft(
    draft_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(require_verified_email)
) -> Response:
    draft = await gen.get_draft(db, draft_id)
    await gen.soft_delete_draft(db, draft)
    await record(
        db,
        "content.draft_deleted",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generated_draft",
        target_id=str(draft.id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{draft_id}/versions", response_model=list[DraftVersionOut])
async def list_versions(
    draft_id: uuid.UUID, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> list[DraftVersionOut]:
    draft = await gen.get_draft(db, draft_id)
    return [_version_out(v) for v in await gen.versions(db, draft.id)]


@router.get("/{draft_id}/versions/{version_id}", response_model=DraftVersionDetailOut)
async def get_version(
    draft_id: uuid.UUID, version_id: uuid.UUID, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> DraftVersionDetailOut:
    draft = await gen.get_draft(db, draft_id)
    return await _version_detail(db, await gen.get_version(db, draft, version_id))


@router.post("/{draft_id}/versions", response_model=DraftSaveOut, status_code=status.HTTP_201_CREATED)
async def save_version(
    draft_id: uuid.UUID,
    body: DraftSaveIn,
    request: Request,
    db: WorkspaceDb,
    user: CurrentUser = Depends(require_verified_email),
) -> DraftSaveOut:
    """Save the user's edit as a new version. `base_version_id` must be the current version, so two tabs cannot
    silently overwrite each other's edits."""
    await hit(EDIT_PER_USER, str(user.user_id))
    draft = await gen.get_draft(db, draft_id)
    if draft.current_version_id != body.base_version_id:
        raise Conflict(
            "This draft changed since you opened it. Reload to see the latest version.", code="version_conflict"
        )
    base = await gen.get_version(db, draft, body.base_version_id)
    text = body.text.replace("\r\n", "\n").strip()
    if not text:
        raise ValidationFailed("The draft cannot be empty.", code="empty_draft")
    if text == base.plain_text:
        raise ValidationFailed("Nothing changed since the current version.", code="no_changes")
    version = await gen.add_version(
        db, draft, text=text, origin="user_edit", user_id=user.user_id, parent=base, note=body.note
    )
    unreferenced = await gen.carry_references(db, base, version)
    proposals = await learning_service.record_edit(
        db, workspace_id=user.workspace_id, user_id=user.user_id, draft=draft, base=base, edited=version
    )
    await record(
        db,
        "content.version_saved",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generated_draft",
        target_id=str(draft.id),
        metadata={"version": version.version_number, "learning_proposals": len(proposals)},
    )
    await db.refresh(version)
    return DraftSaveOut(
        version=await _version_detail(db, version),
        unreferenced_markers=unreferenced,
        learning_proposals=[learning_event_out(e) for e in proposals],
    )


@router.post("/{draft_id}/versions/{version_id}/restore", response_model=DraftVersionDetailOut)
async def restore_version(
    draft_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    db: WorkspaceDb,
    user: CurrentUser = Depends(require_verified_email),
) -> DraftVersionDetailOut:
    """Restoring never deletes history: it adds a new version with the old text and the old references."""
    draft = await gen.get_draft(db, draft_id)
    source = await gen.get_version(db, draft, version_id)
    if source.id == draft.current_version_id:
        raise Conflict("That version is already the current one.", code="already_current")
    version = await gen.add_version(
        db,
        draft,
        text=source.plain_text,
        origin="restore",
        user_id=user.user_id,
        parent=source,
        note=f"Restored version {source.version_number}",
    )
    await gen.carry_references(db, source, version)
    await record(
        db,
        "content.version_restored",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generated_draft",
        target_id=str(draft.id),
        metadata={"restored": source.version_number, "version": version.version_number},
    )
    await db.refresh(version)
    return await _version_detail(db, version)


# ------------------------------------------------------------------------------------ review and feedback


@router.get("/{draft_id}/evaluation", response_model=DraftEvaluationOut)
async def draft_evaluation(
    draft_id: uuid.UUID,
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    version_id: uuid.UUID | None = None,
) -> DraftEvaluationOut:
    """The latest review of a version (the current one by default), with its findings and the user's own
    responses to them. `evaluation` is null when the version has not been reviewed."""
    draft = await gen.get_draft(db, draft_id)
    vid = version_id or draft.current_version_id
    if vid is None:
        return DraftEvaluationOut(evaluation=None, rating=None, thumbs=None)
    version = await gen.get_version(db, draft, vid)
    feedback = list(
        await db.scalars(
            select(UserFeedback)
            .where(UserFeedback.draft_version_id == version.id)
            .order_by(UserFeedback.created_at.desc())
        )
    )
    rating = next((int(f.value["rating"]) for f in feedback if f.kind == "rating"), None)
    thumbs = next((f.value["thumbs"] for f in feedback if f.kind == "thumbs"), None)
    responses: dict[uuid.UUID, Literal["accepted", "dismissed"]] = {}
    for f in feedback:  # newest first: the latest response to a finding wins
        if f.kind in ("suggestion_accepted", "suggestion_rejected") and f.target_id and f.target_id not in responses:
            responses[f.target_id] = "accepted" if f.kind == "suggestion_accepted" else "dismissed"
    evaluation = await evaluation_service.latest_evaluation(db, version.id)
    if evaluation is None:
        return DraftEvaluationOut(evaluation=None, rating=rating, thumbs=thumbs)
    rows = await evaluation_service.evaluation_findings(db, evaluation.id)
    return DraftEvaluationOut(
        evaluation=EvaluationOut(
            id=evaluation.id,
            draft_version_id=version.id,
            version_number=version.version_number,
            generation_run_id=evaluation.generation_run_id,
            revision_status=evaluation.revision_status,
            result=evaluation.result,
            critic_model=evaluation.critic_model,
            critic_available=evaluation.critic_available,
            created_at=evaluation.created_at,
            findings=[
                FindingOut(
                    id=r.id,
                    ordinal=r.ordinal,
                    source=r.source,
                    type=r.type,
                    criterion_key=r.criterion_key,
                    verdict=r.verdict,
                    severity=r.severity,
                    blocking=r.blocking,
                    span_start=r.span_start,
                    span_end=r.span_end,
                    excerpt=r.excerpt,
                    explanation=r.explanation,
                    direction=r.direction,
                    data=r.data,
                    resolved_in_version_id=r.resolved_in_version_id,
                    user_response=responses.get(r.id),
                )
                for r in rows
            ],
        ),
        rating=rating,
        thumbs=thumbs,
    )


@router.post("/{draft_id}/review", response_model=ReviewOut, status_code=status.HTTP_202_ACCEPTED)
async def review_draft(
    draft_id: uuid.UUID,
    body: ReviewIn,
    request: Request,
    background: BackgroundTasks,
    db: WorkspaceDb,
    user: CurrentUser = Depends(require_verified_email),
) -> ReviewOut:
    """Review a version again (`refine: false`), or review it and improve what fails (`refine: true`). Runs in the
    background like generation; an improvement is saved as a new `ai_refine` version and never overwrites one."""
    _require_available()
    await hit(GENERATE_PER_USER, str(user.user_id))
    draft = await gen.get_draft(db, draft_id)
    vid = body.version_id or draft.current_version_id
    if vid is None:
        raise ValidationFailed("This draft has no versions yet.", code="no_versions")
    version = await gen.get_version(db, draft, vid)
    if body.refine and version.id != draft.current_version_id:
        raise ValidationFailed(
            "Only the current version can be improved. Restore this version first.", code="not_current_version"
        )
    run, job, remaining = await gen.start_review(
        db,
        user.workspace_id,
        user.user_id,
        draft,
        version,
        refine=body.refine,
        max_refinement_cycles=body.max_refinement_cycles,
    )
    typical, worst = gen.estimate_review_cost(draft.content_type, refine=body.refine, cycles=body.max_refinement_cycles)
    await record(
        db,
        "content.review_started",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generated_draft",
        target_id=str(draft.id),
        metadata={"run_id": str(run.id), "kind": run.kind, "version": version.version_number},
    )
    background.add_task(_dispatch_after_commit, [job])
    await db.refresh(run)
    return ReviewOut(
        run=GenerationRunOut(**await _run_out(db, run)),
        job_id=run.background_job_id,
        estimated_cost_usd=typical,
        max_cost_usd=worst,
        quota_remaining=max(0, remaining),
    )


@router.post("/{draft_id}/feedback", response_model=FeedbackOut, status_code=status.HTTP_201_CREATED)
async def draft_feedback(
    draft_id: uuid.UUID,
    body: FeedbackIn,
    request: Request,
    db: WorkspaceDb,
    user: CurrentUser = Depends(require_verified_email),
) -> FeedbackOut:
    """Rate a version, give it a thumbs up or down, comment on it, or accept or dismiss one review finding.
    Feedback is stored for the review history; it never changes the Writing DNA by itself."""
    await hit(EDIT_PER_USER, str(user.user_id))
    draft = await gen.get_draft(db, draft_id)
    vid = body.version_id or draft.current_version_id
    if vid is None:
        raise ValidationFailed("This draft has no versions yet.", code="no_versions")
    version = await gen.get_version(db, draft, vid)
    target_type, target_id = "draft_version", version.id
    value: dict[str, Any]
    if body.kind == "rating":
        if body.rating is None:
            raise ValidationFailed("Give a rating from 1 to 5.", code="rating_required")
        value = {"rating": body.rating}
    elif body.kind == "thumbs":
        if body.thumbs is None:
            raise ValidationFailed("Choose thumbs up or down.", code="thumbs_required")
        value = {"thumbs": body.thumbs}
    elif body.kind == "comment":
        comment = (body.comment or "").strip()
        if not comment:
            raise ValidationFailed("The comment is empty.", code="comment_required")
        value = {"comment": comment}
    else:
        if body.finding_id is None:
            raise ValidationFailed("Say which finding this is about.", code="finding_required")
        finding = await db.scalar(
            select(EvaluationFinding)
            .join(
                WritingEvaluation,
                WritingEvaluation.id == EvaluationFinding.evaluation_id,
            )
            .join(DraftVersion, DraftVersion.id == WritingEvaluation.draft_version_id)
            .where(EvaluationFinding.id == body.finding_id, DraftVersion.draft_id == draft.id)
        )
        if finding is None:
            raise ValidationFailed("That finding does not belong to this draft.", code="finding_not_found")
        target_type, target_id = "finding", finding.id
        value = {"type": finding.type, "source": finding.source, "criterion_key": finding.criterion_key}
    row = await learning_service.record_feedback(
        db,
        workspace_id=user.workspace_id,
        user_id=user.user_id,
        draft=draft,
        version_id=version.id,
        kind=body.kind,
        target_type=target_type,
        target_id=target_id,
        value=value,
    )
    await record(
        db,
        "content.feedback_recorded",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="generated_draft",
        target_id=str(draft.id),
        metadata={"kind": body.kind, "version": version.version_number},
    )
    await db.refresh(row)
    return FeedbackOut(
        id=row.id,
        kind=row.kind,
        target_type=row.target_type,
        target_id=row.target_id,
        draft_version_id=row.draft_version_id,
        created_at=row.created_at,
    )


@router.get("/{draft_id}/provenance")
async def draft_provenance(
    draft_id: uuid.UUID,
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    version_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Which professional knowledge, Writing DNA version and exemplars, resource passages and verified research
    claims a version was written with. Each system has its own section; none is merged into another."""
    draft = await gen.get_draft(db, draft_id)
    vid = version_id or draft.current_version_id
    if vid is None:
        raise ValidationFailed("This draft has no versions yet.", code="no_versions")
    version = await gen.get_version(db, draft, vid)
    return await gen.provenance(db, draft, version)


@router.get("/{draft_id}/export", response_class=PlainTextResponse)
async def export_draft(
    draft_id: uuid.UUID,
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    format: Literal["linkedin_text", "markdown"] = "linkedin_text",
) -> PlainTextResponse:
    """`linkedin_text`: ready to paste, citation markers removed. `markdown`: markers kept, sources listed."""
    draft = await gen.get_draft(db, draft_id)
    if draft.current_version_id is None:
        raise ValidationFailed("This draft has no versions yet.", code="no_versions")
    version = await gen.get_version(db, draft, draft.current_version_id)
    if format == "linkedin_text":
        return PlainTextResponse(citations.strip_markers(version.plain_text))
    prov = await gen.provenance(db, draft, version)
    lines = [f"# {draft.title}", "", version.plain_text, ""]
    sources = []
    for c in prov["research_claims"]:
        src = c["sources"][0] if c["sources"] else None
        where = f" ({src['publisher']}, <{src['url']}>)" if src else ""
        sources.append(f"- [{c['marker']}] {c['statement']}{where}")
    for r in prov["resources"]:
        sources.append(f"- [{r['marker']}] Resource: {r['title'] or 'deleted resource'}")
    if sources:
        lines += ["## Sources", "", *sources, ""]
    return PlainTextResponse("\n".join(lines), media_type="text/markdown")
