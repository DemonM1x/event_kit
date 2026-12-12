from datetime import date
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BeforeValidator, Field, model_validator

from app.recommendation_engine.types import EventFormat
from app.schemas.catalog import OfferCategory
from app.schemas.common import (
    DTO,
    MAX_MONEY,
    InquiryItemStatus,
    InquiryStatus,
    ListingStatus,
    OfferKind,
    normalize_text,
)


def decimal_query(value: Any) -> Any:
    if isinstance(value, str) and (not value.isascii() or not value.isdecimal()):
        raise ValueError("decimal parameter required")
    return value


def literal_query(value: Any) -> Any:
    normalize_text(value)  # Reject control characters while preserving literal whitespace.
    return value


class Pagination(DTO):
    limit: Annotated[int, BeforeValidator(decimal_query), Field(ge=1, le=100)] = 20
    offset: Annotated[int, BeforeValidator(decimal_query), Field(ge=0, le=10_000)] = 0


class CatalogFilters(Pagination):
    city_id: UUID | None = None
    max_price_minor: (
        Annotated[int, BeforeValidator(decimal_query), Field(ge=1, le=MAX_MONEY)] | None
    ) = None
    q: Annotated[str, BeforeValidator(literal_query), Field(max_length=100)] | None = None
    sort: Literal["newest", "price_asc", "price_desc"] = "newest"


class VenueFilters(CatalogFilters):
    guests_count: Annotated[int, BeforeValidator(decimal_query), Field(ge=1, le=1000)] | None = None
    format: EventFormat | None = None


class OfferFilters(CatalogFilters):
    category: OfferCategory | None = None
    kind: OfferKind | None = None


class FavoriteFilters(Pagination):
    sort: Literal["newest"] = "newest"


class ListingFilters(Pagination):
    status: ListingStatus | None = None


class InquiryFilters(Pagination):
    status: InquiryStatus | None = None


class SellerInquiryFilters(Pagination):
    status: InquiryItemStatus | None = None


def iso_date(value: Any) -> Any:
    if isinstance(value, str):
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("ISO date required")
        return parsed
    return value


class AnalyticsFilters(DTO):
    date_from: Annotated[date, BeforeValidator(iso_date), Field(alias="from")]
    to: Annotated[date, BeforeValidator(iso_date)]

    @model_validator(mode="after")
    def check_range(self) -> Self:
        if not 0 <= (self.to - self.date_from).days < 90:
            raise ValueError("report range must contain 1 to 90 days")
        return self
