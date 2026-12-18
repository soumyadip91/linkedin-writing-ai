"""The generation job (docs/INTELLIGENCE.md §8.1 steps 2-12).

Every step is persisted in `generation_steps` with its output (ids, counts, hashes), model, tokens, cost and latency.
Cost is the sum of the `ai_usage` rows the step's calls recorded (same job and step key), so the run's total is the
sum of real metered calls. A step that completed is never repeated: when a job is retried after a crash, or
continued after the user picks an angle, it starts at the first step without a completed row and rebuilds the
prompt from the stored ids.

The draft streams to the browser as `token` events on the job channel. Its text, version and references are written
in the same transaction as the draft step's completion, so a draft is either fully recorded or not at all.
"""

from __future__ import annotations

import contextlib
import hashlib
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import cast, func, select, update
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.metering import CallScope, generate_metered
from app.ai.registry import task_config
from app.ai.types import AIError, AITruncated, Message
from app.core.config import get_settings
from app.core.db import set_system_context, workspace_session
from app.core.logging import get_logger
from app.core.redis import get_redis
from app.domain.evaluation import refine
from app.domain.evaluation import service as evaluation
from app.domain.evaluation.findings import Finding
from app.domain.generation import citations, context, intent, plan, prompts
from app.domain.generation.budget import slot_budgets
from app.domain.generation.service import RUN_GENERATION, add_version, carry_references, touch_project
from app.domain.jobs.service import publish
from app.domain.resources.classify import ai_available
from app.models import AiUsage, BackgroundJob
from app.models.content import (
    DraftClaimReference,
    DraftKnowledgeReference,
    DraftVersion,
    GeneratedDraft,
    GenerationRun,
    GenerationStep,
    ResourceGenerationReference,
)
from app.workers.registry import JobCancelled, JobContext, JobError, RetryableJobError, job_handler

log = get_logger(__name__)

STEPS = (
    "intent",
    "mode",
    "knowledge",
    "style",
    "exemplars",
    "resources",
    "research",
    "context",
    "plan",
    "draft",
    "critique",
    "refine",
)
ORDINAL = {key: n for n, key in enumerate(STEPS, start=1)}
PROGRESS = {
    "intent": (5, "Understanding the request"),
    "mode": (10, "Choosing the writing mode"),
    "knowledge": (15, "Retrieving professional knowledge"),
    "style": (20, "Loading your writing profile"),
    "exemplars": (25, "Choosing examples of your writing"),
    "resources": (30, "Searching your resources"),
    "research": (35, "Loading verified research"),
    "context": (40, "Assembling the context"),
    "plan": (45, "Developing angles and structure"),
    "draft": (60, "Writing the draft"),
    "critique": (80, "Reviewing the draft"),
    "refine": (88, "Improving the draft"),
}


def partial_key(run_id: uuid.UUID) -> str:
    return f"gen:{run_id}:partial"


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class StepResult:
    output: dict[str, Any]
    model: str | None = None
    provider: str | None = None


# ------------------------------------------------------------------------------------------ step runner


async def _set_run(ctx: JobContext, run_id: uuid.UUID, **values: Any) -> None:
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
        await db.execute(update(GenerationRun).where(GenerationRun.id == run_id).values(**values))


async def _completed_steps(ctx: JobContext, run_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
        rows = await db.scalars(
            select(GenerationStep).where(GenerationStep.run_id == run_id, GenerationStep.status == "completed")
        )
        return {r.step_key: dict(r.output or {}) for r in rows}


async def _metered(db: AsyncSession, job_id: uuid.UUID, step_key: str) -> tuple[Decimal, int, int, int, int]:
    await db.flush()
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(AiUsage.cost_usd), 0),
                func.coalesce(func.sum(AiUsage.input_tokens), 0),
                func.coalesce(func.sum(AiUsage.output_tokens), 0),
                func.coalesce(func.sum(AiUsage.cache_read_tokens), 0),
                func.count(),
            ).where(AiUsage.job_id == job_id, AiUsage.step_key == step_key)
        )
    ).one()
    return Decimal(row[0]), int(row[1]), int(row[2]), int(row[3]), int(row[4])


