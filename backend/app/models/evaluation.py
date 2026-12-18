"""Evaluation, feedback and learning (Writing Critic and Continuous Learning, docs/INTELLIGENCE.md §9 and §10).

- `writing_evaluations`: one critique of one draft version. `result` holds the full structured output; the critic
  never produces an overall numeric score.
- `evaluation_findings`: one row per finding (rubric criterion, detector hit, voice deviation, evidence issue), with
  character spans into the version's text, so recurring weaknesses can be counted and a refinement can say which
  findings it resolved.
- `user_feedback`: what the user told us: ratings, accepted or dismissed findings, comments, and the diff of an edit
  they made to an AI version.
- `learning_events`: patterns noticed in that feedback and proposals made from them. A proposal changes the Writing
  DNA only when the user approves it; nothing is applied silently.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin

REVISION_STATUSES = ("ready", "revise_recommended", "revise_required")
FINDING_SOURCES = ("rubric", "detector", "voice", "evidence")
VERDICTS = ("pass", "needs_work", "fail", "not_assessed")
SEVERITIES = ("low", "medium", "high")
FEEDBACK_KINDS = ("rating", "thumbs", "suggestion_accepted", "suggestion_rejected", "comment", "edit_diff")
LEARNING_STATUSES = ("observed", "proposed", "approved", "rejected", "applied")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ws() -> Any:
    return mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)


class WritingEvaluation(IdMixin, Base):
    __tablename__ = "writing_evaluations"
    __table_args__ = (
        CheckConstraint(_in("revision_status", REVISION_STATUSES), name="revision_status"),
        Index("ix_writing_evaluations__draft_version_id", "draft_version_id"),
        Index("ix_writing_evaluations__workspace_created", "workspace_id", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = _ws()
    draft_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_versions.id", ondelete="CASCADE"), nullable=False
    )
    generation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generation_runs.id", ondelete="SET NULL")
    )
    rubric_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rubrics.id", ondelete="SET NULL")
    )
    revision_status: Mapped[str] = mapped_column(String(24), nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    critic_model: Mapped[str | None] = mapped_column(String(100))
    critic_available: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class EvaluationFinding(IdMixin, Base):
    __tablename__ = "evaluation_findings"
    __table_args__ = (
        CheckConstraint(_in("source", FINDING_SOURCES), name="source"),
        CheckConstraint(_in("verdict", VERDICTS), name="verdict"),
        CheckConstraint(_in("severity", SEVERITIES), name="severity"),
        CheckConstraint(
            "(span_start IS NULL AND span_end IS NULL) OR (span_start >= 0 AND span_end >= span_start)",
            name="span",
        ),
        Index("ix_evaluation_findings__evaluation_id", "evaluation_id"),
        Index("ix_evaluation_findings__workspace_type", "workspace_id", "type"),
    )

    workspace_id: Mapped[uuid.UUID] = _ws()
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_evaluations.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    criterion_key: Mapped[str | None] = mapped_column(String(64))
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    blocking: Mapped[bool] = mapped_column(Boolean, nullable=False)
    span_start: Mapped[int | None] = mapped_column(Integer)
    span_end: Mapped[int | None] = mapped_column(Integer)
    excerpt: Mapped[str | None] = mapped_column(String(400))
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    direction: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    resolved_in_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_versions.id", ondelete="SET NULL")
    )


class UserFeedback(IdMixin, Base):
    __tablename__ = "user_feedback"
    __table_args__ = (
        CheckConstraint(_in("kind", FEEDBACK_KINDS), name="kind"),
        Index("ix_user_feedback__workspace_created", "workspace_id", "created_at"),
        Index("ix_user_feedback__draft_version_id", "draft_version_id"),
    )

    workspace_id: Mapped[uuid.UUID] = _ws()
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generated_drafts.id", ondelete="CASCADE")
    )
    draft_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_versions.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)
    target_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class LearningEvent(IdMixin, TimestampMixin, Base):
    __tablename__ = "learning_events"
    __table_args__ = (
        CheckConstraint(_in("status", LEARNING_STATUSES), name="status"),
        Index("ix_learning_events__workspace_status", "workspace_id", "status"),
        Index(
            "uq_learning_events__open_proposal",
            "workspace_id",
            "pattern_key",
            unique=True,
            postgresql_where=text("status = 'proposed'"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = _ws()
    source_feedback_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user_feedback.id", ondelete="SET NULL")
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    pattern_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resulting_preference_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user_writing_preferences.id", ondelete="SET NULL")
    )
    resulting_dna_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("writing_dna_versions.id", ondelete="SET NULL")
    )
