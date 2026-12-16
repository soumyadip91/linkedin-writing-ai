"""Generation (Orchestrator): writing projects, generation runs and steps, drafts, versions and provenance.

Separation (docs/INTELLIGENCE.md §2.1): a draft records each knowledge source it used in its own table.
Professional knowledge (`draft_knowledge_references`), verified research claims (`draft_claim_references`) and the
user's resource passages (`resource_generation_references`) are never merged, so the provenance panel can say exactly
which system contributed what. Writing DNA is recorded on the run (`dna_version_id`) and exemplar ids live in the
`exemplars` step output: they shape style only and are never cited as evidence.

Steps record ids, hashes, counts and costs. Prompt text is rebuilt from ids when a run resumes, so private text is
not copied into step rows.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin

PROJECT_STATUSES = ("active", "archived")
RUN_KINDS = ("generate", "refine", "evaluate_only", "dna_test")
RUN_STATUSES = (
    "queued",
    "waiting_research",
    "running",
    "awaiting_angle",
    "completed",
    "failed",
    "cancelled",
)
ACTIVE_RUN_STATUSES = ("queued", "waiting_research", "running", "awaiting_angle")
STEP_STATUSES = ("running", "completed", "failed", "skipped")
DRAFT_STATUSES = ("draft", "final", "exported")
VERSION_ORIGINS = ("ai_generate", "ai_refine", "user_edit", "restore")
KNOWLEDGE_PURPOSES = ("required_skill", "retrieved")
RESOURCE_PURPOSES = ("evidence", "brand", "audience", "craft", "contrast")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ws_fk() -> Any:
    return ForeignKey("workspaces.id", ondelete="CASCADE")


def _user_fk() -> Any:
    return mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))


class ContentProject(IdMixin, TimestampMixin, Base):
    __tablename__ = "content_projects"
    __table_args__ = (
        CheckConstraint(_in("status", PROJECT_STATUSES), name="status"),
        Index("ix_content_projects__workspace_updated", "workspace_id", "updated_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    mode_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_modes.id", ondelete="SET NULL")
    )
    audience: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'active'"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GenerationRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "generation_runs"
    __table_args__ = (
        CheckConstraint(_in("kind", RUN_KINDS), name="kind"),
        CheckConstraint(_in("status", RUN_STATUSES), name="status"),
        Index("ix_generation_runs__project_created", "project_id", "created_at"),
        Index("ix_generation_runs__workspace_created", "workspace_id", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_projects.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'generate'"))
    mode_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_modes.id", ondelete="SET NULL")
    )
    mode_slug: Mapped[str | None] = mapped_column(String(64))
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    dna_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_dna_versions.id", ondelete="SET NULL")
    )
    research_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_sessions.id", ondelete="SET NULL")
    )
    publication_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mastery_publications.id", ondelete="SET NULL")
    )
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    intent: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    mode_selection: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    angles: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    selected_angle: Mapped[int | None] = mapped_column(Integer)
    context_budget_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    warnings: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'queued'"))
    current_step: Mapped[str | None] = mapped_column(String(32))
    stage_message: Mapped[str | None] = mapped_column(String(300))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default=text("0"))
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("background_jobs.id", ondelete="SET NULL")
    )
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generated_drafts.id", ondelete="SET NULL", use_alter=True)
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GenerationStep(IdMixin, Base):
    __tablename__ = "generation_steps"
    __table_args__ = (
        UniqueConstraint("run_id", "step_key", name="uq_generation_steps__run_step_key"),
        CheckConstraint(_in("status", STEP_STATUSES), name="status"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generation_runs.id", ondelete="CASCADE"), nullable=False
    )
    step_key: Mapped[str] = mapped_column(String(32), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str | None] = mapped_column(String(32))
    input_ref: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    tokens: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default=text("0"))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GeneratedDraft(IdMixin, TimestampMixin, Base):
    __tablename__ = "generated_drafts"
    __table_args__ = (
        CheckConstraint(_in("status", DRAFT_STATUSES), name="status"),
        Index("ix_generated_drafts__project_id", "project_id"),
        Index("ix_generated_drafts__workspace_updated", "workspace_id", "updated_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_projects.id", ondelete="SET NULL")
    )
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_versions.id", ondelete="SET NULL", use_alter=True)
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    mode_slug: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'draft'"))
    representative: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DraftVersion(IdMixin, Base):
    __tablename__ = "draft_versions"
    __table_args__ = (
        UniqueConstraint("draft_id", "version_number", name="uq_draft_versions__draft_version"),
        CheckConstraint(_in("origin", VERSION_ORIGINS), name="origin"),
        Index(
            "ix_draft_versions__plain_text_tsv",
            text("to_tsvector('english'::regconfig, plain_text)"),
            postgresql_using="gin",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    draft_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generated_drafts.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    doc: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    plain_text: Mapped[str] = mapped_column(Text, nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    generation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generation_runs.id", ondelete="SET NULL")
    )
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_versions.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class DraftKnowledgeReference(Base):
    """Professional knowledge (PWM) a version was written with. Knowledge versions are immutable, so the
    reference stays exact even after an item is edited or retired."""

    __tablename__ = "draft_knowledge_references"
    __table_args__ = (CheckConstraint(_in("purpose", KNOWLEDGE_PURPOSES), name="purpose"),)

    draft_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_versions.id", ondelete="CASCADE"), primary_key=True
    )
    knowledge_item_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_item_versions.id", ondelete="RESTRICT"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    score: Mapped[float | None] = mapped_column(Float)


class DraftClaimReference(IdMixin, Base):
    """A verified research claim a version cites with a `[C#]` marker.

    The statement and status are kept as they were when the draft was written: research can be deleted later
    (claim_id becomes NULL) and the draft must still say what it relied on.
    """

    __tablename__ = "draft_claim_references"
    __table_args__ = (
        UniqueConstraint("draft_version_id", "marker"),
        Index("ix_draft_claim_references__claim_id", "claim_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    draft_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_versions.id", ondelete="CASCADE"), nullable=False
    )
    claim_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_claims.id", ondelete="SET NULL")
    )
    research_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_sessions.id", ondelete="SET NULL")
    )
    marker: Mapped[str] = mapped_column(String(8), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    claim_status: Mapped[str] = mapped_column(String(16), nullable=False)
    spans: Mapped[list[dict[str, int]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))


class ResourceGenerationReference(IdMixin, Base):
    """A passage from the user's resource library a version cites with an `[R#]` marker.

    No copy of the passage is kept: if the user deletes the resource, the reference points at nothing and the
    provenance panel says so.
    """

    __tablename__ = "resource_generation_references"
    __table_args__ = (
        UniqueConstraint("draft_version_id", "marker"),
        CheckConstraint(_in("purpose", RESOURCE_PURPOSES), name="purpose"),
        Index("ix_resource_generation_references__resource_id", "resource_id"),
        Index("ix_resource_generation_references__draft_version_id", "draft_version_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    draft_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_versions.id", ondelete="CASCADE"), nullable=False
    )
    resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="SET NULL")
    )
    segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resource_segments.id", ondelete="SET NULL")
    )
    marker: Mapped[str] = mapped_column(String(8), nullable=False)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'evidence'"))
    used_span: Mapped[list[dict[str, int]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    retrieval_score: Mapped[float | None] = mapped_column(Float)


class ResourcePermissionProject(Base):
    """Projects a resource may be used in when its permission scope is `selected_projects`."""

    __tablename__ = "resource_permission_projects"

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_projects.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
