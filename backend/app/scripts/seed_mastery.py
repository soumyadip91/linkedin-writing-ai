"""Import the Professional Writing Mastery seed corpus. Safe to run more than once.

Usage: uv run python -m app.scripts.seed_mastery

Imported knowledge arrives in review. An administrator must review and approve it in the Skill Manager and then
publish; nothing is used for writing until a publication passes the retrieval regression suite.
"""

from __future__ import annotations

import asyncio
import json

from app.core.db import system_session
from app.domain.audit.service import record
from app.intelligence.professional_mastery.seeding import import_seed


async def run() -> None:
    async with system_session() as db:
        report = await import_seed(db)
        await record(db, "mastery.seed_imported", actor_user_id=None, workspace_id=None, metadata=report.as_dict())
    print(json.dumps(report.as_dict(), indent=2))


if __name__ == "__main__":
    asyncio.run(run())
