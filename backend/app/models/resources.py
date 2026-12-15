"""Resource library (knowledge the user brings): files, URLs, notes, taxonomy, segments and embeddings.

Every table carries `workspace_id` (denormalised where needed) and is protected by row-level security.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TimestampMixin

EMBEDDING_DIMENSIONS = 1024

RESOURCE_TYPES = ("document", "website", "note")
PROCESSING_STATUSES = ("pending", "fetching", "extracting", "classifying", "segmenting", "embedding", "ready", "failed")
USAGE_CLASSIFICATIONS = (
    "professional_writing_knowledge",
    "personal_writing_sample",
    "research_reference",
    "industry_knowledge",
    "brand_knowledge",
    "audience_knowledge",
    "competitor_reference",
    "general_reference",
)
INTELLIGENCE_SYSTEMS = ("generation_context", "critic_evidence", "dna_reference", "research_evidence", "pwm_reference")
PERMISSION_SCOPES = ("all_projects", "selected_projects", "collection_only")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _subset(column: str, values: tuple[str, ...]) -> str:
    return f"{column} <@ ARRAY[{', '.join(repr(v) for v in values)}]::text[]"


class Resource(IdMixin, TimestampMixin, Base):
    __tablename__ = "resources"
    __table_args__ = (
        CheckConstraint(_in("resource_type", RESOURCE_TYPES), name="resource_type"),
        CheckConstraint(_in("processing_status", PROCESSING_STATUSES), name="processing_status"),
        CheckConstraint(_subset("usage_classifications", USAGE_CLASSIFICATIONS), name="usage_classifications"),
        Index(
            "uq_resources__workspace_id_content_hash",
            "workspace_id",
            "content_hash",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND content_hash IS NOT NULL"),
        ),
        Index("ix_resources__workspace_id_processing_status", "workspace_id", "processing_status"),
        Index("ix_resources__search_tsv", "search_tsv", postgresql_using="gin"),
        Index("ix_resources__usage_classifications", "usage_classifications", postgresql_using="gin"),
        Index("ix_resources__title_trgm", "title", postgresql_using="gin", postgresql_ops={"title": "gin_trgm_ops"}),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    user_notes: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resource_categories.id", ondelete="SET NULL")
    )
    usage_classifications: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("ARRAY['general_reference']::text[]")
    )
    classification_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    suggestions: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    processing_status: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'pending'"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    content_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32))
    extracted_text_key: Mapped[str | None] = mapped_column(String(300))
    language: Mapped[str | None] = mapped_column(String(16))
    char_count: Mapped[int | None] = mapped_column(Integer)
    token_count: Mapped[int | None] = mapped_column(Integer)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    embedding_model: Mapped[str | None] = mapped_column(String(64))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    search_tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english'::regconfig, coalesce(title, '')), 'A') || "
            "setweight(to_tsvector('english'::regconfig, coalesce(description, '')), 'B') || "
            "setweight(to_tsvector('english'::regconfig, coalesce(user_notes, '')), 'C')",
            persisted=True,
        ),
    )

    file: Mapped[ResourceFile | None] = relationship(lazy="selectin", cascade="all, delete-orphan")
    url: Mapped[ResourceUrl | None] = relationship(lazy="selectin", cascade="all, delete-orphan")
    meta: Mapped[ResourceMetadata | None] = relationship(lazy="selectin", cascade="all, delete-orphan")
    permission: Mapped[ResourceUsagePermission | None] = relationship(lazy="selectin", cascade="all, delete-orphan")


class ResourceFile(Base):
    __tablename__ = "resource_files"

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(300), nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)


class ResourceUrl(Base):
    __tablename__ = "resource_urls"
    __table_args__ = (Index("ix_resource_urls__workspace_id_normalized_url", "workspace_id", "normalized_url"),)

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    original_url: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_url: Mapped[str] = mapped_column(Text, nullable=False)
    final_url: Mapped[str | None] = mapped_column(Text)
    http_status: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(String(100))
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    robots_allowed: Mapped[bool | None] = mapped_column(Boolean)
    snapshot_key: Mapped[str | None] = mapped_column(String(300))


class ResourceMetadata(Base):
    """Bibliographic metadata found in the source. Never invented: unknown fields stay null."""

    __tablename__ = "resource_metadata"

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    author: Mapped[str | None] = mapped_column(String(300))
    publisher: Mapped[str | None] = mapped_column(String(300))
    published_at: Mapped[date | None] = mapped_column(Date)
    site_name: Mapped[str | None] = mapped_column(String(300))
    doi: Mapped[str | None] = mapped_column(String(200))
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class ResourceCategory(IdMixin, TimestampMixin, Base):
    """System categories have workspace_id NULL and are visible to every workspace."""

    __tablename__ = "resource_categories"
    __table_args__ = (
        Index(
            "uq_resource_categories__workspace_id_slug",
            "workspace_id",
            "slug",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class ResourceTag(IdMixin, TimestampMixin, Base):
    __tablename__ = "resource_tags"
    __table_args__ = (
        Index("uq_resource_tags__workspace_id_lower_name", "workspace_id", func.lower(text("name")), unique=True),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)


class ResourceTagLink(Base):
    __tablename__ = "resource_tag_links"

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resource_tags.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )


class ResourceCollection(IdMixin, TimestampMixin, Base):
    __tablename__ = "resource_collections"
    __table_args__ = (
        Index(
            "uq_resource_collections__workspace_id_parent_id_name",
            "workspace_id",
            "parent_id",
            "name",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resource_collections.id", ondelete="CASCADE")
    )


class ResourceCollectionItem(Base):
    __tablename__ = "resource_collection_items"

    collection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resource_collections.id", ondelete="CASCADE"), primary_key=True
    )
    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ResourceSegment(IdMixin, Base):
    __tablename__ = "resource_segments"
    __table_args__ = (
        Index("uq_resource_segments__resource_id_ordinal", "resource_id", "ordinal", unique=True),
        Index("ix_resource_segments__workspace_id", "workspace_id"),
        Index("ix_resource_segments__tsv", "tsv", postgresql_using="gin"),
    )

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    heading_path: Mapped[str | None] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english'::regconfig, coalesce(heading_path, '')), 'B') || "
            "setweight(to_tsvector('english'::regconfig, text), 'C')",
            persisted=True,
        ),
    )


class ResourceEmbedding(Base):
    __tablename__ = "resource_embeddings"
    __table_args__ = (
        Index("ix_resource_embeddings__workspace_id", "workspace_id"),
        Index("ix_resource_embeddings__resource_id", "resource_id"),
        Index(
            "ix_resource_embeddings__embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    segment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resource_segments.id", ondelete="CASCADE"), primary_key=True
    )
    embedding_model: Mapped[str] = mapped_column(String(64), primary_key=True)
    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)


class ResourceProcessingJob(IdMixin, Base):
    """One row per processing attempt, for the history shown on the resource page."""

    __tablename__ = "resource_processing_jobs"
    __table_args__ = (Index("ix_resource_processing_jobs__resource_id", "resource_id"),)

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("background_jobs.id", ondelete="SET NULL")
    )
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResourceUsagePermission(Base):
    """Which intelligence systems may use a resource, and in which scope."""

    __tablename__ = "resource_usage_permissions"
    __table_args__ = (
        CheckConstraint(_in("scope", PERMISSION_SCOPES), name="scope"),
        CheckConstraint(_subset("allowed_systems", INTELLIGENCE_SYSTEMS), name="allowed_systems"),
        CheckConstraint(_subset("excluded_systems", INTELLIGENCE_SYSTEMS), name="excluded_systems"),
    )

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'all_projects'"))
    allowed_systems: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    excluded_systems: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
