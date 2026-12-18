"""Full data export (data portability, NFR-9).

The export is a ZIP with:

- `README.md`: what each part holds and anything left out;
- `account.json`: the account, profile and workspace;
- `data/<table>.jsonl`: every row of every workspace table, one JSON object per line. Derived search data that only
  this system can use (embedding vectors, full-text indexes) and secrets (token hashes) are left out;
- `drafts/`: every version of every draft as Markdown;
- `writing-samples/`: the Writing DNA samples as Markdown;
- `research/`: research briefs as Markdown;
- `resources/text/`: the text extracted from each resource, and `resources/files/` the original uploads, while
  their total stays under `EXPORT_MAX_ORIGINAL_BYTES` (the rest are listed in the README).

The job reads under the workspace's Row-Level Security context, so it can only ever see the owner's rows.
"""

from __future__ import annotations

import io
import json
import re
import uuid
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import LargeBinary, Table, select
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import set_system_context, set_workspace_context
from app.domain.storage import StorageError, get_storage, new_key
from app.models import (
    DataExport,
    DraftVersion,
    GeneratedDraft,
    Resource,
    ResourceFile,
    User,
    UserProfile,
    Workspace,
    WritingExample,
)
from app.models.base import Base
from app.models.research import ResearchBrief, ResearchSession
from app.workers.registry import JobCancelled, JobContext, JobError, job_handler

ACCOUNT_EXPORT = "account.export"
EXPIRE_EXPORTS = "maintenance.expire_exports"

# Tables whose rows are not the user's data, or hold only derived vectors.
_SKIPPED_TABLES = frozenset(
    {"data_exports", "resource_embeddings", "document_segment_embeddings", "knowledge_embeddings"}
)
_SKIPPED_TYPES = (Vector, TSVECTOR, LargeBinary)


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        return None
    return str(value)


def _dumps(value: Any) -> str:
    return json.dumps(value, default=_json_default, ensure_ascii=False)


