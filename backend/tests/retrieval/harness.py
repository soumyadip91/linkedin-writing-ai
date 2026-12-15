"""Retrieval evaluation harness: load the golden corpus into a workspace, run every query, compute metrics.

Metrics per mode: hit@1 and recall@5 at the document level, section@5 (the expected section's passage is in
the top 5) and MRR. Section matching uses each passage's heading path.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.ai.metering import CallScope
from app.core.db import workspace_session
from app.domain.resources.search import Mode, search

GOLDEN = Path(__file__).with_name("golden_set.json")


def load_golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text())


@dataclass
class Metrics:
    mode: str
    queries: int
    hit_at_1: float
    recall_at_5: float
    section_at_5: float
    mrr: float

    def row(self) -> str:
        return (
            f"{self.mode:<8} n={self.queries:<3} hit@1={self.hit_at_1:.2f} recall@5={self.recall_at_5:.2f} "
            f"section@5={self.section_at_5:.2f} MRR={self.mrr:.2f}"
        )


async def evaluate(workspace_id: uuid.UUID, user_id: uuid.UUID, mode: Mode) -> Metrics:
    golden = load_golden()
    scope = CallScope(workspace_id=workspace_id, user_id=user_id, step_key="retrieval_eval")
    hits1 = recall5 = section5 = 0
    rr = 0.0
    for q in golden["queries"]:
        async with workspace_session(workspace_id) as session:
            result = await search(session, scope, q["query"], mode=mode, limit=5)
        titles = [h.resource_title for h in result.hits]
        if titles[:1] == [q["document"]]:
            hits1 += 1
        if q["document"] in titles:
            recall5 += 1
            rr += 1.0 / (titles.index(q["document"]) + 1)
        if any(h.resource_title == q["document"] and q["section"] in (h.heading_path or "") for h in result.hits):
            section5 += 1
    n = len(golden["queries"])
    return Metrics(mode, n, hits1 / n, recall5 / n, section5 / n, rr / n)
