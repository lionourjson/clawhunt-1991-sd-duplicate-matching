"""Demand and capability records plus durable duplicate decisions."""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, JSON, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditMixin, Base


class SDItem(AuditMixin, Base):
    __tablename__ = "sd_items"
    __table_args__ = (
        CheckConstraint("kind IN ('request', 'capability')", name="ck_sd_items_kind"),
        CheckConstraint("status IN ('draft', 'pending_review', 'published', 'closed', 'rejected')", name="ck_sd_items_status"),
        Index("ix_sd_items_scope_created", "org_id", "site_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    kind_type: Mapped[str] = mapped_column(String(96), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    embedding: Mapped[list[float] | None] = mapped_column(JSON)
    close_reason: Mapped[str | None] = mapped_column(String(32))
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sd_items.id", ondelete="RESTRICT"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DuplicateDecision(AuditMixin, Base):
    __tablename__ = "sd_duplicate_decisions"
    __table_args__ = (
        UniqueConstraint("org_id", "site_id", "left_item_id", "right_item_id", name="uq_sd_duplicate_pair"),
        CheckConstraint("left_item_id < right_item_id", name="ck_sd_duplicate_pair_order"),
        CheckConstraint("decision = 'not_duplicate'", name="ck_sd_duplicate_decision"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    left_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sd_items.id", ondelete="CASCADE"), nullable=False)
    right_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sd_items.id", ondelete="CASCADE"), nullable=False)
    decision: Mapped[str] = mapped_column(String(24), nullable=False, default="not_duplicate")
    decided_by: Mapped[str] = mapped_column(String(64), nullable=False)
