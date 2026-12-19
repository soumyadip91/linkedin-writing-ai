"""Give one seeded account a 100k-segment library, for the search target NFR-2 (docs/PERFORMANCE.md).

Segments are synthetic text drawn from the project's own original seed corpus (word frequencies kept, so common
words are common), stored exactly as ingestion stores them (generated tsvector, workspace id, ordinals), each
with a 1024-dimension embedding. Embeddings are random unit-scale vectors: they cost the database the same as
real ones, but rankings are meaningless, so this measures speed only.

    uv run python -m tests.perf.bulk_segments --email perf-000@example.com --segments 100000

Runs only against a database whose name ends in `_e2e` or `_perf`.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import yaml
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import get_engine, system_session

SEED = Path(__file__).resolve().parents[2] / "app/intelligence/professional_mastery/seed"
WORD = re.compile(r"[a-z][a-z'-]{1,}")
MODEL = "voyage-4"  # the model id search filters on; the same id FakeEmbeddings reports


def vocabulary() -> list[str]:
    words: list[str] = []
    for path in sorted(SEED.rglob("*.yaml")):
        words += WORD.findall(yaml.safe_load(path.read_text()).__repr__().lower())
    return words  # duplicates kept on purpose: sampling from this list keeps natural frequencies


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", default="perf-000@example.com")
    parser.add_argument("--segments", type=int, default=100_000)
    parser.add_argument("--batch", type=int, default=10_000)
    args = parser.parse_args()
    database = urlparse(get_settings().database_url.replace("+asyncpg", "")).path.lstrip("/")
    if not database.endswith(("_e2e", "_perf")):
        raise SystemExit("Refusing: run only against a *_e2e or *_perf database.")

    words = vocabulary()
    print(f"vocabulary: {len(words)} tokens, {len(set(words))} distinct")
    started = time.monotonic()
    async with system_session() as s:
        row = (
            await s.execute(
                text(
                    """SELECT r.id, r.workspace_id FROM resources r
                       JOIN workspace_members m ON m.workspace_id = r.workspace_id JOIN users u ON u.id = m.user_id
                       WHERE u.email = :email AND r.deleted_at IS NULL ORDER BY r.created_at LIMIT 1"""
                ),
                {"email": args.email},
            )
        ).one()
        resource_id, workspace_id = row
        existing = await s.scalar(
            text("SELECT count(*) FROM resource_segments WHERE resource_id = :r AND ordinal >= 100000"),
            {"r": resource_id},
        )
    todo = args.segments - int(existing or 0)
    print(f"resource {resource_id}: {existing} bulk segments present, adding {max(todo, 0)}")
    if todo > 0:
        async with system_session() as s:
            await s.execute(text("DROP INDEX IF EXISTS ix_resource_embeddings__embedding_hnsw"))
        offset = 100_000 + int(existing or 0)
        for start in range(0, todo, args.batch):
            n = min(args.batch, todo - start)
            async with system_session() as s:
                await s.execute(
                    text(
                        """
                        INSERT INTO resource_segments
                          (id, resource_id, workspace_id, ordinal, text, heading_path,
                           char_start, char_end, token_count)
                        SELECT gen_random_uuid(), :r, :w, :o + g, t.body, 'Section ' || (g % 50),
                               g * 900, g * 900 + length(t.body), 160
                        FROM generate_series(0, :n - 1) AS g
                        CROSS JOIN LATERAL (
                          SELECT string_agg(w[1 + floor(random() * array_length(w, 1))::int], ' ') AS body
                          -- "+ 0 * g" refers to g, so the words are drawn again for every row
                          FROM (SELECT CAST(:words AS text[]) AS w) v, generate_series(1, 120 + 0 * g) AS k
                        ) t
                        """
                    ),
                    {"r": resource_id, "w": workspace_id, "o": offset + start, "n": n, "words": words},
                )
                await s.execute(
                    text(
                        """
                        INSERT INTO resource_embeddings
                          (segment_id, embedding_model, resource_id, workspace_id, embedding)
                        SELECT s.id, :m, s.resource_id, s.workspace_id,
                               -- correlated with s, so each row gets its own vector
                               (SELECT array_agg(random() - 0.5) FROM generate_series(1, 1024) x
                                WHERE s.id IS NOT NULL)::vector
                        FROM resource_segments s
                        WHERE s.resource_id = :r AND s.ordinal >= :lo AND s.ordinal < :hi
                        ON CONFLICT DO NOTHING
                        """
                    ),
                    {"m": MODEL, "r": resource_id, "lo": offset + start, "hi": offset + start + n},
                )
            print(f"  +{start + n}/{todo} segments ({time.monotonic() - started:.0f}s)", flush=True)
        async with system_session() as s:
            await s.execute(
                text("UPDATE resources SET embedding_model = :m WHERE id = :r"), {"m": MODEL, "r": resource_id}
            )
    # Rebuild the vector index exactly as the migration defines it, then refresh planner statistics.
    async with get_engine().connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text("SET maintenance_work_mem = '1GB'"))
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_resource_embeddings__embedding_hnsw ON resource_embeddings "
                "USING hnsw (embedding vector_cosine_ops)"
            )
        )
        for table in ("resource_segments", "resource_embeddings", "resources"):
            await conn.execute(text(f"ANALYZE {table}"))
    print(f"done in {time.monotonic() - started:.0f}s; workspace {workspace_id}")


if __name__ == "__main__":
    asyncio.run(main())
