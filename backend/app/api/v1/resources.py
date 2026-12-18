"""Resource library API: ingestion, library management, taxonomy and passage search."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, Response, UploadFile, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.ai.metering import CallScope
from app.ai.registry import embeddings_configured
from app.api.deps import WorkspaceDb, client_info, current_user, require_verified_email
from app.core.config import get_settings
from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.rate_limit import Limit, hit
from app.domain.accounts.service import CurrentUser
from app.domain.audit.service import record
from app.domain.jobs.service import dispatch
from app.domain.resources import search as search_service
from app.domain.resources import service
from app.domain.resources.files import UploadRejected, sniff
from app.domain.storage import get_storage
from app.models.resources import (
    INTELLIGENCE_SYSTEMS,
    USAGE_CLASSIFICATIONS,
    Resource,
    ResourceCategory,
    ResourceCollection,
    ResourceCollectionItem,
    ResourceSegment,
    ResourceTag,
    ResourceTagLink,
)

router = APIRouter(tags=["resources"])

INGEST_PER_USER = Limit("resource_ingest", 120, 3600)
SEARCH_PER_USER = Limit("resource_search", 120, 60)
MULTIPART_OVERHEAD = 64 * 1024

Classification = Literal[
    "professional_writing_knowledge",
    "personal_writing_sample",
    "research_reference",
    "industry_knowledge",
    "brand_knowledge",
    "audience_knowledge",
    "competitor_reference",
    "general_reference",
]
System = Literal["generation_context", "critic_evidence", "dna_reference", "research_evidence", "pwm_reference"]
assert set(Classification.__args__) == set(USAGE_CLASSIFICATIONS)  # type: ignore[attr-defined]
assert set(System.__args__) == set(INTELLIGENCE_SYSTEMS)  # type: ignore[attr-defined]


# --------------------------------------------------------------------------------------------- schemas


class PermissionIn(BaseModel):
    scope: Literal["all_projects", "selected_projects", "collection_only"] = "all_projects"
    allowed_systems: list[System] = Field(default_factory=list)
    excluded_systems: list[System] = Field(default_factory=list)
    # Required when scope is `selected_projects`: the writing projects this resource may be used in.
    project_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class PermissionOut(BaseModel):
    scope: str
    allowed_systems: list[str]
    excluded_systems: list[str]
    project_ids: list[uuid.UUID] = Field(default_factory=list)


class MetadataIn(BaseModel):
    author: str | None = Field(None, max_length=300)
    publisher: str | None = Field(None, max_length=300)
    site_name: str | None = Field(None, max_length=300)
    doi: str | None = Field(None, max_length=200)
    published_at: date | None = None


class MetadataOut(MetadataIn):
    pass


class FileOut(BaseModel):
    original_filename: str
    mime_type: str
    size_bytes: int
    page_count: int | None


class UrlOut(BaseModel):
    original_url: str
    final_url: str | None
    http_status: int | None
    content_type: str | None
    retrieved_at: datetime | None
    robots_allowed: bool | None


class CollectionRef(BaseModel):
    id: uuid.UUID
    name: str


class ResourceSummary(BaseModel):
    id: uuid.UUID
    resource_type: str
    title: str
    description: str | None
    category_id: uuid.UUID | None
    usage_classifications: list[str]
    classification_confirmed: bool
    processing_status: str
    error_code: str | None
    error_message: str | None
    retryable: bool
    language: str | None
    char_count: int | None
    segment_count: int
    semantic_indexed: bool
    tags: list[str]
    source_label: str | None
    created_at: datetime
    updated_at: datetime
    ready_at: datetime | None
    deleted_at: datetime | None


class HistoryItem(BaseModel):
    stage: str
    attempt: int
    status: str
    error_code: str | None
    started_at: datetime
    finished_at: datetime | None


class ResourceDetail(ResourceSummary):
    user_notes: str | None
    suggestions: dict[str, Any] | None
    permission: PermissionOut | None
    metadata: MetadataOut | None
    file: FileOut | None
    url: UrlOut | None
    collections: list[CollectionRef]
    history: list[HistoryItem]
    embedding_model: str | None


class ResourceCreated(BaseModel):
    resource: ResourceDetail
    job_id: uuid.UUID


class ResourcePage(BaseModel):
    items: list[ResourceSummary]
    total: int
    limit: int
    offset: int


class CommonIn(BaseModel):
    title: str | None = Field(None, max_length=300)
    description: str | None = Field(None, max_length=5000)
    user_notes: str | None = Field(None, max_length=20000)
    category_id: uuid.UUID | None = None
    usage_classifications: list[Classification] | None = None
    tags: list[Annotated[str, Field(max_length=60)]] | None = Field(None, max_length=30)
    collection_ids: list[uuid.UUID] | None = Field(None, max_length=50)

    def fields(self) -> service.CommonFields:
        return service.CommonFields(
            title=self.title,
            description=self.description,
            user_notes=self.user_notes,
            category_id=self.category_id,
            usage_classifications=list(self.usage_classifications) if self.usage_classifications else None,
            tags=self.tags,
            collection_ids=self.collection_ids,
        )


class UrlImportIn(CommonIn):
    url: HttpUrl


class NoteIn(CommonIn):
    title: str = Field(..., min_length=1, max_length=300)
    body: str = Field(..., min_length=1, max_length=500_000)


class ResourceUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    description: str | None = Field(None, max_length=5000)
    user_notes: str | None = Field(None, max_length=20000)
    category_id: uuid.UUID | None = None
    usage_classifications: list[Classification] | None = Field(None, min_length=1)
    permission: PermissionIn | None = None
    metadata: MetadataIn | None = None
    tags: list[Annotated[str, Field(max_length=60)]] | None = Field(None, max_length=30)
    collection_ids: list[uuid.UUID] | None = Field(None, max_length=50)


class SegmentOut(BaseModel):
    id: uuid.UUID
    ordinal: int
    text: str
    heading_path: str | None
    page: int | None
    char_start: int
    char_end: int
    token_count: int


class SegmentPage(BaseModel):
    items: list[SegmentOut]
    total: int


class UsageOut(BaseModel):
    items: list[dict[str, Any]]
    available: bool
    note: str


class SearchFiltersIn(BaseModel):
    resource_ids: list[uuid.UUID] | None = Field(None, max_length=200)
    collection_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    classification: Classification | None = None
    resource_type: Literal["document", "website", "note"] | None = None


class SearchIn(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    mode: Literal["hybrid", "keyword", "semantic"] = "hybrid"
    filters: SearchFiltersIn = Field(default_factory=SearchFiltersIn)
    limit: int = Field(20, ge=1, le=50)
    per_resource: int | None = Field(None, ge=1, le=20)


class HitOut(BaseModel):
    segment_id: uuid.UUID
    resource_id: uuid.UUID
    resource_title: str
    resource_type: str
    ordinal: int
    heading_path: str | None
    page: int | None
    char_start: int
    char_end: int
    text: str
    score: float
    keyword_rank: int | None
    semantic_rank: int | None


class SearchOut(BaseModel):
    mode_requested: str
    mode_used: str
    semantic_available: bool
    notice: str | None
    hits: list[HitOut]


class CategoryIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)


class CategoryOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    is_system: bool
    resource_count: int


class TagOut(BaseModel):
    id: uuid.UUID
    name: str
    resource_count: int


class TagRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)


class CollectionIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(None, max_length=2000)
    parent_id: uuid.UUID | None = None


class CollectionUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=2000)
    parent_id: uuid.UUID | None = None


class CollectionOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    parent_id: uuid.UUID | None
    resource_count: int


class CollectionItemsIn(BaseModel):
    resource_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=200)


class ResourceOptions(BaseModel):
    usage_classifications: list[str]
    intelligence_systems: list[str]
    default_systems: dict[str, list[str]]
    semantic_search_available: bool
    upload_max_bytes: int
    accepted_extensions: list[str]


# ------------------------------------------------------------------------------------------ rendering


def _source_label(r: Resource) -> str | None:
    if r.url is not None:
        return r.url.final_url or r.url.original_url
    if r.file is not None and r.resource_type == "document":
        return r.file.original_filename
    return None


def _summary(r: Resource, tags: list[str]) -> ResourceSummary:
    return ResourceSummary(
        id=r.id,
        resource_type=r.resource_type,
        title=r.title,
        description=r.description,
        category_id=r.category_id,
        usage_classifications=list(r.usage_classifications),
        classification_confirmed=r.classification_confirmed,
        processing_status=r.processing_status,
        error_code=r.error_code,
        error_message=r.error_message,
        retryable=r.retryable,
        language=r.language,
        char_count=r.char_count,
        segment_count=r.segment_count,
        semantic_indexed=r.embedding_model is not None,
        tags=tags,
        source_label=_source_label(r),
        created_at=r.created_at,
        updated_at=r.updated_at,
        ready_at=r.ready_at,
        deleted_at=r.deleted_at,
    )


async def _detail(db: WorkspaceDb, r: Resource) -> ResourceDetail:
    await db.refresh(r)
    tags = (await service.tags_for(db, [r.id])).get(r.id, [])
    collections = await service.collections_for(db, r.id)
    history = await service.history_for(db, r.id)
    base = _summary(r, tags).model_dump()
    return ResourceDetail(
        **base,
        user_notes=r.user_notes,
        suggestions=r.suggestions,
        permission=PermissionOut(
            scope=r.permission.scope,
            allowed_systems=list(r.permission.allowed_systems),
            excluded_systems=list(r.permission.excluded_systems),
            project_ids=await service.permission_project_ids(db, r.id),
        )
        if r.permission
        else None,
        metadata=MetadataOut(
            author=r.meta.author,
            publisher=r.meta.publisher,
            site_name=r.meta.site_name,
            doi=r.meta.doi,
            published_at=r.meta.published_at,
        )
        if r.meta
        else None,
        file=FileOut(
            original_filename=r.file.original_filename,
            mime_type=r.file.mime_type,
            size_bytes=r.file.size_bytes,
            page_count=r.file.page_count,
        )
        if r.file
        else None,
        url=UrlOut(
            original_url=r.url.original_url,
            final_url=r.url.final_url,
            http_status=r.url.http_status,
            content_type=r.url.content_type,
            retrieved_at=r.url.retrieved_at,
            robots_allowed=r.url.robots_allowed,
        )
        if r.url
        else None,
        collections=[CollectionRef(id=c.id, name=c.name) for c in collections],
        history=[
            HistoryItem(
                stage=h.stage,
                attempt=h.attempt,
                status=h.status,
                error_code=h.error_code,
                started_at=h.started_at,
                finished_at=h.finished_at,
            )
            for h in history
        ],
        embedding_model=r.embedding_model,
    )


async def _dispatch_after_commit(jobs: list[tuple[uuid.UUID, str]]) -> None:
    await dispatch(jobs)


# ------------------------------------------------------------------------------------------- ingestion


async def _upload_size_guard(request: Request) -> None:
    """Reject oversized uploads before the multipart body is parsed (the body is not read yet)."""
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        raise LengthRequired("Uploads must declare their size.")
    if int(length) > get_settings().upload_max_bytes + MULTIPART_OVERHEAD:
        raise UploadTooLarge()


class LengthRequired(AppError):
    status_code = 411
    code = "length_required"
    title = "Length required"


class UploadTooLarge(AppError):
    status_code = 413
    code = "file_too_large"
    title = "File too large"

    def __init__(self) -> None:
        super().__init__(f"Files can be at most {get_settings().upload_max_bytes // (1024 * 1024)} MB.")


def _split_list(value: str | None) -> list[str] | None:
    if value is None or not value.strip():
        return None
    return [v.strip() for v in value.split(",") if v.strip()]


@router.post(
    "/resources/upload",
    response_model=ResourceCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_upload_size_guard)],
)
async def upload_resource(
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(max_length=300)] = None,
    description: Annotated[str | None, Form(max_length=5000)] = None,
    user_notes: Annotated[str | None, Form(max_length=20000)] = None,
    category_id: Annotated[uuid.UUID | None, Form()] = None,
    usage_classifications: Annotated[str | None, Form(max_length=500)] = None,
    tags: Annotated[str | None, Form(max_length=2000)] = None,
    collection_ids: Annotated[str | None, Form(max_length=2000)] = None,
    user: CurrentUser = Depends(require_verified_email),
) -> ResourceCreated:
    await hit(INGEST_PER_USER, str(user.user_id))
    limit = get_settings().upload_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise UploadTooLarge()
    try:
        sniffed = sniff(file.filename or "upload", data)
    except UploadRejected as exc:
        raise ValidationFailed(exc.message, code=exc.code) from exc
    try:
        collections = [uuid.UUID(c) for c in _split_list(collection_ids) or []]
    except ValueError as exc:
        raise ValidationFailed("Unknown collection.", code="invalid_collection") from exc
    fields = service.CommonFields(
        title=title,
        description=description,
        user_notes=user_notes,
        category_id=category_id,
        usage_classifications=_split_list(usage_classifications),
        tags=_split_list(tags),
        collection_ids=collections,
    )
    resource, job = await service.create_from_upload(
        db,
        user.workspace_id,
        user.user_id,
        filename=file.filename or "upload",
        data=data,
        sniffed=sniffed,
        fields=fields,
    )
    await record(
        db,
        "resource.created",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="resource",
        target_id=str(resource.id),
        metadata={"type": "document", "mime_type": sniffed.mime_type, "size": sniffed.size},
    )
    background.add_task(_dispatch_after_commit, [job])
    return ResourceCreated(resource=await _detail(db, resource), job_id=job[0])


@router.post("/resources/import-url", response_model=ResourceCreated, status_code=status.HTTP_201_CREATED)
async def import_url(
    body: UrlImportIn,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> ResourceCreated:
    await hit(INGEST_PER_USER, str(user.user_id))
    resource, job = await service.create_from_url(
        db, user.workspace_id, user.user_id, url=str(body.url), fields=body.fields()
    )
    await record(
        db,
        "resource.created",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="resource",
        target_id=str(resource.id),
        metadata={"type": "website"},
    )
    background.add_task(_dispatch_after_commit, [job])
    return ResourceCreated(resource=await _detail(db, resource), job_id=job[0])


@router.post("/resources/notes", response_model=ResourceCreated, status_code=status.HTTP_201_CREATED)
async def create_note(
    body: NoteIn,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> ResourceCreated:
    await hit(INGEST_PER_USER, str(user.user_id))
    resource, job = await service.create_note(db, user.workspace_id, user.user_id, body=body.body, fields=body.fields())
    await record(
        db,
        "resource.created",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="resource",
        target_id=str(resource.id),
        metadata={"type": "note"},
    )
    background.add_task(_dispatch_after_commit, [job])
    return ResourceCreated(resource=await _detail(db, resource), job_id=job[0])


# ---------------------------------------------------------------------------------------------- library


@router.get("/resources/options", response_model=ResourceOptions)
async def resource_options(user: CurrentUser = Depends(current_user)) -> ResourceOptions:
    from app.domain.resources.files import EXTENSIONS
    from app.domain.resources.permissions import DEFAULT_SYSTEMS

    return ResourceOptions(
        usage_classifications=list(USAGE_CLASSIFICATIONS),
        intelligence_systems=list(INTELLIGENCE_SYSTEMS),
        default_systems={k: list(v) for k, v in DEFAULT_SYSTEMS.items()},
        semantic_search_available=embeddings_configured(),
        upload_max_bytes=get_settings().upload_max_bytes,
        accepted_extensions=sorted(EXTENSIONS),
    )


@router.get("/resources", response_model=ResourcePage)
async def list_resources(
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    q: Annotated[str | None, Query(max_length=200)] = None,
    status_: Annotated[str | None, Query(alias="status", pattern="^(processing|ready|failed|pending)$")] = None,
    resource_type: Annotated[str | None, Query(alias="type", pattern="^(document|website|note)$")] = None,
    category_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
    tag: Annotated[str | None, Query(max_length=60)] = None,
    classification: Classification | None = None,
    trash: bool = False,
    sort: Annotated[str, Query(pattern="^(recent|title|relevance)$")] = "recent",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> ResourcePage:
    rows, total = await service.list_resources(
        db,
        user.workspace_id,
        service.ListQuery(
            q=q,
            status=status_,
            resource_type=resource_type,
            category_id=category_id,
            collection_id=collection_id,
            tag=tag,
            classification=classification,
            trash=trash,
            sort=sort,
            limit=limit,
            offset=offset,
        ),
    )
    tags = await service.tags_for(db, [r.id for r in rows])
    return ResourcePage(items=[_summary(r, tags.get(r.id, [])) for r in rows], total=total, limit=limit, offset=offset)


@router.get("/resources/{resource_id}", response_model=ResourceDetail)
async def get_resource(resource_id: uuid.UUID, db: WorkspaceDb) -> ResourceDetail:
    return await _detail(db, await service.get_resource(db, resource_id, include_deleted=True))


@router.patch("/resources/{resource_id}", response_model=ResourceDetail)
async def update_resource(
    resource_id: uuid.UUID,
    body: ResourceUpdate,
    request: Request,
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
) -> ResourceDetail:
    resource = await service.get_resource(db, resource_id)
    changes = body.model_dump(exclude_unset=True)
    if "permission" in changes and body.permission is not None:
        changes["permission"] = body.permission.model_dump()
    if "metadata" in changes and body.metadata is not None:
        changes["metadata"] = body.metadata.model_dump(exclude_unset=True)
    audited = await service.update_resource(db, resource, changes)
    if audited:
        await record(
            db,
            "resource.permissions_changed",
            actor_user_id=user.user_id,
            workspace_id=user.workspace_id,
            client=client_info(request),
            target_type="resource",
            target_id=str(resource.id),
            metadata={
                "fields": audited,
                "usage_classifications": list(resource.usage_classifications),
                "allowed_systems": list(resource.permission.allowed_systems) if resource.permission else [],
                "excluded_systems": list(resource.permission.excluded_systems) if resource.permission else [],
                "scope": resource.permission.scope if resource.permission else None,
            },
        )
    return await _detail(db, resource)


@router.post("/resources/{resource_id}/reprocess", response_model=ResourceCreated)
async def reprocess_resource(
    resource_id: uuid.UUID,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> ResourceCreated:
    await hit(INGEST_PER_USER, str(user.user_id))
    resource = await service.get_resource(db, resource_id)
    job = await service.reprocess(db, resource, user.user_id)
    background.add_task(_dispatch_after_commit, [job])
    return ResourceCreated(resource=await _detail(db, resource), job_id=job[0])


@router.delete("/resources/{resource_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_resource(
    resource_id: uuid.UUID,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    permanent: bool = False,
    user: CurrentUser = Depends(current_user),
) -> Response:
    resource = await service.get_resource(db, resource_id, include_deleted=True)
    if permanent:
        keys = await service.permanently_delete(db, resource)
        await record(
            db,
            "resource.permanently_deleted",
            actor_user_id=user.user_id,
            workspace_id=user.workspace_id,
            client=client_info(request),
            target_type="resource",
            target_id=str(resource_id),
        )
        background.add_task(service.delete_objects, keys)
    else:
        if resource.deleted_at is None:
            await service.soft_delete(db, resource)
            await record(
                db,
                "resource.deleted",
                actor_user_id=user.user_id,
                workspace_id=user.workspace_id,
                client=client_info(request),
                target_type="resource",
                target_id=str(resource_id),
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/resources/{resource_id}/restore", response_model=ResourceDetail)
async def restore_resource(
    resource_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> ResourceDetail:
    resource = await service.get_resource(db, resource_id, include_deleted=True)
    await service.restore(db, resource)
    await record(
        db,
        "resource.restored",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="resource",
        target_id=str(resource_id),
    )
    return await _detail(db, resource)


@router.get("/resources/{resource_id}/segments", response_model=SegmentPage)
async def list_segments(
    resource_id: uuid.UUID,
    db: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SegmentPage:
    resource = await service.get_resource(db, resource_id, include_deleted=True)
    total = await db.scalar(select(func.count()).where(ResourceSegment.resource_id == resource.id)) or 0
    rows = await db.scalars(
        select(ResourceSegment)
        .where(ResourceSegment.resource_id == resource.id)
        .order_by(ResourceSegment.ordinal)
        .limit(limit)
        .offset(offset)
    )
    return SegmentPage(
        items=[
            SegmentOut(
                id=s.id,
                ordinal=s.ordinal,
                text=s.text,
                heading_path=s.heading_path,
                page=s.page,
                char_start=s.char_start,
                char_end=s.char_end,
                token_count=s.token_count,
            )
            for s in rows
        ],
        total=int(total),
    )


@router.get("/resources/{resource_id}/usage", response_model=UsageOut)
async def resource_usage(resource_id: uuid.UUID, db: WorkspaceDb) -> UsageOut:
    await service.get_resource(db, resource_id, include_deleted=True)
    return UsageOut(
        items=[],
        available=False,
        note="Usage history starts recording when content generation is introduced.",
    )


_SAFE_INLINE = re.compile(r"[^A-Za-z0-9._ -]")


@router.get("/resources/{resource_id}/download", response_model=None)
async def download_original(resource_id: uuid.UUID, db: WorkspaceDb) -> Response:
    resource = await service.get_resource(db, resource_id, include_deleted=True)
    if resource.file is None:
        raise NotFound("This resource has no downloadable file.", code="no_file")
    storage = get_storage()
    url = await storage.download_url(
        resource.file.storage_key, resource.file.original_filename, resource.file.mime_type
    )
    if url is not None:
        return RedirectResponse(url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)
    data = await storage.get(resource.file.storage_key)
    ascii_name = _SAFE_INLINE.sub("_", resource.file.original_filename) or "download"
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


# ----------------------------------------------------------------------------------------------- search


@router.post("/resources/search", response_model=SearchOut)
async def search_resources(body: SearchIn, db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> SearchOut:
    await hit(SEARCH_PER_USER, str(user.user_id))
    f = body.filters
    result = await search_service.search(
        db,
        CallScope(workspace_id=user.workspace_id, user_id=user.user_id, step_key="library_search"),
        body.query,
        mode=body.mode,
        filters=search_service.SearchFilters(
            resource_ids=f.resource_ids,
            collection_id=f.collection_id,
            category_id=f.category_id,
            classification=f.classification,
            resource_type=f.resource_type,
        ),
        limit=body.limit,
        per_resource=body.per_resource,
    )
    return SearchOut(
        mode_requested=result.mode_requested,
        mode_used=result.mode_used,
        semantic_available=result.semantic_available,
        notice=result.notice,
        hits=[
            HitOut(
                segment_id=h.segment_id,
                resource_id=h.resource_id,
                resource_title=h.resource_title,
                resource_type=h.resource_type,
                ordinal=h.ordinal,
                heading_path=h.heading_path,
                page=h.page,
                char_start=h.char_start,
                char_end=h.char_end,
                text=h.text,
                score=round(h.score, 6),
                keyword_rank=h.keyword_rank,
                semantic_rank=h.semantic_rank,
            )
            for h in result.hits
        ],
    )


# --------------------------------------------------------------------------------------------- taxonomy


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:90] or "category"


@router.get("/resource-categories", response_model=list[CategoryOut])
async def list_categories(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> list[CategoryOut]:
    counts = (
        select(Resource.category_id, func.count().label("n"))
        .where(Resource.workspace_id == user.workspace_id, Resource.deleted_at.is_(None))
        .group_by(Resource.category_id)
        .subquery()
    )
    rows = await db.execute(
        select(ResourceCategory, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.category_id == ResourceCategory.id)
        .order_by(ResourceCategory.is_system.desc(), ResourceCategory.name)
    )
    return [
        CategoryOut(id=c.id, name=c.name, slug=c.slug, is_system=c.is_system, resource_count=int(n)) for c, n in rows
    ]


@router.post("/resource-categories", response_model=CategoryOut, status_code=status.HTTP_201_CREATED)
async def create_category(body: CategoryIn, db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> CategoryOut:
    name = body.name.strip()
    slug = _slugify(name)
    if await db.scalar(select(ResourceCategory.id).where(ResourceCategory.slug == slug)) is not None:
        raise Conflict("A category with this name already exists.", code="duplicate_category")
    category = ResourceCategory(workspace_id=user.workspace_id, name=name, slug=slug, is_system=False)
    db.add(category)
    await db.flush()
    return CategoryOut(id=category.id, name=category.name, slug=slug, is_system=False, resource_count=0)


async def _own_category(db: WorkspaceDb, category_id: uuid.UUID) -> ResourceCategory:
    category = await db.get(ResourceCategory, category_id)
    if category is None:
        raise NotFound("Category not found.", code="category_not_found")
    if category.is_system or category.workspace_id is None:
        raise ValidationFailed("Built-in categories cannot be changed.", code="system_category")
    return category


@router.patch("/resource-categories/{category_id}", response_model=CategoryOut)
async def rename_category(category_id: uuid.UUID, body: CategoryIn, db: WorkspaceDb) -> CategoryOut:
    category = await _own_category(db, category_id)
    category.name = body.name.strip()
    slug = _slugify(category.name)
    clash = await db.scalar(
        select(ResourceCategory.id).where(ResourceCategory.slug == slug, ResourceCategory.id != category.id)
    )
    if clash is not None:
        raise Conflict("A category with this name already exists.", code="duplicate_category")
    category.slug = slug
    await db.flush()
    count = await db.scalar(
        select(func.count()).where(Resource.category_id == category.id, Resource.deleted_at.is_(None))
    )
    return CategoryOut(id=category.id, name=category.name, slug=slug, is_system=False, resource_count=int(count or 0))


@router.delete("/resource-categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_category(category_id: uuid.UUID, db: WorkspaceDb) -> Response:
    await db.delete(await _own_category(db, category_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/resource-tags", response_model=list[TagOut])
async def list_tags(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> list[TagOut]:
    rows = await db.execute(
        select(ResourceTag, func.count(ResourceTagLink.resource_id))
        .outerjoin(ResourceTagLink, ResourceTagLink.tag_id == ResourceTag.id)
        .where(ResourceTag.workspace_id == user.workspace_id)
        .group_by(ResourceTag.id)
        .order_by(func.lower(ResourceTag.name))
    )
    return [TagOut(id=t.id, name=t.name, resource_count=int(n)) for t, n in rows]


@router.patch("/resource-tags/{tag_id}", response_model=TagOut)
async def rename_tag(tag_id: uuid.UUID, body: TagRename, db: WorkspaceDb) -> TagOut:
    tag = await db.get(ResourceTag, tag_id)
    if tag is None:
        raise NotFound("Tag not found.", code="tag_not_found")
    tag.name = re.sub(r"\s+", " ", body.name.strip())
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as exc:
        raise Conflict("A tag with this name already exists.", code="duplicate_tag") from exc
    count = await db.scalar(select(func.count()).where(ResourceTagLink.tag_id == tag.id))
    return TagOut(id=tag.id, name=tag.name, resource_count=int(count or 0))


@router.delete("/resource-tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tag(tag_id: uuid.UUID, db: WorkspaceDb) -> Response:
    tag = await db.get(ResourceTag, tag_id)
    if tag is None:
        raise NotFound("Tag not found.", code="tag_not_found")
    await db.delete(tag)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _collection_out(db: WorkspaceDb, c: ResourceCollection) -> CollectionOut:
    count = await db.scalar(
        select(func.count())
        .select_from(ResourceCollectionItem)
        .join(Resource, Resource.id == ResourceCollectionItem.resource_id)
        .where(ResourceCollectionItem.collection_id == c.id, Resource.deleted_at.is_(None))
    )
    return CollectionOut(
        id=c.id, name=c.name, description=c.description, parent_id=c.parent_id, resource_count=int(count or 0)
    )


async def _check_parent(db: WorkspaceDb, collection_id: uuid.UUID | None, parent_id: uuid.UUID | None) -> None:
    """The parent must exist in this workspace and must not create a cycle."""
    seen: set[uuid.UUID] = set()
    current = parent_id
    depth = 0
    while current is not None:
        if current == collection_id or current in seen or depth > 10:
            raise ValidationFailed(
                "Collections cannot be nested inside themselves or more than 10 levels deep.", code="invalid_parent"
            )
        parent = await db.get(ResourceCollection, current)
        if parent is None:
            raise ValidationFailed("Unknown parent collection.", code="invalid_parent")
        seen.add(current)
        current = parent.parent_id
        depth += 1


@router.get("/resource-collections", response_model=list[CollectionOut])
async def list_collections(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> list[CollectionOut]:
    rows = await db.scalars(
        select(ResourceCollection)
        .where(ResourceCollection.workspace_id == user.workspace_id)
        .order_by(func.lower(ResourceCollection.name))
    )
    return [await _collection_out(db, c) for c in rows]


@router.post("/resource-collections", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
async def create_collection(
    body: CollectionIn, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> CollectionOut:
    await _check_parent(db, None, body.parent_id)
    collection = ResourceCollection(
        workspace_id=user.workspace_id, name=body.name.strip(), description=body.description, parent_id=body.parent_id
    )
    db.add(collection)
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as exc:
        raise Conflict("A collection with this name already exists here.", code="duplicate_collection") from exc
    return await _collection_out(db, collection)


@router.patch("/resource-collections/{collection_id}", response_model=CollectionOut)
async def update_collection(collection_id: uuid.UUID, body: CollectionUpdate, db: WorkspaceDb) -> CollectionOut:
    collection = await db.get(ResourceCollection, collection_id)
    if collection is None:
        raise NotFound("Collection not found.", code="collection_not_found")
    changes = body.model_dump(exclude_unset=True)
    if "parent_id" in changes:
        await _check_parent(db, collection.id, body.parent_id)
        collection.parent_id = body.parent_id
    if body.name is not None:
        collection.name = body.name.strip()
    if "description" in changes:
        collection.description = body.description
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as exc:
        raise Conflict("A collection with this name already exists here.", code="duplicate_collection") from exc
    return await _collection_out(db, collection)


@router.delete("/resource-collections/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection(collection_id: uuid.UUID, db: WorkspaceDb) -> Response:
    collection = await db.get(ResourceCollection, collection_id)
    if collection is None:
        raise NotFound("Collection not found.", code="collection_not_found")
    await db.delete(collection)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/resource-collections/{collection_id}/items", response_model=CollectionOut)
async def add_collection_items(
    collection_id: uuid.UUID, body: CollectionItemsIn, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> CollectionOut:
    collection = await db.get(ResourceCollection, collection_id)
    if collection is None:
        raise NotFound("Collection not found.", code="collection_not_found")
    ids = list(dict.fromkeys(body.resource_ids))
    found = set(await db.scalars(select(Resource.id).where(Resource.id.in_(ids), Resource.deleted_at.is_(None))))
    if found != set(ids):
        raise NotFound("Resource not found.", code="resource_not_found")
    existing = set(
        await db.scalars(
            select(ResourceCollectionItem.resource_id).where(
                ResourceCollectionItem.collection_id == collection.id, ResourceCollectionItem.resource_id.in_(ids)
            )
        )
    )
    db.add_all(
        ResourceCollectionItem(collection_id=collection.id, resource_id=rid, workspace_id=user.workspace_id)
        for rid in ids
        if rid not in existing
    )
    await db.flush()
    return await _collection_out(db, collection)


@router.delete("/resource-collections/{collection_id}/items/{resource_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_collection_item(collection_id: uuid.UUID, resource_id: uuid.UUID, db: WorkspaceDb) -> Response:
    item = await db.get(ResourceCollectionItem, (collection_id, resource_id))
    if item is None:
        raise NotFound("This resource is not in the collection.", code="not_in_collection")
    await db.delete(item)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
