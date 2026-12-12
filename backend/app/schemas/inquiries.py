from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.schemas.auth import Email, Name, Phone
from app.schemas.common import (
    DTO,
    Count,
    InquiryItemStatus,
    InquiryStatus,
    Money,
    Multiline,
    Positive,
    Text,
    Timestamp,
)
from app.schemas.events import CostLine, EventRead, Guests

Message = Annotated[Multiline, Field(max_length=1000)]


class InquiryCreate(DTO):
    run_id: UUID
    bundle_id: UUID
    contact_name: Name
    contact_email: Email
    contact_phone: Phone | None = None
    message: Message = ""


class InquiryItemRead(DTO):
    id: UUID
    company_id: UUID
    status: InquiryItemStatus
    lines: list[CostLine]
    response_message: Message | None
    version: Positive
    updated_at: Timestamp


class InquiryRead(DTO):
    id: UUID
    event_id: UUID
    bundle_id: UUID
    status: InquiryStatus
    created_at: Timestamp
    updated_at: Timestamp
    version: Positive
    total_minor: Money
    currency: Literal["RUB"]
    items: list[InquiryItemRead]


class InquiryEventSnapshot(EventRead):
    schema_version: Literal[1] = 1


class InquiryLinesSnapshot(DTO):
    schema_version: Literal[1] = 1
    lines: Annotated[list[CostLine], Field(min_length=1)]


class EventSummary(DTO):
    title: Text
    city_id: UUID
    starts_at: Timestamp
    ends_at: Timestamp
    guests_count: Guests


class SellerInquiryRead(InquiryItemRead):
    inquiry_id: UUID
    event_summary: EventSummary
    contact_name: Name
    contact_email: Email
    contact_phone: Phone | None
    message: Message


class SellerDecision(DTO):
    status: Literal["accepted", "rejected"]
    response_message: Message | None = None


class AnalyticsRead(DTO):
    date_from: date = Field(alias="from")
    to: date
    impressions: Count
    views: Count
    inquiries: Count
    accepted: Count
    conversion_rate: Annotated[float, Field(ge=0)] | None


class PromotionRequestCreate(DTO):
    listing_type: Literal["venue", "offer"]
    listing_id: UUID


class PromotionRequestRead(PromotionRequestCreate):
    id: UUID
    status: Literal["pending", "approved", "rejected"]
    created_at: Timestamp
