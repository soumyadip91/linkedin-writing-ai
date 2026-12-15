"""Publishing: snapshot approved knowledge, chunk and embed it, run the retrieval regression suite, then activate.

A publication captures the current approved version of every non-retired item. It becomes active only if the
golden set passes: mean recall at k must stay at or above `mastery_min_recall` and must not fall more than
`mastery_regression_tolerance` below the active publication on the same queries. Otherwise it is marked blocked
and the active publication keeps serving retrieval.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.metering import CallScope, embed_metered
from app.ai.registry import embeddings_configured
from app.ai.types import AIError
from app.core.config import get_settings
from app.core.db import set_system_context
from app.domain.resources.clean import estimate_tokens
from app.intelligence.professional_mastery.retrieval import active_publication, retrieve
from app.models.infrastructure import TERMINAL_JOB_STATUSES, BackgroundJob
from app.models.mastery import (
    KnowledgeChunk,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemVersion,
    MasteryGoldenQuery,
    MasteryPublication,
    ProfessionalDomain,
    ProfessionalSkill,
)
from app.workers.registry import JobCancelled, JobContext, JobError, RetryableJobError, job_handler

PUBLISH = "mastery.publish"
EMBED_BATCH = 64
KIND_LABELS = {
    "principle": "Principle",
    "framework": "Framework",
    "example": "Example",
    "editorial_rule": "Editorial rule",
    "research_finding": "Research finding",
    "rubric_criterion": "Rubric criterion",
    "anti_pattern": "Anti-pattern",
}


def chunk_text(version: KnowledgeItemVersion) -> str:
    """One self-contained retrieval unit per knowledge version; items are short by design."""
    parts = [
        version.title,
        f"Principle: {version.principle}",
        f"Explanation: {version.explanation}",
        f"Application: {version.application}",
    ]
    if version.examples:
        parts.append("Examples: " + " | ".join(version.examples))
    if version.limitations:
        parts.append(f"Limitations: {version.limitations}")
    return "\n".join(parts)


async def build_chunks(session: AsyncSession, publication: MasteryPublication) -> list[KnowledgeChunk]:
    rows = (
        await session.execute(
            select(KnowledgeItem, KnowledgeItemVersion, ProfessionalSkill.name, ProfessionalDomain.name)
            .join(KnowledgeItemVersion, KnowledgeItemVersion.id == KnowledgeItem.current_version_id)
            .join(ProfessionalSkill, ProfessionalSkill.id == KnowledgeItem.skill_id)
            .join(ProfessionalDomain, ProfessionalDomain.id == ProfessionalSkill.domain_id)
            .where(KnowledgeItem.status == "approved", KnowledgeItemVersion.validation_status == "approved")
            .order_by(KnowledgeItem.slug)
        )
    ).all()
    chunks = []
    for item, version, skill_name, domain_name in rows:
        body = chunk_text(version)
        chunk = KnowledgeChunk(
            publication_id=publication.id,
            item_version_id=version.id,
            knowledge_item_id=item.id,
            header=f"{domain_name} > {skill_name} · {KIND_LABELS.get(item.kind, item.kind)}",
            text=body,
            token_count=estimate_tokens(body),
            applicable_modes=list(version.applicable_modes or []),
            applicable_content_types=list(version.applicable_content_types or []),
        )
        session.add(chunk)
        chunks.append(chunk)
    await session.flush()
    return chunks


async def embed_chunks(session: AsyncSession, chunks: list[KnowledgeChunk], scope: CallScope, model: str) -> None:
    for start in range(0, len(chunks), EMBED_BATCH):
        batch = chunks[start : start + EMBED_BATCH]
        vectors = await embed_metered(
            session, scope, [f"{c.header}\n{c.text}" for c in batch], "document", task="mastery_embed"
        )
        for chunk, vector in zip(batch, vectors, strict=True):
            session.add(KnowledgeEmbedding(chunk_id=chunk.id, embedding_model=model, embedding=vector))
    await session.flush()


async def evaluate_golden_set(
    session: AsyncSession,
    publication: MasteryPublication,
    queries: list[MasteryGoldenQuery],
    scope: CallScope | None,
    query_vectors: dict[str, list[float]],
) -> dict[str, Any]:
    """Recall at k per golden query; queries whose expected items are all unpublished are skipped."""
    published = set(
        await session.scalars(
            select(KnowledgeItem.slug)
            .join(KnowledgeChunk, KnowledgeChunk.knowledge_item_id == KnowledgeItem.id)
            .where(KnowledgeChunk.publication_id == publication.id)
        )
    )
    results: list[dict[str, Any]] = []
    for q in queries:
        expected = list(q.expected_item_slugs)
        if not any(slug in published for slug in expected):
            results.append({"id": str(q.id), "query": q.query, "mode": q.mode_slug, "status": "skipped"})
            continue
        found = await retrieve(
            session,
            q.query,
            mode=q.mode_slug,
            k=q.k,
            publication=publication,
            scope=scope,
            query_vectors=query_vectors,
        )
        returned = [h.item_slug for h in found.hits]
        hit = [slug for slug in expected if slug in returned]
        results.append(
            {
                "id": str(q.id),
                "query": q.query,
                "mode": q.mode_slug,
                "status": "evaluated",
                "expected": expected,
                "found": hit,
                "missing": [slug for slug in expected if slug not in returned],
                "recall": round(len(hit) / len(expected), 4),
                "semantic": found.semantic_used,
            }
        )
    evaluated = [r for r in results if r["status"] == "evaluated"]
    mean = round(sum(r["recall"] for r in evaluated) / len(evaluated), 4) if evaluated else None
    return {"queries": results, "evaluated": len(evaluated), "mean_recall": mean}


def decide(candidate: dict[str, Any], baseline: dict[str, Any] | None) -> str | None:
    """Return a blocking reason, or None when the candidate may be activated."""
    settings = get_settings()
    mean = candidate["mean_recall"]
    if mean is None:
        return None
    if mean < settings.mastery_min_recall:
        return f"Mean recall {mean:.2f} is below the minimum of {settings.mastery_min_recall:.2f}."
    if baseline and baseline.get("mean_recall") is not None:
        before = baseline["mean_recall"]
        if mean < before - settings.mastery_regression_tolerance:
            return (
                f"Mean recall fell from {before:.2f} to {mean:.2f}, more than the allowed "
                f"{settings.mastery_regression_tolerance:.2f}."
            )
    return None


def per_query_regressions(candidate: dict[str, Any], baseline: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not baseline:
        return []
    before = {r["id"]: r for r in baseline["queries"] if r["status"] == "evaluated"}
    out = []
    for r in candidate["queries"]:
        prev = before.get(r["id"])
        if r["status"] == "evaluated" and prev and r["recall"] < prev["recall"]:
            out.append({"query": r["query"], "before": prev["recall"], "after": r["recall"], "missing": r["missing"]})
    return out


async def next_publication_number(session: AsyncSession) -> int:
    return int(await session.scalar(select(func.coalesce(func.max(MasteryPublication.number), 0))) or 0) + 1


@job_handler(PUBLISH, queue="ingest", timeout_seconds=1800)
async def publish_knowledge(ctx: JobContext) -> dict[str, Any]:
    publication_id = uuid.UUID(str(ctx.payload["publication_id"]))
    try:
        return await _publish(ctx, publication_id)
    except RetryableJobError:
        raise  # the job is retried; the publication stays "building" until it settles
    except JobError as exc:
        await _record_failure(ctx, publication_id, exc.message)
        raise
    except JobCancelled:
        await _record_failure(ctx, publication_id, "Publishing was cancelled.")
        raise


async def _record_failure(ctx: JobContext, publication_id: uuid.UUID, message: str) -> None:
    async with ctx.sessionmaker() as session, session.begin():
        await set_system_context(session)
        await mark_failed(session, publication_id, message)


async def _publish(ctx: JobContext, publication_id: uuid.UUID) -> dict[str, Any]:
    scope = (
        CallScope(workspace_id=ctx.workspace_id, user_id=ctx.user_id, job_id=ctx.job_id, step_key="mastery_publish")
        if ctx.workspace_id
        else None
    )
    async with ctx.sessionmaker() as session, session.begin():
        await set_system_context(session)
        publication = await session.get(MasteryPublication, publication_id, with_for_update=True)
        if publication is None:
            raise JobError("publication_not_found", "The publication no longer exists.")
        if publication.status != "building":
            return {"publication_id": str(publication.id), "status": publication.status}
        # A retry starts from a clean slate.
        for chunk in await session.scalars(
            select(KnowledgeChunk).where(KnowledgeChunk.publication_id == publication.id)
        ):
            await session.delete(chunk)
        await session.flush()

        await ctx.progress(10, "chunking", "Capturing approved knowledge")
        chunks = await build_chunks(session, publication)
        if not chunks:
            publication.status = "failed"
            publication.blocked_reason = "There is no approved knowledge to publish."
            return {"publication_id": str(publication.id), "status": "failed", "items": 0}
        publication.item_count = len(chunks)

        model = get_settings().embedding_model
        if embeddings_configured() and scope is not None:
            await ctx.progress(30, "embedding", f"Embedding {len(chunks)} items")
            try:
                await embed_chunks(session, chunks, scope, model)
                publication.embedding_model = model
            except AIError as exc:
                if exc.retryable:
                    raise RetryableJobError(exc.code, "The embedding provider is busy. Retrying.") from exc
                raise JobError(exc.code, "Embedding failed, so the knowledge was not published.") from exc

        await ctx.progress(70, "regression", "Running retrieval regression tests")
        queries = list(
            await session.scalars(
                select(MasteryGoldenQuery).where(MasteryGoldenQuery.active.is_(True)).order_by(MasteryGoldenQuery.query)
            )
        )
        vectors: dict[str, list[float]] = {}
        candidate = await evaluate_golden_set(session, publication, queries, scope, vectors)
        current = await active_publication(session)
        baseline = await evaluate_golden_set(session, current, queries, scope, vectors) if current else None
        reason = decide(candidate, baseline)
        publication.regression = {
            "candidate": candidate,
            "baseline": baseline,
            "baseline_publication": current.number if current else None,
            "regressions": per_query_regressions(candidate, baseline),
            "min_recall": get_settings().mastery_min_recall,
            "tolerance": get_settings().mastery_regression_tolerance,
        }
        if reason:
            publication.status, publication.blocked_reason = "blocked", reason
            await ctx.progress(100, "blocked", reason)
            return {"publication_id": str(publication.id), "status": "blocked", "reason": reason}
        if current is not None:
            current.status = "superseded"
            await session.flush()
        publication.status, publication.activated_at = "active", datetime.now(UTC)
        await ctx.progress(100, "done", f"Publication {publication.number} is live")
        return {
            "publication_id": str(publication.id),
            "status": "active",
            "items": len(chunks),
            "mean_recall": candidate["mean_recall"],
            "semantic": publication.embedding_model is not None,
        }


async def mark_failed(session: AsyncSession, publication_id: uuid.UUID, message: str) -> None:
    publication = await session.get(MasteryPublication, publication_id)
    if publication is not None and publication.status == "building":
        publication.status, publication.blocked_reason = "failed", message


async def settle_stale_publications(session: AsyncSession) -> None:
    """A publication left "building" by a job that has already finished (retries exhausted, worker lost) failed."""
    rows = (
        await session.execute(
            select(MasteryPublication, BackgroundJob.status)
            .join(BackgroundJob, BackgroundJob.id == MasteryPublication.job_id)
            .where(MasteryPublication.status == "building", BackgroundJob.status.in_(TERMINAL_JOB_STATUSES))
        )
    ).all()
    for publication, job_status in rows:
        publication.status = "failed"
        publication.blocked_reason = (
            "Publishing was cancelled." if job_status == "cancelled" else "The publishing job did not complete."
        )
    if rows:
        await session.flush()
