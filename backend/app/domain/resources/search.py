"""Passage search over the resource library, and the permission-aware retrieval gateway.

Modes:
- keyword: PostgreSQL full-text search (`websearch_to_tsquery`, heading weight B, body C, `ts_rank_cd`).
- semantic: pgvector cosine distance over the HNSW index, with iterative scan so filters do not starve results.
- hybrid (default): both lists fused with Reciprocal Rank Fusion (k = 60).

When embeddings are not configured, or a resource has no vectors yet, semantic search is unavailable and the
response says so (`semantic_available = false`, `mode_used = "keyword"`); results are never padded or faked.

Every query is scoped to one workspace twice: by RLS (the session's `app.workspace_id`) and by an explicit
`workspace_id` predicate.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import Text, and_, any_, bindparam, false, func, literal_column, not_, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.metering import CallScope, embed_metered
from app.ai.registry import embedding_provider, embeddings_configured
from app.ai.types import AIError
from app.models.content import ResourcePermissionProject
from app.models.resources import (
    INTELLIGENCE_SYSTEMS,
    Resource,
    ResourceCollectionItem,
    ResourceEmbedding,
    ResourceSegment,
    ResourceUsagePermission,
)

Mode = Literal["hybrid", "keyword", "semantic"]
RRF_K = 60
CANDIDATES = 50


@dataclass
class SearchFilters:
    resource_ids: Sequence[uuid.UUID] | None = None
    collection_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    classification: str | None = None
    resource_type: str | None = None


@dataclass
class Hit:
    segment_id: uuid.UUID
    resource_id: uuid.UUID
    resource_title: str
    resource_type: str
    ordinal: int
    heading_path: str | None
    page: int | None
    char_start: int
    char_end: int
    text: str
    score: float
    keyword_rank: int | None = None
    semantic_rank: int | None = None
    semantic_distance: float | None = None


@dataclass
class SearchResult:
    mode_requested: Mode
    mode_used: Mode
    semantic_available: bool
    hits: list[Hit] = field(default_factory=list)
    notice: str | None = None


def _resource_predicates(workspace_id: uuid.UUID, filters: SearchFilters) -> list[Any]:
    preds: list[Any] = [Resource.workspace_id == workspace_id, Resource.deleted_at.is_(None)]
    if filters.resource_ids is not None:
        preds.append(Resource.id.in_(list(filters.resource_ids)) if filters.resource_ids else false())
    if filters.collection_id is not None:
        preds.append(
            Resource.id.in_(
                select(ResourceCollectionItem.resource_id).where(
                    ResourceCollectionItem.collection_id == filters.collection_id
                )
            )
        )
    if filters.category_id is not None:
        preds.append(Resource.category_id == filters.category_id)
    if filters.classification is not None:
        preds.append(Resource.usage_classifications.contains([filters.classification]))
    if filters.resource_type is not None:
        preds.append(Resource.resource_type == filters.resource_type)
    return preds


def _segment_columns() -> Any:
    return select(
        ResourceSegment.id,
        ResourceSegment.resource_id,
        Resource.title,
        Resource.resource_type,
        ResourceSegment.ordinal,
        ResourceSegment.heading_path,
        ResourceSegment.page,
        ResourceSegment.char_start,
        ResourceSegment.char_end,
        ResourceSegment.text,
    ).join(Resource, Resource.id == ResourceSegment.resource_id)


def _hit(row: Sequence[object], score: float) -> Hit:
    return Hit(
        segment_id=row[0],  # type: ignore[arg-type]
        resource_id=row[1],  # type: ignore[arg-type]
        resource_title=str(row[2]),
        resource_type=str(row[3]),
        ordinal=int(row[4]),  # type: ignore[call-overload]
        heading_path=row[5],  # type: ignore[arg-type]
        page=row[6],  # type: ignore[arg-type]
        char_start=int(row[7]),  # type: ignore[call-overload]
        char_end=int(row[8]),  # type: ignore[call-overload]
        text=str(row[9]),
        score=score,
    )


def _ids_param(name: str, ids: Sequence[uuid.UUID]) -> Any:
    # One array parameter, however many resources a workspace has.
    return bindparam(name, list(ids), type_=ARRAY(UUID(as_uuid=True)))


async def allowed_resource_ids(session: AsyncSession, preds: list[Any]) -> list[uuid.UUID]:
    """Resolve the resource filters (permissions, deletion, collection...) to ids, once per search.

    The passage queries then filter only columns of their own table. Two PostgreSQL behaviours make that matter at
    scale (measured at 100k segments, docs/PERFORMANCE.md):
    - With a join between the HNSW index and LIMIT, PostgreSQL ranks every vector in the workspace (780 ms vs 6 ms).
    - Under row-level security only leakproof operators can become index conditions, and the full-text `@@`
      operator is not leakproof, so the GIN index is never used. Joined with `resources` (whose RLS clause makes the
      planner expect one row), the keyword query became a nested loop over every segment (257 ms); filtered by an
      id array it is a parallel scan (about 125 ms).
    The access rules are the same predicates as before.
    """
    return list((await session.scalars(select(Resource.id).where(*preds))).all())


async def keyword_search(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    query: str,
    allowed: Sequence[uuid.UUID],
    limit: int = CANDIDATES,
    *,
    any_terms_fallback: bool = True,
) -> list[Hit]:
    """All-terms matches first (precision), then, if allowed, any-term matches to fill the list (recall).

    `websearch_to_tsquery` ANDs the terms, so a paraphrased question often matches nothing; the any-term
    pass turns the same parsed query into an OR query (`&` -> `|`) and ranks it with `ts_rank_cd`. That pass
    matches most of a large library and ranks all of it, so hybrid search skips it when semantic search has
    already supplied the recall.
    """
    if not allowed:
        return []
    # Plan with the actual ids and query. After five runs of a prepared statement PostgreSQL may switch to a
    # generic plan, which cannot see how few resources the array holds and walks the whole workspace index
    # instead (measured: 538 ms vs 123 ms at 100k segments). Planning costs about a millisecond.
    await session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
    english: Any = literal_column("'english'::regconfig")
    all_terms = func.websearch_to_tsquery(english, query)
    any_terms = func.to_tsquery(english, func.replace(func.cast(all_terms, Text), " & ", " | "))
    rows: list[Any] = []
    seen: set[uuid.UUID] = set()
    for tsq in (all_terms, any_terms) if any_terms_fallback else (all_terms,):
        if len(rows) >= limit:
            break
        rank = func.ts_rank_cd(ResourceSegment.tsv, tsq, 32)
        candidates = (
            select(ResourceSegment.id.label("segment_id"), rank.label("rank"))
            .where(
                ResourceSegment.workspace_id == workspace_id,
                ResourceSegment.resource_id == any_(_ids_param("allowed", allowed)),
                ResourceSegment.tsv.op("@@")(tsq),
            )
            .order_by(rank.desc(), ResourceSegment.id)
            .limit(limit)
            .subquery()
        )
        stmt = (
            _segment_columns()
            .add_columns(candidates.c.rank)
            .join(candidates, candidates.c.segment_id == ResourceSegment.id)
            .order_by(candidates.c.rank.desc(), ResourceSegment.id)
        )
        for row in (await session.execute(stmt)).all():
            if row[0] not in seen and len(rows) < limit:
                seen.add(row[0])
                rows.append(row)
    hits = []
    for i, row in enumerate(rows, start=1):
        hit = _hit(row, float(row[10]))
        hit.keyword_rank = i
        hits.append(hit)
    return hits


async def semantic_search(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    vector: list[float],
    model: str,
    allowed: Sequence[uuid.UUID],
    limit: int = CANDIDATES,
) -> list[Hit]:
    if not allowed:
        return []
    # pgvector >= 0.8: keep scanning the HNSW graph until enough rows pass the filters.
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    await session.execute(text("SET LOCAL hnsw.ef_search = 100"))
    distance = ResourceEmbedding.embedding.cosine_distance(vector)
    candidates = (
        select(ResourceEmbedding.segment_id, distance.label("distance"))
        .where(
            ResourceEmbedding.workspace_id == workspace_id,
            ResourceEmbedding.embedding_model == model,
            ResourceEmbedding.resource_id == any_(_ids_param("allowed", allowed)),
        )
        .order_by(distance)
        .limit(limit)
        .subquery()
    )
    stmt = (
        _segment_columns()
        .add_columns(candidates.c.distance)
        .join(candidates, candidates.c.segment_id == ResourceSegment.id)
        .order_by(candidates.c.distance)
    )
    rows = (await session.execute(stmt)).all()
    hits = []
    for i, row in enumerate(rows, start=1):
        dist = float(row[10])
        hit = _hit(row, 1.0 - dist)
        hit.semantic_rank = i
        hit.semantic_distance = dist
        hits.append(hit)
    return hits


def rrf_fuse(*lists: list[Hit], k: int = RRF_K) -> list[Hit]:
    fused: dict[uuid.UUID, Hit] = {}
    scores: dict[uuid.UUID, float] = {}
    for hits in lists:
        for rank, hit in enumerate(hits, start=1):
            existing = fused.get(hit.segment_id)
            if existing is None:
                fused[hit.segment_id] = existing = Hit(**{**hit.__dict__})
            else:
                existing.keyword_rank = existing.keyword_rank or hit.keyword_rank
                existing.semantic_rank = existing.semantic_rank or hit.semantic_rank
                existing.semantic_distance = existing.semantic_distance or hit.semantic_distance
            scores[hit.segment_id] = scores.get(hit.segment_id, 0.0) + 1.0 / (k + rank)
    for segment_id, hit in fused.items():
        hit.score = round(scores[segment_id], 6)
    return sorted(fused.values(), key=lambda h: (-h.score, str(h.segment_id)))


def diversify(hits: list[Hit], per_resource: int) -> list[Hit]:
    counts: dict[uuid.UUID, int] = {}
    out = []
    for hit in hits:
        if counts.get(hit.resource_id, 0) < per_resource:
            out.append(hit)
            counts[hit.resource_id] = counts.get(hit.resource_id, 0) + 1
    return out


async def search(
    session: AsyncSession,
    scope: CallScope,
    query: str,
    *,
    mode: Mode = "hybrid",
    filters: SearchFilters | None = None,
    extra_predicates: list[Any] | None = None,
    limit: int = 20,
    per_resource: int | None = None,
) -> SearchResult:
    filters = filters or SearchFilters()
    query = query.strip()[:500]
    preds = _resource_predicates(scope.workspace_id, filters) + list(extra_predicates or [])
    semantic_available = embeddings_configured()
    result = SearchResult(mode_requested=mode, mode_used=mode, semantic_available=semantic_available)
    if not query:
        return result

    allowed = await allowed_resource_ids(session, preds)
    keyword_hits: list[Hit] = []
    semantic_hits: list[Hit] = []
    semantic_failed = False
    if mode in ("hybrid", "semantic") and semantic_available:
        try:
            [vector] = await embed_metered(session, scope, [query], "query", task="embed_query")
            semantic_hits = await semantic_search(
                session, scope.workspace_id, vector, embedding_provider().model_id, allowed
            )
        except AIError:
            semantic_failed = True
            result.semantic_available = False
            result.notice = "Semantic search is temporarily unavailable; showing keyword matches."
    if mode in ("hybrid", "keyword") or not result.semantic_available:
        # In hybrid mode the semantic list already supplies recall; the any-term pass is only needed without it.
        keyword_hits = await keyword_search(
            session,
            scope.workspace_id,
            query,
            allowed,
            any_terms_fallback=mode == "keyword" or semantic_failed or not semantic_hits,
        )

    if not result.semantic_available:
        result.mode_used = "keyword"
        result.notice = result.notice or "Semantic search is not configured; showing keyword matches only."
        hits = keyword_hits
    elif mode == "keyword":
        hits = keyword_hits
    elif mode == "semantic":
        hits = semantic_hits
    else:
        hits = rrf_fuse(keyword_hits, semantic_hits)
    if per_resource:
        hits = diversify(hits, per_resource)
    result.hits = hits[:limit]
    return result


# ------------------------------------------------------------------------------------ retrieval gateway


def permission_predicates(
    system: str,
    *,
    explicit_resource_ids: Sequence[uuid.UUID] = (),
    collection_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[Any]:
    """Which resources an intelligence system may read.

    - The resource must be ready, or indexed for keywords with only the embedding step outstanding.
    - `excluded_systems` always wins, even for resources the user selected explicitly.
    - Otherwise the system must be in `allowed_systems`, or the user selected the resource explicitly
      (the only way `general_reference` resources are used).
    - Scope: `all_projects` applies everywhere; `collection_only` only when retrieving within one of the
      resource's collections; `selected_projects` only when retrieving for one of the projects the user chose.
    """
    if system not in INTELLIGENCE_SYSTEMS:
        raise ValueError(f"Unknown intelligence system {system!r}")
    perm = ResourceUsagePermission
    in_collection = (
        Resource.id.in_(
            select(ResourceCollectionItem.resource_id).where(ResourceCollectionItem.collection_id == collection_id)
        )
        if collection_id is not None
        else false()
    )
    in_project = (
        Resource.id.in_(
            select(ResourcePermissionProject.resource_id).where(ResourcePermissionProject.project_id == project_id)
        )
        if project_id is not None
        else false()
    )
    explicit = Resource.id.in_(list(explicit_resource_ids)) if explicit_resource_ids else false()
    return [
        or_(
            Resource.processing_status == "ready",
            and_(Resource.processing_status == "failed", Resource.error_code == "embedding_not_configured"),
        ),
        Resource.id.in_(
            select(perm.resource_id).where(
                not_(perm.excluded_systems.contains([system])),
                or_(perm.allowed_systems.contains([system]), explicit),
                or_(
                    perm.scope == "all_projects",
                    and_(perm.scope == "collection_only", in_collection),
                    and_(perm.scope == "selected_projects", in_project),
                    explicit,
                ),
            )
        ),
    ]


async def retrieve_for_system(
    session: AsyncSession,
    scope: CallScope,
    system: str,
    query: str,
    *,
    explicit_resource_ids: Sequence[uuid.UUID] = (),
    collection_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    limit: int = 12,
    per_resource: int = 3,
) -> SearchResult:
    """The only entry point later phases use to put resource passages into a prompt."""
    preds = permission_predicates(
        system, explicit_resource_ids=explicit_resource_ids, collection_id=collection_id, project_id=project_id
    )
    return await search(
        session, scope, query, mode="hybrid", extra_predicates=preds, limit=limit, per_resource=per_resource
    )
