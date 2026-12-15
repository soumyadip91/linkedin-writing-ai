"""Writing DNA API: sample files (`/documents`), samples, analysis, profile, overrides, versions, test, export.

Ownership is enforced by row-level security on every query (the session is scoped to the caller's
workspace), so another workspace's IDs resolve to 404, never 403.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select

from app.ai.registry import embeddings_configured
from app.api.deps import WorkspaceDb, client_info, current_user, require_verified_email
from app.core.config import get_settings
from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.rate_limit import Limit, hit
from app.core.security import verify_password
from app.domain.accounts.service import CurrentUser
from app.domain.audit.service import record
from app.domain.dna import service
from app.domain.dna.brief import EffectiveObservation, compile_brief, effective
from app.domain.jobs.service import create_job, dispatch
from app.domain.resources.classify import ai_available
from app.domain.resources.files import UploadRejected, sniff
from app.domain.storage import get_storage
from app.models import User
from app.models.dna import (
    CONTENT_TYPES,
    LAYERS,
    PREFERENCE_KINDS,
    DnaObservation,
    DnaObservationOverride,
    UploadedDocument,
    UserWritingPreference,
    WritingDnaProfile,
    WritingDnaVersion,
    WritingExample,
)
from app.models.resources import Resource

router = APIRouter(tags=["writing-dna"])

INGEST_PER_USER = Limit("dna_ingest", 120, 3600)
ANALYZE_PER_USER = Limit("dna_analyze", 10, 3600)
TEST_PER_USER = Limit("dna_test", 30, 3600)
DELETE_ATTEMPTS = Limit("dna_delete", 5, 900, fail_closed=True)
MAX_FILES = 10
MULTIPART_OVERHEAD = 64 * 1024

ContentType = Literal["linkedin_post", "linkedin_article", "newsletter", "blog_post", "email", "other"]
Authorship = Literal["me", "co_written", "ai_assisted"]
PreferenceKind = Literal["banned_phrase", "formatting_rule", "preference", "content_rule"]
assert set(ContentType.__args__) == set(CONTENT_TYPES)  # type: ignore[attr-defined]
assert set(PreferenceKind.__args__) == set(PREFERENCE_KINDS)  # type: ignore[attr-defined]


# --------------------------------------------------------------------------------------------- schemas


class DocumentOut(BaseModel):
    id: uuid.UUID
    filename: str
    mime_type: str
    size_bytes: int
    content_type: str
    authorship: str
    topic: str | None
    status: str
    error_code: str | None
    error_message: str | None
    sample_ids: list[uuid.UUID]
    created_at: datetime


class DocumentRejected(BaseModel):
    filename: str
    code: str
    message: str


class DocumentsCreated(BaseModel):
    documents: list[DocumentOut]
    rejected: list[DocumentRejected]
    job_ids: list[uuid.UUID]


class QuoteSpan(BaseModel):
    start: int
    end: int
    kind: str


class SampleSummary(BaseModel):
    id: uuid.UUID
    title: str
    content_type: str
    topic: str | None
    authorship: str
    written_at: date | None
    word_count: int
    own_word_count: int
    quoted_span_count: int
    included_in_analysis: bool
    is_representative: bool
    status: str
    error_code: str | None
    error_message: str | None
    uploaded_document_id: uuid.UUID | None
    source_resource_id: uuid.UUID | None
    semantic_indexed: bool
    created_at: datetime
    updated_at: datetime


class SampleDetail(SampleSummary):
    body: str
    quote_spans: list[QuoteSpan]
    segment_count: int


class SamplePage(BaseModel):
    items: list[SampleSummary]
    total: int
    limit: int
    offset: int


class SampleIn(BaseModel):
    title: str | None = Field(None, max_length=300)
    body: str = Field(min_length=1, max_length=200_000)
    content_type: ContentType = "linkedin_post"
    authorship: Authorship = "me"
    topic: str | None = Field(None, max_length=200)
    written_at: date | None = None
    included_in_analysis: bool | None = None


class SampleUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    body: str | None = Field(None, min_length=1, max_length=200_000)
    content_type: ContentType | None = None
    authorship: Authorship | None = None
    topic: str | None = Field(None, max_length=200)
    written_at: date | None = None
    included_in_analysis: bool | None = None
    is_representative: bool | None = None


class SampleCreated(BaseModel):
    sample: SampleDetail
    job_id: uuid.UUID


class ImportResourceIn(BaseModel):
    resource_id: uuid.UUID
    content_type: ContentType = "linkedin_post"
    authorship: Authorship = "me"
    topic: str | None = Field(None, max_length=200)
    written_at: date | None = None


class EvidenceOut(BaseModel):
    example_id: str
    kind: str
    quote: str | None = None
    char_start: int | None = None
    char_end: int | None = None
    metric: str | None = None
    value: float | None = None
    sample_title: str | None = None
    sample_available: bool = True


class ObservationOut(BaseModel):
    id: str
    layer: str
    key: str
    statement: str
    observed_statement: str
    classification: str
    confidence: str
    support_count: int
    sample_count: int
    source: str
    evidence: list[EvidenceOut]
    metrics: dict[str, Any] | None
    applies_to: list[str]
    override: str | None
    override_reason: str | None
    applied: bool
    not_applied_reason: str | None


class DnaPreferenceOut(BaseModel):
    id: str
    kind: str
    value: str
    source: str


class SampleStatsOut(BaseModel):
    samples: int
    words: int
    content_types: list[str]
    excluded: int
    pending: int
    status: str
    next_requirements: list[str]


class AnalysisOut(BaseModel):
    state: str
    job_id: uuid.UUID | None
    progress_pct: int | None
    message: str | None
    error_code: str | None
    error_message: str | None
    last_analyzed_at: datetime | None


class VersionSummary(BaseModel):
    id: uuid.UUID
    version_number: int
    status: str
    trigger: str
    sample_count: int
    observation_count: int
    llm: str | None
    created_at: datetime


class BriefOut(BaseModel):
    text: str
    token_estimate: int
    applied_keys: list[str]
    omitted_keys: list[str]


class PositionOut(BaseModel):
    example_id: str
    sample_title: str | None
    written_at: str | None
    topic: str
    stance: str
    evidence: EvidenceOut


class DnaProfileOut(BaseModel):
    status: str
    sample_stats: SampleStatsOut
    analysis: AnalysisOut
    version: VersionSummary | None
    quality: dict[str, Any] | None
    observations: list[ObservationOut]
    preferences: list[DnaPreferenceOut]
    single_content_type: bool
    use_past_positions: bool
    positions: list[PositionOut]
    brief: BriefOut


class DnaPreferenceIn(BaseModel):
    kind: PreferenceKind
    value: str = Field(min_length=1, max_length=300)


class DnaProfileUpdate(BaseModel):
    preferences: list[DnaPreferenceIn] | None = Field(None, max_length=200)
    single_content_type: bool | None = None
    use_past_positions: bool | None = None


class OverrideIn(BaseModel):
    action: Literal["accept", "reject", "edit"] | None
    edited_statement: str | None = Field(None, max_length=1000)
    reason: str | None = Field(None, max_length=500)


class ObservationChange(BaseModel):
    key: str
    layer: str
    changes: dict[str, dict[str, Any]]


class CompareOut(BaseModel):
    from_version: int
    to_version: int
    status: dict[str, str]
    samples_added: list[str]
    samples_removed: list[str]
    observations_added: list[dict[str, Any]]
    observations_removed: list[dict[str, Any]]
    observations_changed: list[ObservationChange]
    stylometry_changed: list[dict[str, Any]]


class JobAccepted(BaseModel):
    job_id: uuid.UUID


class VersionDetail(VersionSummary):
    sample_ids: list[uuid.UUID]
    model_info: dict[str, Any]
    quality: dict[str, Any]
    stylometry: dict[str, Any]
    observations: list[ObservationOut]


class TestIn(BaseModel):
    topic: str = Field(min_length=3, max_length=300)
    content_type: ContentType = "linkedin_post"
    notes: str | None = Field(None, max_length=1000)


class DeleteAllIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class OptionsOut(BaseModel):
    content_types: list[str]
    authorship: list[str]
    layers: list[str]
    preference_kinds: list[str]
    thresholds: dict[str, int]
    llm_configured: bool
    embeddings_configured: bool
    max_sample_chars: int
    upload_max_bytes: int


# --------------------------------------------------------------------------------------------- helpers


async def _dispatch_after_commit(jobs: list[tuple[uuid.UUID, str]]) -> None:
    await dispatch(jobs)


def _sample_summary(e: WritingExample) -> dict[str, Any]:
    return {
        "id": e.id,
        "title": e.title,
        "content_type": e.content_type,
        "topic": e.topic,
        "authorship": e.authorship,
        "written_at": e.written_at,
        "word_count": e.word_count,
        "own_word_count": e.own_word_count,
        "quoted_span_count": len(e.quote_spans or []),
        "included_in_analysis": e.included_in_analysis,
        "is_representative": e.is_representative,
        "status": e.status,
        "error_code": e.error_code,
        "error_message": e.error_message,
        "uploaded_document_id": e.uploaded_document_id,
        "source_resource_id": e.source_resource_id,
        "semantic_indexed": e.embedding_model is not None,
        "created_at": e.created_at,
        "updated_at": e.updated_at,
    }


def _sample_detail(e: WritingExample) -> SampleDetail:
    return SampleDetail(
        **_sample_summary(e),
        body=e.body,
        quote_spans=[QuoteSpan(**s) for s in e.quote_spans or []],
        segment_count=e.segment_count,
    )


async def _document_out(db: WorkspaceDb, d: UploadedDocument) -> DocumentOut:
    ids = list(await db.scalars(select(WritingExample.id).where(WritingExample.uploaded_document_id == d.id)))
    return DocumentOut(
        id=d.id,
        filename=d.filename,
        mime_type=d.mime_type,
        size_bytes=d.size_bytes,
        content_type=d.content_type,
        authorship=d.authorship,
        topic=d.topic,
        status=d.status,
        error_code=d.error_code,
        error_message=d.error_message,
        sample_ids=ids,
        created_at=d.created_at,
    )


async def _titles(db: WorkspaceDb) -> dict[str, str]:
    return {str(i): t for i, t in (await db.execute(select(WritingExample.id, WritingExample.title))).all()}


def _evidence(items: list[dict[str, Any]], titles: dict[str, str]) -> list[EvidenceOut]:
    out = []
    for item in items:
        eid = str(item.get("example_id"))
        out.append(
            EvidenceOut(
                example_id=eid,
                kind=str(item.get("kind", "quote")),
                quote=item.get("quote"),
                char_start=item.get("char_start"),
                char_end=item.get("char_end"),
                metric=item.get("metric"),
                value=item.get("value"),
                sample_title=titles.get(eid),
                sample_available=eid in titles,
            )
        )
    return out


def _observation_out(o: EffectiveObservation, titles: dict[str, str]) -> ObservationOut:
    return ObservationOut(
        id=o.id,
        layer=o.layer,
        key=o.key,
        statement=o.statement,
        observed_statement=o.observed_statement,
        classification=o.classification,
        confidence=o.confidence,
        support_count=o.support_count,
        sample_count=o.sample_count,
        source=o.source,
        evidence=_evidence(o.evidence, titles),
        metrics=o.metrics,
        applies_to=o.applies_to,
        override=o.override,
        override_reason=o.override_reason,
        applied=o.applied,
        not_applied_reason=o.not_applied_reason,
    )


async def _version_summary(db: WorkspaceDb, v: WritingDnaVersion) -> VersionSummary:
    count = await db.scalar(select(func.count()).select_from(DnaObservation).where(DnaObservation.version_id == v.id))
    return VersionSummary(
        id=v.id,
        version_number=v.version_number,
        status=v.status,
        trigger=v.trigger,
        sample_count=len(v.sample_ids),
        observation_count=int(count or 0),
        llm=(v.model_info or {}).get("llm"),
        created_at=v.created_at,
    )


async def _profile_out(db: WorkspaceDb, profile: WritingDnaProfile) -> DnaProfileOut:
    stats = await service.sample_stats(db, profile)
    state, job = await service.analysis_state(db, profile)
    version, eff = await service.effective_profile(db, profile)
    titles = await _titles(db)
    brief = compile_brief(eff)
    positions: list[PositionOut] = []
    if version is not None:
        for p in (version.snapshot or {}).get("positions", []):
            ev = _evidence([p["evidence"]], titles)[0]
            positions.append(
                PositionOut(
                    example_id=p["example_id"],
                    sample_title=titles.get(p["example_id"]),
                    written_at=p.get("written_at"),
                    topic=p["topic"],
                    stance=p["stance"],
                    evidence=ev,
                )
            )
    return DnaProfileOut(
        status=version.status if version is not None else "insufficient",
        sample_stats=SampleStatsOut(**stats.as_dict()),
        analysis=AnalysisOut(
            state=state,
            job_id=profile.analysis_job_id,
            progress_pct=job.progress_pct if job is not None else None,
            message=job.message if job is not None and state in ("queued", "running") else None,
            error_code=(profile.last_error_code or (job.error_code if job else None)) if state == "failed" else None,
            error_message=(profile.last_error_message or (job.error_message if job else None))
            if state == "failed"
            else None,
            last_analyzed_at=profile.last_analyzed_at,
        ),
        version=await _version_summary(db, version) if version is not None else None,
        quality=version.quality if version is not None else None,
        observations=[_observation_out(o, titles) for o in eff.observations],
        preferences=[DnaPreferenceOut(id=p.id, kind=p.kind, value=p.value, source=p.source) for p in eff.preferences],
        single_content_type=profile.single_content_type,
        use_past_positions=profile.use_past_positions,
        positions=positions,
        brief=BriefOut(
            text=brief.text,
            token_estimate=brief.token_estimate,
            applied_keys=brief.applied_keys,
            omitted_keys=brief.omitted_keys,
        ),
    )


# ------------------------------------------------------------------------------------------- documents


async def _documents_size_guard(request: Request) -> None:
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        raise LengthRequired("Uploads must declare their size.")
    if int(length) > get_settings().upload_max_bytes * MAX_FILES + MULTIPART_OVERHEAD:
        raise PayloadTooLarge("The upload is too large.")


class LengthRequired(AppError):
    status_code = 411
    code = "length_required"
    title = "Length required"


class PayloadTooLarge(AppError):
    status_code = 413
    code = "file_too_large"
    title = "File too large"


@router.post(
    "/documents/upload",
    response_model=DocumentsCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_documents_size_guard)],
)
async def upload_documents(
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    files: Annotated[list[UploadFile], File()],
    content_type: Annotated[ContentType, Form()] = "linkedin_post",
    authorship: Annotated[Authorship, Form()] = "me",
    topic: Annotated[str | None, Form(max_length=200)] = None,
    user: CurrentUser = Depends(require_verified_email),
) -> DocumentsCreated:
    await hit(INGEST_PER_USER, str(user.user_id))
    if not files or len(files) > MAX_FILES:
        raise ValidationFailed(f"Upload between 1 and {MAX_FILES} files at a time.", code="invalid_file_count")
    limit = get_settings().upload_max_bytes
    created: list[UploadedDocument] = []
    rejected: list[DocumentRejected] = []
    jobs: list[tuple[uuid.UUID, str]] = []
    for upload in files:
        name = upload.filename or "upload"
        data = await upload.read(limit + 1)
        try:
            if len(data) > limit:
                raise UploadRejected("too_large", f"Files can be at most {limit // (1024 * 1024)} MB.")
            sniffed = sniff(name, data)
            async with db.begin_nested():
                document, job = await service.create_document(
                    db,
                    user.workspace_id,
                    user.user_id,
                    filename=name,
                    data=data,
                    sniffed=sniffed,
                    content_type=content_type,
                    authorship=authorship,
                    topic=topic,
                )
        except UploadRejected as exc:
            rejected.append(DocumentRejected(filename=name[:200], code=exc.code, message=exc.message))
            continue
        except AppError as exc:
            rejected.append(
                DocumentRejected(filename=name[:200], code=exc.code or "rejected", message=exc.detail or "")
            )
            continue
        created.append(document)
        jobs.append(job)
    if not created:
        first = rejected[0]
        raise ValidationFailed(first.message, code=first.code, extra={"rejected": [r.model_dump() for r in rejected]})
    for document in created:
        await record(
            db,
            "dna.document_uploaded",
            actor_user_id=user.user_id,
            workspace_id=user.workspace_id,
            client=client_info(request),
            target_type="uploaded_document",
            target_id=str(document.id),
            metadata={"mime_type": document.mime_type, "size": document.size_bytes},
        )
    background.add_task(_dispatch_after_commit, jobs)
    return DocumentsCreated(
        documents=[await _document_out(db, d) for d in created],
        rejected=rejected,
        job_ids=[j[0] for j in jobs],
    )


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> list[DocumentOut]:
    rows = await db.scalars(select(UploadedDocument).order_by(UploadedDocument.created_at.desc()).limit(500))
    return [await _document_out(db, d) for d in rows]


async def _document(db: WorkspaceDb, document_id: uuid.UUID) -> UploadedDocument:
    document = await db.get(UploadedDocument, document_id)
    if document is None:
        raise NotFound("Document not found.", code="document_not_found")
    return document


@router.get("/documents/{document_id}", response_model=DocumentOut)
async def get_document(document_id: uuid.UUID, db: WorkspaceDb) -> DocumentOut:
    return await _document_out(db, await _document(db, document_id))


async def _delete_objects(keys: list[str]) -> None:
    storage = get_storage()
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # noqa: BLE001, S112 - an orphaned object is retried by the storage sweeper later
            continue


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(current_user),
) -> Response:
    document = await _document(db, document_id)
    key = document.storage_key
    await db.delete(document)  # derived samples, segments and embeddings cascade
    await record(
        db,
        "dna.document_deleted",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="uploaded_document",
        target_id=str(document_id),
    )
    background.add_task(_delete_objects, [key])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------------------------- samples


@router.get("/dna/options", response_model=OptionsOut)
async def dna_options(user: CurrentUser = Depends(current_user)) -> OptionsOut:
    s = get_settings()
    return OptionsOut(
        content_types=list(CONTENT_TYPES),
        authorship=["me", "co_written", "ai_assisted"],
        layers=list(LAYERS),
        preference_kinds=list(PREFERENCE_KINDS),
        thresholds={
            "min_samples": s.dna_min_samples,
            "min_words": s.dna_min_words,
            "established_samples": s.dna_established_samples,
            "established_words": s.dna_established_words,
        },
        llm_configured=ai_available(),
        embeddings_configured=embeddings_configured(),
        max_sample_chars=s.dna_sample_max_chars,
        upload_max_bytes=s.upload_max_bytes,
    )


@router.get("/dna/samples", response_model=SamplePage)
async def list_samples(
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    q: Annotated[str | None, Query(max_length=200)] = None,
    content_type: ContentType | None = None,
    included: bool | None = None,
    sample_status: Annotated[Literal["pending", "processing", "ready", "failed"] | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SamplePage:
    query = select(WritingExample)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(
            or_(
                WritingExample.title.ilike(f"%{escaped}%", escape="\\"),
                WritingExample.topic.ilike(f"%{escaped}%", escape="\\"),
            )
        )
    if content_type:
        query = query.where(WritingExample.content_type == content_type)
    if included is not None:
        query = query.where(WritingExample.included_in_analysis.is_(included))
    if sample_status:
        query = query.where(WritingExample.status == sample_status)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await db.scalars(
        query.order_by(WritingExample.created_at.desc(), WritingExample.id).limit(limit).offset(offset)
    )
    return SamplePage(
        items=[SampleSummary(**_sample_summary(e)) for e in rows], total=int(total or 0), limit=limit, offset=offset
    )


@router.post("/dna/samples", response_model=SampleCreated, status_code=status.HTTP_201_CREATED)
async def create_sample(
    body: SampleIn,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> SampleCreated:
    await hit(INGEST_PER_USER, str(user.user_id))
    example = await service.create_sample(
        db,
        user.workspace_id,
        user.user_id,
        body=body.body,
        fields=service.SampleFields(
            title=body.title,
            content_type=body.content_type,
            authorship=body.authorship,
            topic=body.topic,
            written_at=body.written_at,
            included_in_analysis=body.included_in_analysis,
        ),
    )
    job = await service.queue_sample_processing(db, example, user.user_id)
    await record(
        db,
        "dna.sample_created",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="writing_example",
        target_id=str(example.id),
        metadata={"source": "paste", "authorship": example.authorship, "words": example.word_count},
    )
    background.add_task(_dispatch_after_commit, [job])
    await db.refresh(example)
    return SampleCreated(sample=_sample_detail(example), job_id=job[0])


@router.post("/dna/samples/import-resource", response_model=SampleCreated, status_code=status.HTTP_201_CREATED)
async def import_resource_sample(
    body: ImportResourceIn,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> SampleCreated:
    """Copy a library resource into the DNA corpus. This is the only path from Resources to the profile, and
    it is an explicit user action on a resource the user confirmed as a personal writing sample."""
    await hit(INGEST_PER_USER, str(user.user_id))
    resource = await db.get(Resource, body.resource_id)
    if resource is None or resource.deleted_at is not None:
        raise NotFound("Resource not found.", code="resource_not_found")
    if not (resource.classification_confirmed and "personal_writing_sample" in resource.usage_classifications):
        raise ValidationFailed(
            "Only resources you confirmed as a personal writing sample can be imported.",
            code="not_a_personal_sample",
        )
    if resource.processing_status not in ("ready", "embedding", "failed") or not resource.extracted_text_key:
        raise Conflict("This resource has no extracted text yet.", code="resource_not_ready")
    text = (await get_storage().get(resource.extracted_text_key)).decode("utf-8", errors="replace")
    example = await service.create_sample(
        db,
        user.workspace_id,
        user.user_id,
        body=text,
        fields=service.SampleFields(
            title=resource.title,
            content_type=body.content_type,
            authorship=body.authorship,
            topic=body.topic,
            written_at=body.written_at,
        ),
        source_resource_id=resource.id,
    )
    job = await service.queue_sample_processing(db, example, user.user_id)
    await record(
        db,
        "dna.sample_created",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="writing_example",
        target_id=str(example.id),
        metadata={"source": "resource", "resource_id": str(resource.id)},
    )
    background.add_task(_dispatch_after_commit, [job])
    await db.refresh(example)
    return SampleCreated(sample=_sample_detail(example), job_id=job[0])


@router.get("/dna/samples/{sample_id}", response_model=SampleDetail)
async def get_sample(sample_id: uuid.UUID, db: WorkspaceDb) -> SampleDetail:
    return _sample_detail(await service.get_sample(db, sample_id))


@router.patch("/dna/samples/{sample_id}", response_model=SampleDetail)
async def update_sample(
    sample_id: uuid.UUID,
    body: SampleUpdate,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(current_user),
) -> SampleDetail:
    example = await service.get_sample(db, sample_id)
    changes = body.model_dump(exclude_unset=True)
    changed = await service.update_sample(db, example, changes)
    if "body" in changed:
        job = await service.queue_sample_processing(db, example, user.user_id)
        background.add_task(_dispatch_after_commit, [job])
    await db.flush()
    await db.refresh(example)
    return _sample_detail(example)


@router.post("/dna/samples/{sample_id}/reprocess", response_model=JobAccepted)
async def reprocess_sample(
    sample_id: uuid.UUID, db: WorkspaceDb, background: BackgroundTasks, user: CurrentUser = Depends(current_user)
) -> JobAccepted:
    await hit(INGEST_PER_USER, str(user.user_id))
    example = await service.get_sample(db, sample_id)
    example.status = "pending"
    job = await service.queue_sample_processing(db, example, user.user_id)
    background.add_task(_dispatch_after_commit, [job])
    return JobAccepted(job_id=job[0])


@router.delete("/dna/samples/{sample_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_sample(
    sample_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> Response:
    """Hard delete (segments and embeddings cascade). Existing versions keep the sample id as history and the
    profile marks the evidence as from a removed sample."""
    example = await service.get_sample(db, sample_id)
    await db.delete(example)
    await record(
        db,
        "dna.sample_deleted",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="writing_example",
        target_id=str(sample_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------------------- profile + analysis


@router.get("/dna/profile", response_model=DnaProfileOut)
async def get_profile(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> DnaProfileOut:
    profile = await service.get_or_create_profile(db, user.workspace_id)
    return await _profile_out(db, profile)


@router.put("/dna/profile", response_model=DnaProfileOut)
async def update_profile(
    body: DnaProfileUpdate, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> DnaProfileOut:
    profile = await service.get_or_create_profile(db, user.workspace_id)
    changed: list[str] = []
    if body.preferences is not None:
        await service.replace_preferences(db, user.workspace_id, [(p.kind, p.value) for p in body.preferences])
        changed.append("preferences")
    for name in ("single_content_type", "use_past_positions"):
        value = getattr(body, name)
        if value is not None and value != getattr(profile, name):
            setattr(profile, name, value)
            changed.append(name)
    if changed:
        await record(
            db,
            "dna.profile_updated",
            actor_user_id=user.user_id,
            workspace_id=user.workspace_id,
            client=client_info(request),
            target_type="writing_dna_profile",
            target_id=str(profile.id),
            metadata={"fields": changed},
        )
    await db.flush()
    return await _profile_out(db, profile)


async def _queue_analysis(
    db: WorkspaceDb, user: CurrentUser, request: Request, *, reanalyze: bool
) -> tuple[JobAccepted, tuple[uuid.UUID, str]]:
    await hit(ANALYZE_PER_USER, str(user.user_id))
    profile = await db.scalar(
        select(WritingDnaProfile).where(WritingDnaProfile.workspace_id == user.workspace_id).with_for_update()
    )
    if profile is None:
        profile = await service.get_or_create_profile(db, user.workspace_id)
    state, _ = await service.analysis_state(db, profile)
    if state in ("queued", "running"):
        raise Conflict("An analysis is already in progress.", code="analysis_in_progress")
    if reanalyze and profile.current_version_id is None:
        raise Conflict("There is no profile yet. Run the first analysis.", code="no_profile")
    if not reanalyze and profile.current_version_id is not None:
        raise Conflict("A profile already exists. Use reanalyze to create a new version.", code="profile_exists")
    stats = await service.sample_stats(db, profile)
    if stats.status == "insufficient":
        raise ValidationFailed(
            " ".join(stats.next_requirements) or "Not enough samples to analyse.",
            code="insufficient_samples",
            extra={"sample_stats": stats.as_dict()},
        )
    job = await create_job(
        db,
        job_type=service.ANALYZE,
        queue="ai",
        workspace_id=user.workspace_id,
        created_by=user.user_id,
        payload={"trigger": "reanalysis" if reanalyze else "initial"},
        max_attempts=3,
    )
    profile.analysis_state = "queued"
    profile.analysis_job_id = job.id
    profile.last_error_code = None
    profile.last_error_message = None
    await record(
        db,
        "dna.analysis_requested",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="writing_dna_profile",
        target_id=str(profile.id),
        metadata={"reanalyze": reanalyze, "samples": stats.samples},
    )
    return JobAccepted(job_id=job.id), (job.id, job.queue)


@router.post("/dna/analyze", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def analyze(
    request: Request, db: WorkspaceDb, background: BackgroundTasks, user: CurrentUser = Depends(require_verified_email)
) -> JobAccepted:
    out, job = await _queue_analysis(db, user, request, reanalyze=False)
    background.add_task(_dispatch_after_commit, [job])
    return out


@router.post("/dna/reanalyze", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def reanalyze(
    request: Request, db: WorkspaceDb, background: BackgroundTasks, user: CurrentUser = Depends(require_verified_email)
) -> JobAccepted:
    out, job = await _queue_analysis(db, user, request, reanalyze=True)
    background.add_task(_dispatch_after_commit, [job])
    return out


@router.put("/dna/observations/{key}", response_model=ObservationOut)
async def override_observation(
    key: str, body: OverrideIn, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> ObservationOut:
    profile = await service.get_or_create_profile(db, user.workspace_id)
    if profile.current_version_id is None or (
        await db.scalar(
            select(DnaObservation.id).where(
                DnaObservation.version_id == profile.current_version_id, DnaObservation.key == key
            )
        )
        is None
    ):
        raise NotFound("Observation not found in the current profile.", code="observation_not_found")
    await service.set_override(
        db, user.workspace_id, user.user_id, key, body.action, body.edited_statement, body.reason
    )
    await record(
        db,
        "dna.observation_overridden",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="dna_observation",
        target_id=key,
        metadata={"action": body.action},
    )
    await db.flush()
    _, eff = await service.effective_profile(db, profile)
    titles = await _titles(db)
    match = next(o for o in eff.observations if o.key == key)
    return _observation_out(match, titles)


# ------------------------------------------------------------------------------------------------ versions


@router.get("/dna/versions", response_model=list[VersionSummary])
async def list_versions(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> list[VersionSummary]:
    rows = await db.scalars(select(WritingDnaVersion).order_by(WritingDnaVersion.version_number.desc()))
    return [await _version_summary(db, v) for v in rows]


@router.get("/dna/versions/compare", response_model=CompareOut)
async def compare_versions(
    db: WorkspaceDb, a: uuid.UUID, b: uuid.UUID, user: CurrentUser = Depends(current_user)
) -> dict[str, Any]:
    va, vb = await service.get_version(db, a), await service.get_version(db, b)
    return service.compare_versions(
        va, await service.version_observations(db, va.id), vb, await service.version_observations(db, vb.id)
    )


@router.get("/dna/versions/{version_id}", response_model=VersionDetail)
async def get_version(version_id: uuid.UUID, db: WorkspaceDb) -> VersionDetail:
    v = await service.get_version(db, version_id)
    summary = await _version_summary(db, v)
    observations = [service.observation_dict(o) for o in await service.version_observations(db, v.id)]
    eff = effective(v.status, observations, await service.overrides_by_key(db), [])
    titles = await _titles(db)
    return VersionDetail(
        **summary.model_dump(),
        sample_ids=v.sample_ids,
        model_info=v.model_info,
        quality=v.quality,
        stylometry=v.stylometry,
        observations=[_observation_out(o, titles) for o in eff.observations],
    )


# ---------------------------------------------------------------------------------------------- test


@router.post("/dna/test", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def request_profile_test(
    body: TestIn, db: WorkspaceDb, background: BackgroundTasks, user: CurrentUser = Depends(require_verified_email)
) -> JobAccepted:
    await hit(TEST_PER_USER, str(user.user_id))
    if not ai_available():
        raise ValidationFailed("Text generation is not configured (ANTHROPIC_API_KEY).", code="ai_not_configured")
    profile = await service.get_or_create_profile(db, user.workspace_id)
    if profile.current_version_id is None:
        raise Conflict("Analyse your samples before testing the profile.", code="no_profile")
    job = await create_job(
        db,
        job_type=service.TEST,
        queue="ai",
        workspace_id=user.workspace_id,
        created_by=user.user_id,
        payload={"topic": body.topic, "content_type": body.content_type, "notes": body.notes or ""},
        max_attempts=2,
    )
    background.add_task(_dispatch_after_commit, [(job.id, job.queue)])
    return JobAccepted(job_id=job.id)


# -------------------------------------------------------------------------------------- export + delete


def _markdown(profile: DnaProfileOut, samples: list[WritingExample]) -> str:
    lines = ["# Writing DNA export", ""]
    lines.append(f"- Status: {profile.status}")
    if profile.version:
        lines.append(f"- Version: {profile.version.version_number} ({profile.version.created_at:%Y-%m-%d})")
    lines.append(f"- Samples analysed: {profile.sample_stats.samples} ({profile.sample_stats.words} words)")
    lines.append("")
    if profile.preferences:
        lines += ["## Explicit preferences", ""]
        lines += [f"- {p.kind.replace('_', ' ')}: {p.value}" for p in profile.preferences]
        lines.append("")
    current_layer = None
    for o in profile.observations:
        if o.layer != current_layer:
            lines += ["", f"## {o.layer.capitalize()}", ""]
            current_layer = o.layer
        flags = [
            o.classification.replace("_", " "),
            f"{o.confidence} confidence",
            f"{o.support_count}/{o.sample_count} samples",
        ]
        if o.override:
            flags.append(f"you {o.override}ed" if o.override != "reject" else "you rejected")
        lines.append(f"- **{o.statement}** ({', '.join(flags)})")
        for ev in o.evidence:
            if ev.quote:
                lines.append(f'  - "{ev.quote}" ({ev.sample_title or "removed sample"})')
    if profile.brief.text:
        lines += ["", "## Compiled style brief", "", profile.brief.text]
    lines += ["", "## Samples", ""]
    lines += [f"- {s.title} ({s.content_type}, {s.word_count} words, authorship: {s.authorship})" for s in samples]
    return "\n".join(lines) + "\n"


@router.get("/dna/export", response_model=None)
async def export_dna(
    request: Request,
    db: WorkspaceDb,
    user: CurrentUser = Depends(current_user),
    export_format: Annotated[Literal["json", "markdown"], Query(alias="format")] = "json",
) -> Response:
    profile = await service.get_or_create_profile(db, user.workspace_id)
    out = await _profile_out(db, profile)
    samples = list(await db.scalars(select(WritingExample).order_by(WritingExample.created_at)))
    overrides = await service.overrides_by_key(db)
    versions = [v.model_dump(mode="json") for v in await list_versions(db, user)]
    await record(
        db,
        "dna.exported",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        metadata={"format": export_format},
    )
    stamp = datetime.now().strftime("%Y%m%d")
    if export_format == "markdown":
        return Response(
            _markdown(out, samples),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="writing-dna-{stamp}.md"',
                "X-Content-Type-Options": "nosniff",
            },
        )
    payload = {
        "exported_at": datetime.now().isoformat(),
        "profile": out.model_dump(mode="json"),
        "overrides": overrides,
        "versions": versions,
        "samples": [
            {
                **SampleSummary(**_sample_summary(s)).model_dump(mode="json"),
                "body": s.body,
                "quote_spans": s.quote_spans,
            }
            for s in samples
        ],
    }
    return Response(
        json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="writing-dna-{stamp}.json"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/dna", status_code=status.HTTP_204_NO_CONTENT)
async def delete_all_dna(
    body: DeleteAllIn,
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(current_user),
) -> Response:
    """Delete every DNA record of the workspace. Requires the account password (re-authentication)."""
    await hit(DELETE_ATTEMPTS, str(user.user_id))
    account = await db.get(User, user.user_id)
    if account is None or not verify_password(account.password_hash, body.password):
        raise ValidationFailed("Your password is incorrect.", code="invalid_password")
    keys = list(await db.scalars(select(UploadedDocument.storage_key)))
    counts = {
        "samples": int(await db.scalar(select(func.count()).select_from(WritingExample)) or 0),
        "documents": len(keys),
    }
    # Order matters: the profile cascades to versions and observations; samples cascade to segments.
    ws = user.workspace_id
    await db.execute(delete(WritingDnaProfile).where(WritingDnaProfile.workspace_id == ws))
    await db.execute(delete(WritingExample).where(WritingExample.workspace_id == ws))
    await db.execute(delete(UploadedDocument).where(UploadedDocument.workspace_id == ws))
    await db.execute(delete(DnaObservationOverride).where(DnaObservationOverride.workspace_id == ws))
    await db.execute(delete(UserWritingPreference).where(UserWritingPreference.workspace_id == ws))
    await record(
        db,
        "dna.deleted",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        metadata=counts,
    )
    background.add_task(_delete_objects, keys)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
