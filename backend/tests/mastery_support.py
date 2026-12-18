"""Shared helpers for Professional Writing Mastery tests."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.db import system_session
from app.intelligence.professional_mastery import service
from app.intelligence.professional_mastery.seeding import SeedReport, import_seed
from app.models.mastery import KnowledgeItem
from app.scripts.grant_role import run as grant_role

API = "/api/v1/mastery"


async def make_admin(make_account, email: str = "owner@example.com"):  # type: ignore[no-untyped-def]
    account = await make_account(email)
    assert await grant_role(email, "admin", revoke=False) == 0
    return account


async def seed() -> SeedReport:
    async with system_session() as db:
        return await import_seed(db)


async def approve_all(actor: uuid.UUID) -> int:
    count = 0
    async with system_session() as db:
        for item in await db.scalars(select(KnowledgeItem).where(KnowledgeItem.status == "in_review")):
            await service.approve(db, item, actor)
            count += 1
    return count


async def item_id(slug: str) -> uuid.UUID:
    async with system_session() as db:
        found = await db.scalar(select(KnowledgeItem.id).where(KnowledgeItem.slug == slug))
    assert found is not None, slug
    return found
