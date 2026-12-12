from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.catalog import enum_check
from app.db.models.seller import VersionedEntity
from app.schemas.common import InquiryItemStatus, InquiryStatus

ACTIVE_INQUIRY_STATUSES = (InquiryStatus.PENDING, InquiryStatus.PARTIAL, InquiryStatus.ACCEPTED)
ACTIVE_BUNDLE_INDEX = "uq_inquiries_active_bundle_customer"


class Inquiry(VersionedEntity):
    __tablename__ = "inquiries"
    __table_args__ = (
        enum_check("status", InquiryStatus, name="ck_inquiries_status"),
        CheckConstraint("version >= 1", name="ck_inquiries_version"),
        CheckConstraint("total_minor >= 0", name="ck_inquiries_total"),
        CheckConstraint("currency = 'RUB'", name="ck_inquiries_currency"),
        CheckConstraint("char_length(contact_name) BETWEEN 2 AND 100", name="ck_inquiries_name"),
        CheckConstraint("contact_phone ~ '^[+][1-9][0-9]{1,14}$'", name="ck_inquiries_phone"),
        Index("ix_inquiries_event_id", "event_id"),
        Index("ix_inquiries_run_id", "run_id"),
        Index("ix_inquiries_bundle_id", "bundle_id"),
        Index("ix_inquiries_customer_newest", "customer_id", text("created_at DESC"), "id"),
        Index(
            ACTIVE_BUNDLE_INDEX,
            "bundle_id",
            "customer_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'partial', 'accepted')"),
        ),
    )

    customer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    event_id: Mapped[UUID] = mapped_column(ForeignKey("events.id"))
    run_id: Mapped[UUID] = mapped_column(ForeignKey("recommendation_runs.id"))
    bundle_id: Mapped[UUID] = mapped_column(ForeignKey("recommendation_bundles.id"))
    status: Mapped[str] = mapped_column(String(9))
    contact_name: Mapped[str] = mapped_column(String(100))
    contact_email: Mapped[str] = mapped_column(String(254))
    contact_phone: Mapped[str | None] = mapped_column(String(16))
    message: Mapped[str | None] = mapped_column(String(1000))
    total_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    event_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    items: Mapped[list[InquiryItem]] = relationship(lazy="raise", order_by="InquiryItem.company_id")


class InquiryItem(VersionedEntity):
    __tablename__ = "inquiry_items"
    __table_args__ = (
        enum_check("status", InquiryItemStatus, name="ck_inquiry_items_status"),
        CheckConstraint("version >= 1", name="ck_inquiry_items_version"),
        CheckConstraint(
            "(status = 'accepted') = (accepted_at IS NOT NULL)",
            name="ck_inquiry_items_accepted_at",
        ),
        UniqueConstraint("inquiry_id", "company_id", name="uq_inquiry_items_inquiry_company"),
        Index("ix_inquiry_items_company_status_newest", "company_id", "status", "created_at"),
    )

    inquiry_id: Mapped[UUID] = mapped_column(ForeignKey("inquiries.id"))
    company_id: Mapped[UUID] = mapped_column(ForeignKey("companies.id"))
    status: Mapped[str] = mapped_column(String(9))
    lines_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    response_message: Mapped[str | None] = mapped_column(String(1000))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    inquiry: Mapped[Inquiry] = relationship(lazy="raise", viewonly=True)