def _slug(text: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-")
    return slug or fallback


def _safe_filename(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .")[:120]
    return cleaned or "file"


def workspace_tables() -> list[Table]:
    return [
        t
        for t in Base.metadata.sorted_tables
        if "workspace_id" in t.c and t.name not in _SKIPPED_TABLES and not t.name.startswith("alembic")
    ]


async def _dump_table(session: AsyncSession, table: Table, workspace_id: uuid.UUID) -> tuple[str, int]:
    columns = [c for c in table.c if not isinstance(c.type, _SKIPPED_TYPES)]
    result = await session.execute(select(*columns).where(table.c.workspace_id == workspace_id))
    lines = [_dumps(dict(row._mapping)) for row in result]
    return "\n".join(lines) + ("\n" if lines else ""), len(lines)


async def _account(session: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, Any]:
    user = await session.get(User, user_id)
    profile = await session.get(UserProfile, user_id)
    workspace = await session.get(Workspace, workspace_id)
    return {
        "user": {
            "id": user.id if user else user_id,
            "email": user.email if user else None,
            "email_verified_at": user.email_verified_at if user else None,
            "created_at": user.created_at if user else None,
            "last_login_at": user.last_login_at if user else None,
        },
        "profile": {
            c: getattr(profile, c)
            for c in (
                "display_name",
                "headline",
                "industry",
                "timezone",
                "ai_training_opt_in",
                "default_content_type",
                "default_mode",
                "default_audience",
            )
        }
        if profile
        else None,
        "workspace": {"id": workspace.id, "name": workspace.name, "plan": workspace.plan} if workspace else None,
    }


def _readme(exported_at: datetime, counts: dict[str, int], files: dict[str, Any]) -> str:
    lines = [
        "# Your data export",
        "",
        f"Created {exported_at:%Y-%m-%d %H:%M} UTC.",
        "",
        "- `account.json`: your account, profile and workspace.",
        "- `data/`: every record in your workspace, one JSON object per line, one file per table.",
        "- `drafts/`: every version of every draft, as Markdown.",
        "- `writing-samples/`: your Writing DNA samples, as Markdown.",
        "- `research/`: research briefs, as Markdown.",
        "- `resources/text/`: the text extracted from each resource. `resources/files/`: the files you uploaded.",
        "",
        "Left out: embedding vectors and search indexes (they are derived from your text and only this service can",
        "use them) and security secrets such as session token hashes.",
        "",
        "## Records per table",
        "",
    ]
    lines += [f"- {name}: {count}" for name, count in sorted(counts.items()) if count]
    if files["skipped"]:
        lines += [
            "",
            "## Files not included",
            "",
            "These uploads did not fit in the export size limit. Download them from the Resources page.",
            "",
        ]
        lines += [f"- {name}" for name in files["skipped"]]
    if files["missing"]:
        lines += ["", "## Files that could not be read", ""]
        lines += [f"- {name}" for name in files["missing"]]
    return "\n".join(lines) + "\n"


async def build_export(
    session: AsyncSession, ctx: JobContext | None, user_id: uuid.UUID, workspace_id: uuid.UUID
) -> bytes:
    """Build the ZIP in memory. `session` must run under the workspace's RLS context."""
    s = get_settings()
    storage = get_storage()
    exported_at = datetime.now(UTC)
    buffer = io.BytesIO()
    counts: dict[str, int] = {}
    files: dict[str, Any] = {"included": 0, "skipped": [], "missing": []}

    async def progress(pct: int, step: str) -> None:
        if ctx is not None:
            await ctx.progress(pct, step, None)

    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "account.json",
            json.dumps(
                await _account(session, user_id, workspace_id), default=_json_default, ensure_ascii=False, indent=2
            ),
        )
        tables = workspace_tables()
        for i, table in enumerate(tables):
            body, count = await _dump_table(session, table, workspace_id)
            counts[table.name] = count
            zf.writestr(f"data/{table.name}.jsonl", body)
            if i % 10 == 0:
                await progress(5 + int(40 * i / max(len(tables), 1)), "records")

        await progress(50, "drafts")
        drafts = await session.scalars(select(GeneratedDraft).where(GeneratedDraft.workspace_id == workspace_id))
        for draft in drafts:
            folder = f"drafts/{_slug(draft.title, 'draft')}-{draft.id}"
            versions = await session.scalars(
                select(DraftVersion).where(DraftVersion.draft_id == draft.id).order_by(DraftVersion.version_number)
            )
            for v in versions:
                current = " (current)" if v.id == draft.current_version_id else ""
                header = (
                    f"# {draft.title}\n\nVersion {v.version_number}{current}, {v.origin}, {v.created_at:%Y-%m-%d}\n\n"
                )
                zf.writestr(f"{folder}/v{v.version_number:03d}.md", header + v.plain_text + "\n")

        await progress(60, "samples")
        for sample in await session.scalars(select(WritingExample).where(WritingExample.workspace_id == workspace_id)):
            name = f"writing-samples/{_slug(sample.title, 'sample')}-{sample.id}.md"
            zf.writestr(name, f"# {sample.title}\n\nAuthorship: {sample.authorship}\n\n{sample.body}\n")

        await progress(65, "research")
        briefs = await session.execute(
            select(ResearchSession.topic, ResearchSession.id, ResearchBrief.markdown)
            .join(ResearchBrief, ResearchBrief.session_id == ResearchSession.id)
            .where(ResearchSession.workspace_id == workspace_id)
        )
        for topic, session_id, markdown in briefs:
            zf.writestr(f"research/{_slug(topic, 'research')}-{session_id}.md", markdown)

        await progress(70, "resources")
        rows = await session.execute(
            select(Resource, ResourceFile)
            .outerjoin(ResourceFile, ResourceFile.resource_id == Resource.id)
            .where(Resource.workspace_id == workspace_id, Resource.deleted_at.is_(None))
            .order_by(Resource.created_at)
        )
        budget = s.export_max_original_bytes
        for resource, file in rows:
            stem = f"{_slug(resource.title, 'resource')}-{resource.id}"
            if resource.extracted_text_key:
                try:
                    zf.writestr(f"resources/text/{stem}.txt", await storage.get(resource.extracted_text_key))
                except StorageError:
                    files["missing"].append(f"{resource.title} (extracted text)")
            if file is None:
                continue
            label = f"{resource.title} ({file.original_filename})"
            if file.size_bytes > budget:
                files["skipped"].append(label)
                continue
            try:
                data = await storage.get(file.storage_key)
            except StorageError:
                files["missing"].append(label)
                continue
            budget -= len(data)
            files["included"] += 1
            zf.writestr(f"resources/files/{resource.id}-{_safe_filename(file.original_filename)}", data)

        zf.writestr("README.md", _readme(exported_at, counts, files))
    return buffer.getvalue()


@job_handler(ACCOUNT_EXPORT, queue="maintenance", timeout_seconds=1800)
async def run_export(ctx: JobContext) -> dict[str, Any]:
    if ctx.workspace_id is None or ctx.user_id is None:
        raise JobError("invalid_job", "This export job has no workspace.")
    export_id = uuid.UUID(str(ctx.payload["export_id"]))
    s = get_settings()

    async with ctx.sessionmaker() as session, session.begin():
        await set_workspace_context(session, ctx.workspace_id)
        export = await session.get(DataExport, export_id)
        if export is None:
            raise JobError("not_found", "This export no longer exists.")
        export.status = "running"

    try:
        async with ctx.sessionmaker() as session, session.begin():
            await set_workspace_context(session, ctx.workspace_id)
            data = await build_export(session, ctx, ctx.user_id, ctx.workspace_id)
        await ctx.progress(90, "upload", "Saving your export")
        key = new_key(ctx.workspace_id, "export")
        await get_storage().put(key, data, "application/zip")
    except JobCancelled:
        await _mark_failed(ctx, export_id, "The export was cancelled.")
        raise
    except Exception as exc:
        await _mark_failed(ctx, export_id, "The export could not be created. Try again.")
        raise JobError("export_failed", "The export could not be created.") from exc

    now = datetime.now(UTC)
    async with ctx.sessionmaker() as session, session.begin():
        await set_workspace_context(session, ctx.workspace_id)
        export = await session.get(DataExport, export_id)
        if export is None:  # the account was deleted while the export ran
            await get_storage().delete(key)
            return {"discarded": True}
        export.status = "ready"
        export.storage_key = key
        export.size_bytes = len(data)
        export.completed_at = now
        export.expires_at = now + timedelta(days=s.export_retention_days)
    return {"export_id": str(export_id), "size_bytes": len(data)}


async def _mark_failed(ctx: JobContext, export_id: uuid.UUID, message: str) -> None:
    assert ctx.workspace_id is not None
    async with ctx.sessionmaker() as session, session.begin():
        await set_workspace_context(session, ctx.workspace_id)
        export = await session.get(DataExport, export_id)
        if export is not None:
            export.status = "failed"
            export.error_message = message


@job_handler(EXPIRE_EXPORTS, queue="maintenance", timeout_seconds=600)
async def expire_exports(ctx: JobContext) -> dict[str, Any]:
    """Delete export files past their retention period (data minimisation)."""
    now = datetime.now(UTC)
    storage = get_storage()
    expired = 0
    async with ctx.sessionmaker() as session, session.begin():
        await set_system_context(session)
        rows = await session.scalars(
            select(DataExport).where(DataExport.status == "ready", DataExport.expires_at < now).limit(500)
        )
        for export in rows:
            if export.storage_key:
                await storage.delete(export.storage_key)
            export.status = "expired"
            export.storage_key = None
            expired += 1
    return {"expired": expired}
