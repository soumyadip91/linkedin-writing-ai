"""Professional Writing Mastery API: the Skill Manager (admin) and read access to approved knowledge (users).

PWM is global knowledge, so these endpoints use a system-context session; authorization is by permission, checked
against the database on every request (`require_permission`):

* `mastery.read`: every account. Users see only approved, non-retired knowledge and active modes.
* `mastery.write`: create and edit knowledge, sources, taxonomy, modes, rubrics and golden queries; run retrieval
  tests; submit knowledge for review.
* `mastery.approve`: approve, reject, retire and reinstate knowledge; publish.

Nothing a user does elsewhere in the product writes to these tables (INTELLIGENCE.md §2.1).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select

from app.ai.metering import CallScope
from app.api.deps import SystemDb, client_info, current_user, require_permission
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.core.rate_limit import Limit, hit
from app.domain.accounts.service import CurrentUser
from app.domain.audit.service import record
from app.domain.jobs.service import create_job, dispatch
from app.intelligence.professional_mastery import service
from app.intelligence.professional_mastery.publish import (
    PUBLISH,
    next_publication_number,
    settle_stale_publications,
)
from app.intelligence.professional_mastery.retrieval import retrieve
from app.models.dna import CONTENT_TYPES
from app.models.infrastructure import BackgroundJob
from app.models.mastery import (
    KnowledgeItem,
    KnowledgeItemVersion,
    KnowledgeSource,
    MasteryGoldenQuery,
    MasteryPublication,
    ProfessionalDomain,
    ProfessionalSkill,
    Rubric,
    RubricCriterion,
    WritingMode,
    WritingModeSkill,
)

router = APIRouter(prefix="/mastery", tags=["professional-mastery"])

WRITE_PER_USER = Limit("mastery_write", 600, 3600)
RETRIEVAL_TEST_PER_USER = Limit("mastery_retrieval_test", 120, 3600)
PUBLISH_PER_USER = Limit("mastery_publish", 20, 3600)

Reader = require_permission("mastery.read")
Writer = require_permission("mastery.write")
Approver = require_permission("mastery.approve")

Kind = Literal[
    "principle", "framework", "example", "editorial_rule", "research_finding", "rubric_criterion", "anti_pattern"
]
SourceType = Literal["original", "licensed", "public_domain", "cc_by", "cc_by_sa"]
Rights = Literal["owned", "licensed", "public_domain", "cc_by", "cc_by_sa"]
ItemStatus = Literal["draft", "in_review", "approved", "retired"]
ContentType = Literal["linkedin_post", "linkedin_article", "newsletter", "blog_post", "email", "other"]
assert set(ContentType.__args__) == set(CONTENT_TYPES)  # type: ignore[attr-defined]

Slug = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


# --------------------------------------------------------------------------------------------- schemas


class SkillOut(BaseModel):
    id: uuid.UUID
    domain_id: uuid.UUID
    slug: str
    name: str
    description: str
    sort_order: int
    approved_items: int
    total_items: int | None = None


class DomainOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    description: str
    sort_order: int
    skills: list[SkillOut]


class DomainIn(BaseModel):
    slug: str = Slug
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)
    sort_order: int = Field(default=0, ge=0, le=1000)


class DomainUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)
    sort_order: int = Field(default=0, ge=0, le=1000)


class SkillIn(DomainIn):
    domain_id: uuid.UUID


class VersionBody(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    principle: str = Field(min_length=10, max_length=2000)
    explanation: str = Field(min_length=10, max_length=6000)
    application: str = Field(min_length=10, max_length=4000)
    examples: list[str] = Field(default_factory=list, max_length=12)
    limitations: str = Field(default="", max_length=3000)
    source_type: SourceType = "original"
    knowledge_resource_id: uuid.UUID | None = None
    applicable_modes: list[str] = Field(default_factory=list, max_length=20)
    applicable_content_types: list[ContentType] = Field(default_factory=list, max_length=6)
    change_note: str | None = Field(default=None, max_length=1000)

    @field_validator("examples")
    @classmethod
    def _examples(cls, v: list[str]) -> list[str]:
        cleaned = [e.strip() for e in v if e and e.strip()]
        if any(len(e) > 1500 for e in cleaned):
            raise ValueError("Each example must be at most 1,500 characters.")
        return cleaned

    def as_input(self) -> service.VersionInput:
        return service.VersionInput(
            title=self.title.strip(),
            principle=self.principle.strip(),
            explanation=self.explanation.strip(),
            application=self.application.strip(),
            examples=self.examples,
            limitations=self.limitations.strip(),
            source_type=self.source_type,
            knowledge_resource_id=self.knowledge_resource_id,
            applicable_modes=sorted(set(self.applicable_modes)),
            applicable_content_types=sorted(set(self.applicable_content_types)),
            change_note=(self.change_note or "").strip() or None,
        )


class ItemCreate(VersionBody):
    skill_id: uuid.UUID
    slug: str = Field(min_length=3, max_length=120, pattern=r"^[a-z0-9]+(?:[-.][a-z0-9]+)*$")
    kind: Kind
    priority: int = Field(default=3, ge=1, le=5)


class ItemUpdate(VersionBody):
    priority: int | None = Field(default=None, ge=1, le=5)
    skill_id: uuid.UUID | None = None


class VersionOut(BaseModel):
    id: uuid.UUID
    version: int
    title: str
    principle: str
    explanation: str
    application: str
    examples: list[str]
    limitations: str
    source_type: str
    knowledge_resource_id: uuid.UUID | None
    source_title: str | None
    applicable_modes: list[str]
    applicable_content_types: list[str]
    validation_status: str
    change_note: str | None
    review_note: str | None
    created_by: uuid.UUID | None
    submitted_at: datetime | None
    reviewed_at: datetime | None
    created_at: datetime


class ItemSummary(BaseModel):
    id: uuid.UUID
    slug: str
    kind: str
    status: str
    priority: int
    domain_slug: str
    domain_name: str
    skill_id: uuid.UUID
    skill_slug: str
    skill_name: str
    title: str
    principle: str
    version: int
    version_status: str
    pending_review: bool
    updated_at: datetime


class ItemDetail(ItemSummary):
    current_version_id: uuid.UUID | None
    current: VersionOut | None
    latest: VersionOut
    can_approve_own: bool


class ItemPage(BaseModel):
    items: list[ItemSummary]
    total: int
    page: int
    page_size: int


class ReviewNote(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class RejectBody(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


class BulkApprove(BaseModel):
    item_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=2000)


class BulkResult(BaseModel):
    approved: list[uuid.UUID]
    failed: list[dict[str, str]]


class SourceIn(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    author: str | None = Field(default=None, max_length=300)
    publisher: str | None = Field(default=None, max_length=300)
    source_url: str | None = Field(default=None, max_length=2000, pattern=r"^https?://")
    rights: Rights
    rights_evidence: str = Field(min_length=10, max_length=4000)
    license_url: str | None = Field(default=None, max_length=2000, pattern=r"^https?://")
    notes: str | None = Field(default=None, max_length=4000)


class SourceOut(SourceIn):
    id: uuid.UUID
    used_by: int
    created_at: datetime


class CriterionIn(BaseModel):
    key: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(min_length=5, max_length=2000)
    guidance: str = Field(default="", max_length=2000)
    blocking: bool = False


class CriterionOut(CriterionIn):
    id: uuid.UUID
    sort_order: int


class RubricOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    description: str
    version: int
    criteria: list[CriterionOut]
    updated_at: datetime


class RubricUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)
    criteria: list[CriterionIn] = Field(min_length=1, max_length=20)


class StructureIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    steps: list[str] = Field(min_length=2, max_length=12)


class ModeSkillOut(BaseModel):
    skill_id: uuid.UUID
    ref: str
    name: str
    required: bool


class ModeOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    purpose: str
    audience_guidance: str
    objectives: list[str]
    techniques: list[str]
    structures: list[dict[str, Any]]
    editorial_requirements: list[str]
    output_format: dict[str, Any]
    active: bool
    version: int
    sort_order: int
    skills: list[ModeSkillOut]
    rubric: RubricOut
    updated_at: datetime


class ModeUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    purpose: str = Field(min_length=10, max_length=2000)
    audience_guidance: str = Field(min_length=10, max_length=2000)
    objectives: list[str] = Field(min_length=1, max_length=12)
    techniques: list[str] = Field(default_factory=list, max_length=20)
    structures: list[StructureIn] = Field(default_factory=list, max_length=10)
    editorial_requirements: list[str] = Field(default_factory=list, max_length=20)
    output_format: dict[str, dict[str, int]] = Field(default_factory=dict)
    active: bool = True
    required_skill_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    optional_skill_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class GoldenIn(BaseModel):
    query: str = Field(min_length=5, max_length=1000)
    mode_slug: str | None = Field(default=None, max_length=64)
    expected_item_slugs: list[str] = Field(min_length=1, max_length=10)
    k: int = Field(default=8, ge=1, le=20)
    active: bool = True


class GoldenOut(GoldenIn):
    id: uuid.UUID
    unknown_slugs: list[str]
    created_at: datetime


class PublicationOut(BaseModel):
    id: uuid.UUID
    number: int
    status: str
    item_count: int
    embedding_model: str | None
    blocked_reason: str | None
    regression: dict[str, Any]
    job_id: uuid.UUID | None
    job_status: str | None
    created_at: datetime
    activated_at: datetime | None


class PublishAccepted(BaseModel):
    publication_id: uuid.UUID
    job_id: uuid.UUID


class RetrievalTestIn(BaseModel):
    query: str = Field(min_length=3, max_length=2000)
    mode: str | None = Field(default=None, max_length=64)
    content_type: ContentType | None = None
    k: int = Field(default=8, ge=1, le=20)
    publication_id: uuid.UUID | None = None
    semantic: bool = True


class KnowledgeHitOut(BaseModel):
    item_id: uuid.UUID
    item_slug: str
    version: int
    kind: str
    priority: int
    title: str
    principle: str
    application: str
    domain_name: str
    skill_name: str
    score: float
    keyword_rank: int | None
    semantic_rank: int | None
    semantic_distance: float | None
    required_by_mode: bool
    reasons: list[str]


class RetrievalTestOut(BaseModel):
    publication_id: uuid.UUID | None
    publication_number: int | None
    publication_status: str | None
    mode: str | None
    semantic_used: bool
    notice: str | None
    hits: list[KnowledgeHitOut]
    mode_detail: ModeOut | None


class OverviewOut(BaseModel):
    domains: int
    skills: int
    items_by_status: dict[str, int]
    review_queue: int
    active_publication: PublicationOut | None
    unpublished_changes: bool
    can_write: bool
    can_approve: bool


# --------------------------------------------------------------------------------------------- helpers


async def _dispatch_after_commit(jobs: list[tuple[uuid.UUID, str]]) -> None:
    await dispatch(jobs)


async def _can(db: SystemDb, user: CurrentUser, code: str) -> bool:
    return await service.has_permission(db, user.user_id, code)


async def _audit(
    db: SystemDb, request: Request, user: CurrentUser, action: str, target_type: str, target_id: Any, **meta: Any
) -> None:
    await record(
        db,
        action,
        actor_user_id=user.user_id,
        workspace_id=None,
        client=client_info(request),
        target_type=target_type,
        target_id=str(target_id),
        metadata=meta,
    )


def _version_out(v: KnowledgeItemVersion, sources: dict[uuid.UUID, str]) -> VersionOut:
    return VersionOut(
        id=v.id,
        version=v.version,
        title=v.title,
        principle=v.principle,
        explanation=v.explanation,
        application=v.application,
        examples=list(v.examples or []),
        limitations=v.limitations,
        source_type=v.source_type,
        knowledge_resource_id=v.knowledge_resource_id,
        source_title=sources.get(v.knowledge_resource_id) if v.knowledge_resource_id else None,
        applicable_modes=list(v.applicable_modes or []),
        applicable_content_types=list(v.applicable_content_types or []),
        validation_status=v.validation_status,
        change_note=v.change_note,
        review_note=v.review_note,
        created_by=v.created_by,
        submitted_at=v.submitted_at,
        reviewed_at=v.reviewed_at,
        created_at=v.created_at,
    )


async def _source_titles(db: SystemDb, ids: list[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = [i for i in ids if i]
    if not wanted:
        return {}
    rows = await db.execute(select(KnowledgeSource.id, KnowledgeSource.title).where(KnowledgeSource.id.in_(wanted)))
    return {r.id: r.title for r in rows}


def _latest_versions() -> Any:
    """Subquery: the highest version number per item."""
    return (
        select(KnowledgeItemVersion.knowledge_item_id, func.max(KnowledgeItemVersion.version).label("v"))
        .group_by(KnowledgeItemVersion.knowledge_item_id)
        .subquery()
    )


def _summary(
    item: KnowledgeItem,
    shown: KnowledgeItemVersion,
    latest: KnowledgeItemVersion,
    skill: ProfessionalSkill,
    domain: ProfessionalDomain,
) -> ItemSummary:
    return ItemSummary(
        id=item.id,
        slug=item.slug,
        kind=item.kind,
        status=item.status,
        priority=item.priority,
        domain_slug=domain.slug,
        domain_name=domain.name,
        skill_id=skill.id,
        skill_slug=skill.slug,
        skill_name=skill.name,
        title=shown.title,
        principle=shown.principle,
        version=shown.version,
        version_status=shown.validation_status,
        pending_review=latest.validation_status == "in_review",
        updated_at=item.updated_at,
    )


async def _item_detail(db: SystemDb, user: CurrentUser, item: KnowledgeItem, *, admin: bool) -> ItemDetail:
    await db.refresh(item)  # server-maintained updated_at is expired after a write
    skill = await service.get_skill(db, item.skill_id)
    domain = await service.get_domain(db, skill.domain_id)
    latest = await service.latest_version(db, item.id)
    current = await db.get(KnowledgeItemVersion, item.current_version_id) if item.current_version_id else None
    if not admin:
        if current is None or item.status != "approved":
            raise NotFound("Knowledge item not found.", code="knowledge_not_found")
        latest = current
    sources = await _source_titles(
        db, [latest.knowledge_resource_id, current.knowledge_resource_id if current else None]
    )
    summary = _summary(item, latest if admin else current or latest, latest, skill, domain)
    approvers = await service.users_with_permission(db, "mastery.approve") if admin else 0
    return ItemDetail(
        **summary.model_dump(),
        current_version_id=item.current_version_id,
        current=_version_out(current, sources) if current else None,
        latest=_version_out(latest, sources),
        can_approve_own=approvers <= 1,
    )


async def _item(db: SystemDb, item_id: uuid.UUID, *, lock: bool = False) -> KnowledgeItem:
    item = await db.get(KnowledgeItem, item_id, with_for_update=lock)
    if item is None:
        raise NotFound("Knowledge item not found.", code="knowledge_not_found")
    return item


async def _rubric_out(db: SystemDb, rubric: Rubric) -> RubricOut:
    await db.refresh(rubric)
    criteria = await db.scalars(
        select(RubricCriterion).where(RubricCriterion.rubric_id == rubric.id).order_by(RubricCriterion.sort_order)
    )
    return RubricOut(
        id=rubric.id,
        slug=rubric.slug,
        name=rubric.name,
        description=rubric.description,
        version=rubric.version,
        updated_at=rubric.updated_at,
        criteria=[
            CriterionOut(
                id=c.id,
                key=c.key,
                name=c.name,
                description=c.description,
                guidance=c.guidance,
                blocking=c.blocking,
                sort_order=c.sort_order,
            )
            for c in criteria
        ],
    )


async def _mode_out(db: SystemDb, mode: WritingMode) -> ModeOut:
    await db.refresh(mode)
    rows = await db.execute(
        select(WritingModeSkill.required, ProfessionalSkill, ProfessionalDomain.slug)
        .join(ProfessionalSkill, ProfessionalSkill.id == WritingModeSkill.skill_id)
        .join(ProfessionalDomain, ProfessionalDomain.id == ProfessionalSkill.domain_id)
        .where(WritingModeSkill.mode_id == mode.id)
        .order_by(WritingModeSkill.required.desc(), ProfessionalDomain.sort_order, ProfessionalSkill.sort_order)
    )
    rubric = await db.get(Rubric, mode.rubric_id)
    assert rubric is not None
    return ModeOut(
        id=mode.id,
        slug=mode.slug,
        name=mode.name,
        purpose=mode.purpose,
        audience_guidance=mode.audience_guidance,
        objectives=list(mode.objectives),
        techniques=list(mode.techniques),
        structures=list(mode.structures),
        editorial_requirements=list(mode.editorial_requirements),
        output_format=dict(mode.output_format),
        active=mode.active,
        version=mode.version,
        sort_order=mode.sort_order,
        updated_at=mode.updated_at,
        skills=[
            ModeSkillOut(skill_id=s.id, ref=f"{d}/{s.slug}", name=s.name, required=required)
            for required, s, d in rows.all()
        ],
        rubric=await _rubric_out(db, rubric),
    )


async def _mode(db: SystemDb, slug: str) -> WritingMode:
    mode = await db.scalar(select(WritingMode).where(WritingMode.slug == slug))
    if mode is None:
        raise NotFound("Writing mode not found.", code="mode_not_found")
    return mode


async def _publication_out(db: SystemDb, p: MasteryPublication) -> PublicationOut:
    job_status = await db.scalar(select(BackgroundJob.status).where(BackgroundJob.id == p.job_id)) if p.job_id else None
    return PublicationOut(
        id=p.id,
        number=p.number,
        status=p.status,
        item_count=p.item_count,
        embedding_model=p.embedding_model,
        blocked_reason=p.blocked_reason,
        regression=dict(p.regression or {}),
        job_id=p.job_id,
        job_status=job_status,
        created_at=p.created_at,
        activated_at=p.activated_at,
    )


async def _golden_out(db: SystemDb, q: MasteryGoldenQuery) -> GoldenOut:
    known = set(await db.scalars(select(KnowledgeItem.slug).where(KnowledgeItem.slug.in_(q.expected_item_slugs))))
    return GoldenOut(
        id=q.id,
        query=q.query,
        mode_slug=q.mode_slug,
        expected_item_slugs=list(q.expected_item_slugs),
        k=q.k,
        active=q.active,
        unknown_slugs=[s for s in q.expected_item_slugs if s not in known],
        created_at=q.created_at,
    )


# --------------------------------------------------------------------------------------------- overview & taxonomy


@router.get("/overview", response_model=OverviewOut)
async def overview(db: SystemDb, user: CurrentUser = Depends(Reader)) -> OverviewOut:
    by_status = dict(
        (await db.execute(select(KnowledgeItem.status, func.count()).group_by(KnowledgeItem.status))).all()
    )
    latest = _latest_versions()
    review = await db.scalar(
        select(func.count())
        .select_from(KnowledgeItemVersion)
        .join(
            latest,
            (latest.c.knowledge_item_id == KnowledgeItemVersion.knowledge_item_id)
            & (latest.c.v == KnowledgeItemVersion.version),
        )
        .where(KnowledgeItemVersion.validation_status == "in_review")
    )
    await settle_stale_publications(db)
    active = await db.scalar(select(MasteryPublication).where(MasteryPublication.status == "active"))
    unpublished = False
    if active is not None:
        last_review = await db.scalar(
            select(func.max(KnowledgeItem.updated_at)).where(KnowledgeItem.status.in_(("approved", "retired")))
        )
        unpublished = bool(last_review and last_review > (active.activated_at or active.created_at))
    else:
        unpublished = bool(by_status.get("approved"))
    return OverviewOut(
        domains=int(await db.scalar(select(func.count()).select_from(ProfessionalDomain)) or 0),
        skills=int(await db.scalar(select(func.count()).select_from(ProfessionalSkill)) or 0),
        items_by_status={k: int(v) for k, v in by_status.items()},
        review_queue=int(review or 0),
        active_publication=await _publication_out(db, active) if active else None,
        unpublished_changes=unpublished,
        can_write=await _can(db, user, "mastery.write"),
        can_approve=await _can(db, user, "mastery.approve"),
    )


@router.get("/domains", response_model=list[DomainOut])
async def list_domains(db: SystemDb, user: CurrentUser = Depends(Reader)) -> list[DomainOut]:
    admin = await _can(db, user, "mastery.write")
    approved = dict(
        (
            await db.execute(
                select(KnowledgeItem.skill_id, func.count())
                .where(KnowledgeItem.status == "approved")
                .group_by(KnowledgeItem.skill_id)
            )
        ).all()
    )
    totals = dict(
        (await db.execute(select(KnowledgeItem.skill_id, func.count()).group_by(KnowledgeItem.skill_id))).all()
    )
    skills: dict[uuid.UUID, list[SkillOut]] = {}
    for s in await db.scalars(select(ProfessionalSkill).order_by(ProfessionalSkill.sort_order, ProfessionalSkill.name)):
        skills.setdefault(s.domain_id, []).append(
            SkillOut(
                id=s.id,
                domain_id=s.domain_id,
                slug=s.slug,
                name=s.name,
                description=s.description,
                sort_order=s.sort_order,
                approved_items=int(approved.get(s.id, 0)),
                total_items=int(totals.get(s.id, 0)) if admin else None,
            )
        )
    return [
        DomainOut(
            id=d.id,
            slug=d.slug,
            name=d.name,
            description=d.description,
            sort_order=d.sort_order,
            skills=skills.get(d.id, []),
        )
        for d in await db.scalars(
            select(ProfessionalDomain).order_by(ProfessionalDomain.sort_order, ProfessionalDomain.name)
        )
    ]


@router.post("/domains", response_model=DomainOut, status_code=status.HTTP_201_CREATED)
async def create_domain(
    body: DomainIn, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> DomainOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    if await db.scalar(select(ProfessionalDomain.id).where(ProfessionalDomain.slug == body.slug)):
        raise Conflict("A domain with this key already exists.", code="duplicate_slug")
    d = ProfessionalDomain(**body.model_dump())
    db.add(d)
    await db.flush()
    await _audit(db, request, user, "mastery.domain_created", "professional_domain", d.id, slug=d.slug)
    return DomainOut(id=d.id, slug=d.slug, name=d.name, description=d.description, sort_order=d.sort_order, skills=[])


@router.put("/domains/{domain_id}", response_model=DomainOut)
async def update_domain(
    domain_id: uuid.UUID, body: DomainUpdate, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> DomainOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    d = await service.get_domain(db, domain_id)
    d.name, d.description, d.sort_order = body.name, body.description, body.sort_order
    await db.flush()
    await _audit(db, request, user, "mastery.domain_updated", "professional_domain", d.id)
    return next(x for x in await list_domains(db, user) if x.id == d.id)


@router.post("/skills", response_model=SkillOut, status_code=status.HTTP_201_CREATED)
async def create_skill(body: SkillIn, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)) -> SkillOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    await service.get_domain(db, body.domain_id)
    exists = await db.scalar(
        select(ProfessionalSkill.id).where(
            ProfessionalSkill.domain_id == body.domain_id, ProfessionalSkill.slug == body.slug
        )
    )
    if exists:
        raise Conflict("This domain already has a skill with this key.", code="duplicate_slug")
    s = ProfessionalSkill(**body.model_dump())
    db.add(s)
    await db.flush()
    await _audit(db, request, user, "mastery.skill_created", "professional_skill", s.id, slug=s.slug)
    return SkillOut(
        id=s.id,
        domain_id=s.domain_id,
        slug=s.slug,
        name=s.name,
        description=s.description,
        sort_order=s.sort_order,
        approved_items=0,
        total_items=0,
    )


@router.put("/skills/{skill_id}", response_model=SkillOut)
async def update_skill(
    skill_id: uuid.UUID, body: DomainUpdate, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> SkillOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    s = await service.get_skill(db, skill_id)
    s.name, s.description, s.sort_order = body.name, body.description, body.sort_order
    await db.flush()
    await _audit(db, request, user, "mastery.skill_updated", "professional_skill", s.id)
    approved = await db.scalar(
        select(func.count())
        .select_from(KnowledgeItem)
        .where(KnowledgeItem.skill_id == s.id, KnowledgeItem.status == "approved")
    )
    total = await db.scalar(select(func.count()).select_from(KnowledgeItem).where(KnowledgeItem.skill_id == s.id))
    return SkillOut(
        id=s.id,
        domain_id=s.domain_id,
        slug=s.slug,
        name=s.name,
        description=s.description,
        sort_order=s.sort_order,
        approved_items=int(approved or 0),
        total_items=int(total or 0),
    )


# --------------------------------------------------------------------------------------------- knowledge


@router.get("/knowledge", response_model=ItemPage)
async def list_knowledge(
    db: SystemDb,
    user: CurrentUser = Depends(Reader),
    domain_id: uuid.UUID | None = None,
    skill_id: uuid.UUID | None = None,
    kind: Kind | None = None,
    status_: ItemStatus | None = Query(default=None, alias="status"),
    review: bool = False,
    mode: str | None = Query(default=None, max_length=64),
    q: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1, le=1000),
    page_size: int = Query(default=50, ge=1, le=200),
) -> ItemPage:
    """Users see approved knowledge only. Editors see everything, including drafts and the review queue."""
    admin = await _can(db, user, "mastery.write")
    latest_sq = _latest_versions()
    Latest = KnowledgeItemVersion
    stmt = (
        select(KnowledgeItem, Latest, ProfessionalSkill, ProfessionalDomain)
        .join(latest_sq, latest_sq.c.knowledge_item_id == KnowledgeItem.id)
        .join(Latest, (Latest.knowledge_item_id == KnowledgeItem.id) & (Latest.version == latest_sq.c.v))
        .join(ProfessionalSkill, ProfessionalSkill.id == KnowledgeItem.skill_id)
        .join(ProfessionalDomain, ProfessionalDomain.id == ProfessionalSkill.domain_id)
    )
    if not admin:
        stmt = stmt.where(KnowledgeItem.status == "approved")
    elif status_:
        stmt = stmt.where(KnowledgeItem.status == status_)
    if admin and review:
        stmt = stmt.where(Latest.validation_status == "in_review")
    if domain_id:
        stmt = stmt.where(ProfessionalSkill.domain_id == domain_id)
    if skill_id:
        stmt = stmt.where(KnowledgeItem.skill_id == skill_id)
    if kind:
        stmt = stmt.where(KnowledgeItem.kind == kind)
    if mode:
        stmt = stmt.where(or_(func.cardinality(Latest.applicable_modes) == 0, Latest.applicable_modes.contains([mode])))
    if q and q.strip():
        like = f"%{q.strip().replace('\\', '').replace('%', '').replace('_', ' ')}%"
        stmt = stmt.where(or_(Latest.title.ilike(like), Latest.principle.ilike(like), KnowledgeItem.slug.ilike(like)))
    total = int(await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = (
        await db.execute(
            stmt.order_by(
                ProfessionalDomain.sort_order,
                ProfessionalSkill.sort_order,
                KnowledgeItem.priority.desc(),
                KnowledgeItem.slug,
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    current_ids = [item.current_version_id for item, *_ in rows if item.current_version_id]
    currents = (
        {
            v.id: v
            for v in await db.scalars(select(KnowledgeItemVersion).where(KnowledgeItemVersion.id.in_(current_ids)))
        }
        if current_ids
        else {}
    )
    items = []
    for item, latest, skill, domain in rows:
        shown = latest if admin else currents.get(item.current_version_id, latest)  # type: ignore[arg-type]
        items.append(_summary(item, shown, latest, skill, domain))
    return ItemPage(items=items, total=total, page=page, page_size=page_size)


@router.get("/knowledge/{item_id}", response_model=ItemDetail)
async def get_knowledge(item_id: uuid.UUID, db: SystemDb, user: CurrentUser = Depends(Reader)) -> ItemDetail:
    item = await _item(db, item_id)
    return await _item_detail(db, user, item, admin=await _can(db, user, "mastery.write"))


@router.get("/knowledge/{item_id}/versions", response_model=list[VersionOut])
async def knowledge_versions(item_id: uuid.UUID, db: SystemDb, user: CurrentUser = Depends(Writer)) -> list[VersionOut]:
    await _item(db, item_id)
    found = await service.versions(db, item_id)
    sources = await _source_titles(db, [v.knowledge_resource_id for v in found])
    return [_version_out(v, sources) for v in found]


@router.post("/knowledge", response_model=ItemDetail, status_code=status.HTTP_201_CREATED)
async def create_knowledge(
    body: ItemCreate, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> ItemDetail:
    await hit(WRITE_PER_USER, str(user.user_id))
    item, _version = await service.create_item(
        db,
        skill_id=body.skill_id,
        slug=body.slug,
        kind=body.kind,
        priority=body.priority,
        data=body.as_input(),
        author=user.user_id,
    )
    await _audit(db, request, user, "mastery.item_created", "knowledge_item", item.id, slug=item.slug)
    return await _item_detail(db, user, item, admin=True)


@router.put("/knowledge/{item_id}", response_model=ItemDetail)
async def update_knowledge(
    item_id: uuid.UUID, body: ItemUpdate, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> ItemDetail:
    await hit(WRITE_PER_USER, str(user.user_id))
    item = await _item(db, item_id, lock=True)
    version = await service.edit_item(
        db, item, data=body.as_input(), author=user.user_id, priority=body.priority, skill_id=body.skill_id
    )
    await _audit(db, request, user, "mastery.item_edited", "knowledge_item", item.id, version=version.version)
    return await _item_detail(db, user, item, admin=True)


@router.post("/knowledge/{item_id}/submit", response_model=ItemDetail)
async def submit_knowledge(
    item_id: uuid.UUID, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> ItemDetail:
    item = await _item(db, item_id, lock=True)
    version = await service.submit(db, item, user.user_id)
    await _audit(db, request, user, "mastery.item_submitted", "knowledge_item", item.id, version=version.version)
    return await _item_detail(db, user, item, admin=True)


@router.post("/knowledge/{item_id}/approve", response_model=ItemDetail)
async def approve_knowledge(
    item_id: uuid.UUID, body: ReviewNote, request: Request, db: SystemDb, user: CurrentUser = Depends(Approver)
) -> ItemDetail:
    item = await _item(db, item_id, lock=True)
    version = await service.approve(db, item, user.user_id, (body.note or "").strip() or None)
    await _audit(db, request, user, "mastery.item_approved", "knowledge_item", item.id, version=version.version)
    return await _item_detail(db, user, item, admin=True)


@router.post("/knowledge/bulk-approve", response_model=BulkResult)
async def bulk_approve(
    body: BulkApprove, request: Request, db: SystemDb, user: CurrentUser = Depends(Approver)
) -> BulkResult:
    """Approve several versions in review. Each is checked individually; one failure does not stop the others."""
    approved: list[uuid.UUID] = []
    failed: list[dict[str, str]] = []
    note = (body.note or "").strip() or None
    for item_id in dict.fromkeys(body.item_ids):
        item = await db.get(KnowledgeItem, item_id, with_for_update=True)
        if item is None:
            failed.append({"item_id": str(item_id), "code": "knowledge_not_found", "message": "Not found."})
            continue
        try:
            async with db.begin_nested():
                await service.approve(db, item, user.user_id, note)
        except (Conflict, Forbidden) as exc:
            failed.append({"item_id": str(item_id), "code": exc.code, "message": exc.detail})
            continue
        approved.append(item_id)
    await _audit(
        db,
        request,
        user,
        "mastery.items_bulk_approved",
        "knowledge_item",
        "bulk",
        approved=len(approved),
        failed=len(failed),
    )
    return BulkResult(approved=approved, failed=failed)


@router.post("/knowledge/{item_id}/reject", response_model=ItemDetail)
async def reject_knowledge(
    item_id: uuid.UUID, body: RejectBody, request: Request, db: SystemDb, user: CurrentUser = Depends(Approver)
) -> ItemDetail:
    item = await _item(db, item_id, lock=True)
    version = await service.reject(db, item, user.user_id, body.note.strip())
    await _audit(db, request, user, "mastery.item_rejected", "knowledge_item", item.id, version=version.version)
    return await _item_detail(db, user, item, admin=True)


@router.post("/knowledge/{item_id}/retire", response_model=ItemDetail)
async def retire_knowledge(
    item_id: uuid.UUID, request: Request, db: SystemDb, user: CurrentUser = Depends(Approver)
) -> ItemDetail:
    item = await _item(db, item_id, lock=True)
    await service.retire(db, item)
    await _audit(db, request, user, "mastery.item_retired", "knowledge_item", item.id)
    return await _item_detail(db, user, item, admin=True)


@router.post("/knowledge/{item_id}/reinstate", response_model=ItemDetail)
async def reinstate_knowledge(
    item_id: uuid.UUID, request: Request, db: SystemDb, user: CurrentUser = Depends(Approver)
) -> ItemDetail:
    item = await _item(db, item_id, lock=True)
    await service.reinstate(db, item)
    await _audit(db, request, user, "mastery.item_reinstated", "knowledge_item", item.id)
    return await _item_detail(db, user, item, admin=True)


# --------------------------------------------------------------------------------------------- sources


async def _source_out(db: SystemDb, s: KnowledgeSource) -> SourceOut:
    used = await db.scalar(
        select(func.count()).select_from(KnowledgeItemVersion).where(KnowledgeItemVersion.knowledge_resource_id == s.id)
    )
    return SourceOut(
        id=s.id,
        title=s.title,
        author=s.author,
        publisher=s.publisher,
        source_url=s.source_url,
        rights=s.rights,
        rights_evidence=s.rights_evidence,
        license_url=s.license_url,
        notes=s.notes,
        used_by=int(used or 0),
        created_at=s.created_at,
    )


def _check_license(body: SourceIn) -> None:
    if body.rights in ("licensed", "cc_by", "cc_by_sa") and not body.license_url:
        raise ValidationFailed("Licensed and Creative Commons sources need a licence URL.", code="license_url_required")


@router.get("/sources", response_model=list[SourceOut])
async def list_sources(db: SystemDb, user: CurrentUser = Depends(Writer)) -> list[SourceOut]:
    return [await _source_out(db, s) for s in await db.scalars(select(KnowledgeSource).order_by(KnowledgeSource.title))]


@router.post("/sources", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
async def create_source(
    body: SourceIn, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> SourceOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    _check_license(body)
    s = KnowledgeSource(**body.model_dump(), registered_by=user.user_id)
    db.add(s)
    await db.flush()
    await _audit(db, request, user, "mastery.source_registered", "knowledge_resource", s.id, rights=s.rights)
    return await _source_out(db, s)


@router.put("/sources/{source_id}", response_model=SourceOut)
async def update_source(
    source_id: uuid.UUID, body: SourceIn, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> SourceOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    _check_license(body)
    s = await db.get(KnowledgeSource, source_id, with_for_update=True)
    if s is None:
        raise NotFound("Source not found.", code="source_not_found")
    out = await _source_out(db, s)
    if out.used_by and body.rights != s.rights:
        raise Conflict(
            "Knowledge cites this source, so its rights cannot change. Register a new source.", code="source_in_use"
        )
    for name, value in body.model_dump().items():
        setattr(s, name, value)
    await db.flush()
    await _audit(db, request, user, "mastery.source_updated", "knowledge_resource", s.id, rights=s.rights)
    return await _source_out(db, s)


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: uuid.UUID, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> Response:
    s = await db.get(KnowledgeSource, source_id, with_for_update=True)
    if s is None:
        raise NotFound("Source not found.", code="source_not_found")
    if (await _source_out(db, s)).used_by:
        raise Conflict("Knowledge cites this source, so it cannot be deleted.", code="source_in_use")
    await db.delete(s)
    await _audit(db, request, user, "mastery.source_deleted", "knowledge_resource", source_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------------------------- modes & rubrics


@router.get("/modes", response_model=list[ModeOut])
async def list_modes(db: SystemDb, user: CurrentUser = Depends(Reader)) -> list[ModeOut]:
    stmt = select(WritingMode).order_by(WritingMode.sort_order, WritingMode.name)
    if not await _can(db, user, "mastery.write"):
        stmt = stmt.where(WritingMode.active.is_(True))
    return [await _mode_out(db, m) for m in await db.scalars(stmt)]


@router.get("/modes/{slug}", response_model=ModeOut)
async def get_mode(slug: str, db: SystemDb, user: CurrentUser = Depends(Reader)) -> ModeOut:
    mode = await _mode(db, slug)
    if not mode.active and not await _can(db, user, "mastery.write"):
        raise NotFound("Writing mode not found.", code="mode_not_found")
    return await _mode_out(db, mode)


@router.put("/modes/{slug}", response_model=ModeOut)
async def update_mode(
    slug: str, body: ModeUpdate, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> ModeOut:
    """Modes are edited in place with a version number; the audit log keeps who changed what and when."""
    await hit(WRITE_PER_USER, str(user.user_id))
    mode = await db.scalar(select(WritingMode).where(WritingMode.slug == slug).with_for_update())
    if mode is None:
        raise NotFound("Writing mode not found.", code="mode_not_found")
    overlap = set(body.required_skill_ids) & set(body.optional_skill_ids)
    if overlap:
        raise ValidationFailed("A skill cannot be both required and optional.", code="skill_overlap")
    wanted = set(body.required_skill_ids) | set(body.optional_skill_ids)
    known = (
        set(await db.scalars(select(ProfessionalSkill.id).where(ProfessionalSkill.id.in_(wanted)))) if wanted else set()
    )
    if wanted - known:
        raise ValidationFailed("One or more skills do not exist.", code="skill_not_found")
    for key, spec in body.output_format.items():
        if (
            key not in CONTENT_TYPES
            or not {"min_words", "max_words"} <= spec.keys()
            or spec["min_words"] > spec["max_words"]
        ):
            raise ValidationFailed(
                "Output format must map a content type to min_words and max_words, with min at most max.",
                code="invalid_output_format",
            )
    mode.name, mode.purpose, mode.audience_guidance = body.name, body.purpose, body.audience_guidance
    mode.objectives, mode.techniques = body.objectives, body.techniques
    mode.structures = [s.model_dump() for s in body.structures]
    mode.editorial_requirements, mode.output_format, mode.active = (
        body.editorial_requirements,
        body.output_format,
        body.active,
    )
    mode.version += 1
    mode.updated_by = user.user_id
    for link in await db.scalars(select(WritingModeSkill).where(WritingModeSkill.mode_id == mode.id)):
        await db.delete(link)
    await db.flush()
    for sid in body.required_skill_ids:
        db.add(WritingModeSkill(mode_id=mode.id, skill_id=sid, required=True))
    for sid in body.optional_skill_ids:
        db.add(WritingModeSkill(mode_id=mode.id, skill_id=sid, required=False))
    await db.flush()
    await _audit(
        db, request, user, "mastery.mode_updated", "writing_mode", mode.id, slug=mode.slug, version=mode.version
    )
    return await _mode_out(db, mode)


@router.put("/rubrics/{rubric_id}", response_model=RubricOut)
async def update_rubric(
    rubric_id: uuid.UUID, body: RubricUpdate, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> RubricOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    rubric = await db.get(Rubric, rubric_id, with_for_update=True)
    if rubric is None:
        raise NotFound("Rubric not found.", code="rubric_not_found")
    keys = [c.key for c in body.criteria]
    if len(keys) != len(set(keys)):
        raise ValidationFailed("Criterion keys must be unique.", code="duplicate_key")
    rubric.name, rubric.description = body.name, body.description
    rubric.version += 1
    rubric.updated_by = user.user_id
    for old in await db.scalars(select(RubricCriterion).where(RubricCriterion.rubric_id == rubric.id)):
        await db.delete(old)
    await db.flush()
    for order, c in enumerate(body.criteria):
        db.add(RubricCriterion(rubric_id=rubric.id, sort_order=order, **c.model_dump()))
    await db.flush()
    await _audit(db, request, user, "mastery.rubric_updated", "rubric", rubric.id, version=rubric.version)
    return await _rubric_out(db, rubric)


# --------------------------------------------------------------------------------------------- golden queries


async def _check_golden_mode(db: SystemDb, mode_slug: str | None) -> None:
    if mode_slug and not await db.scalar(select(WritingMode.id).where(WritingMode.slug == mode_slug)):
        raise ValidationFailed("Unknown writing mode.", code="unknown_mode")


@router.get("/golden-queries", response_model=list[GoldenOut])
async def list_golden(db: SystemDb, user: CurrentUser = Depends(Writer)) -> list[GoldenOut]:
    return [
        await _golden_out(db, q)
        for q in await db.scalars(select(MasteryGoldenQuery).order_by(MasteryGoldenQuery.created_at))
    ]


@router.post("/golden-queries", response_model=GoldenOut, status_code=status.HTTP_201_CREATED)
async def create_golden(
    body: GoldenIn, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> GoldenOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    await _check_golden_mode(db, body.mode_slug)
    q = MasteryGoldenQuery(**body.model_dump(), created_by=user.user_id)
    db.add(q)
    try:
        async with db.begin_nested():
            await db.flush()
    except Exception as exc:  # unique (query, mode)
        raise Conflict("This query already exists for that mode.", code="duplicate_query") from exc
    await _audit(db, request, user, "mastery.golden_created", "mastery_golden_query", q.id)
    return await _golden_out(db, q)


@router.put("/golden-queries/{query_id}", response_model=GoldenOut)
async def update_golden(
    query_id: uuid.UUID, body: GoldenIn, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> GoldenOut:
    await hit(WRITE_PER_USER, str(user.user_id))
    q = await db.get(MasteryGoldenQuery, query_id, with_for_update=True)
    if q is None:
        raise NotFound("Golden query not found.", code="golden_not_found")
    await _check_golden_mode(db, body.mode_slug)
    for name, value in body.model_dump().items():
        setattr(q, name, value)
    await db.flush()
    await _audit(db, request, user, "mastery.golden_updated", "mastery_golden_query", q.id)
    return await _golden_out(db, q)


@router.delete("/golden-queries/{query_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_golden(
    query_id: uuid.UUID, request: Request, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> Response:
    q = await db.get(MasteryGoldenQuery, query_id)
    if q is None:
        raise NotFound("Golden query not found.", code="golden_not_found")
    await db.delete(q)
    await _audit(db, request, user, "mastery.golden_deleted", "mastery_golden_query", query_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------------------------- publishing


@router.get("/publications", response_model=list[PublicationOut])
async def list_publications(db: SystemDb, user: CurrentUser = Depends(Writer)) -> list[PublicationOut]:
    await settle_stale_publications(db)
    found = await db.scalars(select(MasteryPublication).order_by(MasteryPublication.number.desc()).limit(50))
    return [await _publication_out(db, p) for p in found]


@router.get("/publications/{publication_id}", response_model=PublicationOut)
async def get_publication(
    publication_id: uuid.UUID, db: SystemDb, user: CurrentUser = Depends(Writer)
) -> PublicationOut:
    await settle_stale_publications(db)
    p = await db.get(MasteryPublication, publication_id)
    if p is None:
        raise NotFound("Publication not found.", code="publication_not_found")
    return await _publication_out(db, p)


@router.post("/publish", response_model=PublishAccepted, status_code=status.HTTP_202_ACCEPTED)
async def publish(
    request: Request, db: SystemDb, background: BackgroundTasks, user: CurrentUser = Depends(Approver)
) -> PublishAccepted:
    await hit(PUBLISH_PER_USER, str(user.user_id))
    await settle_stale_publications(db)
    # Serialise publishing: the advisory lock is released at commit.
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("mastery.publish"))))
    if await db.scalar(select(MasteryPublication.id).where(MasteryPublication.status == "building")):
        raise Conflict("A publication is already being built.", code="publish_in_progress")
    if not await db.scalar(select(KnowledgeItem.id).where(KnowledgeItem.status == "approved").limit(1)):
        raise ValidationFailed("Approve some knowledge before publishing.", code="nothing_approved")
    publication = MasteryPublication(
        number=await next_publication_number(db), status="building", created_by=user.user_id
    )
    db.add(publication)
    await db.flush()
    job = await create_job(
        db,
        job_type=PUBLISH,
        queue="ingest",
        workspace_id=user.workspace_id,
        created_by=user.user_id,
        payload={"publication_id": str(publication.id)},
        max_attempts=3,
    )
    publication.job_id = job.id
    await _audit(
        db, request, user, "mastery.publish_requested", "mastery_publication", publication.id, number=publication.number
    )
    background.add_task(_dispatch_after_commit, [(job.id, job.queue)])
    return PublishAccepted(publication_id=publication.id, job_id=job.id)


# --------------------------------------------------------------------------------------------- retrieval test


@router.post("/retrieval-test", response_model=RetrievalTestOut)
async def retrieval_test(body: RetrievalTestIn, db: SystemDb, user: CurrentUser = Depends(Writer)) -> RetrievalTestOut:
    """Run retrieval exactly as writing will, against the active publication or a chosen (for example blocked) one."""
    await hit(RETRIEVAL_TEST_PER_USER, str(user.user_id))
    mode_detail = None
    if body.mode:
        mode_detail = await _mode_out(db, await _mode(db, body.mode))
    publication = None
    if body.publication_id:
        publication = await db.get(MasteryPublication, body.publication_id)
        if publication is None or publication.status in ("building", "failed"):
            raise NotFound("That publication cannot be searched.", code="publication_not_found")
    scope = CallScope(workspace_id=user.workspace_id, user_id=user.user_id, step_key="mastery_retrieval_test")
    result = await retrieve(
        db,
        body.query.strip(),
        mode=body.mode,
        content_type=body.content_type,
        k=body.k,
        publication=publication,
        scope=scope if body.semantic else None,
    )
    pub_status = None
    if result.publication_id:
        pub_status = await db.scalar(
            select(MasteryPublication.status).where(MasteryPublication.id == result.publication_id)
        )
    return RetrievalTestOut(
        publication_id=result.publication_id,
        publication_number=result.publication_number,
        publication_status=pub_status,
        mode=result.mode,
        semantic_used=result.semantic_used,
        notice=result.notice,
        mode_detail=mode_detail,
        hits=[
            KnowledgeHitOut(
                item_id=h.item_id,
                item_slug=h.item_slug,
                version=h.version,
                kind=h.kind,
                priority=h.priority,
                title=h.title,
                principle=h.principle,
                application=h.application,
                domain_name=h.domain_name,
                skill_name=h.skill_name,
                score=round(h.score, 6),
                keyword_rank=h.keyword_rank,
                semantic_rank=h.semantic_rank,
                semantic_distance=round(h.semantic_distance, 6) if h.semantic_distance is not None else None,
                required_by_mode=h.required_by_mode,
                reasons=h.reasons,
            )
            for h in result.hits
        ],
    )


__all__ = ["current_user", "router"]
