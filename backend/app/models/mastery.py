"""Professional Writing Mastery (PWM): global, admin-governed craft knowledge.

Separation (docs/INTELLIGENCE.md §2.1): these tables have no workspace column and no foreign key to any user
content, so a personal sample, resource or research result can never become global knowledge. Writes happen only
through admin endpoints guarded by the `mastery.write` / `mastery.approve` permissions.

Knowledge items are versioned. A version's content is frozen once it leaves `draft` (database trigger), and
retrieval reads only the versions captured by the active publication, which is built and regression-tested by the
publish job before it replaces the previous one.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin
from app.models.resources import EMBEDDING_DIMENSIONS

KNOWLEDGE_KINDS = (
    "principle",
    "framework",
    "example",
    "editorial_rule",
    "research_finding",
    "rubric_criterion",
    "anti_pattern",
)
ITEM_STATUSES = ("draft", "in_review", "approved", "retired")
VERSION_STATUSES = ("draft", "in_review", "approved", "rejected", "superseded")
SOURCE_TYPES = ("original", "licensed", "public_domain", "cc_by", "cc_by_sa")
RIGHTS = ("owned", "licensed", "public_domain", "cc_by", "cc_by_sa")
PUBLICATION_STATUSES = ("building", "active", "blocked", "failed", "superseded")
# Which source rights allow which source types on a knowledge version.
SOURCE_TYPE_FOR_RIGHTS = {
    "owned": "original",
    "licensed": "licensed",
    "public_domain": "public_domain",
    "cc_by": "cc_by",
    "cc_by_sa": "cc_by_sa",
}


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _user_fk() -> Mapped[uuid.UUID | None]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))


class ProfessionalDomain(IdMixin, TimestampMixin, Base):
    __tablename__ = "professional_domains"
    __table_args__ = (UniqueConstraint("slug"),)

    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ProfessionalSkill(IdMixin, TimestampMixin, Base):
    __tablename__ = "professional_skills"
    __table_args__ = (UniqueConstraint("domain_id", "slug"), Index("ix_professional_skills__domain_id", "domain_id"))

    domain_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("professional_domains.id", ondelete="RESTRICT"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class KnowledgeSource(IdMixin, TimestampMixin, Base):
    """A registered source with its rights record. Nothing non-original can be cited without one (D-12)."""

    __tablename__ = "knowledge_resources"
    __table_args__ = (
        CheckConstraint(_in("rights", RIGHTS), name="rights"),
        CheckConstraint("length(btrim(rights_evidence)) >= 10", name="rights_evidence"),
        CheckConstraint(
            "rights NOT IN ('licensed', 'cc_by', 'cc_by_sa') OR license_url IS NOT NULL", name="license_url"
        ),
    )

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    author: Mapped[str | None] = mapped_column(String(300))
    publisher: Mapped[str | None] = mapped_column(String(300))
    source_url: Mapped[str | None] = mapped_column(Text)
    rights: Mapped[str] = mapped_column(String(32), nullable=False)
    rights_evidence: Mapped[str] = mapped_column(Text, nullable=False)
    license_url: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    registered_by: Mapped[uuid.UUID | None] = _user_fk()


class KnowledgeItem(IdMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_items"
    __table_args__ = (
        UniqueConstraint("slug"),
        CheckConstraint(_in("kind", KNOWLEDGE_KINDS), name="kind"),
        CheckConstraint(_in("status", ITEM_STATUSES), name="status"),
        CheckConstraint("priority BETWEEN 1 AND 5", name="priority"),
        CheckConstraint("status <> 'approved' OR current_version_id IS NOT NULL", name="approved_has_version"),
        Index("ix_knowledge_items__skill_status", "skill_id", "status"),
    )

    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("professional_skills.id", ondelete="RESTRICT"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    # The approved version that retrieval and users see. Null until the first approval.
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "knowledge_item_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_knowledge_items__current_version",
        ),
    )
    created_by: Mapped[uuid.UUID | None] = _user_fk()


class KnowledgeItemVersion(IdMixin, Base):
    __tablename__ = "knowledge_item_versions"
    __table_args__ = (
        UniqueConstraint("knowledge_item_id", "version"),
        CheckConstraint(_in("validation_status", VERSION_STATUSES), name="validation_status"),
        CheckConstraint(_in("source_type", SOURCE_TYPES), name="source_type"),
        # Rights gate: only original writing may stand without a registered source.
        CheckConstraint("source_type = 'original' OR knowledge_resource_id IS NOT NULL", name="source_required"),
        Index("ix_knowledge_item_versions__status", "validation_status"),
    )

    knowledge_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_items.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    principle: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    application: Mapped[str] = mapped_column(Text, nullable=False)
    examples: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    limitations: Mapped[str] = mapped_column(Text, nullable=False, default="")
    knowledge_resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_resources.id", ondelete="RESTRICT")
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="original")
    applicable_modes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    applicable_content_types: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    validation_status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    change_note: Mapped[str | None] = mapped_column(Text)
    review_note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    submitted_by: Mapped[uuid.UUID | None] = _user_fk()
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[uuid.UUID | None] = _user_fk()
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class MasteryPublication(IdMixin, Base):
    """A regression-tested snapshot of approved knowledge. Retrieval reads only the active one."""

    __tablename__ = "mastery_publications"
    __table_args__ = (
        UniqueConstraint("number"),
        CheckConstraint(_in("status", PUBLICATION_STATUSES), name="status"),
        Index("uq_mastery_publications__one_active", "status", unique=True, postgresql_where=text("status = 'active'")),
    )

    number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="building")
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding_model: Mapped[str | None] = mapped_column(String(64))
    regression: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("background_jobs.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KnowledgeChunk(IdMixin, Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("publication_id", "item_version_id"),
        Index("ix_knowledge_chunks__tsv", "tsv", postgresql_using="gin"),
        Index("ix_knowledge_chunks__item_version_id", "item_version_id"),
    )

    publication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mastery_publications.id", ondelete="CASCADE"), nullable=False
    )
    item_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_item_versions.id", ondelete="CASCADE"), nullable=False
    )
    knowledge_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_items.id", ondelete="CASCADE"), nullable=False
    )
    header: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    applicable_modes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    applicable_content_types: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english'::regconfig, header), 'B') || "
            "setweight(to_tsvector('english'::regconfig, text), 'C')",
            persisted=True,
        ),
    )


class KnowledgeEmbedding(Base):
    __tablename__ = "knowledge_embeddings"
    __table_args__ = (
        Index(
            "ix_knowledge_embeddings__embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    chunk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), primary_key=True
    )
    embedding_model: Mapped[str] = mapped_column(String(64), primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)


class MasteryGoldenQuery(IdMixin, Base):
    """A retrieval regression case: this request must surface these items in the top k."""

    __tablename__ = "mastery_golden_queries"
    __table_args__ = (UniqueConstraint("query", "mode_slug"), CheckConstraint("k BETWEEN 1 AND 20", name="k"))

    query: Mapped[str] = mapped_column(Text, nullable=False)
    mode_slug: Mapped[str | None] = mapped_column(String(64))
    expected_item_slugs: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    k: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class Rubric(IdMixin, TimestampMixin, Base):
    __tablename__ = "rubrics"
    __table_args__ = (UniqueConstraint("slug"),)

    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by: Mapped[uuid.UUID | None] = _user_fk()


class RubricCriterion(IdMixin, Base):
    __tablename__ = "rubric_criteria"
    __table_args__ = (UniqueConstraint("rubric_id", "key"),)

    rubric_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rubrics.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    guidance: Mapped[str] = mapped_column(Text, nullable=False, default="")
    blocking: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class WritingMode(IdMixin, TimestampMixin, Base):
    __tablename__ = "writing_modes"
    __table_args__ = (UniqueConstraint("slug"),)

    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    audience_guidance: Mapped[str] = mapped_column(Text, nullable=False)
    objectives: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    techniques: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    structures: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    editorial_requirements: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    output_format: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    rubric_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rubrics.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_by: Mapped[uuid.UUID | None] = _user_fk()


class WritingModeSkill(Base):
    __tablename__ = "writing_mode_skills"

    mode_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_modes.id", ondelete="CASCADE"), primary_key=True
    )
    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("professional_skills.id", ondelete="CASCADE"), primary_key=True
    )
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
