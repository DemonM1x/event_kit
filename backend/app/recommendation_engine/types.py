from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from app.recommendation_engine.availability import Availability, AvailabilityInterval


class EventType(StrEnum):
    CONFERENCE = "conference"
    BIRTHDAY = "birthday"
    CORPORATE = "corporate"


class EventFormat(StrEnum):
    TALKS = "talks"
    BANQUET = "banquet"
    PARTY = "party"
    WORKSHOP = "workshop"
    NETWORKING = "networking"


ALLOWED_FORMATS = {
    EventType.CONFERENCE: (EventFormat.TALKS, EventFormat.WORKSHOP, EventFormat.NETWORKING),
    EventType.BIRTHDAY: (EventFormat.BANQUET, EventFormat.PARTY),
    EventType.CORPORATE: tuple(EventFormat),
}


class RequirementCode(StrEnum):
    CHAIRS = "chairs"
    TABLES = "tables"
    PROJECTOR = "projector"
    SCREEN = "screen"
    MICROPHONE = "microphone"
    SOUND_SYSTEM = "sound_system"
    WIFI = "wifi"
    CATERING = "catering"
    VIDEO_RECORDING = "video_recording"
    LIGHTING = "lighting"


class Priority(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"


class Category(StrEnum):
    VENUE = "venue"
    AV = "av"
    FURNITURE = "furniture"
    CATERING = "catering"


class OfferKind(StrEnum):
    PRODUCT = "product"
    SERVICE = "service"


class VenuePriceUnit(StrEnum):
    HOUR = "hour"
    DAY = "day"


class OfferPriceUnit(StrEnum):
    ITEM = "item"
    HOUR = "hour"
    DAY = "day"
    PERSON = "person"
    FLAT = "flat"


class ListingStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class BundleStrategy(StrEnum):
    CHEAPEST = "cheapest"
    BALANCED = "balanced"
    FEWER_SUPPLIERS = "fewer_suppliers"


class RuleFormula(StrEnum):
    FIXED = "fixed"
    GUESTS = "guests"
    CEIL_GUESTS_DIVISOR = "ceil_guests_divisor"
    CEIL_HOURS = "ceil_hours"


PriceUnit = VenuePriceUnit | OfferPriceUnit


@dataclass(frozen=True)
class ItemQuantity:
    code: RequirementCode
    quantity: int


IncludedItem = ItemQuantity


@dataclass(frozen=True)
class EventRequirementInput:
    code: RequirementCode
    priority: Priority


@dataclass(frozen=True)
class EventSpec:
    id: UUID
    city_id: UUID
    event_type: EventType
    format: EventFormat
    starts_at: datetime
    duration_minutes: int
    guests_count: int
    budget_minor: int
    requirements: tuple[EventRequirementInput, ...] = ()
    version: int = 1

    @property
    def ends_at(self) -> datetime:
        return self.starts_at + timedelta(minutes=self.duration_minutes)


@dataclass(frozen=True)
class VenueSpec:
    id: UUID
    company_id: UUID
    city_id: UUID
    title: str
    capacity: int
    price_minor: int
    price_unit: VenuePriceUnit
    formats: tuple[EventFormat, ...]
    included_items: tuple[ItemQuantity, ...]
    power_watts: int
    external_catering_allowed: bool
    setup_buffer_minutes: int
    teardown_buffer_minutes: int
    status: ListingStatus
    availability_intervals: tuple[AvailabilityInterval, ...] = ()
    version: int = 1


@dataclass(frozen=True)
class OfferSpec:
    id: UUID
    company_id: UUID
    title: str
    kind: OfferKind
    category: Category
    city_ids: tuple[UUID, ...]
    price_minor: int
    price_unit: OfferPriceUnit
    quantity_available: int
    provides: tuple[ItemQuantity, ...]
    power_watts: int
    delivery_minor: int
    setup_minutes: int
    teardown_minutes: int
    status: ListingStatus
    availability_intervals: tuple[AvailabilityInterval, ...] = ()
    version: int = 1


@dataclass(frozen=True)
class RequirementRule:
    code: RequirementCode
    priority: Priority
    formula: RuleFormula
    base_quantity: int | None
    reason_code: str
    explanation: str
    event_type: EventType | None = None
    format: EventFormat | None = None
    ruleset_version: int = 1


@dataclass(frozen=True)
class Requirement:
    code: RequirementCode
    quantity: int
    priority: Priority
    reason_codes: tuple[str, ...]
    explanations: tuple[str, ...]

    @property
    def reason_code(self) -> str:
        return self.reason_codes[0] if self.reason_codes else ""

    @property
    def explanation(self) -> str:
        return "; ".join(self.explanations)


@dataclass(frozen=True)
class VenueRequirementBreakdown:
    code: RequirementCode
    quantity_required: int
    priority: Priority
    quantity_included: int
    quantity_missing: int
    reason_codes: tuple[str, ...]
    explanations: tuple[str, ...]

    @property
    def reason_code(self) -> str:
        return self.reason_codes[0] if self.reason_codes else ""

    @property
    def explanation(self) -> str:
        return "; ".join(self.explanations)


@dataclass(frozen=True)
class VenueEvaluation:
    eligible: bool
    reason_codes: tuple[str, ...]
    requirements: tuple[VenueRequirementBreakdown, ...]
    availability: Availability
    venue_cost_minor: int


@dataclass(frozen=True)
class OfferSelection:
    offer_id: UUID
    quantity: int
    offer: OfferSpec | None = None


@dataclass(frozen=True)
class CostLine:
    listing_type: str
    listing_id: UUID
    company_id: UUID
    title: str
    quantity: int
    price_unit: PriceUnit
    unit_price_minor: int
    billing_units: int
    delivery_minor: int
    total_minor: int
    coverage: tuple[ItemQuantity, ...]
    availability: Availability


@dataclass(frozen=True)
class BundleEvaluation:
    eligible: bool
    reason_codes: tuple[str, ...]
    coverage: tuple[ItemQuantity, ...]
    unfulfilled_optional: tuple[ItemQuantity, ...]
    total_minor: int
    supplier_count: int
    availability: Availability
    score: int = 0
    lines: tuple[CostLine, ...] = ()
    budget_reserve_minor: int = 0
    requirements: tuple[VenueRequirementBreakdown, ...] = ()
    explanations: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecommendationInput:
    event: EventSpec
    venues: tuple[VenueSpec, ...]
    offers: tuple[OfferSpec, ...]
    rules: tuple[RequirementRule, ...]
    selected_venue_id: UUID | None = None
    max_bundles: int = 3
    algorithm_version: str = "rules-1/engine-1"


@dataclass(frozen=True)
class RecommendationBundle:
    venue_id: UUID
    strategy: BundleStrategy
    score: int
    requirements: tuple[VenueRequirementBreakdown, ...]
    lines: tuple[CostLine, ...]
    unfulfilled_optional: tuple[ItemQuantity, ...]
    total_minor: int
    budget_reserve_minor: int
    supplier_count: int
    availability: Availability
    explanations: tuple[str, ...]


@dataclass(frozen=True)
class RecommendationDiagnostics:
    eligible_venues: int
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class RecommendationResult:
    bundles: tuple[RecommendationBundle, ...]
    diagnostics: RecommendationDiagnostics
