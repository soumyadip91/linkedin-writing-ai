"""Usage against the workspace's limits for the current calendar month (UTC)."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.generation.service import month_start
from app.domain.generation.service import usage as generation_usage
from app.models import AiUsage, Resource, ResourceFile
from app.models.research import ACTIVE_SESSION_STATUSES, ResearchSession


@dataclass(frozen=True)
class Meter:
    used: int
    limit: int


@dataclass(frozen=True)
class UsageSummary:
    period_start: datetime
    period_end: datetime
    generations: Meter
    active_generations: Meter
    research_runs: Meter
    active_research_runs: Meter
    resources: Meter
    storage_bytes: Meter
    ai_calls: int
    ai_input_tokens: int
    ai_output_tokens: int
    ai_cost_usd: Decimal
    search_cost_usd: Decimal

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _next_month(start: datetime) -> datetime:
    return (start.replace(day=28) + timedelta(days=4)).replace(day=1)


async def usage_summary(session: AsyncSession, workspace_id: uuid.UUID) -> UsageSummary:
    s = get_settings()
    start = month_start()
    gen_used, gen_active = await generation_usage(session, workspace_id)

    research = (
        await session.execute(
            select(
                func.count().filter(ResearchSession.created_at >= start),
                func.count().filter(ResearchSession.status.in_(ACTIVE_SESSION_STATUSES)),
                func.coalesce(func.sum(ResearchSession.search_cost_usd).filter(ResearchSession.created_at >= start), 0),
            ).where(ResearchSession.workspace_id == workspace_id)
        )
    ).one()
    resources = await session.scalar(
        select(func.count())
        .select_from(Resource)
        .where(Resource.workspace_id == workspace_id, Resource.deleted_at.is_(None))
    )
    storage = await session.scalar(
        select(func.coalesce(func.sum(ResourceFile.size_bytes), 0)).where(ResourceFile.workspace_id == workspace_id)
    )
    ai = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(AiUsage.input_tokens), 0),
                func.coalesce(func.sum(AiUsage.output_tokens), 0),
                func.coalesce(func.sum(AiUsage.cost_usd), 0),
            ).where(AiUsage.workspace_id == workspace_id, AiUsage.created_at >= start)
        )
    ).one()
    return UsageSummary(
        period_start=start,
        period_end=_next_month(start),
        generations=Meter(gen_used, s.generation_max_runs_per_month),
        active_generations=Meter(gen_active, s.generation_max_active_runs),
        research_runs=Meter(int(research[0] or 0), s.research_max_runs_per_month),
        active_research_runs=Meter(int(research[1] or 0), s.research_max_active_runs),
        resources=Meter(int(resources or 0), s.workspace_max_resources),
        storage_bytes=Meter(int(storage or 0), s.workspace_max_storage_bytes),
        ai_calls=int(ai[0] or 0),
        ai_input_tokens=int(ai[1] or 0),
        ai_output_tokens=int(ai[2] or 0),
        ai_cost_usd=Decimal(ai[3] or 0),
        search_cost_usd=Decimal(research[2] or 0),
    )
