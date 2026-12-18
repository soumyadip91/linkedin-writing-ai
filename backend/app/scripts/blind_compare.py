"""Blind quality comparison: the full pipeline against a plain single-prompt baseline.

For each request in a JSON file this writes two drafts of the same piece:

- **pipeline**: a real generation run (intent, mode, knowledge, Writing DNA, resources, research, plan, draft),
  run in this process exactly as the worker would run it;
- **baseline**: one call to the same drafting model with only the request, no context.

Citation markers are removed from both so they cannot reveal which is which. The pairs are written in random order
to `sheet.md` for reviewers, and the order is written to `key.json`, which reviewers must not see. Reviewers pick
the better draft of each pair (or "same"); score the result with the key afterwards.

This spends real AI credit (about two drafts per request) and refuses to run without ANTHROPIC_API_KEY. It runs in
the workspace of an existing account, so that account's Writing DNA and resources are used; its runs count toward
that workspace's monthly drafting limit and appear in its history.

Usage (from a trusted shell with database access):
    uv run python -m app.scripts.blind_compare --email owner@example.com --requests requests.json --out ./blind

requests.json is a list of objects with `topic` and optionally `content_type`, `audience`, `objective`, `notes`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.ai.metering import CallScope, generate_metered
from app.ai.types import Message
from app.api.v1.content import GenerateIn
from app.core.db import get_sessionmaker, system_session, workspace_session
from app.domain.generation import service
from app.domain.generation.citations import strip_markers
from app.domain.generation.prompts import length_hint
from app.domain.resources.classify import ai_available
from app.models import DraftVersion, GeneratedDraft, GenerationRun, User, WorkspaceMember, WritingMode
from app.workers.runner import execute_job

BASELINE_SYSTEM = "You are a skilled professional writer. Write the requested piece. Return only the text."


async def _account(email: str) -> tuple[uuid.UUID, uuid.UUID]:
    async with system_session() as db:
        user = await db.scalar(select(User).where(User.email == email))
        if user is None:
            raise SystemExit("No account uses that email address.")
        ws = await db.scalar(select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id))
        if ws is None:
            raise SystemExit("That account has no workspace.")
        return ws, user.id


async def _pipeline(ws: uuid.UUID, uid: uuid.UUID, request: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The run's final draft text, and the output format of the mode it used (so the baseline gets the same length)."""
    body = GenerateIn(**request).model_dump()
    async with workspace_session(ws, get_sessionmaker()) as db:
        run, jobs, _ = await service.start_run(db, ws, uid, body)
        run_id = run.id
    for job_id, _queue in jobs:
        await execute_job(job_id, get_sessionmaker())
    async with workspace_session(ws, get_sessionmaker()) as db:
        done = await db.get(GenerationRun, run_id)
        if done is None or done.draft_id is None:
            raise RuntimeError(f"run {run_id} produced no draft ({done.status if done else 'missing'})")
        draft = await db.get(GeneratedDraft, done.draft_id)
        version = await db.get(DraftVersion, draft.current_version_id) if draft and draft.current_version_id else None
        if version is None:
            raise RuntimeError(f"run {run_id} has no draft version")
        mode = await db.get(WritingMode, done.mode_id) if done.mode_id else None
        return version.plain_text, (mode.output_format if mode else {})


async def _baseline(ws: uuid.UUID, uid: uuid.UUID, request: dict[str, Any], output_format: dict[str, Any]) -> str:
    content_type = request.get("content_type", "linkedin_post")
    lines = [
        f"Write a {content_type.replace('_', ' ')} about: {request['topic']}",
        length_hint(output_format, content_type),
    ]
    for key in ("audience", "objective", "notes"):
        if request.get(key):
            lines.append(f"{key.capitalize()}: {request[key]}")
    async with workspace_session(ws, get_sessionmaker()) as db:
        result = await generate_metered(
            db,
            CallScope(ws, uid, step_key="blind_baseline"),
            "draft",
            [Message(role="user", content="\n".join(lines))],
            system=BASELINE_SYSTEM,
        )
    return result.text


async def run(email: str, requests_path: Path, out: Path, seed: int | None) -> int:
    if not ai_available():
        print("ANTHROPIC_API_KEY is not configured; the comparison needs live generation.", file=sys.stderr)
        return 1
    requests = json.loads(await asyncio.to_thread(requests_path.read_text))
    if not isinstance(requests, list) or not all(isinstance(r, dict) and r.get("topic") for r in requests):
        print("The requests file must be a JSON list of objects with a topic.", file=sys.stderr)
        return 1
    ws, uid = await _account(email)
    rng = random.Random(seed)  # noqa: S311 - shuffles review order; not a security use
    await asyncio.to_thread(out.mkdir, parents=True, exist_ok=True)
    sheet = ["# Blind comparison", "", "For each pair, record which draft is better: A, B or same.", ""]
    key: list[dict[str, Any]] = []
    for n, request in enumerate(requests, start=1):
        raw, output_format = await _pipeline(ws, uid, request)
        pipeline_text = strip_markers(raw).strip()
        baseline_text = strip_markers(await _baseline(ws, uid, request, output_format)).strip()
        pipeline_first = rng.random() < 0.5
        a, b = (pipeline_text, baseline_text) if pipeline_first else (baseline_text, pipeline_text)
        sheet += [f"## Pair {n}: {request['topic']}", "", "### Draft A", "", a, "", "### Draft B", "", b, ""]
        key.append({"pair": n, "A": "pipeline" if pipeline_first else "baseline"})
        print(f"pair {n} written")
    await asyncio.to_thread((out / "sheet.md").write_text, "\n".join(sheet))
    await asyncio.to_thread((out / "key.json").write_text, json.dumps(key, indent=2))
    print(f"Wrote {out / 'sheet.md'} for reviewers and {out / 'key.json'} (keep it hidden).")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", required=True)
    parser.add_argument("--requests", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.email, args.requests, args.out, args.seed)))


if __name__ == "__main__":
    main()
