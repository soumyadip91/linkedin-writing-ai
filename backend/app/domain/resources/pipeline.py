"""Resource processing jobs.

`resources.fetch_url` (queue `fetch`): SSRF-safe fetch, store a private snapshot, then queue processing.
`resources.process` (queue `ingest`): extract → clean → classify (suggestions only) → segment → embed → ready.

Every stage commits its own status, so the library shows live progress and a crash leaves an honest state.
Each stage writes a `resource_processing_jobs` row for the history view. Failures set `error_code`,
a user-safe `error_message` and `retryable`; nothing here logs document content.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.metering import CallScope, embed_metered
from app.ai.registry import embedding_provider, embeddings_configured
from app.ai.types import AIError
from app.core.config import get_settings
from app.core.db import workspace_session
from app.core.logging import get_logger
from app.domain.fetcher.client import FetchError, SafeFetcher
from app.domain.fetcher.policy import FetchBlocked
from app.domain.jobs.service import create_job, dispatch
from app.domain.resources import classify
from app.domain.resources.clean import clean_text, estimate_tokens
from app.domain.resources.extract import (
    Extracted,
    ExtractionError,
    Unit,
    decode_text,
    extract_docx,
    extract_html,
    extract_pdf,
    extract_text,
)
from app.domain.resources.segment import Segment, canonical_text, segment
from app.domain.storage import get_storage, new_key
from app.models.resources import (
    Resource,
    ResourceCategory,
    ResourceEmbedding,
    ResourceMetadata,
    ResourceProcessingJob,
    ResourceSegment,
)
from app.workers.registry import JobCancelled, JobContext, JobError, RetryableJobError, job_handler

log = get_logger(__name__)

PROCESS = "resources.process"
FETCH_URL = "resources.fetch_url"
EMBED_BATCH = 64

# The fetcher's own test seam: tests replace it with one using a mock transport and resolver.
fetcher_factory = SafeFetcher


class StageFailed(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def _now() -> datetime:
    return datetime.now(UTC)


async def queue_processing(
    session: AsyncSession, resource: Resource, user_id: uuid.UUID | None, *, auto_title: bool = False
) -> tuple[uuid.UUID, str]:
    """Create the processing job in the caller's transaction. Dispatch after commit."""
    job = await create_job(
        session,
        job_type=PROCESS,
        queue="ingest",
        workspace_id=resource.workspace_id,
        created_by=user_id,
        payload={"resource_id": str(resource.id), "auto_title": auto_title},
        max_attempts=3,
    )
    return job.id, job.queue


async def queue_fetch(
    session: AsyncSession, resource: Resource, user_id: uuid.UUID | None, *, auto_title: bool = False
) -> tuple[uuid.UUID, str]:
    job = await create_job(
        session,
        job_type=FETCH_URL,
        queue="fetch",
        workspace_id=resource.workspace_id,
        created_by=user_id,
        payload={"resource_id": str(resource.id), "auto_title": auto_title},
        max_attempts=3,
    )
    return job.id, job.queue


# --------------------------------------------------------------------------------------------- helpers


async def _set_status(ctx: JobContext, resource_id: uuid.UUID, status: str, **values: Any) -> None:
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as session:
        await session.execute(
            update(Resource).where(Resource.id == resource_id).values(processing_status=status, **values)
        )


async def _stage(ctx: JobContext, resource_id: uuid.UUID, stage: str) -> uuid.UUID:
    assert ctx.workspace_id is not None
    await _set_status(ctx, resource_id, stage, error_code=None, error_message=None, retryable=False)
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as session:
        row = ResourceProcessingJob(
            resource_id=resource_id,
            workspace_id=ctx.workspace_id,
            background_job_id=ctx.job_id,
            stage=stage,
            attempt=ctx.attempt,
            status="running",
        )
        session.add(row)
        await session.flush()
        return row.id


async def _stage_done(
    ctx: JobContext, row_id: uuid.UUID, status: str = "succeeded", error_code: str | None = None
) -> None:
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as session:
        await session.execute(
            update(ResourceProcessingJob)
            .where(ResourceProcessingJob.id == row_id)
            .values(status=status, error_code=error_code, finished_at=_now())
        )


