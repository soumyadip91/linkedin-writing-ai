"""Retrieval quality baseline on the golden set (docs/phase-reports/phase-2.md records the numbers).

The keyword baseline runs in every test run. Semantic and hybrid baselines need the real embedding model, so they
run only with `-m live` and VOYAGE_API_KEY set; a hashing test double would produce meaningless numbers.
"""

from __future__ import annotations

import os

import pytest

from tests.resource_support import run_jobs
from tests.retrieval.harness import evaluate, load_golden

# Measured baseline (keyword mode) when this suite was written; a drop below it fails the build.
KEYWORD_MIN = {"hit_at_1": 0.90, "recall_at_5": 0.95}  # measured: 1.00 and 1.00


async def _load_corpus(account) -> None:  # type: ignore[no-untyped-def]
    for doc in load_golden()["documents"]:
        r = await account.client.post(
            "/api/v1/resources/notes",
            json={"title": doc["title"], "body": doc["body"], "usage_classifications": ["research_reference"]},
            headers=account.headers,
        )
        assert r.status_code == 201, r.text
    await run_jobs(limit=20)


async def test_keyword_baseline(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("golden-kw@example.com")
    await _load_corpus(alice)
    metrics = await evaluate(alice.workspace_id, alice.user_id, "keyword")
    print("\n" + metrics.row())
    assert metrics.hit_at_1 >= KEYWORD_MIN["hit_at_1"]
    assert metrics.recall_at_5 >= KEYWORD_MIN["recall_at_5"]


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("VOYAGE_API_KEY_LIVE"), reason="set VOYAGE_API_KEY_LIVE to run")
async def test_semantic_and_hybrid_baseline(make_account) -> None:  # type: ignore[no-untyped-def]
    from app.ai import registry
    from app.ai.providers.voyage_provider import VoyageProvider
    from app.core.config import get_settings

    s = get_settings()
    registry.register_embedding_provider(
        VoyageProvider(
            os.environ["VOYAGE_API_KEY_LIVE"],
            model_id=s.embedding_model,
            dimensions=s.embedding_dimensions,
            rerank_model=s.rerank_model,
        )
    )
    try:
        alice = await make_account("golden-live@example.com")
        await _load_corpus(alice)
        for mode in ("keyword", "semantic", "hybrid"):
            print("\n" + (await evaluate(alice.workspace_id, alice.user_id, mode)).row())  # type: ignore[arg-type]
    finally:
        registry.register_embedding_provider(None)