async def _step(
    ctx: JobContext,
    run_id: uuid.UUID,
    key: str,
    done: dict[str, dict[str, Any]],
    fn: Callable[[AsyncSession], Awaitable[StepResult]],
) -> dict[str, Any]:
    if key in done:
        return done[key]
    assert ctx.workspace_id is not None
    pct, message = PROGRESS[key]
    await ctx.progress(pct, key, message)
    await _set_run(ctx, run_id, current_step=key, stage_message=message)
    started_at = _now()
    started = time.perf_counter()
    try:
        async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
            result = await fn(db)
            cost, tin, tout, cached, calls = await _metered(db, ctx.job_id, key)
            values = {
                "workspace_id": ctx.workspace_id,
                "run_id": run_id,
                "step_key": key,
                "ordinal": ORDINAL[key],
                "status": "completed",
                "model": result.model,
                "provider": result.provider,
                "input_ref": {"job_id": str(ctx.job_id), "attempt": ctx.attempt},
                "output": result.output,
                "tokens": {"input": tin, "output": tout, "cache_read": cached, "calls": calls},
                "cost_usd": cost,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "error_code": None,
                "started_at": started_at,
                "finished_at": _now(),
            }
            await db.execute(
                insert(GenerationStep)
                .values(**values)
                .on_conflict_do_update(
                    constraint="uq_generation_steps__run_step_key",
                    set_={
                        **{k: v for k, v in values.items() if k not in ("workspace_id", "run_id", "step_key")},
                        "attempts": GenerationStep.attempts + 1,
                    },
                )
            )
            await _roll_up(db, run_id)
    except (JobError, JobCancelled, AIError, Exception) as exc:
        code = getattr(exc, "code", None) or ("cancelled" if isinstance(exc, JobCancelled) else "internal_error")
        await _record_failed_step(ctx, run_id, key, started_at, started, str(code))
        raise
    done[key] = result.output
    return result.output


async def _record_failed_step(
    ctx: JobContext, run_id: uuid.UUID, key: str, started_at: datetime, started: float, code: str
) -> None:
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
        cost, tin, tout, cached, calls = await _metered(db, ctx.job_id, key)
        values = {
            "workspace_id": ctx.workspace_id,
            "run_id": run_id,
            "step_key": key,
            "ordinal": ORDINAL[key],
            "status": "failed",
            "input_ref": {"job_id": str(ctx.job_id), "attempt": ctx.attempt},
            "tokens": {"input": tin, "output": tout, "cache_read": cached, "calls": calls},
            "cost_usd": cost,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_code": code[:64],
            "started_at": started_at,
            "finished_at": _now(),
        }
        await db.execute(
            insert(GenerationStep)
            .values(**values)
            .on_conflict_do_update(
                constraint="uq_generation_steps__run_step_key",
                set_={
                    **{k: v for k, v in values.items() if k not in ("workspace_id", "run_id", "step_key")},
                    "attempts": GenerationStep.attempts + 1,
                },
            )
        )
        await _roll_up(db, run_id)


async def _roll_up(db: AsyncSession, run_id: uuid.UUID) -> None:
    """Run totals from every metered call made for this run's jobs (completed and failed steps alike)."""
    job_ids = select(cast(GenerationStep.input_ref["job_id"].astext, PG_UUID(as_uuid=True))).where(
        GenerationStep.run_id == run_id
    )
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(AiUsage.cost_usd), 0),
                func.coalesce(func.sum(AiUsage.input_tokens), 0),
                func.coalesce(func.sum(AiUsage.output_tokens), 0),
            ).where(AiUsage.job_id.in_(job_ids), AiUsage.step_key.in_(STEPS))
        )
    ).one()
    await db.execute(
        update(GenerationRun)
        .where(GenerationRun.id == run_id)
        .values(cost_usd=Decimal(row[0]), tokens_in=int(row[1]), tokens_out=int(row[2]))
    )


# -------------------------------------------------------------------------------------------- streaming


