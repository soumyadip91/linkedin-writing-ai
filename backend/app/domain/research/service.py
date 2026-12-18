"""Research session operations used by the API, plus the deterministic planning and source-selection steps."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import Conflict, TooManyRequests, ValidationFailed
from app.domain.fetcher.policy import FetchBlocked, normalize_url, parse_url
from app.domain.jobs.service import create_job
from app.domain.research.analysis import parse_json
from app.domain.research.search import SearchHit
from app.domain.research.sources import assess, owner_domain
from app.models.research import ACTIVE_SESSION_STATUSES, ResearchSession, ResearchSource

JobRef = tuple[uuid.UUID, str]
RUN_RESEARCH = "research.run"
MAX_PER_OWNER = 2
MAX_FOCUS_QUESTIONS = 5


@dataclass(frozen=True)
class DepthPreset:
    queries: int
    results_per_query: int
    max_sources: int
    label: str


DEPTHS: dict[str, DepthPreset] = {
    "quick": DepthPreset(queries=3, results_per_query=5, max_sources=6, label="Quick (about 6 sources)"),
    "standard": DepthPreset(queries=6, results_per_query=6, max_sources=12, label="Standard (about 12 sources)"),
    "deep": DepthPreset(queries=12, results_per_query=8, max_sources=25, label="Deep (about 25 sources)"),
}
TIER_WEIGHT = {1: 3.0, 2: 2.2, 3: 1.2, 4: 0.3}


# --------------------------------------------------------------------------------------------- plan


@dataclass(frozen=True)
class PlannedQuery:
    query: str
    angle: str


def fallback_plan(topic: str, questions: Sequence[str], count: int) -> list[PlannedQuery]:
    """Queries built from the user's own words when AI planning is unavailable."""
    base = " ".join(topic.split())[:200]
    candidates = [PlannedQuery(base, "background")]
    candidates += [PlannedQuery(" ".join(q.split())[:200], "question") for q in questions]
    candidates += [
        PlannedQuery(f"{base} statistics data", "statistics"),
        PlannedQuery(f"{base} research study", "primary"),
        PlannedQuery(f"{base} criticism risks", "counterpoint"),
        PlannedQuery(f"{base} latest developments", "recent"),
        PlannedQuery(f"{base} expert analysis", "analysis"),
    ]
    return _dedupe(candidates)[:count]


def parse_plan(raw: str, count: int) -> list[PlannedQuery]:
    data = parse_json(raw)
    items = data.get("queries") if isinstance(data, dict) else None
    planned: list[PlannedQuery] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("query"), str):
            continue
        query = " ".join(item["query"].split())
        if not 3 <= len(query) <= 200:
            continue
        angle = item.get("angle") if isinstance(item.get("angle"), str) else "background"
        planned.append(PlannedQuery(query, str(angle)[:32]))
    return _dedupe(planned)[:count]


def _dedupe(queries: Sequence[PlannedQuery]) -> list[PlannedQuery]:
    seen: set[str] = set()
    out: list[PlannedQuery] = []
    for q in queries:
        key = q.query.lower()
        if key and key not in seen:
            seen.add(key)
            out.append(q)
    return out


# ---------------------------------------------------------------------------------------- selection


@dataclass(frozen=True)
class Candidate:
    url: str
    normalized_url: str
    owner_domain: str
    tier: int
    tier_reason: str
    title: str | None
    snippet: str | None
    published_at: date | None
    query: str
    rank: int
    score: float


def candidate_score(tier: int, rank: int, published_at: date | None, today: date) -> float:
    score = TIER_WEIGHT[tier] + 1.0 / rank
    if published_at is not None:
        age_days = max(0, (today - published_at).days)
        score += 0.5 if age_days <= 365 else 0.2 if age_days <= 3 * 365 else 0.0
    return round(score, 4)