async def _fail(ctx: JobContext, resource_id: uuid.UUID, row_id: uuid.UUID | None, exc: StageFailed) -> None:
    await _set_status(
        ctx, resource_id, "failed", error_code=exc.code, error_message=exc.message, retryable=exc.retryable
    )
    if row_id is not None:
        await _stage_done(ctx, row_id, "failed", exc.code)


# The resource can be reprocessed later, but retrying the job now cannot help.
NOT_RETRIED_BY_JOB = {"embedding_not_configured", "cancelled"}


def _raise_for_job(exc: StageFailed) -> None:
    if exc.retryable and exc.code not in NOT_RETRIED_BY_JOB:
        raise RetryableJobError(exc.code, exc.message) from exc
    raise JobError(exc.code, exc.message) from exc


async def _load(ctx: JobContext) -> Resource | None:
    assert ctx.workspace_id is not None
    resource_id = uuid.UUID(str(ctx.payload["resource_id"]))
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as session:
        resource = await session.get(Resource, resource_id)
        if resource is None or resource.deleted_at is not None:
            return None
        return resource


# ---------------------------------------------------------------------------------------------- fetch


@job_handler(FETCH_URL, queue="fetch", timeout_seconds=120)
async def fetch_url(ctx: JobContext) -> dict[str, Any]:
    resource = await _load(ctx)
    if resource is None or resource.url is None:
        return {"skipped": "resource_missing"}
    assert ctx.workspace_id is not None
    row_id = await _stage(ctx, resource.id, "fetching")
    await ctx.progress(5, "fetching", "Fetching the page")
    try:
        result = await fetcher_factory().fetch(resource.url.original_url)
    except FetchBlocked as exc:
        failure = StageFailed(exc.code, exc.message)
        await _fail(ctx, resource.id, row_id, failure)
        _raise_for_job(failure)
        raise  # unreachable
    except FetchError as exc:
        failure = StageFailed(exc.code, exc.message, exc.retryable)
        await _fail(ctx, resource.id, row_id, failure)
        _raise_for_job(failure)
        raise  # unreachable

    storage = get_storage()
    snapshot_key = new_key(ctx.workspace_id, "snapshots")
    await storage.put(snapshot_key, result.body, result.content_type)
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as session:
        fresh = await session.get(Resource, resource.id)
        if fresh is None or fresh.url is None:
            return {"skipped": "resource_missing"}
        previous = fresh.url.snapshot_key
        fresh.url.final_url = result.final_url
        fresh.url.http_status = result.status
        fresh.url.content_type = result.content_type + (f"; charset={result.charset}" if result.charset else "")
        fresh.url.retrieved_at = _now()
        fresh.url.robots_allowed = result.robots_allowed
        fresh.url.snapshot_key = snapshot_key
        fresh.content_hash = hashlib.sha256(result.body).digest()
        job_ref = await queue_processing(session, fresh, ctx.user_id, auto_title=bool(ctx.payload.get("auto_title")))
    if previous and previous != snapshot_key:
        try:
            await storage.delete(previous)
        except Exception:  # noqa: BLE001 - orphaned snapshots are removed by maintenance
            log.warning("snapshot_delete_failed", resource_id=str(resource.id))
    await _stage_done(ctx, row_id)
    await dispatch([job_ref])
    return {"resource_id": str(resource.id), "bytes": len(result.body), "kind": result.kind}


# -------------------------------------------------------------------------------------------- process


async def _read_source(resource: Resource) -> tuple[str, bytes, str | None]:
    """Return (kind, bytes, charset) for the stored original."""
    storage = get_storage()
    if resource.file is not None:
        kinds = {
            "application/pdf": "pdf",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
            "text/markdown": "markdown",
            "text/plain": "text",
        }
        return kinds.get(resource.file.mime_type, "text"), await storage.get(resource.file.storage_key), None
    if resource.url is not None and resource.url.snapshot_key:
        media_type, _, params = (resource.url.content_type or "").partition(";")
        kinds = {
            "application/pdf": "pdf",
            "text/plain": "text",
            "text/markdown": "markdown",
            "text/x-markdown": "markdown",
        }
        charset = params.split("=", 1)[1].strip() if "charset=" in params else None
        return kinds.get(media_type.strip(), "html"), await storage.get(resource.url.snapshot_key), charset
    raise StageFailed("source_missing", "The original content is missing. Upload or import it again.")


