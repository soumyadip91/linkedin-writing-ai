"""Professional knowledge retrieval (docs/INTELLIGENCE.md §6.3).

Two mechanisms, combined:

1. Structured selection: a writing mode declares required skills; their highest-priority approved items are always
   included, so a Thought Leadership request always carries thesis and counterargument guidance.
2. Hybrid search over the publication's chunks: PostgreSQL full text (all terms, then any term) and, when the
   publication was embedded, pgvector cosine search, fused with Reciprocal Rank Fusion.

Only knowledge captured in a publication is retrievable, and by default only the active publication: drafts, items
in review and retired items are never returned. Every hit carries the reasons it was selected.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Text, func, literal_column, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.metering import CallScope, embed_metered
from app.ai.registry import embeddings_configured
from app.ai.types import AIError
from app.core.config import get_settings
from app.models.mastery import (
    KnowledgeChunk,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemVersion,
    MasteryPublication,
    ProfessionalDomain,
    ProfessionalSkill,
    WritingMode,
    WritingModeSkill,
)

RRF_K = 60
CANDIDATES = 40
# Items selected by a mode's required skills come first in this order of kinds.
STRUCTURED_KINDS = ("principle", "framework", "editorial_rule", "anti_pattern")


@dataclass
class KnowledgeHit:
    item_id: uuid.UUID
    item_slug: str
    version_id: uuid.UUID
    version: int
    kind: str
    priority: int
    title: str
    principle: str
    explanation: str
    application: str
    examples: list[str]
    limitations: str
    domain_slug: str
    domain_name: str
    skill_slug: str
    skill_name: str
    chunk_id: uuid.UUID
    score: float = 0.0
    keyword_rank: int | None = None
    semantic_rank: int | None = None
    semantic_distance: float | None = None
    required_by_mode: bool = False
    reasons: list[str] = field(default_factory=list)


@dataclass
class RetrievalResult:
    publication_id: uuid.UUID | None
    publication_number: int | None
    mode: str | None
    semantic_used: bool
    notice: str | None
    hits: list[KnowledgeHit]


async def active_publication(session: AsyncSession) -> MasteryPublication | None:
    return (
        await session.scalars(select(MasteryPublication).where(MasteryPublication.status == "active"))
    ).one_or_none()


def _columns() -> Any:
    return (
        select(
            KnowledgeItem.id.label("item_id"),
            KnowledgeItem.slug.label("item_slug"),
            KnowledgeItemVersion.id.label("version_id"),
            KnowledgeItemVersion.version.label("version"),
            KnowledgeItem.kind.label("kind"),
            KnowledgeItem.priority.label("priority"),
            KnowledgeItemVersion.title.label("title"),
            KnowledgeItemVersion.principle.label("principle"),
            KnowledgeItemVersion.explanation.label("explanation"),
            KnowledgeItemVersion.application.label("application"),
            KnowledgeItemVersion.examples.label("examples"),
            KnowledgeItemVersion.limitations.label("limitations"),
            ProfessionalDomain.slug.label("domain_slug"),
            ProfessionalDomain.name.label("domain_name"),
            ProfessionalSkill.slug.label("skill_slug"),
            ProfessionalSkill.name.label("skill_name"),
            KnowledgeChunk.id.label("chunk_id"),
        )
        .select_from(KnowledgeChunk)
        .join(KnowledgeItemVersion, KnowledgeItemVersion.id == KnowledgeChunk.item_version_id)
        .join(KnowledgeItem, KnowledgeItem.id == KnowledgeChunk.knowledge_item_id)
        .join(ProfessionalSkill, ProfessionalSkill.id == KnowledgeItem.skill_id)
        .join(ProfessionalDomain, ProfessionalDomain.id == ProfessionalSkill.domain_id)
    )


N_COLUMNS = 17


def _hit(row: Any) -> KnowledgeHit:
    return KnowledgeHit(*row[:N_COLUMNS])


def _predicates(publication_id: uuid.UUID, mode: str | None, content_type: str | None) -> list[Any]:
    preds: list[Any] = [KnowledgeChunk.publication_id == publication_id]
    if mode:
        preds.append(
            or_(
                func.cardinality(KnowledgeChunk.applicable_modes) == 0, KnowledgeChunk.applicable_modes.contains([mode])
            )
        )
    if content_type:
        preds.append(
            or_(
                func.cardinality(KnowledgeChunk.applicable_content_types) == 0,
                KnowledgeChunk.applicable_content_types.contains([content_type]),
            )
        )
    return preds


async def required_skill_ids(session: AsyncSession, mode: str) -> list[uuid.UUID]:
    rows = await session.scalars(
        select(WritingModeSkill.skill_id)
        .join(WritingMode, WritingMode.id == WritingModeSkill.mode_id)
        .where(WritingMode.slug == mode, WritingMode.active.is_(True), WritingModeSkill.required.is_(True))
    )
    return list(rows)


async def structured_selection(
    session: AsyncSession, publication_id: uuid.UUID, mode: str, content_type: str | None, per_skill: int
) -> list[KnowledgeHit]:
    skills = await required_skill_ids(session, mode)
    if not skills:
        return []
    kind_order = func.array_position(literal_column(f"ARRAY{list(STRUCTURED_KINDS)!r}::text[]"), KnowledgeItem.kind)
    ranked = (
        _columns()
        .add_columns(
            func.row_number()
            .over(
                partition_by=KnowledgeItem.skill_id,
                order_by=(KnowledgeItem.priority.desc(), kind_order.asc(), KnowledgeItem.slug),
            )
            .label("rn")
        )
        .where(
            KnowledgeItem.skill_id.in_(skills),
            KnowledgeItem.kind.in_(STRUCTURED_KINDS),
            *_predicates(publication_id, mode, content_type),
        )
        .subquery()
    )
    rows = (
        await session.execute(
            select(ranked).where(ranked.c.rn <= per_skill).order_by(ranked.c.priority.desc(), ranked.c.item_slug)
        )
    ).all()
    hits = []
    for row in rows:
        hit = _hit(row)
        hit.required_by_mode = True
        hit.reasons.append(f"Required by the {mode} mode ({hit.skill_name})")
        hits.append(hit)
    return hits


async def keyword_search(
    session: AsyncSession, query: str, preds: list[Any], limit: int = CANDIDATES
) -> list[KnowledgeHit]:
    """All-terms matches first, then any-term matches to fill (same approach as resource search)."""
    english: Any = literal_column("'english'::regconfig")
    all_terms = func.websearch_to_tsquery(english, query)
    any_terms = func.to_tsquery(english, func.replace(func.cast(all_terms, Text), " & ", " | "))
    rows: list[Any] = []
    seen: set[uuid.UUID] = set()
    for tsq in (all_terms, any_terms):
        if len(rows) >= limit:
            break
        rank = func.ts_rank_cd(KnowledgeChunk.tsv, tsq, 32)
        stmt = (
            _columns()
            .add_columns(rank.label("rank"))
            .where(KnowledgeChunk.tsv.op("@@")(tsq), *preds)
            .order_by(rank.desc(), KnowledgeChunk.id)
            .limit(limit)
        )
        for row in (await session.execute(stmt)).all():
            if row[16] not in seen and len(rows) < limit:
                seen.add(row[16])
                rows.append(row)
    hits = []
    for i, row in enumerate(rows, start=1):
        hit = _hit(row)
        hit.keyword_rank = i
        hits.append(hit)
    return hits


async def semantic_search(
    session: AsyncSession, vector: list[float], model: str, preds: list[Any], limit: int = CANDIDATES
) -> list[KnowledgeHit]:
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    distance = KnowledgeEmbedding.embedding.cosine_distance(vector)
    candidates = (
        select(KnowledgeEmbedding.chunk_id, distance.label("distance"))
        .join(KnowledgeChunk, KnowledgeChunk.id == KnowledgeEmbedding.chunk_id)
        .where(KnowledgeEmbedding.embedding_model == model, *preds)
        .order_by(distance)
        .limit(limit)
        .subquery()
    )
    stmt = (
        _columns()
        .add_columns(candidates.c.distance)
        .join(candidates, candidates.c.chunk_id == KnowledgeChunk.id)
        .order_by(candidates.c.distance)
    )
    hits = []
    for i, row in enumerate((await session.execute(stmt)).all(), start=1):
        hit = _hit(row)
        hit.semantic_rank = i
        hit.semantic_distance = float(row[N_COLUMNS])
        hits.append(hit)
    return hits


def rrf_fuse(*lists: list[KnowledgeHit], k: int = RRF_K) -> list[KnowledgeHit]:
    fused: dict[uuid.UUID, KnowledgeHit] = {}
    for hits in lists:
        for rank, hit in enumerate(hits, start=1):
            existing = fused.setdefault(hit.item_id, hit)
            if existing is not hit:
                existing.keyword_rank = existing.keyword_rank or hit.keyword_rank
                existing.semantic_rank = existing.semantic_rank or hit.semantic_rank
                existing.semantic_distance = existing.semantic_distance or hit.semantic_distance
            existing.score = round(existing.score + 1.0 / (k + rank), 6)
    return sorted(fused.values(), key=lambda h: (-h.score, h.item_slug))


def _explain(hit: KnowledgeHit) -> None:
    if hit.keyword_rank:
        hit.reasons.append(f"Keyword match (rank {hit.keyword_rank})")
    if hit.semantic_rank:
        similarity = 1 - (hit.semantic_distance or 0)
        hit.reasons.append(f"Semantic match (rank {hit.semantic_rank}, similarity {similarity:.2f})")


async def retrieve(
    session: AsyncSession,
    query: str,
    *,
    mode: str | None = None,
    content_type: str | None = None,
    k: int = 8,
    publication: MasteryPublication | None = None,
    scope: CallScope | None = None,
    query_vectors: dict[str, list[float]] | None = None,
) -> RetrievalResult:
    """Retrieve approved, published knowledge for a writing request.

    `scope` is required for semantic search, because embedding the query is metered against a workspace.
    `query_vectors` lets a caller (the regression suite) embed each query once across several publications.
    """
    settings = get_settings()
    pub = publication or await active_publication(session)
    if pub is None:
        return RetrievalResult(None, None, mode, False, "No knowledge has been published yet.", [])
    preds = _predicates(pub.id, mode, content_type)
    structured = (
        await structured_selection(session, pub.id, mode, content_type, settings.mastery_structured_per_skill)
        if mode
        else []
    )
    keyword = await keyword_search(session, query, preds)
    semantic: list[KnowledgeHit] = []
    notice: str | None = None
    if not pub.embedding_model:
        notice = "This publication has no embeddings, so retrieval used keyword search only."
    elif not embeddings_configured():
        notice = "Embeddings are not configured, so retrieval used keyword search only."
    elif scope is None:
        notice = "Semantic search was not requested for this call."
    else:
        try:
            vector = (query_vectors or {}).get(query)
            if vector is None:
                vector = (await embed_metered(session, scope, [query], "query", task="mastery_query"))[0]
                if query_vectors is not None:
                    query_vectors[query] = vector
            semantic = await semantic_search(session, vector, pub.embedding_model, preds)
        except AIError:
            notice = "Semantic search is temporarily unavailable, so retrieval used keyword search only."
    ranked = rrf_fuse(keyword, semantic)
    for hit in ranked:
        _explain(hit)
    seen = {h.item_id for h in structured}
    searched = [h for h in ranked if h.item_id not in seen][:k]
    by_id = {h.item_id: h for h in ranked}
    for hit in structured:
        match = by_id.get(hit.item_id)
        if match:
            hit.score, hit.keyword_rank, hit.semantic_rank = match.score, match.keyword_rank, match.semantic_rank
            hit.semantic_distance = match.semantic_distance
            _explain(hit)
    return RetrievalResult(pub.id, pub.number, mode, bool(semantic), notice, structured + searched)