def select_sources(hits: Sequence[tuple[str, SearchHit]], max_sources: int, today: date) -> list[Candidate]:
    """Deduplicate by normalised URL, cap sources per owner, and keep the best-scoring candidates."""
    best: dict[str, Candidate] = {}
    for query, hit in hits:
        try:
            parsed = parse_url(hit.url)
            normalized = normalize_url(hit.url)
        except FetchBlocked:
            continue
        assessment = assess(parsed.url)
        candidate = Candidate(
            url=parsed.url,
            normalized_url=normalized,
            owner_domain=owner_domain(parsed.url),
            tier=assessment.tier,
            tier_reason=assessment.reason,
            title=hit.title,
            snippet=hit.snippet,
            published_at=hit.published_at,
            query=query,
            rank=hit.rank,
            score=candidate_score(assessment.tier, hit.rank, hit.published_at, today),
        )
        current = best.get(normalized)
        if current is None or candidate.score > current.score:
            best[normalized] = candidate
    chosen: list[Candidate] = []
    per_owner: dict[str, int] = {}
    for candidate in sorted(best.values(), key=lambda c: (-c.score, c.normalized_url)):
        if per_owner.get(candidate.owner_domain, 0) >= MAX_PER_OWNER:
            continue
        per_owner[candidate.owner_domain] = per_owner.get(candidate.owner_domain, 0) + 1
        chosen.append(candidate)
        if len(chosen) >= max_sources:
            break
    return chosen


# ----------------------------------------------------------------------------------------- sessions


def clean_request(topic: str, questions: Sequence[str]) -> tuple[str, list[str]]:
    topic = " ".join(topic.split())
    if len(topic) < 3:
        raise ValidationFailed("Describe the research topic in a few words.", code="topic_too_short")
    if len(topic) > 500:
        raise ValidationFailed("Keep the topic under 500 characters.", code="topic_too_long")
    cleaned: list[str] = []
    for question in questions:
        q = " ".join(question.split())
        if q and q not in cleaned:
            if len(q) > 300:
                raise ValidationFailed("Keep each question under 300 characters.", code="question_too_long")
            cleaned.append(q)
    if len(cleaned) > MAX_FOCUS_QUESTIONS:
        raise ValidationFailed(f"Add at most {MAX_FOCUS_QUESTIONS} questions.", code="too_many_questions")
    return topic, cleaned


async def check_quotas(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    s = get_settings()
    active = await session.scalar(
        select(func.count())
        .select_from(ResearchSession)
        .where(ResearchSession.workspace_id == workspace_id, ResearchSession.status.in_(ACTIVE_SESSION_STATUSES))
    )
    if (active or 0) >= s.research_max_active_runs:
        raise Conflict(
            f"You already have {active} research runs in progress. Wait for one to finish or cancel it.",
            code="research_active_limit",
        )
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    used = await session.scalar(
        select(func.count())
        .select_from(ResearchSession)
        .where(ResearchSession.workspace_id == workspace_id, ResearchSession.created_at >= month_start)
    )
    if (used or 0) >= s.research_max_runs_per_month:
        now = datetime.now(UTC)
        next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
        raise TooManyRequests(
            int((next_month - now).total_seconds()),
            f"Your workspace has used its {s.research_max_runs_per_month} research runs for this month.",
        )


async def start_session(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    topic: str,
    questions: Sequence[str],
    depth: str,
    recency_days: int | None,
    rerun_of: uuid.UUID | None = None,
) -> tuple[ResearchSession, JobRef]:
    if depth not in DEPTHS:
        raise ValidationFailed("Choose quick, standard or deep research.", code="invalid_depth")
    if recency_days is not None and not 1 <= recency_days <= 3650:
        raise ValidationFailed("The date window must be between 1 day and 10 years.", code="invalid_recency")
    topic, cleaned = clean_request(topic, questions)
    await check_quotas(session, workspace_id)
    research = ResearchSession(
        workspace_id=workspace_id,
        created_by=user_id,
        topic=topic,
        focus_questions=cleaned,
        depth=depth,
        recency_days=recency_days,
        status="queued",
        stage_message="Waiting to start",
        rerun_of_id=rerun_of,
    )
    session.add(research)
    await session.flush()
    job = await create_job(
        session,
        job_type=RUN_RESEARCH,
        queue="research",
        workspace_id=workspace_id,
        created_by=user_id,
        payload={"session_id": str(research.id)},
        max_attempts=2,
    )
    research.background_job_id = job.id
    await session.flush()
    return research, (job.id, "research")


async def storage_keys(session: AsyncSession, session_id: uuid.UUID) -> list[str]:
    rows = await session.execute(
        select(ResearchSource.snapshot_key, ResearchSource.text_key).where(ResearchSource.session_id == session_id)
    )
    return [key for pair in rows.all() for key in pair if key]