def _decode(data: bytes, charset: str | None) -> str:
    if charset:
        try:
            return data.decode(charset)
        except (LookupError, UnicodeDecodeError):
            pass
    return decode_text(data)


async def _extract(kind: str, data: bytes, charset: str | None, url: str | None) -> Extracted:
    if kind == "pdf":
        return await extract_pdf(data)
    if kind == "docx":
        return await asyncio.to_thread(extract_docx, data)
    if kind == "html":
        return await asyncio.to_thread(extract_html, _decode(data, charset), url)
    if charset:
        return Extracted(units=[Unit(text=_decode(data, charset))])
    return await asyncio.to_thread(extract_text, data)


def _clean_units(extracted: Extracted) -> list[Unit]:
    units = [Unit(text=clean_text(u.text), page=u.page) for u in extracted.units]
    return [u for u in units if u.text.strip()] or []


def embedding_input(title: str, segment_: Segment | ResourceSegment) -> str:
    """Contextual header (document title > heading path) prepended to the embedding input only."""
    context = title if not segment_.heading_path else f"{title} > {segment_.heading_path}"
    return f"{context}\n\n{segment_.text}"


@job_handler(PROCESS, queue="ingest", timeout_seconds=900)
async def process_resource(ctx: JobContext) -> dict[str, Any]:
    resource = await _load(ctx)
    if resource is None:
        return {"skipped": "resource_missing"}
    assert ctx.workspace_id is not None
    workspace_id = ctx.workspace_id
    rid = resource.id
    row_id: uuid.UUID | None = None
    try:
        # 1. Extract and clean.
        row_id = await _stage(ctx, rid, "extracting")
        await ctx.progress(5, "extracting", "Reading the content")
        kind, data, charset = await _read_source(resource)
        url = resource.url.final_url if resource.url else None
        try:
            extracted = await _extract(kind, data, charset, url)
        except ExtractionError as exc:
            raise StageFailed(exc.code, exc.message, exc.retryable) from exc
        units = _clean_units(extracted)
        text = canonical_text(units)
        if len(text.strip()) < 20:
            raise StageFailed("no_text", "No readable text was found.")
        limit = get_settings().resource_max_extracted_chars
        if len(text) > limit:
            raise StageFailed("too_much_text", f"The content has more than {limit:,} characters of text.")
        storage = get_storage()
        text_key = new_key(workspace_id, "extracted")
        await storage.put(text_key, text.encode("utf-8"), "text/plain; charset=utf-8")
        async with workspace_session(workspace_id, ctx.sessionmaker) as session:
            fresh = await session.get(Resource, rid)
            if fresh is None:
                return {"skipped": "resource_missing"}
            old_text_key = fresh.extracted_text_key
            fresh.extracted_text_key = text_key
            fresh.char_count = len(text)
            fresh.token_count = estimate_tokens(text)
            if ctx.payload.get("auto_title") and extracted.title and extracted.title.strip():
                fresh.title = clean_text(extracted.title)[:300]
            if fresh.file is not None and extracted.page_count:
                fresh.file.page_count = extracted.page_count
            if fresh.description is None and extracted.description:
                fresh.description = clean_text(extracted.description)[:2000]
            meta = fresh.meta or ResourceMetadata(resource_id=rid, workspace_id=workspace_id)
            # Source metadata only fills gaps; values the user edited are kept.
            meta.author = meta.author or (extracted.author[:300] if extracted.author else None)
            meta.published_at = meta.published_at or extracted.published_at
            meta.site_name = meta.site_name or (extracted.site_name[:300] if extracted.site_name else None)
            if fresh.meta is None:
                session.add(meta)
            title = fresh.title
        if old_text_key and old_text_key != text_key:
            try:
                await storage.delete(old_text_key)
            except Exception:  # noqa: BLE001
                log.warning("extracted_text_delete_failed", resource_id=str(rid))
        await _stage_done(ctx, row_id)

        # 2. Classification suggestions (never applied as permissions).
        row_id = await _stage(ctx, rid, "classifying")
        await ctx.progress(30, "classifying", "Suggesting a category and tags")
        scope = CallScope(workspace_id=workspace_id, user_id=ctx.user_id, job_id=ctx.job_id, step_key="classify")
        async with workspace_session(workspace_id, ctx.sessionmaker) as session:
            categories = list(await session.scalars(select(ResourceCategory.slug).order_by(ResourceCategory.slug)))
            suggestions = await classify.suggest(session, scope, title=title, text=text, categories=categories)
            fresh = await session.get(Resource, rid)
            if fresh is not None:
                if suggestions is not None:
                    fresh.suggestions = {**suggestions, "generated_at": _now().isoformat()}
                    if fresh.language is None and suggestions.get("language"):
                        fresh.language = suggestions["language"]
                else:
                    fresh.suggestions = None
        await _stage_done(ctx, row_id, "succeeded" if suggestions is not None else "skipped")

        # 3. Segment.
        row_id = await _stage(ctx, rid, "segmenting")
        await ctx.progress(45, "segmenting", "Splitting into passages")
        segments = segment(units)
        if not segments:
            raise StageFailed("no_text", "No readable text was found.")
        async with workspace_session(workspace_id, ctx.sessionmaker) as session:
            await session.execute(delete(ResourceSegment).where(ResourceSegment.resource_id == rid))
            session.add_all(
                ResourceSegment(
                    resource_id=rid,
                    workspace_id=workspace_id,
                    ordinal=s.ordinal,
                    text=s.text,
                    heading_path=s.heading_path,
                    page=s.page,
                    char_start=s.char_start,
                    char_end=s.char_end,
                    token_count=s.token_count,
                )
                for s in segments
            )
            await session.execute(
                update(Resource).where(Resource.id == rid).values(segment_count=len(segments), embedding_model=None)
            )
        await _stage_done(ctx, row_id)

        # 4. Embed.
        row_id = await _stage(ctx, rid, "embedding")
        if not embeddings_configured():
            raise StageFailed(
                "embedding_not_configured",
                "Semantic indexing is not configured (VOYAGE_API_KEY). Keyword search already works on this resource.",
                retryable=True,
            )
        await ctx.progress(55, "embedding", "Indexing for semantic search")
        model = embedding_provider().model_id
        async with workspace_session(workspace_id, ctx.sessionmaker) as session:
            stored = list(
                await session.scalars(
                    select(ResourceSegment).where(ResourceSegment.resource_id == rid).order_by(ResourceSegment.ordinal)
                )
            )
        for start in range(0, len(stored), EMBED_BATCH):
            batch = stored[start : start + EMBED_BATCH]
            async with workspace_session(workspace_id, ctx.sessionmaker) as session:
                try:
                    vectors = await embed_metered(
                        session, scope, [embedding_input(title, s) for s in batch], "document"
                    )
                except AIError as exc:
                    raise StageFailed(
                        exc.code, "The embedding service failed. Processing will be retried.", exc.retryable
                    ) from exc
                await session.execute(
                    delete(ResourceEmbedding).where(
                        ResourceEmbedding.segment_id.in_([s.id for s in batch]),
                        ResourceEmbedding.embedding_model == model,
                    )
                )
                session.add_all(
                    ResourceEmbedding(
                        segment_id=s.id, embedding_model=model, resource_id=rid, workspace_id=workspace_id, embedding=v
                    )
                    for s, v in zip(batch, vectors, strict=True)
                )
            done = min(start + EMBED_BATCH, len(stored))
            await ctx.progress(
                55 + int(40 * done / len(stored)), "embedding", f"Indexed {done} of {len(stored)} passages"
            )
        await _set_status(ctx, rid, "ready", embedding_model=model, ready_at=_now())
        await _stage_done(ctx, row_id)
        await ctx.progress(100, "ready", "Ready")
        return {"resource_id": str(rid), "segments": len(segments), "embedding_model": model}
    except StageFailed as exc:
        await _fail(ctx, rid, row_id, exc)
        _raise_for_job(exc)
        raise  # unreachable
    except JobCancelled:
        await _fail(ctx, rid, row_id, StageFailed("cancelled", "Processing was cancelled.", retryable=True))
        raise
    except Exception:
        await _fail(
            ctx, rid, row_id, StageFailed("processing_error", "Something went wrong while processing.", retryable=True)
        )
        raise