class DraftSink:
    """Batches streamed text into `token` events (about every 80 characters or quarter second) and keeps the
    partial text in Redis so a page opened mid-stream can show what was already written."""

    def __init__(self, ctx: JobContext, run_id: uuid.UUID):
        self.ctx = ctx
        self.run_id = run_id
        self.pending = ""
        self.chars = 0
        self.last_flush = time.monotonic()
        self.last_check = time.monotonic()

    async def text(self, delta: str) -> None:
        self.pending += delta
        self.chars += len(delta)
        now = time.monotonic()
        if len(self.pending) >= 80 or now - self.last_flush >= 0.25:
            await self.flush()
        if now - self.last_check >= 3:
            self.last_check = now
            # Raises JobCancelled when the user cancelled; the stream is abandoned and nothing is saved.
            await self.ctx.progress(min(95, 60 + self.chars // 60), "draft", "Writing the draft")

    async def flush(self) -> None:
        if not self.pending:
            return
        text, self.pending = self.pending, ""
        self.last_flush = time.monotonic()
        try:
            redis = get_redis()
            await redis.append(partial_key(self.run_id), text)
            await redis.expire(partial_key(self.run_id), 3600)
        except Exception as exc:  # noqa: BLE001 - streaming is best effort; the saved draft is the record
            log.warning("generation_partial_failed", run_id=str(self.run_id), error_type=type(exc).__name__)
        await publish(self.ctx.job_id, {"event": "token", "run_id": str(self.run_id), "text": text})

    async def reset(self) -> None:
        self.pending = ""
        self.chars = 0
        try:
            await get_redis().delete(partial_key(self.run_id))
        except Exception as exc:  # noqa: BLE001
            log.warning("generation_partial_failed", run_id=str(self.run_id), error_type=type(exc).__name__)
        await publish(self.ctx.job_id, {"event": "token_reset", "run_id": str(self.run_id)})


# ------------------------------------------------------------------------------------------------ steps


def _scope(ctx: JobContext, run: GenerationRun, key: str) -> CallScope:
    return CallScope(workspace_id=run.workspace_id, user_id=run.created_by, job_id=ctx.job_id, step_key=key)


def _req(run: GenerationRun) -> dict[str, Any]:
    return dict(run.request or {})


def _uuids(values: Any) -> list[uuid.UUID]:
    out = []
    for v in values or []:
        try:
            out.append(uuid.UUID(str(v)))
        except ValueError:
            continue
    return out


def _query(run: GenerationRun, intent_out: dict[str, Any]) -> str:
    req = _req(run)
    parts = [intent_out.get("topic") or req.get("topic") or "", intent_out.get("objective") or ""]
    parts += list(intent_out.get("key_points") or [])
    return " ".join(p for p in parts if p)[:1000]


async def _intent_step(ctx: JobContext, run: GenerationRun, db: AsyncSession) -> StepResult:
    modes = await context.active_modes(db)
    if not modes:
        raise JobError("no_modes", "No writing modes are configured on this server.")
    slugs = [m.slug for m in modes]
    req = _req(run)
    cfg = task_config("classify_intent")
    try:
        result = await generate_metered(
            db,
            _scope(ctx, run, "intent"),
            "classify_intent",
            [
                Message(
                    "user",
                    prompts.INTENT_PROMPT.format(
                        **intent.intent_prompt_values(req),
                        modes=intent.modes_list([(m.slug, m.purpose) for m in modes]),
                    ),
                )
            ],
            system=prompts.INTENT_SYSTEM,
            json_schema=prompts.intent_schema(slugs),
        )
        parsed = intent.parse_intent(result.text, slugs)
        if parsed is not None:
            return StepResult({"intent": parsed, "source": "ai"}, model=result.model, provider=cfg.provider)
        reason = "invalid_output"
    except AIError as exc:
        if exc.retryable:
            raise RetryableJobError(exc.code, "The AI provider is temporarily unavailable.") from exc
        reason = exc.code
    return StepResult({"intent": intent.fallback_intent(req, slugs), "source": "fallback", "reason": reason})


async def _mode_step(run: GenerationRun, intent_out: dict[str, Any], db: AsyncSession) -> StepResult:
    requested = run.mode_slug
    if requested:
        spec = await context.load_mode(db, requested)
        if spec is None:
            raise JobError("invalid_mode", "The chosen writing mode is no longer available.")
        selection = {"slug": spec.slug, "name": spec.name, "source": "user", "rationale": "Chosen by you."}
    else:
        slug = intent_out["intent"]["suggested_mode"]
        spec = await context.load_mode(db, slug)
        if spec is None:
            modes = [m.slug for m in await context.active_modes(db)]
            slug, rationale = intent.heuristic_mode(_req(run).get("topic", ""), modes)
            spec = await context.load_mode(db, slug)
            assert spec is not None
            selection = {"slug": slug, "name": spec.name, "source": "fallback", "rationale": rationale}
        else:
            selection = {
                "slug": spec.slug,
                "name": spec.name,
                "source": "recommended" if intent_out.get("source") == "ai" else "fallback",
                "rationale": intent_out["intent"]["mode_rationale"],
            }
    await db.execute(
        update(GenerationRun)
        .where(GenerationRun.id == run.id)
        .values(mode_id=spec.id, mode_slug=spec.slug, mode_selection=selection, intent=intent_out["intent"])
    )
    return StepResult(selection)


async def _knowledge_step(ctx: JobContext, run: GenerationRun, query: str, mode: str, db: AsyncSession) -> StepResult:
    s = get_settings()
    out = await context.retrieve_knowledge(
        db, _scope(ctx, run, "knowledge"), query, mode, run.content_type, s.generation_knowledge_items
    )
    if out["publication_id"]:
        await db.execute(
            update(GenerationRun)
            .where(GenerationRun.id == run.id)
            .values(publication_id=uuid.UUID(out["publication_id"]))
        )
    return StepResult(out)


async def _style_step(run: GenerationRun, db: AsyncSession) -> StepResult:
    info = await context.load_style(db, run.workspace_id, slot_budgets(run.content_type)["style"])
    if info.dna_version_id:
        await db.execute(
            update(GenerationRun).where(GenerationRun.id == run.id).values(dna_version_id=info.dna_version_id)
        )
    return StepResult(
        {
            "dna_version_id": str(info.dna_version_id) if info.dna_version_id else None,
            "status": info.status,
            "applied_keys": info.applied_keys,
            "banned_phrases": len(info.banned_phrases),
            "brief_sha256": hashlib.sha256(info.brief.encode()).hexdigest() if info.brief else None,
        }
    )


async def _research_step(run: GenerationRun, intent_out: dict[str, Any], db: AsyncSession) -> StepResult:
    s = get_settings()
    req = _req(run)
    research_req = req.get("research") or {}
    warnings: list[str] = []
    if run.research_session_id is None:
        if intent_out["intent"].get("research_need") == "required":
            warnings.append(
                "This topic makes factual claims about the world and no research was used. "
                "Run research to back them with verified sources."
            )
        out: dict[str, Any] = {"used": False, "reason": "not_requested", "items": [], "warnings": warnings}
        return StepResult(out)
    research = await context.usable_session(db, run.research_session_id)
    if research is None:
        warnings.append("The research did not complete, so the draft was written without research claims.")
        return StepResult({"used": False, "reason": "research_unavailable", "items": [], "warnings": warnings})
    out = await context.retrieve_claims(db, research.id, s.generation_research_claims)
    out.update(used=bool(out["items"]), reason=None if out["items"] else "no_verified_claims", warnings=warnings)
    if not out["items"]:
        warnings.append("The research found no claims with verified quotes, so none were used.")
    out["requested_session"] = bool(research_req.get("session_id"))
    return StepResult(out)


async def _build_context(
    run: GenerationRun, done: dict[str, dict[str, Any]], db: AsyncSession
) -> context.WritingContext:
    s = get_settings()
    req = _req(run)
    intent_data = done["intent"]["intent"]
    mode = await context.load_mode(db, done["mode"]["slug"])
    if mode is None:
        raise JobError("invalid_mode", "The writing mode is no longer available.")
    budgets = slot_budgets(run.content_type)
    style = await context.load_style(db, run.workspace_id, budgets["style"])
    knowledge = await context.load_knowledge(db, done["knowledge"])
    per_exemplar = max(200, budgets["exemplars"] // max(1, s.generation_exemplars))
    exemplars = await context.load_exemplars(db, done["exemplars"], per_exemplar)
    passages = await context.load_passages(
        db,
        done["resources"],
        explicit_resource_ids=_uuids(req.get("resource_ids")),
        collection_id=_uuids([req["collection_id"]])[0] if req.get("collection_id") else None,
        project_id=run.project_id,
    )
    claims = await context.load_claims(db, done["research"])
    request = context.RequestSpec(
        topic=req.get("topic") or intent_data["topic"],
        content_type=run.content_type,
        audience=req.get("audience") or intent_data.get("audience") or "",
        objective=req.get("objective") or intent_data.get("objective") or "",
        tone=req.get("tone") or intent_data.get("tone") or "",
        notes=req.get("notes") or "",
        key_points=list(intent_data.get("key_points") or []),
    )
    return context.assemble(
        request=request,
        mode=mode,
        knowledge=knowledge,
        style=style,
        exemplars=exemplars,
        passages=passages,
        claims=claims,
        system_prompt=prompts.DRAFT_SYSTEM,
        target=s.generation_input_target_tokens,
        ceiling=s.generation_input_ceiling_tokens,
    )


async def _plan_step(ctx: JobContext, run: GenerationRun, wctx: context.WritingContext, db: AsyncSession) -> StepResult:
    cfg = task_config("idea_development")
    try:
        result = await generate_metered(
            db,
            _scope(ctx, run, "plan"),
            "idea_development",
            [Message("user", prompts.PLAN_PROMPT.format(context=wctx.render()))],
            system=prompts.PLAN_SYSTEM,
            json_schema=prompts.PLAN_SCHEMA,
            estimated_input_tokens=wctx.budget.total,
        )
    except AIError as exc:
        if exc.retryable or isinstance(exc, AITruncated):
            raise RetryableJobError(exc.code, "Planning the draft failed. Retrying.") from exc
        raise JobError(exc.code, "The AI provider could not plan this draft.") from exc
    parsed = plan.parse_plan(result.text, wctx.markers)
    if parsed is None:
        raise RetryableJobError("plan_invalid", "The plan could not be read. Retrying.")
    await db.execute(update(GenerationRun).where(GenerationRun.id == run.id).values(angles=parsed["angles"]))
    return StepResult(parsed, model=result.model, provider=cfg.provider)


async def _draft_step(
    ctx: JobContext,
    run: GenerationRun,
    wctx: context.WritingContext,
    plan_out: dict[str, Any],
    angle_index: int,
    db: AsyncSession,
) -> StepResult:
    cfg = task_config("draft")
    angle = plan_out["angles"][angle_index]
    with contextlib.suppress(Exception):  # best effort: a stale partial only affects a page opened mid-stream
        await get_redis().delete(partial_key(run.id))
    sink = DraftSink(ctx, run.id)
    prompt = prompts.DRAFT_PROMPT.format(
        context=wctx.render(),
        content_label=context.CONTENT_TYPE_LABELS.get(run.content_type, "piece"),
        length=prompts.length_hint(wctx.mode.output_format, run.content_type),
        **plan.plan_text_values(angle),
    )
    try:
        result = await generate_metered(
            db,
            _scope(ctx, run, "draft"),
            "draft",
            [Message("user", prompt)],
            system=prompts.DRAFT_SYSTEM,
            estimated_input_tokens=wctx.budget.total + 1500,
            stream=sink,
        )
    except AIError as exc:
        if exc.retryable or isinstance(exc, AITruncated):
            raise RetryableJobError(exc.code, "Writing the draft failed. Retrying.") from exc
        raise JobError(exc.code, "The AI provider could not write this draft.") from exc
    await sink.flush()
    found = citations.process(result.text, wctx.markers)
    if len(found.text.split()) < 15:
        raise RetryableJobError("draft_empty", "The draft came back empty. Retrying.")

    req = _req(run)
    draft = GeneratedDraft(
        workspace_id=run.workspace_id,
        created_by=run.created_by,
        project_id=run.project_id,
        title=(req.get("title") or angle["title"] or req.get("topic") or "Untitled draft")[:300],
        content_type=run.content_type,
        mode_slug=wctx.mode.slug,
        status="draft",
    )
    db.add(draft)
    await db.flush()
    version = await add_version(db, draft, text=found.text, origin="ai_generate", user_id=run.created_by, run_id=run.id)
    for k in wctx.knowledge:
        db.add(
            DraftKnowledgeReference(
                workspace_id=run.workspace_id,
                draft_version_id=version.id,
                knowledge_item_version_id=k.version_id,
                purpose="required_skill" if k.required else "retrieved",
                score=k.score,
            )
        )
    claims = {c.marker: c for c in wctx.claims}
    passages = {p.marker: p for p in wctx.passages}
    for marker, use in found.used.items():
        if marker in claims:
            c = claims[marker]
            db.add(
                DraftClaimReference(
                    workspace_id=run.workspace_id,
                    draft_version_id=version.id,
                    claim_id=c.claim_id,
                    research_session_id=c.session_id,
                    marker=marker,
                    statement=c.statement,
                    claim_status=c.status,
                    spans=use.spans,
                )
            )
        elif marker in passages:
            p = passages[marker]
            db.add(
                ResourceGenerationReference(
                    workspace_id=run.workspace_id,
                    draft_version_id=version.id,
                    resource_id=p.resource_id,
                    segment_id=p.segment_id,
                    marker=marker,
                    purpose="evidence",
                    used_span=use.spans,
                    retrieval_score=p.score,
                )
            )
    warnings = list(run.warnings or [])
    if found.removed:
        warnings.append(
            f"{len(found.removed)} citation marker(s) named no evidence block and were removed from the draft."
        )
    await touch_project(db, run.project_id)
    await db.execute(
        update(GenerationRun)
        .where(GenerationRun.id == run.id)
        .values(draft_id=draft.id, selected_angle=angle_index, warnings=warnings)
    )
    return StepResult(
        {
            "draft_id": str(draft.id),
            "version_id": str(version.id),
            "angle": angle_index,
            "words": version.word_count,
            "markers_used": sorted(found.used),
            "markers_removed": found.removed,
            "text_sha256": hashlib.sha256(found.text.encode()).hexdigest(),
            "streamed_chars": sink.chars,
            "served_by_fallback": result.served_by_fallback,
        },
        model=result.model,
        provider=cfg.provider,
    )


# ------------------------------------------------------------------------------------- critique and refine


async def _critique_step(
    ctx: JobContext, run: GenerationRun, draft_id: uuid.UUID, version_id: uuid.UUID, db: AsyncSession
) -> StepResult:
    draft = await db.get(GeneratedDraft, draft_id)
    version = await db.get(DraftVersion, version_id)
    if draft is None or draft.deleted_at is not None or version is None:
        raise JobError("draft_not_found", "The draft no longer exists.")
    if run.kind == "refine":
        existing = await evaluation.latest_evaluation(db, version.id)
        if existing is not None:
            return StepResult(_evaluation_summary(existing.id, version.id, existing.revision_status, existing.result))
    inputs = await evaluation.load_inputs(db, draft, version)
    try:
        outcome = await evaluation.evaluate(
            db, _scope(ctx, run, "critique"), inputs, retry_on_outage=not await _final_attempt(ctx)
        )
    except AIError as exc:
        raise RetryableJobError(exc.code, "The critic is temporarily unavailable. Retrying.") from exc
    saved = await evaluation.persist(db, inputs, outcome, run.id)
    if outcome.critic is None:
        await _add_warning(db, run, "The critic model could not review this draft; only the automatic checks ran.")
    return StepResult(
        _evaluation_summary(saved.id, version.id, saved.revision_status, saved.result),
        model=saved.critic_model,
        provider=task_config("critique").provider if outcome.critic else None,
    )


def _evaluation_summary(
    evaluation_id: uuid.UUID, version_id: uuid.UUID, status: str, result: dict[str, Any]
) -> dict[str, Any]:
    return {
        "evaluation_id": str(evaluation_id),
        "version_id": str(version_id),
        "revision_status": status,
        "counts": result.get("counts"),
        "critic_available": result.get("critic_available"),
    }


async def _add_warning(db: AsyncSession, run: GenerationRun, message: str) -> None:
    current = await db.scalar(select(GenerationRun.warnings).where(GenerationRun.id == run.id))
    warnings = list(current or [])
    if message not in warnings:
        warnings.append(message)
        await db.execute(update(GenerationRun).where(GenerationRun.id == run.id).values(warnings=warnings))


def _resolved(before: list[Finding], after: list[Finding]) -> set[int]:
    """Indexes of `before` problems that no longer appear in `after` (same type, criterion and phrase)."""

    def key(f: Finding) -> tuple[Any, ...]:
        return (f.source, f.type, f.criterion_key, f.data.get("phrase"), f.data.get("feature"))

    remaining = {key(f) for f in after if f.counts_against}
    out = set()
    for n, f in enumerate(before):
        if f.counts_against and key(f) not in remaining:
            out.add(n)
    return out


async def _refine_step(
    ctx: JobContext, run: GenerationRun, draft_id: uuid.UUID, max_cycles: int, db: AsyncSession
) -> StepResult:
    s = get_settings()
    draft = await db.get(GeneratedDraft, draft_id)
    if draft is None or draft.deleted_at is not None or draft.current_version_id is None:
        raise JobError("draft_not_found", "The draft no longer exists.")
    current = await db.get(DraftVersion, draft.current_version_id)
    assert current is not None
    latest = await evaluation.latest_evaluation(db, current.id)
    if latest is None:
        raise JobError("not_evaluated", "The draft has not been reviewed yet.")
    rows = await evaluation.evaluation_findings(db, latest.id)
    findings = evaluation.findings_from_rows(rows)
    best_version, best_score, best_status = current, refine.score(findings), latest.revision_status
    cycles: list[dict[str, Any]] = []
    stop = "max_cycles"
    cfg = task_config("refine")
    model = None
    for cycle in range(1, max_cycles + 1):
        if best_score == (0, 0, 0) or best_status == "ready":
            stop = "ready"
            break
        plan = refine.build_plan(current.plain_text, findings)
        if not plan.issues:
            stop = "nothing_to_fix"
            break
        await ctx.progress(88, "refine", f"Improving the draft (cycle {cycle} of {max_cycles})")
        limit = s.refine_unanchored_change_max if plan.has_unanchored else s.refine_untouched_change_max
        inputs_style = (
            await context.load_style(db, draft.workspace_id, slot_budgets(draft.content_type)["style"])
        ).brief
        applied = None
        for strict in (False, True):
            try:
                result = await generate_metered(
                    db,
                    _scope(ctx, run, "refine"),
                    "refine",
                    [
                        Message(
                            "user",
                            refine.REFINE_PROMPT.format(
                                style=prompts.escape(inputs_style) or "(no Writing DNA profile yet)",
                                issues=plan.render(current.plain_text),
                                draft=prompts.escape(current.plain_text),
                                strict=refine.STRICT if strict else "",
                            ),
                        )
                    ],
                    system=refine.REFINE_SYSTEM,
                    json_schema=refine.SCHEMA,
                )
            except AIError as exc:
                if exc.retryable and not await _final_attempt(ctx):
                    raise RetryableJobError(exc.code, "Refinement failed. Retrying.") from exc
                # The draft and its review stand; refinement is an improvement, not a requirement.
                await _add_warning(db, run, "The draft could not be refined automatically; its review is ready.")
                applied = refine.Applied(current.plain_text, 0, [], 0.0, False, exc.code)
                break
            model = result.model
            applied = refine.apply_edits(current.plain_text, result.text, plan.regions, limit=limit)
            if applied.accepted or applied.reason != "changed_too_much":
                break
        assert applied is not None
        if not applied.accepted:
            stop = applied.reason or "rejected"
            cycles.append(
                {"cycle": cycle, "accepted": False, "reason": applied.reason, "outside_ratio": applied.outside_ratio}
            )
            break
        known = await _version_markers(db, current.id)
        checked = citations.process(applied.text, known)
        new_version = await add_version(
            db,
            draft,
            text=checked.text,
            origin="ai_refine",
            user_id=run.created_by,
            run_id=run.id,
            parent=current,
            note=f"Refinement cycle {cycle}: {applied.applied} edit(s) for {len(plan.issues)} issue(s)",
        )
        await carry_references(db, current, new_version)
        inputs = await evaluation.load_inputs(db, draft, new_version)
        try:
            outcome = await evaluation.evaluate(
                db, _scope(ctx, run, "refine"), inputs, retry_on_outage=not await _final_attempt(ctx)
            )
        except AIError as exc:
            raise RetryableJobError(exc.code, "The critic is temporarily unavailable. Retrying.") from exc
        saved = await evaluation.persist(db, inputs, outcome, run.id)
        for n in _resolved(findings, outcome.findings):
            rows[n].resolved_in_version_id = new_version.id
        new_score = refine.score(outcome.findings)
        cycles.append(
            {
                "cycle": cycle,
                "accepted": True,
                "version_id": str(new_version.id),
                "evaluation_id": str(saved.id),
                "edits": applied.applied,
                "edits_rejected": len(applied.rejected),
                "outside_ratio": applied.outside_ratio,
                "markers_removed": checked.removed,
                "score_before": list(best_score),
                "score_after": list(new_score),
                "revision_status": saved.revision_status,
            }
        )
        if new_score < best_score:
            best_version, best_score, best_status = new_version, new_score, saved.revision_status
            current, findings, rows = new_version, outcome.findings, await evaluation.evaluation_findings(db, saved.id)
        else:
            stop = "no_improvement"
            break
    if draft.current_version_id != best_version.id:
        draft.current_version_id = best_version.id
        await _add_warning(
            db,
            run,
            f"The last refinement did not improve the draft, so version {best_version.version_number} is kept as "
            "current. The other version is in the history.",
        )
    await db.flush()
    return StepResult(
        {
            "cycles": cycles,
            "stopped": stop,
            "current_version_id": str(best_version.id),
            "revision_status": best_status,
            "score": list(best_score),
        },
        model=model,
        provider=cfg.provider if model else None,
    )


async def _version_markers(db: AsyncSession, version_id: uuid.UUID) -> set[str]:
    claims = await db.scalars(
        select(DraftClaimReference.marker).where(DraftClaimReference.draft_version_id == version_id)
    )
    passages = await db.scalars(
        select(ResourceGenerationReference.marker).where(ResourceGenerationReference.draft_version_id == version_id)
    )
    return set(claims) | set(passages)


# ------------------------------------------------------------------------------------------------- run


async def _load_run(ctx: JobContext, run_id: uuid.UUID) -> GenerationRun | None:
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
        run = await db.get(GenerationRun, run_id)
        if run is not None:
            db.expunge(run)
        return run


async def _run(ctx: JobContext, run_id: uuid.UUID) -> dict[str, Any]:
    assert ctx.workspace_id is not None
    run = await _load_run(ctx, run_id)
    if run is None:
        return {"skipped": "run_missing"}
    if run.status in ("completed", "cancelled"):
        return {"skipped": run.status}
    if not ai_available():
        raise JobError("ai_not_configured", "Text generation is not configured on this server.")
    await _set_run(
        ctx, run_id, status="running", started_at=run.started_at or _now(), error_code=None, error_message=None
    )
    done = await _completed_steps(ctx, run_id)
    if run.kind in ("refine", "evaluate_only"):
        return await _run_review_only(ctx, run, done)

    def bind(fn: Callable[..., Awaitable[StepResult]], *args: Any) -> Callable[[AsyncSession], Awaitable[StepResult]]:
        async def call(db: AsyncSession) -> StepResult:
            return await fn(*args, db)

        return call

    intent_out = await _step(ctx, run_id, "intent", done, bind(_intent_step, ctx, run))
    mode_out = await _step(ctx, run_id, "mode", done, bind(_mode_step, run, intent_out))
    query = _query(run, intent_out["intent"])
    await _step(ctx, run_id, "knowledge", done, bind(_knowledge_step, ctx, run, query, mode_out["slug"]))
    await _step(ctx, run_id, "style", done, bind(_style_step, run))

    s = get_settings()

    async def exemplars(db: AsyncSession) -> StepResult:
        return StepResult(
            await context.retrieve_exemplars(
                db, _scope(ctx, run, "exemplars"), query, run.content_type, s.generation_exemplars
            )
        )

    await _step(ctx, run_id, "exemplars", done, exemplars)
    req = _req(run)

    async def resources(db: AsyncSession) -> StepResult:
        return StepResult(
            await context.retrieve_resources(
                db,
                _scope(ctx, run, "resources"),
                query,
                explicit_resource_ids=_uuids(req.get("resource_ids")),
                collection_id=_uuids([req["collection_id"]])[0] if req.get("collection_id") else None,
                project_id=run.project_id,
                limit=s.generation_resource_passages,
            )
        )

    await _step(ctx, run_id, "resources", done, resources)
    research_out = await _step(ctx, run_id, "research", done, bind(_research_step, run, intent_out))
    if research_out.get("warnings"):
        await _set_run(ctx, run_id, warnings=list(research_out["warnings"]))
        run.warnings = list(research_out["warnings"])

    async def assemble(db: AsyncSession) -> StepResult:
        wctx = await _build_context(run, done, db)
        report = wctx.budget.as_dict()
        await db.execute(update(GenerationRun).where(GenerationRun.id == run.id).values(context_budget_report=report))
        return StepResult(
            {
                "total_tokens": wctx.budget.total,
                "knowledge": [k.key for k in wctx.knowledge],
                "exemplars": [e.key for e in wctx.exemplars],
                "claims": [c.marker for c in wctx.claims],
                "passages": [p.marker for p in wctx.passages],
                "notices": wctx.notices,
            }
        )

    await _step(ctx, run_id, "context", done, assemble)

    async def plan_fn(db: AsyncSession) -> StepResult:
        return await _plan_step(ctx, run, await _build_context(run, _restricted(done), db), db)

    plan_out = await _step(ctx, run_id, "plan", done, plan_fn)

    fresh = await _load_run(ctx, run_id)
    assert fresh is not None
    angle = fresh.selected_angle
    if angle is None:
        if req.get("angles_first"):
            await _set_run(
                ctx, run_id, status="awaiting_angle", current_step="plan", stage_message="Choose an angle to continue"
            )
            await ctx.progress(50, "awaiting_angle", "Choose an angle to continue")
            return {"run_id": str(run_id), "status": "awaiting_angle"}
        angle = int(plan_out.get("recommended") or 0)

    async def draft_fn(db: AsyncSession) -> StepResult:
        return await _draft_step(ctx, fresh, await _build_context(fresh, _restricted(done), db), plan_out, angle, db)

    draft_out = await _step(ctx, run_id, "draft", done, draft_fn)
    draft_id = uuid.UUID(draft_out["draft_id"])
    await _review(ctx, fresh, done, draft_id, uuid.UUID(draft_out["version_id"]), _cycles(req))
    await _set_run(ctx, run_id, status="completed", current_step=None, stage_message="Draft ready", completed_at=_now())
    await ctx.progress(100, "completed", "Draft ready")
    return {"run_id": str(run_id), "draft_id": draft_out["draft_id"], "version_id": draft_out["version_id"]}


def _cycles(req: dict[str, Any]) -> int:
    try:
        return max(0, min(3, int(req.get("max_refinement_cycles", 1))))
    except (TypeError, ValueError):
        return 1


async def _review(
    ctx: JobContext,
    run: GenerationRun,
    done: dict[str, dict[str, Any]],
    draft_id: uuid.UUID,
    version_id: uuid.UUID,
    max_cycles: int,
) -> None:
    """Steps 13 to 17: review the version, then refine it while that helps (docs/INTELLIGENCE.md §8.1)."""

    async def critique_fn(db: AsyncSession) -> StepResult:
        return await _critique_step(ctx, run, draft_id, version_id, db)

    await _step(ctx, run.id, "critique", done, critique_fn)
    if max_cycles <= 0:
        return

    async def refine_fn(db: AsyncSession) -> StepResult:
        return await _refine_step(ctx, run, draft_id, max_cycles, db)

    await _step(ctx, run.id, "refine", done, refine_fn)


async def _run_review_only(ctx: JobContext, run: GenerationRun, done: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Runs of kind `refine` (review if needed, then improve) and `evaluate_only` (review) on an existing draft."""
    req = _req(run)
    if run.draft_id is None or not req.get("version_id"):
        raise JobError("draft_not_found", "The draft to review is missing.")
    cycles = _cycles(req) if run.kind == "refine" else 0
    await _review(ctx, run, done, run.draft_id, uuid.UUID(str(req["version_id"])), cycles)
    message = "Review ready" if run.kind == "evaluate_only" else "Improvements ready"
    await _set_run(ctx, run.id, status="completed", current_step=None, stage_message=message, completed_at=_now())
    await ctx.progress(100, "completed", message)
    return {"run_id": str(run.id), "draft_id": str(run.draft_id)}


def _restricted(done: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Retrieval outputs limited to what the context step kept, so plan and draft prompts match the budget report
    exactly, even when a resumed run reloads the items."""
    ctx_out = done["context"]
    keep_k = set(ctx_out.get("knowledge") or [])
    keep_e = set(ctx_out.get("exemplars") or [])
    keep_c = set(ctx_out.get("claims") or [])
    keep_p = set(ctx_out.get("passages") or [])
    out = dict(done)
    out["knowledge"] = {
        **done["knowledge"],
        "items": [i for i in done["knowledge"]["items"] if i["version_id"] in keep_k],
    }
    out["exemplars"] = {
        **done["exemplars"],
        "items": [i for i in done["exemplars"]["items"] if i["example_id"] in keep_e],
    }
    out["research"] = {**done["research"], "items": [i for i in done["research"]["items"] if i["marker"] in keep_c]}
    out["resources"] = {**done["resources"], "items": [i for i in done["resources"]["items"] if i["marker"] in keep_p]}
    return out


async def _final_attempt(ctx: JobContext) -> bool:
    async with ctx.sessionmaker() as db:
        await set_system_context(db)
        job = await db.get(BackgroundJob, ctx.job_id)
        return job is None or job.attempts >= job.max_attempts or job.cancel_requested


async def _finish(ctx: JobContext, run_id: uuid.UUID, status: str, code: str, message: str) -> None:
    await _set_run(
        ctx,
        run_id,
        status=status,
        error_code=code,
        error_message=message,
        stage_message=message,
        completed_at=_now(),
    )


@job_handler(RUN_GENERATION, queue="ai", timeout_seconds=900)
async def run_generation(ctx: JobContext) -> dict[str, Any]:
    run_id = uuid.UUID(ctx.payload["run_id"])
    try:
        return await _run(ctx, run_id)
    except RetryableJobError as exc:
        if await _final_attempt(ctx):
            await _finish(ctx, run_id, "failed", exc.code, exc.message)
        else:
            await _set_run(ctx, run_id, stage_message="Retrying shortly", error_code=exc.code)
        raise
    except JobError as exc:
        await _finish(ctx, run_id, "failed", exc.code, exc.message)
        raise
    except JobCancelled:
        await _finish(ctx, run_id, "cancelled", "cancelled", "Cancelled")
        raise
    except Exception:
        await _finish(ctx, run_id, "failed", "internal_error", "Something went wrong while writing the draft.")
        raise


__all__ = ["DraftSink", "partial_key", "run_generation"]
