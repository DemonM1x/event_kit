from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StrictInt, model_validator

from app.recommendation_engine.types import (
    ALLOWED_FORMATS,
    EventFormat,
    EventType,
    Priority,
    RequirementCode,
)
from app.schemas.catalog import IncludedItem, OfferRead, VenueRead
from app.schemas.common import (
    DTO,
    Count,
    EntityMeta,
    Money,
    Positive,
    Price,
    Text,
    Timestamp,
    patch_model,
    require_unique,
)

Guests = Annotated[StrictInt, Field(ge=1, le=1000)]
Availability = Literal["available", "unavailable", "unknown"]


class RequirementInput(DTO):
    code: RequirementCode
    priority: Priority


class EventWrite(DTO):
    title: Annotated[Text, Field(min_length=2, max_length=120)]
    city_id: UUID
    event_type: EventType
    format: EventFormat
    starts_at: Timestamp
    duration_minutes: Annotated[StrictInt, Field(ge=60, le=1440, multiple_of=30)]
    guests_count: Guests
    budget_minor: Price
    requirements: Annotated[list[RequirementInput], Field(max_length=20)]

    @model_validator(mode="after")
    def check_format_and_requirements(self) -> Self:
        if self.format not in ALLOWED_FORMATS[self.event_type]:
            raise ValueError("format is invalid for event type")
        require_unique([item.code for item in self.requirements])
        return self


EventPatch = patch_model("EventPatch", EventWrite)


class EventRead(EntityMeta, EventWrite):
    ends_at: Timestamp


class GenerateRequest(DTO):
    venue_id: UUID | None = None
    max_bundles: Annotated[StrictInt, Field(ge=1, le=3)] = 3


class RequirementResult(DTO):
    code: RequirementCode
    quantity_required: Positive
    priority: Priority
    quantity_included: Count
    quantity_missing: Count
    reason_code: str
    explanation: str


class CostLine(DTO):
    listing_type: Literal["venue", "offer"]
    listing_id: UUID
    company_id: UUID
    title: Text
    quantity: Positive
    price_unit: Literal["item", "hour", "day", "person", "flat"]
    unit_price_minor: Price
    billing_units: Positive
    delivery_minor: Money
    total_minor: Money
    coverage: list[IncludedItem]
    availability: Availability


class BundleRead(DTO):
    id: UUID
    venue_id: UUID
    strategy: Literal["cheapest", "balanced", "fewer_suppliers"]
    score: Annotated[StrictInt, Field(ge=0, le=100)]
    requirements: list[RequirementResult]
    lines: list[CostLine]
    unfulfilled_optional: list[IncludedItem]
    total_minor: Money
    budget_reserve_minor: Money
    supplier_count: Positive
    availability: Availability
    explanations: list[str]


class Diagnostics(DTO):
    eligible_venues: Count
    reason_codes: list[str]


class RecommendationRunRead(DTO):
    id: UUID
    event_id: UUID
    event_version: Positive
    algorithm_version: str
    created_at: Timestamp
    expires_at: Timestamp
    status: Literal["ok", "no_match"]
    bundles: list[BundleRead]
    diagnostics: Diagnostics


class VenueCandidate(DTO):
    venue: VenueRead
    availability: Availability
    estimated_venue_cost_minor: Money
    missing_requirements: list[RequirementResult]


class SponsoredOfferRead(DTO):
    offer: OfferRead
    label: Literal["sponsored"]


class SponsoredOffersRead(DTO):
    items: list[SponsoredOfferRead]
