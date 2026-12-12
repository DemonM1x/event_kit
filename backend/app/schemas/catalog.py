from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, Field, model_validator

from app.recommendation_engine.availability import IntervalStatus
from app.recommendation_engine.types import EventFormat, RequirementCode
from app.schemas.auth import CityIDs, PublicCompanyRead
from app.schemas.common import (
    DTO,
    Boolean,
    EntityMeta,
    ListingStatus,
    Minutes,
    Money,
    Multiline,
    OfferKind,
    Price,
    Quantity,
    Text,
    Timestamp,
    Watts,
    patch_model,
    require_unique,
)


class OfferCategory(StrEnum):
    AV = "av"
    FURNITURE = "furniture"
    CATERING = "catering"


class IncludedItem(DTO):
    code: RequirementCode
    quantity: Quantity


def unique_codes(items: list[IncludedItem]) -> list[IncludedItem]:
    require_unique([item.code for item in items])
    return items


class VenueWrite(DTO):
    title: Annotated[Text, Field(min_length=2, max_length=160)]
    description: Annotated[Multiline, Field(max_length=3000)]
    city_id: UUID
    address: Annotated[Text, Field(min_length=3, max_length=250)]
    capacity: Quantity
    price_minor: Price
    price_unit: Literal["hour", "day"]
    formats: Annotated[
        list[EventFormat], Field(min_length=1, max_length=5), AfterValidator(require_unique)
    ]
    included_items: Annotated[
        list[IncludedItem], Field(max_length=30), AfterValidator(unique_codes)
    ]
    power_watts: Watts
    external_catering_allowed: Boolean
    setup_buffer_minutes: Minutes
    teardown_buffer_minutes: Minutes


VenuePatch = patch_model("VenuePatch", VenueWrite)


class VenueRead(EntityMeta, VenueWrite):
    company: PublicCompanyRead
    status: ListingStatus


CATEGORY_CODES = {
    OfferCategory.AV: {
        RequirementCode.PROJECTOR,
        RequirementCode.SCREEN,
        RequirementCode.MICROPHONE,
        RequirementCode.SOUND_SYSTEM,
        RequirementCode.VIDEO_RECORDING,
        RequirementCode.LIGHTING,
    },
    OfferCategory.FURNITURE: {RequirementCode.CHAIRS, RequirementCode.TABLES},
    OfferCategory.CATERING: {RequirementCode.CATERING},
}


class OfferWrite(DTO):
    title: Annotated[Text, Field(min_length=2, max_length=160)]
    description: Annotated[Multiline, Field(max_length=3000)]
    kind: OfferKind
    category: OfferCategory
    city_ids: CityIDs
    price_minor: Price
    price_unit: Literal["item", "hour", "day", "person", "flat"]
    quantity_available: Quantity
    provides: Annotated[
        list[IncludedItem], Field(min_length=1, max_length=10), AfterValidator(unique_codes)
    ]
    power_watts: Watts
    delivery_minor: Money
    setup_minutes: Minutes
    teardown_minutes: Minutes

    @model_validator(mode="after")
    def validate_coverage(self) -> Self:
        codes = {item.code for item in self.provides}
        if not codes <= CATEGORY_CODES[self.category]:
            raise ValueError("coverage must match category")
        for code, unit in (
            (RequirementCode.CATERING, "person"),
            (RequirementCode.VIDEO_RECORDING, "hour"),
        ):
            if code in codes and (
                len(self.provides) != 1
                or self.provides[0].quantity != 1
                or self.price_unit != unit
                or self.kind != OfferKind.SERVICE
            ):
                raise ValueError("invalid service coverage or billing unit")
        if self.price_unit == "person" and self.category != OfferCategory.CATERING:
            raise ValueError("person pricing is reserved for catering")
        return self


OfferPatch = patch_model("OfferPatch", OfferWrite)


class OfferRead(EntityMeta, OfferWrite):
    company: PublicCompanyRead
    status: ListingStatus


class ListingStatusWrite(DTO):
    status: ListingStatus


class AvailabilityWrite(DTO):
    starts_at: Timestamp
    ends_at: Timestamp
    status: IntervalStatus

    @model_validator(mode="after")
    def check_interval(self) -> Self:
        if not timedelta() < self.ends_at - self.starts_at <= timedelta(days=366):
            raise ValueError("invalid interval")
        return self


class AvailabilityRead(EntityMeta, AvailabilityWrite):
    pass


class CatalogInteraction(DTO):
    listing_type: Literal["venue", "offer"]
    listing_id: UUID
    kind: Literal["impression", "view"]
