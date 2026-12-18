"""Generation service: projects, runs, quotas and cost estimates, drafts, versions and provenance."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.metering import worst_case_cost
from app.ai.registry import task_config
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, TooManyRequests, ValidationFailed
from app.domain.generation import budget as budget_mod
from app.domain.generation import citations
from app.domain.jobs.service import create_job, request_cancel
from app.domain.research import service as research_service
from app.domain.resources.search import permission_predicates
from app.models import BackgroundJob
from app.models.content import (
    ACTIVE_RUN_STATUSES,
    ContentProject,
    DraftClaimReference,
    DraftKnowledgeReference,
    DraftVersion,
    GeneratedDraft,
    GenerationRun,
    GenerationStep,
    ResourceGenerationReference,
)
from app.models.dna import CONTENT_TYPES, WritingDnaVersion, WritingExample
from app.models.mastery import KnowledgeItem, KnowledgeItemVersion, WritingMode
from app.models.research import ResearchClaim, ResearchClaimSource, ResearchSession, ResearchSource
from app.models.resources import Resource, ResourceSegment

RUN_GENERATION = "generation.run"
JobRef = tuple[uuid.UUID, str]
TERMINAL_RESEARCH = ("completed", "failed", "cancelled")

# Typical output sizes, used for the cost estimate shown before a run starts.
_TYPICAL_OUTPUT = {"intent": 400, "plan": 2500, "draft_short": 900, "draft_long": 3000}


def _now() -> datetime:
    return datetime.now(UTC)


def month_start(now: datetime | None = None) -> datetime:
    now = now or _now()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


# --------------------------------------------------------------------------------------------- quotas


async def usage(session: AsyncSession, workspace_id: uuid.UUID) -> tuple[int, int]:
    used = await session.scalar(
        select(func.count())
        .select_from(GenerationRun)
        .where(
            GenerationRun.workspace_id == workspace_id,
            # Every run that calls a model counts: generation, refinement and review alike.
            GenerationRun.created_at >= month_start(),
        )
    )
    active = await session.scalar(
        select(func.count())
        .select_from(GenerationRun)
        .where(GenerationRun.workspace_id == workspace_id, GenerationRun.status.in_(ACTIVE_RUN_STATUSES))
    )
    return int(used or 0), int(active or 0)


async def check_quotas(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    """Raise if the workspace is at its active or monthly limit; return the generations left this month."""
    s = get_settings()
    used, active = await usage(session, workspace_id)
    if active >= s.generation_max_active_runs:
        raise Conflict(
            f"You already have {active} drafts in progress. Wait for one to finish or cancel it.",
            code="generation_active_limit",
        )
    if used >= s.generation_max_runs_per_month:
        start = month_start()
        next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        raise TooManyRequests(
            int((next_month - _now()).total_seconds()),
            f"Your workspace has used its {s.generation_max_runs_per_month} drafts for this month.",
        )
    return s.generation_max_runs_per_month - used


def estimate_cost(content_type: str, refinement_cycles: int = 1) -> tuple[Decimal, Decimal]:
    """(typical, worst case) model cost of one run in USD, from the configured price table, including the critique
    and up to `refinement_cycles` refinement rounds.

    Typical assumes the input target and usual output sizes; worst case assumes the input ceiling and every call
    using its full output allowance. Research and embeddings are billed separately and are not included.
    """
    s = get_settings()
    factor = 2 if content_type in budget_mod.LONG_FORM else 1
    target, ceiling = s.generation_input_target_tokens * factor, s.generation_input_ceiling_tokens * factor
    intent, plan, draft = task_config("classify_intent"), task_config("idea_development"), task_config("draft")
    draft_out = _TYPICAL_OUTPUT["draft_long" if factor == 2 else "draft_short"]
    typical = (
        worst_case_cost(intent.model, 1500, _TYPICAL_OUTPUT["intent"])
        + worst_case_cost(plan.model, target, _TYPICAL_OUTPUT["plan"])
        + worst_case_cost(draft.model, target + _TYPICAL_OUTPUT["plan"], draft_out)
    )
    worst = (
        worst_case_cost(intent.model, 3000, intent.max_tokens)
        + worst_case_cost(plan.model, ceiling, plan.max_tokens)
        + worst_case_cost(draft.model, ceiling + plan.max_tokens, draft.max_tokens)
    )
    review_typical, review_worst = estimate_review_cost(
        content_type, refine=refinement_cycles > 0, cycles=refinement_cycles
    )
    return (typical + review_typical).quantize(Decimal("0.0001")), (worst + review_worst).quantize(Decimal("0.0001"))


def estimate_review_cost(content_type: str, *, refine: bool, cycles: int) -> tuple[Decimal, Decimal]:
    """(typical, worst case) cost of a critique, plus `cycles` rounds of refine + re-critique when refining."""
    factor = 2 if content_type in budget_mod.LONG_FORM else 1
    critic, refiner = task_config("critique"), task_config("refine")
    draft_in = _TYPICAL_OUTPUT["draft_long" if factor == 2 else "draft_short"]
    critic_in = 2500 * factor + draft_in
    one_critique = worst_case_cost(critic.model, critic_in, 1200)
    one_critique_worst = worst_case_cost(critic.model, critic_in * 2, critic.max_tokens)
    one_refine = worst_case_cost(refiner.model, critic_in, 800)
    one_refine_worst = worst_case_cost(refiner.model, critic_in * 2, refiner.max_tokens)
    rounds = cycles if refine else 0
    typical = one_critique + rounds * (one_refine + one_critique)
    # A refine round can retry once under the stricter instruction.
    worst = one_critique_worst + rounds * (2 * one_refine_worst + one_critique_worst)
    return typical.quantize(Decimal("0.0001")), worst.quantize(Decimal("0.0001"))


# ------------------------------------------------------------------------------------------- projects


async def get_project(session: AsyncSession, project_id: uuid.UUID) -> ContentProject:
    project = await session.get(ContentProject, project_id)
    if project is None or project.deleted_at is not None:
        raise NotFound("Project not found.", code="project_not_found")
    return project


async def mode_by_slug(session: AsyncSession, slug: str) -> WritingMode:
    mode = await session.scalar(select(WritingMode).where(WritingMode.slug == slug, WritingMode.active.is_(True)))
    if mode is None:
        raise ValidationFailed("Unknown writing mode.", code="invalid_mode")
    return mode


def check_content_type(content_type: str) -> None:
    if content_type not in CONTENT_TYPES:
        raise ValidationFailed("Unknown content type.", code="invalid_content_type")


# ----------------------------------------------------------------------------------------------- runs


async def _new_job(session: AsyncSession, run: GenerationRun) -> JobRef:
    job = await create_job(
        session,
        job_type=RUN_GENERATION,
        queue="ai",
        workspace_id=run.workspace_id,
        created_by=run.created_by,
        payload={"run_id": str(run.id)},
        max_attempts=2,
    )
    run.background_job_id = job.id
    await session.flush()
    return job.id, "ai"


async def start_run(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, request: dict[str, Any]
) -> tuple[GenerationRun, list[JobRef], int]:
    """Validate the request, check quotas, and queue the run (after research, when new research is requested)."""
    check_content_type(request["content_type"])
    remaining = await check_quotas(session, workspace_id)
    mode_id = None
    if request.get("mode"):
        mode_id = (await mode_by_slug(session, request["mode"])).id
    project = await get_project(session, request["project_id"]) if request.get("project_id") else None
    research = request.get("research") or {}
    research_session: ResearchSession | None = None
    if research.get("session_id"):
        research_session = await session.get(ResearchSession, research["session_id"])
        if research_session is None:
            raise ValidationFailed("Research session not found.", code="research_not_found")
        if research_session.status != "completed":
            raise ValidationFailed(
                "That research session has not completed, so its claims cannot be used yet.",
                code="research_not_completed",
            )
    typical, _worst = estimate_cost(request["content_type"], int(request.get("max_refinement_cycles", 1)))
    run = GenerationRun(
        workspace_id=workspace_id,
        created_by=user_id,
        project_id=project.id if project else None,
        kind="generate",
        mode_id=mode_id,
        mode_slug=request.get("mode"),
        content_type=request["content_type"],
        research_session_id=research_session.id if research_session else None,
        request=_jsonable(request),
        status="queued",
        stage_message="Waiting to start",
        estimated_cost_usd=typical,
    )
    session.add(run)
    await session.flush()
    jobs: list[JobRef] = []
    if research.get("enabled") and research_session is None:
        new_session, research_job = await research_service.start_session(
            session,
            workspace_id,
            user_id,
            topic=request["topic"],
            questions=list(research.get("questions") or []),
            depth=research.get("depth") or "standard",
            recency_days=research.get("recency_days"),
        )
        run.research_session_id = new_session.id
        run.status = "waiting_research"
        run.stage_message = "Researching the topic first"
        jobs.append(research_job)
    else:
        jobs.append(await _new_job(session, run))
    await session.flush()
    return run, jobs, remaining - 1


async def start_review(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    draft: GeneratedDraft,
    version: DraftVersion,
    *,
    refine: bool,
    max_refinement_cycles: int,
) -> tuple[GenerationRun, JobRef, int]:
    """Queue a review (`evaluate_only`) or an improvement (`refine`) of one version of an existing draft."""
    remaining = await check_quotas(session, workspace_id)
    active = await session.scalar(
        select(func.count())
        .select_from(GenerationRun)
        .where(GenerationRun.draft_id == draft.id, GenerationRun.status.in_(ACTIVE_RUN_STATUSES))
    )
    if active:
        raise Conflict("This draft is already being written or reviewed.", code="draft_busy")
    kind = "refine" if refine else "evaluate_only"
    mode_id = (
        await session.scalar(select(WritingMode.id).where(WritingMode.slug == draft.mode_slug))
        if draft.mode_slug
        else None
    )
    typical, _worst = estimate_review_cost(draft.content_type, refine=refine, cycles=max_refinement_cycles)
    run = GenerationRun(
        workspace_id=workspace_id,
        created_by=user_id,
        project_id=draft.project_id,
        kind=kind,
        mode_id=mode_id,
        mode_slug=draft.mode_slug,
        content_type=draft.content_type,
        draft_id=draft.id,
        request={
            "topic": draft.title,
            "version_id": str(version.id),
            "max_refinement_cycles": max_refinement_cycles if refine else 0,
        },
        status="queued",
        stage_message="Waiting to start",
        estimated_cost_usd=typical,
    )
    session.add(run)
    await session.flush()
    job = await _new_job(session, run)
    return run, job, remaining - 1


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


async def resume_waiting_runs(session: AsyncSession, research_session_id: uuid.UUID) -> list[JobRef]:
    """Queue runs that were waiting for this research session. Called when the research ends, however it ends:
    a run whose research failed still writes its draft, without research claims, and says so."""
    research = await session.get(ResearchSession, research_session_id)
    if research is None or research.status not in TERMINAL_RESEARCH:
        return []
    runs = await session.scalars(
        select(GenerationRun).where(
            GenerationRun.research_session_id == research_session_id, GenerationRun.status == "waiting_research"
        )
    )
    jobs = []
    for run in runs:
        run.status = "queued"
        run.stage_message = "Waiting to start"
        jobs.append(await _new_job(session, run))
    return jobs


async def get_run(session: AsyncSession, run_id: uuid.UUID) -> GenerationRun:
    run = await session.get(GenerationRun, run_id)
    if run is None:
        raise NotFound("Run not found.", code="run_not_found")
    return run


async def run_steps(session: AsyncSession, run_id: uuid.UUID) -> list[GenerationStep]:
    return list(
        await session.scalars(
            select(GenerationStep).where(GenerationStep.run_id == run_id).order_by(GenerationStep.ordinal)
        )
    )


async def select_angle(session: AsyncSession, run: GenerationRun, index: int) -> JobRef:
    if run.status != "awaiting_angle":
        raise Conflict("This run is not waiting for an angle.", code="not_awaiting_angle")
    if not run.angles or not 0 <= index < len(run.angles):
        raise ValidationFailed("Choose one of the angles offered.", code="invalid_angle")
    run.selected_angle = index
    run.status = "queued"
    run.stage_message = "Writing the draft"
    return await _new_job(session, run)


async def cancel_run(session: AsyncSession, run: GenerationRun) -> None:
    """Cancel now when nothing is running; otherwise ask the running job to stop at its next checkpoint."""
    if run.status not in ACTIVE_RUN_STATUSES:
        raise Conflict("This run has already finished.", code="run_finished")
    job = await session.get(BackgroundJob, run.background_job_id) if run.background_job_id else None
    if job is not None and job.status == "running" and run.status in ("queued", "running"):
        await request_cancel(session, job)
        run.stage_message = "Cancelling"
        return
    if job is not None and job.status in ("pending", "retrying"):
        await request_cancel(session, job)
    run.status = "cancelled"
    run.stage_message = "Cancelled"
    run.error_code = "cancelled"
    run.completed_at = _now()


# ---------------------------------------------------------------------------------------------- drafts


def text_to_doc(text: str) -> dict[str, Any]:
    """Tiptap-compatible JSON: one paragraph per blank-line block, single newlines as hard breaks."""
    content: list[dict[str, Any]] = []
    for block in [b for b in text.replace("\r\n", "\n").split("\n\n") if b.strip()]:
        nodes: list[dict[str, Any]] = []
        for i, line in enumerate(block.split("\n")):
            if i:
                nodes.append({"type": "hardBreak"})
            if line:
                nodes.append({"type": "text", "text": line})
        content.append({"type": "paragraph", "content": nodes})
    return {"type": "doc", "content": content}


def word_count(text: str) -> int:
    return len(citations.strip_markers(text).split())


async def get_draft(session: AsyncSession, draft_id: uuid.UUID) -> GeneratedDraft:
    draft = await session.get(GeneratedDraft, draft_id)
    if draft is None or draft.deleted_at is not None:
        raise NotFound("Draft not found.", code="draft_not_found")
    return draft


async def get_version(session: AsyncSession, draft: GeneratedDraft, version_id: uuid.UUID) -> DraftVersion:
    version = await session.get(DraftVersion, version_id)
    if version is None or version.draft_id != draft.id:
        raise NotFound("Version not found.", code="version_not_found")
    return version


async def versions(session: AsyncSession, draft_id: uuid.UUID) -> list[DraftVersion]:
    return list(
        await session.scalars(
            select(DraftVersion).where(DraftVersion.draft_id == draft_id).order_by(DraftVersion.version_number.desc())
        )
    )


async def add_version(
    session: AsyncSession,
    draft: GeneratedDraft,
    *,
    text: str,
    origin: str,
    user_id: uuid.UUID | None,
    run_id: uuid.UUID | None = None,
    parent: DraftVersion | None = None,
    note: str | None = None,
) -> DraftVersion:
    number = (
        await session.scalar(select(func.max(DraftVersion.version_number)).where(DraftVersion.draft_id == draft.id))
        or 0
    ) + 1
    version = DraftVersion(
        workspace_id=draft.workspace_id,
        draft_id=draft.id,
        version_number=number,
        origin=origin,
        doc=text_to_doc(text),
        plain_text=text,
        word_count=word_count(text),
        generation_run_id=run_id,
        parent_version_id=parent.id if parent else None,
        note=note,
        created_by=user_id,
    )
    session.add(version)
    await session.flush()
    draft.current_version_id = version.id
    draft.updated_at = _now()
    return version


async def carry_references(session: AsyncSession, source: DraftVersion, target: DraftVersion) -> list[str]:
    """Copy the source version's references to a new version for the markers its text still contains.

    Returns markers that the new text uses but the source never had; they are removed from nothing (the user wrote
    them) but get no reference, and the caller reports them.
    """
    claim_refs = list(
        await session.scalars(select(DraftClaimReference).where(DraftClaimReference.draft_version_id == source.id))
    )
    res_refs = list(
        await session.scalars(
            select(ResourceGenerationReference).where(ResourceGenerationReference.draft_version_id == source.id)
        )
    )
    known = {r.marker for r in claim_refs} | {r.marker for r in res_refs}
    found = citations.process(target.plain_text, known | _all_markers(target.plain_text))
    used = found.used
    for ref in claim_refs:
        if ref.marker in used:
            session.add(
                DraftClaimReference(
                    workspace_id=target.workspace_id,
                    draft_version_id=target.id,
                    claim_id=ref.claim_id,
                    research_session_id=ref.research_session_id,
                    marker=ref.marker,
                    statement=ref.statement,
                    claim_status=ref.claim_status,
                    spans=used[ref.marker].spans,
                )
            )
    for rref in res_refs:
        if rref.marker in used:
            session.add(
                ResourceGenerationReference(
                    workspace_id=target.workspace_id,
                    draft_version_id=target.id,
                    resource_id=rref.resource_id,
                    segment_id=rref.segment_id,
                    marker=rref.marker,
                    purpose=rref.purpose,
                    used_span=used[rref.marker].spans,
                    retrieval_score=rref.retrieval_score,
                )
            )
    knowledge = await session.scalars(
        select(DraftKnowledgeReference).where(DraftKnowledgeReference.draft_version_id == source.id)
    )
    for k in knowledge:
        session.add(
            DraftKnowledgeReference(
                workspace_id=target.workspace_id,
                draft_version_id=target.id,
                knowledge_item_version_id=k.knowledge_item_version_id,
                purpose=k.purpose,
                score=k.score,
            )
        )
    await session.flush()
    return sorted(m for m in used if m not in known)


def _all_markers(text: str) -> set[str]:
    return set(citations.process(text, set()).removed)


# ------------------------------------------------------------------------------------------- provenance


async def provenance(session: AsyncSession, draft: GeneratedDraft, version: DraftVersion) -> dict[str, Any]:
    """What each knowledge system contributed to one version, kept in separate sections."""
    run = await session.get(GenerationRun, version.generation_run_id) if version.generation_run_id else None
    if run is None:
        # A user edit or restore: provenance comes from the AI version it descends from.
        parent = version
        while run is None and parent.parent_version_id:
            parent_row = await session.get(DraftVersion, parent.parent_version_id)
            if parent_row is None:
                break
            parent = parent_row
            run = await session.get(GenerationRun, parent.generation_run_id) if parent.generation_run_id else None
    steps = await run_steps(session, run.id) if run else []
    by_key = {s.step_key: s for s in steps}

    dna: dict[str, Any] = {"version_id": None, "version_number": None, "status": None, "exemplars": []}
    if run is not None:
        style = by_key.get("style")
        dna["status"] = (style.output or {}).get("status") if style else None
        dna["applied_traits"] = len((style.output or {}).get("applied_keys") or []) if style else 0
        if run.dna_version_id:
            v = await session.get(WritingDnaVersion, run.dna_version_id)
            dna["version_id"] = run.dna_version_id
            dna["version_number"] = v.version_number if v else None
        ctx_step = by_key.get("context")
        ex_ids = [uuid.UUID(x) for x in ((ctx_step.output or {}).get("exemplars") or [])] if ctx_step else []
        if ex_ids:
            examples = {
                e.id: e for e in await session.scalars(select(WritingExample).where(WritingExample.id.in_(ex_ids)))
            }
            dna["exemplars"] = [
                {"id": i, "title": examples[i].title if i in examples else None, "available": i in examples}
                for i in ex_ids
            ]

    k_rows = (
        await session.execute(
            select(DraftKnowledgeReference, KnowledgeItemVersion, KnowledgeItem.kind)
            .join(KnowledgeItemVersion, KnowledgeItemVersion.id == DraftKnowledgeReference.knowledge_item_version_id)
            .join(KnowledgeItem, KnowledgeItem.id == KnowledgeItemVersion.knowledge_item_id)
            .where(DraftKnowledgeReference.draft_version_id == version.id)
            .order_by(DraftKnowledgeReference.purpose, KnowledgeItemVersion.title)
        )
    ).all()
    knowledge = [
        {
            "version_id": kv.id,
            "item_id": kv.knowledge_item_id,
            "title": kv.title,
            "kind": kind,
            "version": kv.version,
            "principle": kv.principle,
            "purpose": ref.purpose,
        }
        for ref, kv, kind in k_rows
    ]

    claims = []
    for ref in await session.scalars(
        select(DraftClaimReference)
        .where(DraftClaimReference.draft_version_id == version.id)
        .order_by(DraftClaimReference.marker)
    ):
        sources = []
        if ref.claim_id:
            evidence = (
                await session.execute(
                    select(ResearchClaimSource, ResearchSource)
                    .join(ResearchSource, ResearchSource.id == ResearchClaimSource.source_id)
                    .where(ResearchClaimSource.claim_id == ref.claim_id, ResearchClaimSource.quote_verified.is_(True))
                    .order_by(ResearchSource.authority_tier)
                )
            ).all()
            sources = [
                {
                    "title": src.title or src.owner_domain,
                    "url": src.final_url or src.url,
                    "publisher": src.publisher or src.owner_domain,
                    "published_at": src.published_at,
                    "quote": cs.verbatim_quote,
                }
                for cs, src in evidence
            ]
        current = await session.get(ResearchClaim, ref.claim_id) if ref.claim_id else None
        claims.append(
            {
                "marker": ref.marker,
                "claim_id": ref.claim_id,
                "research_session_id": ref.research_session_id,
                "statement": ref.statement,
                "status_when_used": ref.claim_status,
                "status_now": current.status if current else None,
                "available": current is not None,
                "spans": ref.spans,
                "sources": sources,
            }
        )

    # A passage is shown only while its resource still exists and may still be used for drafting in the scope the
    # run had (its explicit selection, collection and project): revoking permission hides the excerpt too.
    req = dict(run.request or {}) if run else {}
    explicit = _uuid_list(req.get("resource_ids"))
    collections = _uuid_list([req["collection_id"]]) if req.get("collection_id") else []
    collection = collections[0] if collections else None
    resources = []
    res_rows = (
        await session.execute(
            select(ResourceGenerationReference, Resource, ResourceSegment)
            .select_from(ResourceGenerationReference)
            .outerjoin(
                Resource,
                and_(
                    Resource.id == ResourceGenerationReference.resource_id,
                    *permission_predicates(
                        "generation_context",
                        explicit_resource_ids=explicit,
                        collection_id=collection,
                        project_id=run.project_id if run else draft.project_id,
                    ),
                ),
            )
            .outerjoin(ResourceSegment, ResourceSegment.id == ResourceGenerationReference.segment_id)
            .where(ResourceGenerationReference.draft_version_id == version.id)
            .order_by(ResourceGenerationReference.marker)
        )
    ).all()
    for gref, res, seg in res_rows:
        ok = res is not None and res.deleted_at is None and seg is not None
        resources.append(
            {
                "marker": gref.marker,
                "resource_id": gref.resource_id if ok else None,
                "segment_id": gref.segment_id if ok else None,
                "title": res.title if ok and res else None,
                "excerpt": seg.text[:600] if ok and seg else None,
                "heading_path": seg.heading_path if ok and seg else None,
                "page": seg.page if ok and seg else None,
                "purpose": gref.purpose,
                "retrieval_score": gref.retrieval_score,
                "spans": gref.used_span,
                "available": ok,
            }
        )

    run_info = None
    if run is not None:
        research = await session.get(ResearchSession, run.research_session_id) if run.research_session_id else None
        run_info = {
            "id": run.id,
            "mode_slug": run.mode_slug,
            "mode_selection": run.mode_selection,
            "intent": run.intent,
            "research_session_id": run.research_session_id,
            "research_topic": research.topic if research else None,
            "publication_id": run.publication_id,
            "budget": run.context_budget_report,
            "warnings": run.warnings,
            "cost_usd": run.cost_usd,
            "tokens_in": run.tokens_in,
            "tokens_out": run.tokens_out,
            "steps": [
                {
                    "step_key": s.step_key,
                    "status": s.status,
                    "model": s.model,
                    "cost_usd": s.cost_usd,
                    "tokens": s.tokens,
                    "latency_ms": s.latency_ms,
                }
                for s in steps
            ],
        }
    return {
        "draft_id": draft.id,
        "version_id": version.id,
        "version_number": version.version_number,
        "origin": version.origin,
        "run": run_info,
        "writing_dna": dna,
        "knowledge": knowledge,
        "research_claims": claims,
        "resources": resources,
    }


def _uuid_list(values: Any) -> list[uuid.UUID]:
    out = []
    for value in values or []:
        try:
            out.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return out


async def soft_delete_draft(session: AsyncSession, draft: GeneratedDraft) -> None:
    draft.deleted_at = _now()


async def touch_project(session: AsyncSession, project_id: uuid.UUID | None) -> None:
    if project_id:
        await session.execute(update(ContentProject).where(ContentProject.id == project_id).values(updated_at=_now()))
