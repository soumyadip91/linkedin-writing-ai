"""Account data rights: full data exports (portability) requested from Settings.

An export is a ZIP built by a background job and kept in object storage for a limited time. Account deletion needs
no table of its own: it marks the user `pending_deletion` and queues a purge job (see `app/domain/account_data`).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin

EXPORT_STATUSES = ("queued", "running", "ready", "failed", "expired")


class DataExport(IdMixin, TimestampMixin, Base):
    __tablename__ = "data_exports"
    __table_args__ = (
        CheckConstraint(f"status IN ({', '.join(repr(s) for s in EXPORT_STATUSES)})", name="status"),
        Index("ix_data_exports__workspace_created", "workspace_id", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="queued")
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("background_jobs.id", ondelete="SET NULL")
    )
    storage_key: Mapped[str | None] = mapped_column(String(300))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    error_message: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


__all__ = ["EXPORT_STATUSES", "DataExport"]
