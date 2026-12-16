"""The `research.run` job: plan -> search -> select -> fetch -> extract claims -> verify -> corroborate -> brief.

Every stage is recorded on the session row so the UI can show progress, and failures are honest: a source that
could not be fetched is listed as such, a claim whose quote was not found is labelled unverified, and a brief built
without AI says so. The job is idempotent: a retry clears the previous attempt's rows and stored objects first.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select, update

from app.ai.metering import CallScope, generate_metered, price_table_version
from app.ai.types import AIError, Message
from app.core.config import get_settings
from app.core.db import workspace_session
from app.core.logging import get_logger
from app.domain.fetcher.client import FetchError, FetchResult, SafeFetcher
from app.domain.fetcher.policy import FetchBlocked
from app.domain.jobs.service import dispatch
from app.domain.research import brief as brief_mod
from app.domain.research import prompts
from app.domain.research.analysis import Evidence, build_claims, parse_claims, verify_quote
from app.domain.research.search import SearchError, SearchHit, search_provider
from app.domain.research.service import DEPTHS, RUN_RESEARCH, Candidate, fallback_plan, parse_plan, select_sources
from app.domain.resources.classify import ai_available
from app.domain.resources.clean import clean_text
from app.domain.resources.extract import (
    Extracted,
    ExtractionError,
    Unit,
    decode_text,
    extract_html,
    extract_pdf,
    extract_text,
)
from app.domain.storage import get_storage, new_key
from app.models import AiUsage
from app.models.research import ResearchBrief, ResearchClaim, ResearchClaimSource, ResearchSession, ResearchSource
from app.workers.registry import JobCancelled, JobContext, JobError, RetryableJobError, job_handler

log = get_logger(__name__)

# Monkeypatched in tests, like the resource pipeline's fetcher.
fetcher_factory = SafeFetcher


def _now() -> datetime:
    return datetime.now(UTC)


async def _update(ctx: JobContext, session_id: uuid.UUID, **values: Any) -> None:
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
        await db.execute(update(ResearchSession).where(ResearchSession.id == session_id).values(**values))


async def _stage(ctx: JobContext, session_id: uuid.UUID, status: str, pct: int, message: str) -> None:
    await _update(ctx, session_id, status=status, stage_message=message)
    await ctx.progress(pct, status, message)


# ---------------------------------------------------------------------------------------------- reset


async def _reset(ctx: JobContext, session_id: uuid.UUID) -> None:
    """Remove rows and objects from an earlier attempt so a retry starts clean."""
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
        rows = await db.execute(
            select(ResearchSource.snapshot_key, ResearchSource.text_key).where(ResearchSource.session_id == session_id)
        )
        keys = [k for pair in rows.all() for k in pair if k]
        await db.execute(delete(ResearchBrief).where(ResearchBrief.session_id == session_id))
        await db.execute(delete(ResearchClaim).where(ResearchClaim.session_id == session_id))
        await db.execute(delete(ResearchSource).where(ResearchSource.session_id == session_id))
    storage = get_storage()
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # noqa: BLE001 - orphaned objects are removed by maintenance
            log.warning("research_object_delete_failed")


# ----------------------------------------------------------------------------------------------- plan


async def _plan(ctx: JobContext, research: ResearchSession) -> tuple[list[Any], str]:
    preset = DEPTHS[research.depth]
    if not ai_available():
        return fallback_plan(research.topic, research.focus_questions, preset.queries), "fallback"
    assert ctx.workspace_id is not None
    recency = f" (only the last {research.recency_days} days matter)" if research.recency_days else ""
    prompt = prompts.PLAN_PROMPT.format(
        count=preset.queries,
        recency=recency,
        topic=prompts.fence(research.topic, "request"),
        questions=prompts.fence("\n".join(f"- {q}" for q in research.focus_questions) or "- (none)", "request"),
    )
    scope = CallScope(ctx.workspace_id, ctx.user_id, job_id=ctx.job_id, step_key="research_plan")
    try:
        async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
            result = await generate_metered(
                db,
                scope,
                "research_plan",
                [Message("user", prompt)],
                system=prompts.PLAN_SYSTEM,
                json_schema=prompts.PLAN_SCHEMA,
            )
    except AIError:
        return fallback_plan(research.topic, research.focus_questions, preset.queries), "fallback"
    planned = parse_plan(result.text, preset.queries)
    if not planned:
        return fallback_plan(research.topic, research.focus_questions, preset.queries), "fallback"
    # The user's own topic is always searched, whatever the model proposed.
    own = fallback_plan(research.topic, [], 1)
    merged = own + [q for q in planned if q.query.lower() != own[0].query.lower()]
    return merged[: preset.queries], "ai"


# --------------------------------------------------------------------------------------------- search


async def _search(
    ctx: JobContext, research: ResearchSession, queries: list[Any]
) -> tuple[list[tuple[str, SearchHit]], list[str]]:
    provider = search_provider()
    if provider is None:
        raise JobError("search_not_configured", "Web search is not configured on this server.")
    assert ctx.workspace_id is not None
    settings = get_settings()
    preset = DEPTHS[research.depth]
    hits: list[tuple[str, SearchHit]] = []
    failures: list[str] = []
    for calls, planned in enumerate(queries, start=1):
        outcome, error_code = "ok", None
        try:
            found = await provider.search(
                planned.query, max_results=preset.results_per_query, recency_days=research.recency_days
            )
            hits.extend((planned.query, hit) for hit in found)
        except SearchError as exc:
            outcome, error_code = "error", exc.code
            failures.append(exc.code)
        cost = Decimal(str(settings.search_cost_per_call_usd)) if outcome == "ok" else Decimal(0)
        async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
            db.add(
                AiUsage(
                    workspace_id=ctx.workspace_id,
                    user_id=ctx.user_id,
                    job_id=ctx.job_id,
                    step_key="research_search",
                    task="web_search",
                    provider=provider.name,
                    model=f"{provider.name}-search",
                    search_calls=1,
                    cost_usd=cost,
                    price_table_version=price_table_version(),
                    outcome=outcome,
                    error_code=error_code,
                )
            )
            await db.execute(
                update(ResearchSession)
                .where(ResearchSession.id == research.id)
                .values(
                    search_calls=ResearchSession.search_calls + 1,
                    search_cost_usd=ResearchSession.search_cost_usd + cost,
                    search_provider=provider.name,
                )
            )
        await ctx.progress(10 + int(15 * calls / max(1, len(queries))), "searching", f"Searched {calls} queries")
        if error_code == "search_auth":
            break
    if not hits:
        if failures and all(
            code in ("search_timeout", "search_unreachable", "search_unavailable") for code in failures
        ):
            raise RetryableJobError("search_unavailable", "The search provider is unavailable. Try again shortly.")
        if "search_auth" in failures:
            raise JobError("search_auth", "The search provider rejected the configured API key.")
        if failures:
            raise JobError(failures[0], "Web search failed for every query.")
        raise JobError("no_results", "Web search returned no results for this topic. Try wording it differently.")
    return hits, failures


# ---------------------------------------------------------------------------------------------- fetch


async def _extract(result: FetchResult) -> Extracted:
    if result.kind == "pdf":
        return await extract_pdf(result.body)
    if result.kind == "html":
        html = _decode(result.body, result.charset)
        return await asyncio.to_thread(extract_html, html, result.final_url)
    if result.charset:
        return Extracted(units=[Unit(text=_decode(result.body, result.charset))])
    return await asyncio.to_thread(extract_text, result.body)


def _decode(data: bytes, charset: str | None) -> str:
    if charset:
        try:
            return data.decode(charset)
        except (LookupError, UnicodeDecodeError):
            pass
    return decode_text(data)


async def _fetch_one(
    ctx: JobContext, source_id: uuid.UUID, candidate: Candidate, gate: asyncio.Semaphore
) -> tuple[uuid.UUID, str | None]:
    """Fetch, extract and store one source. Returns (source id, clean text or None)."""
    assert ctx.workspace_id is not None
    settings = get_settings()
    async with gate:
        values: dict[str, Any] = {}
        text: str | None = None
        try:
            result = await fetcher_factory().fetch(candidate.url)
            extracted = await _extract(result)
            text = clean_text("\n\n".join(u.text for u in extracted.units))[: settings.research_max_source_chars]
            if len(text.strip()) < 200:
                values = {"fetch_status": "failed", "fetch_error": "too_little_text", "http_status": result.status}
                text = None
            else:
                storage = get_storage()
                snapshot_key = new_key(ctx.workspace_id, "research")
                text_key = new_key(ctx.workspace_id, "research")
                await storage.put(snapshot_key, result.body, result.content_type)
                await storage.put(text_key, text.encode("utf-8"), "text/plain")
                values = {
                    "fetch_status": "fetched",
                    "final_url": result.final_url,
                    "http_status": result.status,
                    "content_type": result.content_type + (f"; charset={result.charset}" if result.charset else ""),
                    "robots_allowed": result.robots_allowed,
                    "retrieved_at": _now(),
                    "snapshot_key": snapshot_key,
                    "text_key": text_key,
                    "char_count": len(text),
                    "content_hash": hashlib.sha256(result.body).digest(),
                    "title": (extracted.title or candidate.title or candidate.owner_domain)[:500],
                    "author": extracted.author[:300] if extracted.author else None,
                    "publisher": (extracted.site_name or candidate.owner_domain)[:300],
                    "published_at": extracted.published_at or candidate.published_at,
                }
        except FetchBlocked as exc:
            values = {"fetch_status": "blocked", "fetch_error": exc.code[:64]}
        except FetchError as exc:
            values = {"fetch_status": "failed", "fetch_error": exc.code[:64]}
        except ExtractionError as exc:
            values = {"fetch_status": "failed", "fetch_error": getattr(exc, "code", "extraction_failed")[:64]}
        async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
            await db.execute(update(ResearchSource).where(ResearchSource.id == source_id).values(**values))
        return source_id, text


# --------------------------------------------------------------------------------------------- claims


async def _extract_claims(
    ctx: JobContext, research: ResearchSession, source: ResearchSource, text: str, gate: asyncio.Semaphore
) -> list[dict[str, Any]] | None:
    assert ctx.workspace_id is not None
    settings = get_settings()
    prompt = prompts.EXTRACT_PROMPT.format(
        topic=prompts.fence(research.topic, "source"),
        max_claims=settings.research_max_claims_per_source,
        title=prompts.fence((source.title or "")[:300], "source"),
        url=source.final_url or source.url,
        text=prompts.fence(text, "source"),
    )
    scope = CallScope(ctx.workspace_id, ctx.user_id, job_id=ctx.job_id, step_key="research_extract")
    async with gate:
        try:
            async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
                result = await generate_metered(
                    db,
                    scope,
                    "extract_claims",
                    [Message("user", prompt)],
                    system=prompts.EXTRACT_SYSTEM,
                    json_schema=prompts.EXTRACT_SCHEMA,
                )
        except AIError as exc:
            log.warning("research_extract_failed", code=exc.code)
            return None
    return parse_claims(result.text, settings.research_max_claims_per_source)


# ---------------------------------------------------------------------------------------------- brief


async def _synthesize(
    ctx: JobContext,
    research: ResearchSession,
    views: list[brief_mod.ClaimView],
    source_numbers: dict[int, str],
) -> tuple[dict[str, Any], str, str | None, str | None]:
    """Return (content, generated_by, model, fallback_reason)."""
    assert ctx.workspace_id is not None
    if not any(v.status in brief_mod.CITABLE for v in views):
        return brief_mod.deterministic_content(views), "deterministic", None, "no_verified_claims"
    if not ai_available():
        return brief_mod.deterministic_content(views), "deterministic", None, "ai_not_configured"
    lines = []
    for v in views:
        if v.status == "unverified":
            continue
        owners = ", ".join(source_numbers[n] for n in v.verified_sources)
        lines.append(f"C{v.ordinal} | {v.status} | {v.claim_type} | {prompts.fence(v.statement, 'claims')} | {owners}")
    prompt = prompts.SYNTHESIS_PROMPT.format(
        topic=prompts.fence(research.topic, "claims"),
        questions="\n".join(f"- {q}" for q in research.focus_questions) or "- (none)",
        claims="\n".join(lines),
    )
    scope = CallScope(ctx.workspace_id, ctx.user_id, job_id=ctx.job_id, step_key="research_synthesis")
    try:
        async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
            result = await generate_metered(
                db,
                scope,
                "research_synthesis",
                [Message("user", prompt)],
                system=prompts.SYNTHESIS_SYSTEM,
                json_schema=prompts.SYNTHESIS_SCHEMA,
            )
    except AIError as exc:
        return brief_mod.deterministic_content(views), "deterministic", None, f"ai_error:{exc.code}"[:64]
    content, dropped = brief_mod.validate_synthesis(result.text, views)
    if content is None:
        return brief_mod.deterministic_content(views), "deterministic", None, "synthesis_unusable"
    content["dropped_items"] = dropped
    return content, "ai", result.model, None


# ------------------------------------------------------------------------------------------------ run


async def _run(ctx: JobContext, session_id: uuid.UUID) -> dict[str, Any]:
    assert ctx.workspace_id is not None
    workspace_id = ctx.workspace_id
    settings = get_settings()
    today = date.today()

    async with workspace_session(workspace_id, ctx.sessionmaker) as db:
        research = await db.get(ResearchSession, session_id)
        if research is None:
            return {"skipped": "session_missing"}
        if research.status in ("completed", "cancelled"):
            return {"skipped": research.status}
        db.expunge(research)
    await _reset(ctx, session_id)
    await _update(
        ctx,
        session_id,
        started_at=_now(),
        error_code=None,
        error_message=None,
        search_calls=0,
        search_cost_usd=Decimal(0),
    )
    stats: dict[str, Any] = {}

    # 1. plan
    await _stage(ctx, session_id, "planning", 3, "Planning search queries")
    queries, plan_source = await _plan(ctx, research)
    stats.update(queries_planned=len(queries), plan_source=plan_source)
    await _update(
        ctx, session_id, query_plan={"source": plan_source, "queries": [q.__dict__ for q in queries]}, stats=stats
    )

    # 2. search and select
    await _stage(ctx, session_id, "searching", 8, "Searching the web")
    hits, failures = await _search(ctx, research, queries)
    candidates = select_sources(hits, DEPTHS[research.depth].max_sources, today)
    stats.update(search_results=len(hits), search_failures=len(failures), sources_selected=len(candidates))
    if not candidates:
        raise JobError("no_usable_results", "None of the search results could be used as sources.")
    source_ids: dict[uuid.UUID, Candidate] = {}
    async with workspace_session(workspace_id, ctx.sessionmaker) as db:
        for c in candidates:
            row = ResearchSource(
                workspace_id=workspace_id,
                session_id=session_id,
                url=c.url,
                normalized_url=c.normalized_url,
                title=c.title,
                published_at=c.published_at,
                owner_domain=c.owner_domain,
                authority_tier=c.tier,
                tier_reason=c.tier_reason,
                search_query=c.query,
                search_rank=c.rank,
                snippet=c.snippet,
                fetch_status="pending",
            )
            db.add(row)
            await db.flush()
            source_ids[row.id] = c

    # 3. fetch
    await _stage(ctx, session_id, "fetching", 28, f"Reading {len(candidates)} sources")
    gate = asyncio.Semaphore(max(1, settings.research_fetch_concurrency))
    fetched = await asyncio.gather(*(_fetch_one(ctx, sid, c, gate) for sid, c in source_ids.items()))
    texts = {sid: text for sid, text in fetched if text}
    stats.update(sources_fetched=len(texts), sources_failed=len(candidates) - len(texts))
    await _update(ctx, session_id, stats=stats)
    if not texts:
        raise JobError("no_sources_fetched", "None of the selected sources could be read. Try a different topic.")

    # 4. extract and verify
    if not ai_available():
        raise JobError("ai_not_configured", "AI analysis is not configured on this server.")
    await _stage(ctx, session_id, "analyzing", 50, "Extracting and verifying claims")
    async with workspace_session(workspace_id, ctx.sessionmaker) as db:
        sources = list((await db.scalars(select(ResearchSource).where(ResearchSource.id.in_(list(texts))))).all())
        for s in sources:
            db.expunge(s)
    sources.sort(key=lambda s: (s.authority_tier, s.search_rank or 99, str(s.id)))
    extractions = await asyncio.gather(*(_extract_claims(ctx, research, s, texts[s.id], gate) for s in sources))
    evidence: list[Evidence] = []
    source_for_key: dict[int, ResearchSource] = {}
    extraction_failed = 0
    for key, (source, claims) in enumerate(zip(sources, extractions, strict=True)):
        source_for_key[key] = source
        if claims is None:
            extraction_failed += 1
            continue
        for item in claims:
            span = verify_quote(texts[source.id], item["quote"])
            evidence.append(
                Evidence(
                    source_key=key,
                    owner_domain=source.owner_domain,
                    tier=source.authority_tier,
                    published_at=source.published_at,
                    claim=item["claim"],
                    claim_type=item["type"],
                    quote=item["quote"],
                    value=item["value"],
                    unit=item["unit"],
                    as_of=item["as_of"],
                    entities=item["entities"],
                    verified=span is not None,
                    span=span,
                )
            )
    if extraction_failed == len(sources):
        raise RetryableJobError("analysis_unavailable", "Claim extraction failed for every source. Try again shortly.")
    await ctx.progress(75, "analyzing", "Checking corroboration")
    results = build_claims(evidence, today, settings.research_conflict_tolerance)
    stats.update(
        extraction_failed=extraction_failed,
        quotes_checked=len(evidence),
        quotes_verified=sum(1 for e in evidence if e.verified),
        claims=len(results),
        claims_by_status={s: sum(1 for r in results if r.status == s) for s in brief_mod.STATUS_LABELS},
    )

    # Source numbers for the brief: fetched sources, in display order.
    number_of: dict[uuid.UUID, int] = {s.id: i for i, s in enumerate(sources, start=1)}
    views: list[brief_mod.ClaimView] = []
    async with workspace_session(workspace_id, ctx.sessionmaker) as db:
        for ordinal, r in enumerate(results, start=1):
            claim = ResearchClaim(
                workspace_id=workspace_id,
                session_id=session_id,
                ordinal=ordinal,
                statement=r.statement,
                claim_type=r.claim_type,
                status=r.status,
                status_reason=r.reason,
                value=r.value,
                unit=r.unit,
                as_of=r.as_of,
                entities=r.entities,
                flags=r.flags,
                source_count=len({e.source_key for e in r.evidence}),
                verified_source_count=len({e.source_key for e in r.evidence if e.verified}),
            )
            db.add(claim)
            await db.flush()
            for e in r.evidence:
                db.add(
                    ResearchClaimSource(
                        workspace_id=workspace_id,
                        claim_id=claim.id,
                        source_id=source_for_key[e.source_key].id,
                        stated_claim=e.claim,
                        verbatim_quote=e.quote,
                        quote_verified=e.verified,
                        char_start=e.span[0] if e.span else None,
                        char_end=e.span[1] if e.span else None,
                        value=e.value,
                        unit=e.unit,
                    )
                )
            verified_numbers = sorted({number_of[source_for_key[e.source_key].id] for e in r.evidence if e.verified})
            all_numbers = sorted({number_of[source_for_key[e.source_key].id] for e in r.evidence})
            views.append(
                brief_mod.ClaimView(
                    ordinal=ordinal,
                    statement=r.statement,
                    claim_type=r.claim_type,
                    status=r.status,
                    reason=r.reason,
                    value=r.value,
                    unit=r.unit,
                    as_of=r.as_of,
                    flags=tuple(r.flags),
                    verified_sources=tuple(verified_numbers),
                    all_sources=tuple(all_numbers),
                )
            )

    # 5. brief
    await _stage(ctx, session_id, "synthesizing", 85, "Writing the brief")
    owner_by_number = {number_of[s.id]: s.owner_domain for s in sources}
    content, generated_by, model, fallback_reason = await _synthesize(ctx, research, views, owner_by_number)
    source_views = [
        brief_mod.SourceView(
            number=number_of[s.id],
            title=s.title or s.owner_domain,
            url=s.final_url or s.url,
            owner_domain=s.owner_domain,
            tier=s.authority_tier,
            published_at=s.published_at,
        )
        for s in sources
    ]
    content["source_numbers"] = {str(sid): n for sid, n in number_of.items()}
    markdown = brief_mod.render_markdown(research.topic, content, views, source_views, generated_by=generated_by)
    stats.update(brief=generated_by)
    async with workspace_session(workspace_id, ctx.sessionmaker) as db:
        db.add(
            ResearchBrief(
                workspace_id=workspace_id,
                session_id=session_id,
                generated_by=generated_by,
                model=model,
                fallback_reason=fallback_reason,
                content=content,
                markdown=markdown,
            )
        )
        await db.execute(
            update(ResearchSession)
            .where(ResearchSession.id == session_id)
            .values(status="completed", stage_message="Research complete", stats=stats, completed_at=_now())
        )
    await ctx.progress(100, "completed", "Research complete")
    return {"session_id": str(session_id), "claims": len(results), "sources": len(texts), "brief": generated_by}


async def _finish_failed(ctx: JobContext, session_id: uuid.UUID, status: str, code: str, message: str) -> None:
    assert ctx.workspace_id is not None
    async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
        await db.execute(
            update(ResearchSession)
            .where(ResearchSession.id == session_id)
            .values(status=status, error_code=code, error_message=message, stage_message=message, completed_at=_now())
        )


async def _resume_generation(ctx: JobContext, session_id: uuid.UUID) -> None:
    """Queue drafts that were waiting for this research (docs/INTELLIGENCE.md §8.1 step 8)."""
    from app.domain.generation.service import resume_waiting_runs

    assert ctx.workspace_id is not None
    try:
        async with workspace_session(ctx.workspace_id, ctx.sessionmaker) as db:
            jobs = await resume_waiting_runs(db, session_id)
        if jobs:
            await dispatch(jobs)
    except Exception as exc:  # noqa: BLE001 - the run page resumes waiting runs again when it is opened
        log.warning("generation_resume_failed", session_id=str(session_id), error_type=type(exc).__name__)


@job_handler(RUN_RESEARCH, queue="research", timeout_seconds=1200)
async def run_research(ctx: JobContext) -> dict[str, Any]:
    session_id = uuid.UUID(ctx.payload["session_id"])
    try:
        result = await _run(ctx, session_id)
        await _resume_generation(ctx, session_id)
        return result
    except RetryableJobError as exc:
        # The runner retries up to max_attempts; record the failure so a final attempt leaves an honest state.
        await _finish_failed(ctx, session_id, "failed", exc.code, exc.message)
        if ctx.attempt >= 2:  # research jobs are created with max_attempts=2
            await _resume_generation(ctx, session_id)
        raise
    except JobError as exc:
        await _finish_failed(ctx, session_id, "failed", exc.code, exc.message)
        await _resume_generation(ctx, session_id)
        raise
    except JobCancelled:
        await _finish_failed(ctx, session_id, "cancelled", "cancelled", "Research was cancelled.")
        await _resume_generation(ctx, session_id)
        raise
    except Exception:
        await _finish_failed(ctx, session_id, "failed", "internal_error", "Something went wrong during research.")
        await _resume_generation(ctx, session_id)
        raise


async def load_text(source: ResearchSource) -> str | None:
    if not source.text_key:
        return None
    return (await get_storage().get(source.text_key)).decode("utf-8", errors="replace")


__all__ = ["fetcher_factory", "load_text", "run_research"]
