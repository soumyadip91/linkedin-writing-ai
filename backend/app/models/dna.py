"""Personal Writing DNA: the user's own writing samples and the evidence-bearing profile learned from them.

Corpus separation (docs/INTELLIGENCE.md §2.1): DNA analysis reads only `writing_examples`. Resources never
feed the profile unless the user explicitly imports one as a sample. Every table carries `workspace_id` and is
protected by row-level security. Profile versions and their observations are immutable (database trigger).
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
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin
from app.models.resources import EMBEDDING_DIMENSIONS

CONTENT_TYPES = ("linkedin_post", "linkedin_article", "newsletter", "blog_post", "email", "other")
AUTHORSHIP = ("me", "co_written", "ai_assisted")
# Authorship values whose text counts as the user's own writing for analysis and thresholds.
ANALYSABLE_AUTHORSHIP = ("me", "co_written")
SAMPLE_STATUSES = ("pending", "processing", "ready", "failed")
DOCUMENT_STATUSES = ("pending", "extracting", "ready", "failed")
PROFILE_STATUSES = ("insufficient", "provisional", "established")
ANALYSIS_STATES = ("idle", "queued", "running", "failed")
VERSION_TRIGGERS = ("initial", "reanalysis", "learning")
LAYERS = ("linguistic", "structural", "formatting", "stylistic", "intellectual", "editorial")
CLASSIFICATIONS = ("consistent", "occasional", "topic_specific", "likely_error", "explicit", "uncertain")
CONFIDENCES = ("low", "medium", "high")
OVERRIDE_ACTIONS = ("accept", "reject", "edit")
PREFERENCE_KINDS = ("banned_phrase", "formatting_rule", "preference", "content_rule")
PREFERENCE_SOURCES = ("explicit", "learned_approved")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ws_fk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)


class UploadedDocument(IdMixin, TimestampMixin, Base):
    """An original file uploaded as a writing sample (purpose `writing_sample`). Served by `/documents`."""

    __tablename__ = "uploaded_documents"
    __table_args__ = (
        CheckConstraint(_in("status", DOCUMENT_STATUSES), name="status"),
        CheckConstraint(_in("content_type", CONTENT_TYPES), name="content_type"),
        CheckConstraint(_in("authorship", AUTHORSHIP), name="authorship"),
        CheckConstraint("purpose = 'writing_sample'", name="purpose"),
        Index("uq_uploaded_documents__workspace_id_content_hash", "workspace_id", "content_hash", unique=True),
    )

    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(300), nullable=False)
    content_hash: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'writing_sample'"))
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    authorship: Mapped[str] = mapped_column(String(16), nullable=False)
    topic: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)


class WritingExample(IdMixin, TimestampMixin, Base):
    """One writing sample. `body` is what the user wrote; `body_for_analysis` has quoted text masked."""

    __tablename__ = "writing_examples"
    __table_args__ = (
        CheckConstraint(_in("content_type", CONTENT_TYPES), name="content_type"),
        CheckConstraint(_in("authorship", AUTHORSHIP), name="authorship"),
        CheckConstraint(_in("status", SAMPLE_STATUSES), name="status"),
        CheckConstraint("NOT (included_in_analysis AND authorship = 'ai_assisted')", name="ai_assisted_not_analysed"),
        Index("uq_writing_examples__workspace_id_content_hash", "workspace_id", "content_hash", unique=True),
        Index("ix_writing_examples__workspace_id_content_type", "workspace_id", "content_type"),
    )

    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    uploaded_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("uploaded_documents.id", ondelete="CASCADE")
    )
    # Set when the sample was imported from the resource library (explicit user action only).
    source_resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="SET NULL")
    )
    # Reserved for Phase 6/7 (a generated draft the user promotes to a sample). No FK until drafts exist.
    source_draft_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    topic: Mapped[str | None] = mapped_column(String(200))
    authorship: Mapped[str] = mapped_column(String(16), nullable=False)
    written_at: Mapped[date | None] = mapped_column(Date)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    body_for_analysis: Mapped[str | None] = mapped_column(Text)
    quote_spans: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    own_word_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    content_hash: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    included_in_analysis: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    is_representative: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    embedding_model: Mapped[str | None] = mapped_column(String(64))
    # Cached per-sample LLM analysis, keyed by `analysis_key` (content hash + prompt version + model), so a
    # reanalysis never pays twice for an unchanged sample.
    llm_analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    analysis_key: Mapped[str | None] = mapped_column(String(128))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    search_tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english'::regconfig, coalesce(title, '')), 'A') || "
            "setweight(to_tsvector('english'::regconfig, coalesce(topic, '')), 'B')",
            persisted=True,
        ),
    )


class DocumentSegment(IdMixin, Base):
    __tablename__ = "document_segments"
    __table_args__ = (
        Index("uq_document_segments__example_ordinal", "writing_example_id", "ordinal", unique=True),
        Index("ix_document_segments__tsv", "tsv", postgresql_using="gin"),
        Index("ix_document_segments__workspace_id", "workspace_id"),
    )

    writing_example_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_examples.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed("to_tsvector('english'::regconfig, text)", persisted=True))


class DocumentSegmentEmbedding(Base):
    """Embeddings of personal samples, kept apart from resource embeddings (corpus separation)."""

    __tablename__ = "document_segment_embeddings"
    __table_args__ = (
        Index(
            "ix_document_segment_embeddings__embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_document_segment_embeddings__workspace_id", "workspace_id"),
    )

    segment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_segments.id", ondelete="CASCADE"), primary_key=True
    )
    embedding_model: Mapped[str] = mapped_column(String(64), primary_key=True)
    writing_example_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_examples.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)


class WritingDnaProfile(IdMixin, TimestampMixin, Base):
    """One profile per workspace (MVP). `current_version_id` points at the newest immutable version."""

    __tablename__ = "writing_dna_profiles"
    __table_args__ = (
        CheckConstraint(_in("status", PROFILE_STATUSES), name="status"),
        CheckConstraint(_in("analysis_state", ANALYSIS_STATES), name="analysis_state"),
        Index("uq_writing_dna_profiles__workspace_id", "workspace_id", unique=True),
    )

    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("writing_dna_versions.id", ondelete="SET NULL", use_alter=True),
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'insufficient'"))
    analysis_state: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'idle'"))
    analysis_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("background_jobs.id", ondelete="SET NULL")
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error_message: Mapped[str | None] = mapped_column(Text)
    last_analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The user writes only one content type on purpose, so "established" does not need two types.
    single_content_type: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # Opinions found in samples are context only when the user turns this on (docs/INTELLIGENCE.md §5.3).
    use_past_positions: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class WritingDnaVersion(IdMixin, Base):
    """An immutable snapshot of the observed profile. Never updated (trigger), only created or deleted."""

    __tablename__ = "writing_dna_versions"
    __table_args__ = (
        CheckConstraint(_in("status", PROFILE_STATUSES), name="status"),
        CheckConstraint(_in("trigger", VERSION_TRIGGERS), name="trigger"),
        Index("uq_writing_dna_versions__profile_version", "profile_id", "version_number", unique=True),
        Index("ix_writing_dna_versions__workspace_id", "workspace_id"),
    )

    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_dna_profiles.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    stylometry: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    sample_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=False)
    model_info: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    quality: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    analysis_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class DnaObservation(IdMixin, Base):
    """An evidence-bearing observation. `key` is stable across versions so overrides survive reanalysis."""

    __tablename__ = "dna_observations"
    __table_args__ = (
        CheckConstraint(_in("layer", LAYERS), name="layer"),
        CheckConstraint(_in("classification", CLASSIFICATIONS), name="classification"),
        CheckConstraint(_in("confidence", CONFIDENCES), name="confidence"),
        CheckConstraint("support_count >= 0 AND sample_count >= support_count", name="support"),
        Index("ix_dna_observations__version_layer", "version_id", "layer"),
        Index("uq_dna_observations__version_key", "version_id", "key", unique=True),
        Index("ix_dna_observations__workspace_id", "workspace_id"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_dna_versions.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    layer: Mapped[str] = mapped_column(String(16), nullable=False)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    classification: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[str] = mapped_column(String(8), nullable=False)
    support_count: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)  # stylometry | llm
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    applies_to: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))


class DnaObservationOverride(IdMixin, TimestampMixin, Base):
    __tablename__ = "dna_observation_overrides"
    __table_args__ = (
        CheckConstraint(_in("action", OVERRIDE_ACTIONS), name="action"),
        CheckConstraint("action <> 'edit' OR edited_statement IS NOT NULL", name="edit_has_statement"),
        Index(
            "uq_dna_observation_overrides__workspace_id_observation_key",
            "workspace_id",
            "observation_key",
            unique=True,
        ),
    )

    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    observation_key: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(8), nullable=False)
    edited_statement: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class UserWritingPreference(IdMixin, TimestampMixin, Base):
    """Explicit rules from the user. They outrank anything observed."""

    __tablename__ = "user_writing_preferences"
    __table_args__ = (
        CheckConstraint(_in("kind", PREFERENCE_KINDS), name="kind"),
        CheckConstraint(_in("source", PREFERENCE_SOURCES), name="source"),
        Index("ix_user_writing_preferences__workspace_id_kind", "workspace_id", "kind"),
    )

    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'explicit'"))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
