"""Retrieval from the four knowledge systems and assembly of the writing context (docs/INTELLIGENCE.md §8.2).

Each system is reached through its own interface and its output is kept apart:

- Professional knowledge (PWM): `professional_mastery.retrieval.retrieve`, approved and published items only.
- Writing DNA: the effective profile compiled into a style brief, plus 2-4 of the user's own samples as exemplars.
  Exemplars carry voice only and never become evidence.
- Resources (RIN): `resources.search.retrieve_for_system("generation_context")`, so every passage has passed the
  resource's usage permissions (allowed and excluded systems, collection and project scope).
- Research (RI): claims of a completed research session in this workspace that have at least one verified quote,
  `supported` before `single_source`. Unverified, conflicting and outdated claims are never given to the writer.

Retrieval steps return ids and scores. `load_*` functions turn those ids back into text when the context is
assembled, which is also how a resumed run rebuilds exactly the same prompt without storing private text in steps.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.metering import CallScope, embed_metered
from app.ai.registry import embedding_provider, embeddings_configured
from app.ai.types import AIError
from app.domain.dna.brief import compile_brief
from app.domain.dna.service import effective_profile
from app.domain.generation import budget as budget_mod
from app.domain.generation.prompts import CONTENT_TYPE_GUIDANCE, escape
from app.domain.resources.search import permission_predicates, retrieve_for_system
from app.intelligence.professional_mastery.retrieval import retrieve as retrieve_knowledge_hits
from app.models.dna import (
    ANALYSABLE_AUTHORSHIP,
    DocumentSegmentEmbedding,
    UserWritingPreference,
    WritingDnaProfile,
    WritingExample,
)
from app.models.mastery import KnowledgeItemVersion, Rubric, RubricCriterion, WritingMode
from app.models.research import ResearchClaim, ResearchClaimSource, ResearchSession, ResearchSource
from app.models.resources import Resource, ResourceSegment

GENERATION_SYSTEM = "generation_context"
USABLE_CLAIM_STATUSES = ("supported", "single_source")
CONTENT_TYPE_LABELS = {
    "linkedin_post": "LinkedIn post",
    "linkedin_article": "LinkedIn article",
    "newsletter": "newsletter issue",
    "blog_post": "blog post",
    "email": "email",
    "other": "piece",
}

# ------------------------------------------------------------------------------------------------ modes


@dataclass
class ModeSpec:
    id: uuid.UUID
    slug: str
    name: str
    purpose: str
    audience_guidance: str
    objectives: list[str]
    techniques: list[str]
    structures: list[dict[str, Any]]
    editorial_requirements: list[str]
    output_format: dict[str, Any]
    rubric: list[dict[str, Any]]

    def block(self) -> str:
        lines = [f"Writing mode: {self.name}", f"Purpose: {self.purpose}", f"Audience: {self.audience_guidance}"]
        if self.objectives:
            lines.append("Objectives:\n" + "\n".join(f"- {o}" for o in self.objectives))
        if self.techniques:
            lines.append("Techniques: " + "; ".join(self.techniques))
        for s in self.structures:
            steps = s.get("steps") or []
            lines.append(f"Structure option '{s.get('name', 'Structure')}': " + " → ".join(str(x) for x in steps))
        if self.rubric:
            lines.append(
                "The draft will be judged on:\n" + "\n".join(f"- {c['name']}: {c['description']}" for c in self.rubric)
            )
        return "\n".join(lines)


async def active_modes(session: AsyncSession) -> list[WritingMode]:
    return list(
        await session.scalars(select(WritingMode).where(WritingMode.active.is_(True)).order_by(WritingMode.sort_order))
    )


async def load_mode(session: AsyncSession, slug: str) -> ModeSpec | None:
    mode = await session.scalar(select(WritingMode).where(WritingMode.slug == slug, WritingMode.active.is_(True)))
    if mode is None:
        return None
    criteria = await session.scalars(
        select(RubricCriterion).where(RubricCriterion.rubric_id == mode.rubric_id).order_by(RubricCriterion.sort_order)
    )
    rubric = await session.get(Rubric, mode.rubric_id)
    return ModeSpec(
        id=mode.id,
        slug=mode.slug,
        name=mode.name,
        purpose=mode.purpose,
        audience_guidance=mode.audience_guidance,
        objectives=list(mode.objectives or []),
        techniques=list(mode.techniques or []),
        structures=list(mode.structures or []),
        editorial_requirements=list(mode.editorial_requirements or []),
        output_format=dict(mode.output_format or {}),
        rubric=[{"key": c.key, "name": c.name, "description": c.description, "blocking": c.blocking} for c in criteria]
        if rubric
        else [],
    )


# --------------------------------------------------------------------------------------- knowledge (PWM)


async def retrieve_knowledge(
    session: AsyncSession, scope: CallScope, query: str, mode: str, content_type: str, k: int
) -> dict[str, Any]:
    result = await retrieve_knowledge_hits(session, query, mode=mode, content_type=content_type, k=k, scope=scope)
    return {
        "publication_id": str(result.publication_id) if result.publication_id else None,
        "publication_number": result.publication_number,
        "semantic_used": result.semantic_used,
        "notice": result.notice,
        "items": [
            {
                "version_id": str(h.version_id),
                "item_id": str(h.item_id),
                "title": h.title,
                "kind": h.kind,
                "skill": h.skill_name,
                "required": h.required_by_mode,
                "score": round(h.score, 6),
                "reasons": h.reasons,
            }
            for h in result.hits
        ],
    }


@dataclass
class KnowledgeRef:
    version_id: uuid.UUID
    item_id: uuid.UUID
    title: str
    kind: str
    skill: str
    required: bool
    score: float
    principle: str
    application: str

    @property
    def key(self) -> str:
        return str(self.version_id)

    def block(self) -> str:
        return f"[{self.kind}] {self.title} ({self.skill})\nPrinciple: {self.principle}\nApply: {self.application}"


async def load_knowledge(session: AsyncSession, output: dict[str, Any]) -> list[KnowledgeRef]:
    items = output.get("items") or []
    ids = [uuid.UUID(i["version_id"]) for i in items]
    if not ids:
        return []
    rows = {
        v.id: v for v in await session.scalars(select(KnowledgeItemVersion).where(KnowledgeItemVersion.id.in_(ids)))
    }
    refs = []
    for i in items:
        v = rows.get(uuid.UUID(i["version_id"]))
        if v is None:
            continue
        refs.append(
            KnowledgeRef(
                version_id=v.id,
                item_id=v.knowledge_item_id,
                title=v.title,
                kind=i.get("kind", ""),
                skill=i.get("skill", ""),
                required=bool(i.get("required")),
                score=float(i.get("score") or 0),
                principle=v.principle,
                application=v.application,
            )
        )
    return refs


# -------------------------------------------------------------------------------------------- Writing DNA


@dataclass
class StyleInfo:
    dna_version_id: uuid.UUID | None
    status: str
    brief: str
    applied_keys: list[str]
    banned_phrases: list[str]


async def load_style(session: AsyncSession, workspace_id: uuid.UUID, budget: int) -> StyleInfo:
    profile = await session.scalar(select(WritingDnaProfile).where(WritingDnaProfile.workspace_id == workspace_id))
    banned = [
        p.value
        for p in await session.scalars(
            select(UserWritingPreference).where(
                UserWritingPreference.kind == "banned_phrase", UserWritingPreference.active.is_(True)
            )
        )
    ]
    if profile is None:
        return StyleInfo(None, "insufficient", "", [], banned)
    version, eff = await effective_profile(session, profile)
    brief = compile_brief(eff, budget=budget)
    return StyleInfo(version.id if version else None, eff.status, brief.text, brief.applied_keys, banned)


async def retrieve_exemplars(
    session: AsyncSession, scope: CallScope, query: str, content_type: str, count: int
) -> dict[str, Any]:
    """Rank the user's own analysable samples: same content type, marked representative, then topical similarity.

    Similarity is semantic when sample segments are embedded with the configured model, otherwise full-text rank.
    Exemplars teach voice, so a sample on another topic is still useful; topic only breaks ties.
    """
    base = [
        WritingExample.status == "ready",
        WritingExample.included_in_analysis.is_(True),
        WritingExample.authorship.in_(ANALYSABLE_AUTHORSHIP),
    ]
    tsquery = func.websearch_to_tsquery("english", " or ".join(query.split()[:30]))
    rank = func.ts_rank_cd(WritingExample.search_tsv, tsquery)
    rows = (
        await session.execute(
            select(
                WritingExample.id,
                WritingExample.content_type,
                WritingExample.is_representative,
                WritingExample.word_count,
                rank.label("rank"),
            )
            .where(*base)
            .order_by(WritingExample.created_at.desc())
            .limit(200)
        )
    ).all()
    if not rows:
        return {"items": [], "method": "none"}
    topical: dict[uuid.UUID, float] = {}
    method = "keyword"
    if embeddings_configured():
        try:
            provider = embedding_provider()
            vector = (await embed_metered(session, scope, [query], "query", task="exemplar_query"))[0]
            distance = func.min(DocumentSegmentEmbedding.embedding.cosine_distance(vector))
            sem = await session.execute(
                select(DocumentSegmentEmbedding.writing_example_id, distance.label("d"))
                .where(
                    DocumentSegmentEmbedding.embedding_model == provider.model_id,
                    DocumentSegmentEmbedding.writing_example_id.in_([r.id for r in rows]),
                )
                .group_by(DocumentSegmentEmbedding.writing_example_id)
            )
            topical = {r.writing_example_id: max(0.0, 1.0 - float(r.d)) for r in sem.all()}
            if topical:
                method = "semantic"
        except AIError:
            topical = {}
    if not topical:
        top = max((float(r.rank or 0) for r in rows), default=0.0) or 1.0
        topical = {r.id: float(r.rank or 0) / top for r in rows}
    scored = []
    for r in rows:
        if r.word_count < 40:
            continue
        score = 0.5 * (r.content_type == content_type) + 0.3 * bool(r.is_representative) + 0.2 * topical.get(r.id, 0)
        scored.append((round(score, 6), str(r.id)))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return {"items": [{"example_id": eid, "score": s} for s, eid in scored[:count]], "method": method}


@dataclass
class ExemplarRef:
    example_id: uuid.UUID
    title: str
    content_type: str
    text: str
    score: float

    @property
    def key(self) -> str:
        return str(self.example_id)

    def block(self, index: int) -> str:
        return f'<exemplar n="{index}" type="{self.content_type}">\n{escape(self.text)}\n</exemplar>'


async def load_exemplars(session: AsyncSession, output: dict[str, Any], per_item_tokens: int) -> list[ExemplarRef]:
    items = output.get("items") or []
    ids = [uuid.UUID(i["example_id"]) for i in items]
    if not ids:
        return []
    rows = {e.id: e for e in await session.scalars(select(WritingExample).where(WritingExample.id.in_(ids)))}
    refs = []
    for i in items:
        e = rows.get(uuid.UUID(i["example_id"]))
        if e is None or e.status != "ready":
            continue
        body = e.body_for_analysis or e.body
        refs.append(
            ExemplarRef(
                example_id=e.id,
                title=e.title,
                content_type=e.content_type,
                text=budget_mod.trim_to_tokens(body, per_item_tokens),
                score=float(i.get("score") or 0),
            )
        )
    return refs


# ------------------------------------------------------------------------------------------- resources


async def retrieve_resources(
    session: AsyncSession,
    scope: CallScope,
    query: str,
    *,
    explicit_resource_ids: list[uuid.UUID],
    collection_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    limit: int,
) -> dict[str, Any]:
    result = await retrieve_for_system(
        session,
        scope,
        GENERATION_SYSTEM,
        query,
        explicit_resource_ids=explicit_resource_ids,
        collection_id=collection_id,
        project_id=project_id,
        limit=limit,
        per_resource=3,
    )
    return {
        "mode_used": result.mode_used,
        "notice": result.notice,
        "items": [
            {
                "marker": f"R{n}",
                "segment_id": str(h.segment_id),
                "resource_id": str(h.resource_id),
                "score": round(h.score, 6),
            }
            for n, h in enumerate(result.hits, start=1)
        ],
    }


@dataclass
class PassageRef:
    marker: str
    segment_id: uuid.UUID
    resource_id: uuid.UUID
    resource_title: str
    heading_path: str | None
    page: int | None
    char_start: int
    char_end: int
    text: str
    score: float

    @property
    def key(self) -> str:
        return self.marker

    def block(self) -> str:
        where = ", ".join(x for x in (self.heading_path, f"page {self.page}" if self.page else None) if x)
        label = escape(self.resource_title) + (f" ({escape(where)})" if where else "")
        return (
            f'<source id="{self.marker}" kind="resource" trust="untrusted">\n'
            f"From the writer's resource: {label}\n{escape(self.text)}\n</source>"
        )


async def load_passages(
    session: AsyncSession,
    output: dict[str, Any],
    *,
    explicit_resource_ids: list[uuid.UUID],
    collection_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> list[PassageRef]:
    """Reload passages by id, re-checking permissions: a resource whose permission changed since retrieval drops out."""
    items = output.get("items") or []
    if not items:
        return []
    seg_ids = [uuid.UUID(i["segment_id"]) for i in items]
    preds = permission_predicates(
        GENERATION_SYSTEM,
        explicit_resource_ids=explicit_resource_ids,
        collection_id=collection_id,
        project_id=project_id,
    )
    rows = (
        await session.execute(
            select(ResourceSegment, Resource.title)
            .join(Resource, Resource.id == ResourceSegment.resource_id)
            .where(ResourceSegment.id.in_(seg_ids), Resource.deleted_at.is_(None), *preds)
        )
    ).all()
    by_id = {seg.id: (seg, title) for seg, title in rows}
    refs = []
    for i in items:
        found = by_id.get(uuid.UUID(i["segment_id"]))
        if found is None:
            continue
        seg, title = found
        refs.append(
            PassageRef(
                marker=i["marker"],
                segment_id=seg.id,
                resource_id=seg.resource_id,
                resource_title=title,
                heading_path=seg.heading_path,
                page=seg.page,
                char_start=seg.char_start,
                char_end=seg.char_end,
                text=seg.text,
                score=float(i.get("score") or 0),
            )
        )
    return refs


# -------------------------------------------------------------------------------------------- research


async def usable_session(session: AsyncSession, session_id: uuid.UUID) -> ResearchSession | None:
    research = await session.get(ResearchSession, session_id)
    return research if research is not None and research.status == "completed" else None


async def retrieve_claims(session: AsyncSession, session_id: uuid.UUID, limit: int) -> dict[str, Any]:
    status_rank = case((ResearchClaim.status == "supported", 0), else_=1)
    rows = await session.scalars(
        select(ResearchClaim)
        .where(
            ResearchClaim.session_id == session_id,
            ResearchClaim.status.in_(USABLE_CLAIM_STATUSES),
            ResearchClaim.verified_source_count > 0,
        )
        .order_by(status_rank, ResearchClaim.ordinal)
        .limit(limit)
    )
    return {
        "session_id": str(session_id),
        "items": [
            {"marker": f"C{n}", "claim_id": str(c.id), "status": c.status, "ordinal": c.ordinal}
            for n, c in enumerate(rows, start=1)
        ],
    }


@dataclass
class ClaimRef:
    marker: str
    claim_id: uuid.UUID
    session_id: uuid.UUID
    statement: str
    status: str
    quote: str
    source_title: str
    source_url: str
    publisher: str
    published: str | None

    @property
    def key(self) -> str:
        return self.marker

    @property
    def priority(self) -> float:
        return 2.0 if self.status == "supported" else 1.0

    def block(self) -> str:
        date = f", {self.published}" if self.published else ""
        return (
            f'<source id="{self.marker}" kind="research_claim" status="{self.status}" trust="untrusted">\n'
            f"Claim: {escape(self.statement)}\n"
            f'Evidence: "{escape(self.quote)}" ({escape(self.publisher)}: {escape(self.source_title)}{date}; '
            f"{escape(self.source_url)})\n</source>"
        )


async def load_claims(session: AsyncSession, output: dict[str, Any]) -> list[ClaimRef]:
    items = output.get("items") or []
    if not items:
        return []
    ids = [uuid.UUID(i["claim_id"]) for i in items]
    claims = {
        c.id: c
        for c in await session.scalars(
            select(ResearchClaim).where(ResearchClaim.id.in_(ids), ResearchClaim.status.in_(USABLE_CLAIM_STATUSES))
        )
    }
    evidence_rows = (
        await session.execute(
            select(ResearchClaimSource, ResearchSource)
            .join(ResearchSource, ResearchSource.id == ResearchClaimSource.source_id)
            .where(ResearchClaimSource.claim_id.in_(ids), ResearchClaimSource.quote_verified.is_(True))
            .order_by(ResearchSource.authority_tier, ResearchClaimSource.id)
        )
    ).all()
    first: dict[uuid.UUID, tuple[ResearchClaimSource, ResearchSource]] = {}
    for cs, src in evidence_rows:
        first.setdefault(cs.claim_id, (cs, src))
    refs = []
    for i in items:
        cid = uuid.UUID(i["claim_id"])
        claim = claims.get(cid)
        ev = first.get(cid)
        if claim is None or ev is None:
            continue
        cs, src = ev
        refs.append(
            ClaimRef(
                marker=i["marker"],
                claim_id=cid,
                session_id=claim.session_id,
                statement=claim.statement,
                status=claim.status,
                quote=cs.verbatim_quote,
                source_title=src.title or src.owner_domain,
                source_url=src.final_url or src.url,
                publisher=src.publisher or src.owner_domain,
                published=src.published_at.isoformat() if src.published_at else None,
            )
        )
    return refs


# ------------------------------------------------------------------------------------------- assembly


@dataclass
class RequestSpec:
    topic: str
    content_type: str
    audience: str
    objective: str
    tone: str
    notes: str
    key_points: list[str] = field(default_factory=list)

    def block(self) -> str:
        lines = [
            f"Topic: {escape(self.topic)}",
            f"Format: {CONTENT_TYPE_LABELS.get(self.content_type, self.content_type)}",
            f"Audience: {escape(self.audience or 'their usual LinkedIn audience')}",
            f"Objective: {escape(self.objective or 'not stated')}",
            f"Tone: {escape(self.tone or 'their natural tone')}",
        ]
        if self.key_points:
            lines.append("Points to cover:\n" + "\n".join(f"- {escape(p)}" for p in self.key_points))
        if self.notes:
            lines.append(f"Notes from the writer: {escape(self.notes)}")
        return "<request>\n" + "\n".join(lines) + "\n</request>"


@dataclass
class WritingContext:
    request: RequestSpec
    mode: ModeSpec
    knowledge: list[KnowledgeRef]
    style: StyleInfo
    exemplars: list[ExemplarRef]
    passages: list[PassageRef]
    claims: list[ClaimRef]
    budget: budget_mod.BudgetReport
    notices: list[str] = field(default_factory=list)

    @property
    def markers(self) -> set[str]:
        return {c.marker for c in self.claims} | {p.marker for p in self.passages}

    def render(self) -> str:
        parts = ["<mode>\n" + self.mode.block() + "\n</mode>"]
        editorial = list(self.mode.editorial_requirements)
        if self.style.banned_phrases:
            editorial.append(
                "Never use these phrases: " + "; ".join(f'"{escape(p)}"' for p in self.style.banned_phrases)
            )
        if editorial:
            parts.append("Editorial requirements:\n" + "\n".join(f"- {e}" for e in editorial))
        parts.append("Format: " + CONTENT_TYPE_GUIDANCE.get(self.request.content_type, CONTENT_TYPE_GUIDANCE["other"]))
        if self.knowledge:
            parts.append(
                "<knowledge>\nProfessional writing principles to apply:\n\n"
                + "\n\n".join(k.block() for k in self.knowledge)
                + "\n</knowledge>"
            )
        if self.style.brief:
            parts.append("<style_brief>\n" + self.style.brief + "\n</style_brief>")
        else:
            parts.append(
                "<style_brief>\nNo writing profile is available yet. Write in a clear, direct, natural professional "
                "voice.\n</style_brief>"
            )
        if self.exemplars:
            parts.append(
                "Samples of the writer's own writing (voice only):\n"
                + "\n\n".join(e.block(n) for n, e in enumerate(self.exemplars, start=1))
            )
        evidence = [c.block() for c in self.claims] + [p.block() for p in self.passages]
        if evidence:
            parts.append(
                "Evidence you may cite. [C#] blocks are verified research claims; [R#] blocks are passages from the "
                "writer's own resources:\n\n" + "\n\n".join(evidence)
            )
        else:
            parts.append(
                "No evidence blocks are available for this piece. Do not state statistics or external facts; "
                "write from the writer's perspective and experience."
            )
        parts.append(self.request.block())
        return "\n\n".join(parts)


def assemble(
    *,
    request: RequestSpec,
    mode: ModeSpec,
    knowledge: list[KnowledgeRef],
    style: StyleInfo,
    exemplars: list[ExemplarRef],
    passages: list[PassageRef],
    claims: list[ClaimRef],
    system_prompt: str,
    target: int,
    ceiling: int,
) -> WritingContext:
    """Fit every slot to its budget and keep only what fits (see `budget` for the drop order)."""
    ct = request.content_type
    budgets = budget_mod.slot_budgets(ct)
    style_text = budget_mod.trim_to_tokens(style.brief, budgets["style"]) if style.brief else ""
    style = StyleInfo(style.dna_version_id, style.status, style_text, style.applied_keys, style.banned_phrases)
    editorial_text = "\n".join(mode.editorial_requirements + style.banned_phrases)
    fixed = {
        "system": budget_mod.tokens(system_prompt) + budget_mod.tokens(mode.block()),
        "editorial": budget_mod.tokens(editorial_text),
        "style": budget_mod.tokens(style_text),
        "request": budget_mod.tokens(request.block()),
    }
    variable = {
        "exemplars": [budget_mod.Candidate(e.key, budget_mod.tokens(e.block(1)), e.score) for e in exemplars],
        "knowledge": [
            budget_mod.Candidate(k.key, budget_mod.tokens(k.block()), k.score, required=k.required) for k in knowledge
        ],
        "research": [
            budget_mod.Candidate(c.key, budget_mod.tokens(c.block()), c.priority - int(c.marker[1:]) / 1000)
            for c in claims
        ],
        "resources": [budget_mod.Candidate(p.key, budget_mod.tokens(p.block()), p.score) for p in passages],
    }
    report = budget_mod.build_report(ct, fixed, variable, target=target, ceiling=ceiling)
    keep = {slot: set(report.included(slot)) for slot in variable}
    notices = []
    if report.total > report.ceiling:
        notices.append("The fixed parts of the prompt exceed the token ceiling.")
    return WritingContext(
        request=request,
        mode=mode,
        knowledge=[k for k in knowledge if k.key in keep["knowledge"]],
        style=style,
        exemplars=[e for e in exemplars if e.key in keep["exemplars"]],
        passages=[p for p in passages if p.key in keep["resources"]],
        claims=[c for c in claims if c.key in keep["research"]],
        budget=report,
        notices=notices,
    )
