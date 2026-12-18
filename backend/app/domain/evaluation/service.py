"""Evaluating and refining a draft version: loading what the critic may see, running the four layers, persisting.

Layers (docs/INTELLIGENCE.md §9.2): deterministic detectors, the stylometric voice check, the claim check (code),
and the critic model's rubric judgement and holistic read. The first three always run. If the critic model is
unavailable or returns something unusable, the evaluation is still saved with the code layers and says the critic
did not run: nothing is invented to fill the gap.

The revision status is decided in code from the findings (any blocking problem: `revise_required`; any weak or
failing criterion or medium-severity finding: `revise_recommended`; otherwise `ready`), and the critic's own
status can only make it stricter.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.metering import CallScope, generate_metered
from app.ai.registry import task_config
from app.ai.types import AIError, Message
from app.domain.dna.service import effective_profile
from app.domain.evaluation import claims as claim_check
from app.domain.evaluation import critic, detectors, voice
from app.domain.evaluation.findings import Finding
from app.domain.generation import context
from app.domain.generation.budget import slot_budgets
from app.domain.resources.search import permission_predicates
from app.models.content import (
    DraftClaimReference,
    DraftVersion,
    GeneratedDraft,
    GenerationRun,
    ResourceGenerationReference,
)
from app.models.dna import WritingDnaProfile
from app.models.evaluation import EvaluationFinding, WritingEvaluation
from app.models.mastery import WritingMode
from app.models.research import ResearchClaimSource
from app.models.resources import Resource, ResourceSegment

STATUS_ORDER = {"ready": 0, "revise_recommended": 1, "revise_required": 2}


@dataclass
class Inputs:
    draft: GeneratedDraft
    version: DraftVersion
    text: str
    run: GenerationRun | None
    mode: context.ModeSpec | None
    rubric_id: uuid.UUID | None
    style: context.StyleInfo
    observations: list[dict[str, Any]]
    sources: dict[str, claim_check.SourceText]
    request: str


@dataclass
class Outcome:
    findings: list[Finding]
    revision_status: str
    voice: dict[str, Any]
    critic: critic.CriticResult | None
    critic_model: str | None
    critic_error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def result(self) -> dict[str, Any]:
        """The structured output of docs/INTELLIGENCE.md §9.3. No overall score."""
        c = self.critic
        criteria = [f for f in self.findings if f.source == "rubric"]
        return {
            "revision_status": self.revision_status,
            "overall_assessment": c.overall_assessment if c else None,
            "strengths": c.strengths if c else [],
            "weaknesses": c.weaknesses if c else [],
            "critic_available": c is not None,
            "critic_error": self.critic_error,
            "criteria_passed": sum(1 for f in criteria if f.verdict == "pass"),
            "criteria_total": len(criteria),
            "voice": self.voice,
            "counts": {
                "blocking": sum(1 for f in self.findings if f.blocking and f.counts_against),
                "evidence_issues": sum(1 for f in self.findings if f.source == "evidence"),
                "detector_findings": sum(1 for f in self.findings if f.source == "detector"),
            },
            "unlocated_quotes": c.unlocated_quotes if c else 0,
            **self.extra,
        }


async def origin_run(session: AsyncSession, version: DraftVersion) -> GenerationRun | None:
    """The generation run that produced this version or the AI version it descends from."""
    current: DraftVersion | None = version
    seen: set[uuid.UUID] = set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if current.generation_run_id:
            run = await session.get(GenerationRun, current.generation_run_id)
            if run is not None and run.kind == "generate":
                return run
        current = await session.get(DraftVersion, current.parent_version_id) if current.parent_version_id else None
    # Fall back to the run that created the draft.
    return await session.scalar(
        select(GenerationRun)
        .where(GenerationRun.draft_id == version.draft_id, GenerationRun.kind == "generate")
        .order_by(GenerationRun.created_at)
        .limit(1)
    )


def _request_text(run: GenerationRun | None, draft: GeneratedDraft) -> str:
    if run is None:
        return f"Content type: {draft.content_type}\nTitle: {draft.title}"
    req = dict(run.request or {})
    intent = dict(run.intent or {})
    lines = [
        f"Topic: {req.get('topic') or intent.get('topic') or draft.title}",
        f"Content type: {draft.content_type}",
        f"Audience: {req.get('audience') or intent.get('audience') or ''}",
        f"Objective: {req.get('objective') or intent.get('objective') or ''}",
        f"Tone: {req.get('tone') or intent.get('tone') or ''}",
    ]
    if req.get("notes"):
        lines.append(f"Notes: {req['notes']}")
    return "\n".join(lines)


async def _sources(
    session: AsyncSession, version: DraftVersion, draft: GeneratedDraft, run: GenerationRun | None
) -> dict[str, claim_check.SourceText]:
    out: dict[str, claim_check.SourceText] = {}
    for ref in await session.scalars(
        select(DraftClaimReference).where(DraftClaimReference.draft_version_id == version.id)
    ):
        quotes: list[str] = []
        if ref.claim_id:
            quotes = list(
                await session.scalars(
                    select(ResearchClaimSource.verbatim_quote).where(
                        ResearchClaimSource.claim_id == ref.claim_id, ResearchClaimSource.quote_verified.is_(True)
                    )
                )
            )
        out[ref.marker] = claim_check.SourceText(ref.marker, "\n".join([ref.statement, *quotes]), True)
    req = dict(run.request or {}) if run else {}
    explicit = []
    for value in req.get("resource_ids") or []:
        try:
            explicit.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    collection = None
    if req.get("collection_id"):
        try:
            collection = uuid.UUID(str(req["collection_id"]))
        except ValueError:
            collection = None
    rows = (
        await session.execute(
            select(ResourceGenerationReference, ResourceSegment.text)
            .outerjoin(ResourceSegment, ResourceSegment.id == ResourceGenerationReference.segment_id)
            .outerjoin(
                Resource,
                and_(
                    Resource.id == ResourceGenerationReference.resource_id,
                    Resource.deleted_at.is_(None),
                    *permission_predicates(
                        "critic_evidence",
                        explicit_resource_ids=explicit,
                        collection_id=collection,
                        project_id=draft.project_id,
                    ),
                ),
            )
            .add_columns(Resource.id)
            .where(ResourceGenerationReference.draft_version_id == version.id)
        )
    ).all()
    for gref, seg_text, resource_id in rows:
        ok = resource_id is not None and seg_text is not None
        out[gref.marker] = claim_check.SourceText(gref.marker, seg_text if ok else "", ok)
    return out


async def load_inputs(session: AsyncSession, draft: GeneratedDraft, version: DraftVersion) -> Inputs:
    run = await origin_run(session, version)
    mode = await context.load_mode(session, draft.mode_slug) if draft.mode_slug else None
    rubric_id = None
    if mode is not None:
        rubric_id = await session.scalar(select(WritingMode.rubric_id).where(WritingMode.id == mode.id))
    style = await context.load_style(session, draft.workspace_id, slot_budgets(draft.content_type)["style"])
    observations: list[dict[str, Any]] = []
    profile = await session.scalar(
        select(WritingDnaProfile).where(WritingDnaProfile.workspace_id == draft.workspace_id)
    )
    if profile is not None:
        _version, eff = await effective_profile(session, profile)
        observations = [
            {
                "key": o.key,
                "statement": o.statement,
                "classification": o.classification,
                "source": o.source,
                "metrics": o.metrics,
            }
            for o in eff.observations
            if o.applied and o.override not in ("reject", "edit")
        ]
    return Inputs(
        draft=draft,
        version=version,
        text=version.plain_text,
        run=run,
        mode=mode,
        rubric_id=rubric_id,
        style=style,
        observations=observations,
        sources=await _sources(session, version, draft, run),
        request=_request_text(run, draft),
    )


def code_layers(inputs: Inputs) -> tuple[list[Finding], dict[str, Any]]:
    text = inputs.text
    found = detectors.run_all(
        text,
        banned=inputs.style.banned_phrases,
        output_format=inputs.mode.output_format if inputs.mode else {},
        content_type=inputs.draft.content_type,
    )
    found += claim_check.check(text, inputs.sources)
    voice_summary, voice_findings = voice.check(text, inputs.observations, set())
    return found + voice_findings, voice_summary


def decide_status(findings: list[Finding], critic_status: str | None) -> str:
    if any(f.blocking and f.counts_against for f in findings):
        status = "revise_required"
    elif any(f.counts_against and (f.source == "rubric" or f.severity != "low") for f in findings):
        status = "revise_recommended"
    else:
        status = "ready"
    if critic_status and STATUS_ORDER.get(critic_status, 0) > STATUS_ORDER[status]:
        status = critic_status
    return status


async def evaluate(session: AsyncSession, scope: CallScope, inputs: Inputs, *, retry_on_outage: bool = True) -> Outcome:
    """Run every layer. A temporary AI outage is raised for the job to retry while `retry_on_outage`; any other AI
    failure (or an outage on the last attempt) leaves the critic out and says so."""
    findings, voice_summary = code_layers(inputs)
    rubric = inputs.mode.rubric if inputs.mode else []
    values = critic.prompt_values(
        mode=inputs.mode.block() if inputs.mode else "General professional writing",
        rubric=rubric,
        editorial=inputs.mode.editorial_requirements if inputs.mode else [],
        style=inputs.style.brief,
        request=inputs.request,
        sources={m: s.text for m, s in inputs.sources.items() if s.available},
        draft=inputs.text,
    )
    result: critic.CriticResult | None = None
    model: str | None = None
    error: str | None = None
    try:
        response = await generate_metered(
            session,
            scope,
            "critique",
            [Message("user", critic.CRITIC_PROMPT.format(**values))],
            system=critic.CRITIC_SYSTEM,
            json_schema=critic.schema([c["key"] for c in rubric]),
        )
        model = response.model
        result = critic.parse(response.text, inputs.text, rubric)
        if result is None:
            error = "invalid_output"
    except AIError as exc:
        if exc.retryable and retry_on_outage:
            raise
        error = exc.code
    if result is not None:
        findings = result.findings + findings
    status = decide_status(findings, result.revision_status if result else None)
    return Outcome(
        findings=findings,
        revision_status=status,
        voice=voice_summary,
        critic=result,
        critic_model=model or task_config("critique").model,
        critic_error=error,
    )


async def persist(
    session: AsyncSession, inputs: Inputs, outcome: Outcome, run_id: uuid.UUID | None
) -> WritingEvaluation:
    evaluation = WritingEvaluation(
        workspace_id=inputs.draft.workspace_id,
        draft_version_id=inputs.version.id,
        generation_run_id=run_id,
        rubric_id=inputs.rubric_id,
        revision_status=outcome.revision_status,
        result=outcome.result(),
        critic_model=outcome.critic_model if outcome.critic else None,
        critic_available=outcome.critic is not None,
    )
    session.add(evaluation)
    await session.flush()
    for n, f in enumerate(outcome.findings):
        session.add(
            EvaluationFinding(
                workspace_id=inputs.draft.workspace_id,
                evaluation_id=evaluation.id,
                ordinal=n,
                source=f.source,
                type=f.type,
                criterion_key=f.criterion_key,
                verdict=f.verdict,
                severity=f.severity,
                blocking=f.blocking,
                span_start=f.span[0] if f.span else None,
                span_end=f.span[1] if f.span else None,
                excerpt=f.excerpt,
                explanation=f.explanation,
                direction=f.direction,
                data=f.data,
            )
        )
    await session.flush()
    return evaluation


async def latest_evaluation(session: AsyncSession, version_id: uuid.UUID) -> WritingEvaluation | None:
    return await session.scalar(
        select(WritingEvaluation)
        .where(WritingEvaluation.draft_version_id == version_id)
        .order_by(WritingEvaluation.created_at.desc())
        .limit(1)
    )


async def evaluation_findings(session: AsyncSession, evaluation_id: uuid.UUID) -> list[EvaluationFinding]:
    return list(
        await session.scalars(
            select(EvaluationFinding)
            .where(EvaluationFinding.evaluation_id == evaluation_id)
            .order_by(EvaluationFinding.ordinal)
        )
    )


def findings_from_rows(rows: list[EvaluationFinding]) -> list[Finding]:
    return [
        Finding(
            source=r.source,
            type=r.type,
            explanation=r.explanation,
            blocking=r.blocking,
            severity=r.severity,
            verdict=r.verdict,
            span=(r.span_start, r.span_end) if r.span_start is not None and r.span_end is not None else None,
            criterion_key=r.criterion_key,
            direction=r.direction,
            excerpt=r.excerpt,
            data=dict(r.data or {}),
        )
        for r in rows
    ]
