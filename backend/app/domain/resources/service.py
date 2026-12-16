"""Resource library operations used by the API. All functions run in a workspace-scoped session (RLS on).

Creation writes the resource, its source row, its permission row and the processing job in one
transaction (transactional outbox); the caller dispatches the returned job after commit.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import and_, delete, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.domain.fetcher.policy import FetchBlocked, normalize_url, parse_url
from app.domain.resources.files import SniffedFile, safe_filename
from app.domain.resources.permissions import default_allowed_systems
from app.domain.resources.pipeline import queue_fetch, queue_processing
from app.domain.storage import get_storage, new_key
from app.models.content import ContentProject, ResourcePermissionProject
from app.models.resources import (
    INTELLIGENCE_SYSTEMS,
    PERMISSION_SCOPES,
    USAGE_CLASSIFICATIONS,
    Resource,
    ResourceCategory,
    ResourceCollection,
    ResourceCollectionItem,
    ResourceFile,
    ResourceMetadata,
    ResourceProcessingJob,
    ResourceSegment,
    ResourceTag,
    ResourceTagLink,
    ResourceUrl,
    ResourceUsagePermission,
)

JobRef = tuple[uuid.UUID, str]
IN_PROGRESS = ("pending", "fetching", "extracting", "classifying", "segmenting", "embedding")


@dataclass
class CommonFields:
    title: str | None = None
    description: str | None = None
    user_notes: str | None = None
    category_id: uuid.UUID | None = None
    usage_classifications: list[str] | None = None
    tags: list[str] | None = None
    collection_ids: list[uuid.UUID] | None = None


# ------------------------------------------------------------------------------------------- lookups


async def get_resource(session: AsyncSession, resource_id: uuid.UUID, *, include_deleted: bool = False) -> Resource:
    resource = await session.get(Resource, resource_id)
    if resource is None or (resource.deleted_at is not None and not include_deleted):
        raise NotFound("Resource not found.", code="resource_not_found")
    return resource


async def tags_for(session: AsyncSession, resource_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    if not resource_ids:
        return {}
    rows = await session.execute(
        select(ResourceTagLink.resource_id, ResourceTag.name)
        .join(ResourceTag, ResourceTag.id == ResourceTagLink.tag_id)
        .where(ResourceTagLink.resource_id.in_(list(resource_ids)))
        .order_by(ResourceTag.name)
    )
    out: dict[uuid.UUID, list[str]] = {}
    for rid, name in rows:
        out.setdefault(rid, []).append(name)
    return out


async def collections_for(session: AsyncSession, resource_id: uuid.UUID) -> list[ResourceCollection]:
    rows = await session.scalars(
        select(ResourceCollection)
        .join(ResourceCollectionItem, ResourceCollectionItem.collection_id == ResourceCollection.id)
        .where(ResourceCollectionItem.resource_id == resource_id)
        .order_by(ResourceCollection.name)
    )
    return list(rows)


async def history_for(session: AsyncSession, resource_id: uuid.UUID, limit: int = 30) -> list[ResourceProcessingJob]:
    rows = await session.scalars(
        select(ResourceProcessingJob)
        .where(ResourceProcessingJob.resource_id == resource_id)
        .order_by(ResourceProcessingJob.started_at.desc(), ResourceProcessingJob.id)
        .limit(limit)
    )
    return list(rows)


# ---------------------------------------------------------------------------------------- validation


def _clean_title(value: str | None, fallback: str) -> str:
    title = re.sub(r"\s+", " ", (value or "").strip())[:300]
    return title or fallback[:300]


def validate_classifications(values: Sequence[str]) -> list[str]:
    cleaned = list(dict.fromkeys(values))
    unknown = [v for v in cleaned if v not in USAGE_CLASSIFICATIONS]
    if unknown:
        raise ValidationFailed(f"Unknown usage classification: {', '.join(unknown)}.", code="invalid_classification")
    if not cleaned:
        raise ValidationFailed("Choose at least one usage classification.", code="invalid_classification")
    return cleaned


async def _check_category(session: AsyncSession, category_id: uuid.UUID | None) -> None:
    if category_id is not None and await session.get(ResourceCategory, category_id) is None:
        raise ValidationFailed("Unknown category.", code="invalid_category")


async def _check_quota(session: AsyncSession, workspace_id: uuid.UUID, add_bytes: int = 0) -> None:
    s = get_settings()
    count = await session.scalar(
        select(func.count())
        .select_from(Resource)
        .where(Resource.workspace_id == workspace_id, Resource.deleted_at.is_(None))
    )
    if (count or 0) >= s.workspace_max_resources:
        raise Conflict(
            f"Your library has reached its limit of {s.workspace_max_resources:,} resources. "
            "Delete resources you no longer need.",
            code="resource_quota_exceeded",
        )
    if add_bytes:
        used = await session.scalar(
            select(func.coalesce(func.sum(ResourceFile.size_bytes), 0)).where(ResourceFile.workspace_id == workspace_id)
        )
        if int(used or 0) + add_bytes > s.workspace_max_storage_bytes:
            raise Conflict("Your library has run out of storage space.", code="storage_quota_exceeded")


async def _check_duplicate_hash(session: AsyncSession, workspace_id: uuid.UUID, digest: bytes) -> None:
    existing = await session.scalar(
        select(Resource.id).where(
            Resource.workspace_id == workspace_id, Resource.content_hash == digest, Resource.deleted_at.is_(None)
        )
    )
    if existing is not None:
        raise Conflict(
            "This file is already in your library.", code="duplicate_resource", extra={"resource_id": str(existing)}
        )


# ------------------------------------------------------------------------------------------ creation


async def _new_resource(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    resource_type: str,
    title: str,
    fields: CommonFields,
) -> Resource:
    await _check_category(session, fields.category_id)
    confirmed = fields.usage_classifications is not None
    classifications = validate_classifications(fields.usage_classifications or ["general_reference"])
    resource = Resource(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        created_by=user_id,
        resource_type=resource_type,
        title=title,
        description=(fields.description or "").strip() or None,
        user_notes=(fields.user_notes or "").strip() or None,
        category_id=fields.category_id,
        usage_classifications=classifications,
        classification_confirmed=confirmed,
        processing_status="pending",
    )
    session.add(resource)
    resource.permission = ResourceUsagePermission(
        resource_id=resource.id,
        workspace_id=workspace_id,
        scope="all_projects",
        allowed_systems=default_allowed_systems(classifications, confirmed=confirmed),
        excluded_systems=[],
    )
    await session.flush()
    if fields.tags:
        await set_tags(session, resource, fields.tags)
    if fields.collection_ids:
        await set_collections(session, resource, fields.collection_ids)
    return resource


async def create_from_upload(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    filename: str,
    data: bytes,
    sniffed: SniffedFile,
    fields: CommonFields,
) -> tuple[Resource, JobRef]:
    await _check_quota(session, workspace_id, sniffed.size)
    await _check_duplicate_hash(session, workspace_id, sniffed.sha256)
    name = safe_filename(filename)
    stem = name.rsplit(".", 1)[0] if "." in name else name
    key = new_key(workspace_id, "files")
    await get_storage().put(key, data, sniffed.mime_type)
    resource = await _new_resource(
        session, workspace_id, user_id, "document", _clean_title(fields.title, stem or "Untitled document"), fields
    )
    resource.content_hash = sniffed.sha256
    resource.file = ResourceFile(
        resource_id=resource.id,
        workspace_id=workspace_id,
        original_filename=name,
        mime_type=sniffed.mime_type,
        size_bytes=sniffed.size,
        storage_key=key,
    )
    await session.flush()
    job = await queue_processing(session, resource, user_id, auto_title=not fields.title)
    return resource, job


async def create_from_url(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, *, url: str, fields: CommonFields
) -> tuple[Resource, JobRef]:
    try:
        parsed = parse_url(url)
        normalized = normalize_url(url)
    except FetchBlocked as exc:
        raise ValidationFailed(exc.message, code=exc.code) from exc
    await _check_quota(session, workspace_id)
    existing = await session.scalar(
        select(Resource.id)
        .join(ResourceUrl, ResourceUrl.resource_id == Resource.id)
        .where(
            ResourceUrl.workspace_id == workspace_id,
            ResourceUrl.normalized_url == normalized,
            Resource.deleted_at.is_(None),
        )
    )
    if existing is not None:
        raise Conflict(
            "This page is already in your library.", code="duplicate_resource", extra={"resource_id": str(existing)}
        )
    resource = await _new_resource(
        session,
        workspace_id,
        user_id,
        "website",
        _clean_title(fields.title, parsed.host + parsed.path_and_query),
        fields,
    )
    resource.url = ResourceUrl(
        resource_id=resource.id, workspace_id=workspace_id, original_url=parsed.url, normalized_url=normalized
    )
    await session.flush()
    job = await queue_fetch(session, resource, user_id, auto_title=not fields.title)
    return resource, job


async def create_from_snapshot(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    url: str,
    final_url: str | None,
    snapshot: bytes,
    content_type: str,
    http_status: int | None,
    retrieved_at: datetime | None,
    robots_allowed: bool | None,
    fields: CommonFields,
) -> tuple[Resource, JobRef]:
    """Add a page that was already fetched (e.g. a research source) without fetching it again.

    The snapshot is copied to a new object so the resource and the research session can be deleted independently.
    """
    try:
        parsed = parse_url(url)
        normalized = normalize_url(url)
    except FetchBlocked as exc:
        raise ValidationFailed(exc.message, code=exc.code) from exc
    await _check_quota(session, workspace_id)
    existing = await session.scalar(
        select(Resource.id)
        .join(ResourceUrl, ResourceUrl.resource_id == Resource.id)
        .where(
            ResourceUrl.workspace_id == workspace_id,
            ResourceUrl.normalized_url == normalized,
            Resource.deleted_at.is_(None),
        )
    )
    if existing is not None:
        raise Conflict(
            "This page is already in your library.", code="duplicate_resource", extra={"resource_id": str(existing)}
        )
    key = new_key(workspace_id, "snapshots")
    await get_storage().put(key, snapshot, content_type.split(";", 1)[0].strip())
    resource = await _new_resource(
        session,
        workspace_id,
        user_id,
        "website",
        _clean_title(fields.title, parsed.host + parsed.path_and_query),
        fields,
    )
    resource.content_hash = hashlib.sha256(snapshot).digest()
    resource.url = ResourceUrl(
        resource_id=resource.id,
        workspace_id=workspace_id,
        original_url=parsed.url,
        normalized_url=normalized,
        final_url=final_url,
        http_status=http_status,
        content_type=content_type,
        retrieved_at=retrieved_at,
        robots_allowed=robots_allowed,
        snapshot_key=key,
    )
    await session.flush()
    job = await queue_processing(session, resource, user_id, auto_title=not fields.title)
    return resource, job


async def create_note(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, *, body: str, fields: CommonFields
) -> tuple[Resource, JobRef]:
    body = body.strip()
    if len(body) < 20:
        raise ValidationFailed("A note needs at least 20 characters of text.", code="note_too_short")
    data = body.encode("utf-8")
    if len(data) > get_settings().upload_max_bytes:
        raise ValidationFailed("This note is too long.", code="note_too_long")
    await _check_quota(session, workspace_id, len(data))
    digest = hashlib.sha256(data).digest()
    await _check_duplicate_hash(session, workspace_id, digest)
    title = _clean_title(fields.title, body.splitlines()[0].lstrip("# ")[:80] or "Untitled note")
    key = new_key(workspace_id, "notes")
    await get_storage().put(key, data, "text/markdown")
    resource = await _new_resource(session, workspace_id, user_id, "note", title, fields)
    resource.content_hash = digest
    resource.file = ResourceFile(
        resource_id=resource.id,
        workspace_id=workspace_id,
        original_filename=f"{safe_filename(title)[:120] or 'note'}.md",
        mime_type="text/markdown",
        size_bytes=len(data),
        storage_key=key,
    )
    await session.flush()
    job = await queue_processing(session, resource, user_id)
    return resource, job


# -------------------------------------------------------------------------------------------- updates


async def set_tags(session: AsyncSession, resource: Resource, names: Sequence[str]) -> None:
    cleaned: list[str] = []
    for raw in names:
        name = re.sub(r"\s+", " ", raw.strip())[:60]
        if name and name.lower() not in {c.lower() for c in cleaned}:
            cleaned.append(name)
    if len(cleaned) > 30:
        raise ValidationFailed("A resource can have at most 30 tags.", code="too_many_tags")
    await session.execute(delete(ResourceTagLink).where(ResourceTagLink.resource_id == resource.id))
    for name in cleaned:
        tag = await session.scalar(
            select(ResourceTag).where(
                ResourceTag.workspace_id == resource.workspace_id, func.lower(ResourceTag.name) == name.lower()
            )
        )
        if tag is None:
            tag = ResourceTag(workspace_id=resource.workspace_id, name=name)
            session.add(tag)
            await session.flush()
        session.add(ResourceTagLink(resource_id=resource.id, tag_id=tag.id, workspace_id=resource.workspace_id))
    await session.flush()


async def set_collections(session: AsyncSession, resource: Resource, collection_ids: Sequence[uuid.UUID]) -> None:
    ids = list(dict.fromkeys(collection_ids))
    if ids:
        found = set(await session.scalars(select(ResourceCollection.id).where(ResourceCollection.id.in_(ids))))
        if found != set(ids):
            raise ValidationFailed("Unknown collection.", code="invalid_collection")
    await session.execute(delete(ResourceCollectionItem).where(ResourceCollectionItem.resource_id == resource.id))
    session.add_all(
        ResourceCollectionItem(collection_id=cid, resource_id=resource.id, workspace_id=resource.workspace_id)
        for cid in ids
    )
    await session.flush()


async def permission_project_ids(session: AsyncSession, resource_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await session.scalars(
        select(ResourcePermissionProject.project_id)
        .where(ResourcePermissionProject.resource_id == resource_id)
        .order_by(ResourcePermissionProject.project_id)
    )
    return list(rows)


async def set_permission_projects(
    session: AsyncSession, resource: Resource, scope: str, project_ids: Sequence[uuid.UUID]
) -> None:
    """Projects a `selected_projects` resource may be used in. Other scopes keep no project rows."""
    await session.execute(delete(ResourcePermissionProject).where(ResourcePermissionProject.resource_id == resource.id))
    if scope != "selected_projects":
        return
    ids = list(dict.fromkeys(project_ids))
    if not ids:
        raise ValidationFailed("Choose at least one project for this resource.", code="projects_required")
    found = set(
        await session.scalars(
            select(ContentProject.id).where(ContentProject.id.in_(ids), ContentProject.deleted_at.is_(None))
        )
    )
    if found != set(ids):
        raise ValidationFailed("Unknown project.", code="invalid_project")
    session.add_all(
        ResourcePermissionProject(resource_id=resource.id, project_id=pid, workspace_id=resource.workspace_id)
        for pid in ids
    )
    await session.flush()


def validate_permission(
    resource: Resource, scope: str, allowed: Sequence[str], excluded: Sequence[str]
) -> tuple[str, list[str], list[str]]:
    if scope not in PERMISSION_SCOPES:
        raise ValidationFailed("Unknown permission scope.", code="invalid_scope")
    for value in (*allowed, *excluded):
        if value not in INTELLIGENCE_SYSTEMS:
            raise ValidationFailed(f"Unknown intelligence system: {value}.", code="invalid_system")
    allowed_l = [s for s in INTELLIGENCE_SYSTEMS if s in set(allowed) and s not in set(excluded)]
    excluded_l = [s for s in INTELLIGENCE_SYSTEMS if s in set(excluded)]
    if "dna_reference" in allowed_l and not (
        resource.classification_confirmed and "personal_writing_sample" in resource.usage_classifications
    ):
        raise ValidationFailed(
            "Only confirmed personal writing samples can be used for Writing DNA.", code="dna_requires_personal_sample"
        )
    return scope, allowed_l, excluded_l


async def update_resource(session: AsyncSession, resource: Resource, changes: dict[str, Any]) -> list[str]:
    """Apply a partial update. Returns the names of changed permission-relevant fields (for the audit log)."""
    audited: list[str] = []
    if "title" in changes:
        resource.title = _clean_title(changes["title"], resource.title)
    for name in ("description", "user_notes"):
        if name in changes:
            setattr(resource, name, (changes[name] or "").strip() or None)
    if "category_id" in changes:
        await _check_category(session, changes["category_id"])
        resource.category_id = changes["category_id"]
    if "usage_classifications" in changes:
        classifications = validate_classifications(changes["usage_classifications"])
        resource.usage_classifications = classifications
        resource.classification_confirmed = True
        audited.append("usage_classifications")
        if "permission" not in changes and resource.permission is not None:
            resource.permission.allowed_systems = [
                s
                for s in default_allowed_systems(classifications, confirmed=True)
                if s not in resource.permission.excluded_systems
            ]
    if "permission" in changes and changes["permission"] is not None:
        p = changes["permission"]
        scope, allowed, excluded = validate_permission(
            resource, p.get("scope", "all_projects"), p.get("allowed_systems", []), p.get("excluded_systems", [])
        )
        if resource.permission is None:
            resource.permission = ResourceUsagePermission(resource_id=resource.id, workspace_id=resource.workspace_id)
        resource.permission.scope = scope
        resource.permission.allowed_systems = allowed
        resource.permission.excluded_systems = excluded
        await set_permission_projects(session, resource, scope, p.get("project_ids") or [])
        audited.append("permission")
    if "metadata" in changes and changes["metadata"] is not None:
        meta = resource.meta or ResourceMetadata(resource_id=resource.id, workspace_id=resource.workspace_id)
        for key in ("author", "publisher", "site_name", "doi"):
            if key in changes["metadata"]:
                value = (changes["metadata"][key] or "").strip()
                setattr(meta, key, value[:300] or None)
        if "published_at" in changes["metadata"]:
            published = changes["metadata"]["published_at"]
            meta.published_at = published if isinstance(published, date) or published is None else None
        if resource.meta is None:
            resource.meta = meta
    if "tags" in changes and changes["tags"] is not None:
        await set_tags(session, resource, changes["tags"])
    if "collection_ids" in changes and changes["collection_ids"] is not None:
        await set_collections(session, resource, changes["collection_ids"])
    await session.flush()
    return audited


async def reprocess(session: AsyncSession, resource: Resource, user_id: uuid.UUID) -> JobRef:
    if resource.processing_status in IN_PROGRESS:
        raise Conflict("This resource is already being processed.", code="processing_in_progress")
    resource.processing_status = "pending"
    resource.error_code = resource.error_message = None
    resource.retryable = False
    await session.flush()
    if resource.url is not None and (resource.url.snapshot_key is None or resource.resource_type == "website"):
        return await queue_fetch(session, resource, user_id)
    return await queue_processing(session, resource, user_id)


async def soft_delete(session: AsyncSession, resource: Resource) -> None:
    resource.deleted_at = datetime.now(UTC)
    await session.flush()


async def restore(session: AsyncSession, resource: Resource) -> None:
    if resource.deleted_at is None:
        return
    if resource.content_hash is not None:
        clash = await session.scalar(
            select(Resource.id).where(
                Resource.workspace_id == resource.workspace_id,
                Resource.content_hash == resource.content_hash,
                Resource.deleted_at.is_(None),
                Resource.id != resource.id,
            )
        )
        if clash is not None:
            raise Conflict(
                "An identical resource is already in your library.",
                code="duplicate_resource",
                extra={"resource_id": str(clash)},
            )
    await _check_quota(session, resource.workspace_id)
    resource.deleted_at = None
    await session.flush()


async def permanently_delete(session: AsyncSession, resource: Resource) -> list[str]:
    """Delete the rows (segments and embeddings cascade) and return the storage keys to remove after commit."""
    keys = [
        k
        for k in (
            resource.file.storage_key if resource.file else None,
            resource.url.snapshot_key if resource.url else None,
            resource.extracted_text_key,
        )
        if k
    ]
    await session.delete(resource)
    await session.flush()
    return keys


async def delete_objects(keys: Sequence[str]) -> None:
    storage = get_storage()
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # noqa: BLE001, S112 - orphaned objects are harmless and removed by maintenance
            continue


# --------------------------------------------------------------------------------------------- listing


@dataclass
class ListQuery:
    q: str | None = None
    status: str | None = None
    resource_type: str | None = None
    category_id: uuid.UUID | None = None
    collection_id: uuid.UUID | None = None
    tag: str | None = None
    classification: str | None = None
    trash: bool = False
    sort: str = "recent"
    limit: int = 25
    offset: int = 0


async def list_resources(
    session: AsyncSession, workspace_id: uuid.UUID, query: ListQuery
) -> tuple[list[Resource], int]:
    preds: list[Any] = [Resource.workspace_id == workspace_id]
    preds.append(Resource.deleted_at.is_not(None) if query.trash else Resource.deleted_at.is_(None))
    if query.status == "processing":
        preds.append(Resource.processing_status.in_(IN_PROGRESS))
    elif query.status:
        preds.append(Resource.processing_status == query.status)
    if query.resource_type:
        preds.append(Resource.resource_type == query.resource_type)
    if query.category_id:
        preds.append(Resource.category_id == query.category_id)
    if query.classification:
        preds.append(Resource.usage_classifications.contains([query.classification]))
    if query.collection_id:
        preds.append(
            Resource.id.in_(
                select(ResourceCollectionItem.resource_id).where(
                    ResourceCollectionItem.collection_id == query.collection_id
                )
            )
        )
    if query.tag:
        preds.append(
            Resource.id.in_(
                select(ResourceTagLink.resource_id)
                .join(ResourceTag, ResourceTag.id == ResourceTagLink.tag_id)
                .where(func.lower(ResourceTag.name) == query.tag.strip().lower())
            )
        )
    rank = None
    if query.q and query.q.strip():
        text_q = query.q.strip()[:200]
        tsq = func.websearch_to_tsquery(literal_column("'english'::regconfig"), text_q)
        rank = func.ts_rank_cd(Resource.search_tsv, tsq)
        preds.append(
            or_(
                Resource.search_tsv.op("@@")(tsq),
                Resource.title.ilike(f"%{_escape_like(text_q)}%", escape="\\"),
                Resource.id.in_(
                    select(ResourceSegment.resource_id).where(
                        ResourceSegment.workspace_id == workspace_id, ResourceSegment.tsv.op("@@")(tsq)
                    )
                ),
            )
        )
    total = await session.scalar(select(func.count()).select_from(Resource).where(and_(*preds))) or 0
    stmt = select(Resource).where(and_(*preds))
    if query.sort == "title":
        stmt = stmt.order_by(func.lower(Resource.title), Resource.id)
    elif query.sort == "relevance" and rank is not None:
        stmt = stmt.order_by(rank.desc(), Resource.created_at.desc())
    else:
        stmt = stmt.order_by(Resource.created_at.desc(), Resource.id)
    rows = await session.scalars(stmt.limit(query.limit).offset(query.offset))
    return list(rows), int(total)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
