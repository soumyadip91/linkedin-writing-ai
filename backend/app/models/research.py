"""Research (RIN): workspace-private research sessions, sources, claims with verified quotes, and briefs.

Separation (docs/INTELLIGENCE.md §4): research output is evidence for one workspace. It is never written into
Writing DNA or Professional Writing Mastery, and it reaches the resource library only when a user explicitly
saves a source.

Traceability: every claim row links to at least one `research_claim_sources` row naming a stored source and the
verbatim quote that supports it. `quote_verified` is set by code (the quote was located in the stored source text),
never by the model.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin

DEPTHS = ("quick", "standard", "deep")
SESSION_STATUSES = (
    "queued",
    "planning",
    "searching",
    "fetching",
    "analyzing",
    "synthesizing",
    "completed",
    "failed",
    "cancelled",
)
ACTIVE_SESSION_STATUSES = ("queued", "planning", "searching", "fetching", "analyzing", "synthesizing")
FETCH_STATUSES = ("pending", "fetched", "failed", "blocked", "skipped")
CLAIM_TYPES = ("fact", "statistic", "quote", "interpretation", "hypothesis", "opinion")
CLAIM_STATUSES = ("supported", "single_source", "conflicting", "unverified", "outdated")
BRIEF_GENERATORS = ("ai", "deterministic")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ws_fk() -> Any:
    return ForeignKey("workspaces.id", ondelete="CASCADE")


class ResearchSession(IdMixin, TimestampMixin, Base):
    __tablename__ = "research_sessions"
    __table_args__ = (
        CheckConstraint(_in("depth", DEPTHS), name="depth"),
        CheckConstraint(_in("status", SESSION_STATUSES), name="status"),
        CheckConstraint("recency_days IS NULL OR recency_days > 0", name="recency_days"),
        Index("ix_research_sessions__workspace_created", "workspace_id", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    focus_questions: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))
    depth: Mapped[str] = mapped_column(String(16), nullable=False)
    recency_days: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'queued'"))
    stage_message: Mapped[str | None] = mapped_column(String(300))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    search_provider: Mapped[str | None] = mapped_column(String(32))
    query_plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    stats: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    search_calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    search_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default=text("0"))
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("background_jobs.id", ondelete="SET NULL")
    )
    rerun_of_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_sessions.id", ondelete="SET NULL")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResearchSource(IdMixin, Base):
    __tablename__ = "research_sources"
    __table_args__ = (
        UniqueConstraint("session_id", "normalized_url"),
        CheckConstraint(_in("fetch_status", FETCH_STATUSES), name="fetch_status"),
        CheckConstraint("authority_tier BETWEEN 1 AND 4", name="authority_tier"),
        Index("ix_research_sources__session", "session_id"),
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_url: Mapped[str] = mapped_column(Text, nullable=False)
    final_url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(String(500))
    publisher: Mapped[str | None] = mapped_column(String(300))
    author: Mapped[str | None] = mapped_column(String(300))
    published_at: Mapped[date | None] = mapped_column(Date)
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    owner_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    authority_tier: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    tier_reason: Mapped[str] = mapped_column(String(200), nullable=False)
    search_query: Mapped[str | None] = mapped_column(Text)
    search_rank: Mapped[int | None] = mapped_column(Integer)
    snippet: Mapped[str | None] = mapped_column(Text)
    fetch_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    fetch_error: Mapped[str | None] = mapped_column(String(64))
    http_status: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(String(100))
    robots_allowed: Mapped[bool | None] = mapped_column(Boolean)
    snapshot_key: Mapped[str | None] = mapped_column(String(300))
    text_key: Mapped[str | None] = mapped_column(String(300))
    char_count: Mapped[int | None] = mapped_column(Integer)
    content_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32))
    saved_resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("resources.id", ondelete="SET NULL")
    )


class ResearchClaim(IdMixin, Base):
    __tablename__ = "research_claims"
    __table_args__ = (
        UniqueConstraint("session_id", "ordinal"),
        CheckConstraint(_in("claim_type", CLAIM_TYPES), name="claim_type"),
        CheckConstraint(_in("status", CLAIM_STATUSES), name="status"),
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    claim_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    status_reason: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(32))
    as_of: Mapped[str | None] = mapped_column(String(32))
    entities: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))
    flags: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))
    source_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    verified_source_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class ResearchClaimSource(IdMixin, Base):
    """One source's evidence for a claim: the verbatim quote and where (if anywhere) it was found."""

    __tablename__ = "research_claim_sources"
    __table_args__ = (
        CheckConstraint(
            "NOT quote_verified OR (char_start IS NOT NULL AND char_end IS NOT NULL AND char_end > char_start)",
            name="verified_has_offsets",
        ),
        Index("ix_research_claim_sources__claim", "claim_id"),
        Index("ix_research_claim_sources__source", "source_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    claim_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_claims.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False
    )
    stated_claim: Mapped[str] = mapped_column(Text, nullable=False)
    verbatim_quote: Mapped[str] = mapped_column(Text, nullable=False)
    quote_verified: Mapped[bool] = mapped_column(Boolean, nullable=False)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(32))


class ResearchBrief(IdMixin, Base):
    __tablename__ = "research_briefs"
    __table_args__ = (
        UniqueConstraint("session_id"),
        CheckConstraint(_in("generated_by", BRIEF_GENERATORS), name="generated_by"),
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _ws_fk(), nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    generated_by: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str | None] = mapped_column(String(96))
    fallback_reason: Mapped[str | None] = mapped_column(String(64))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    markdown: Mapped[str] = mapped_column(Text, nullable=False)
