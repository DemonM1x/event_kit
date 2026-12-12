from enum import StrEnum
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.base import Base
from app.db.models.seller import VersionedEntity
from app.recommendation_engine.types import EventFormat, RequirementCode
from app.schemas.common import MAX_MONEY


def enum_check(column: str, values: type[StrEnum], *, name: str) -> CheckConstraint:
    allowed = ", ".join(f"'{value.value}'" for value in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=name)


class VenueFormat(Base):
    __tablename__ = "venue_formats"
    __table_args__ = (enum_check("format", EventFormat, name="ck_venue_formats_format"),)

    venue_id: Mapped[UUID] = mapped_column(ForeignKey("venues.id"), primary_key=True)
    format: Mapped[str] = mapped_column(String(16), primary_key=True)


class VenueIncludedItem(Base):
    __tablename__ = "venue_included_items"
    __table_args__ = (
        enum_check("code", RequirementCode, name="ck_venue_included_items_code"),
        CheckConstraint("quantity BETWEEN 1 AND 10000", name="ck_venue_included_items_quantity"),
    )

    venue_id: Mapped[UUID] = mapped_column(ForeignKey("venues.id"), primary_key=True)
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    quantity: Mapped[int]


class OfferCity(Base):
    __tablename__ = "offer_cities"
    __table_args__ = (Index("ix_offer_cities_city_offer", "city_id", "offer_id"),)

    offer_id: Mapped[UUID] = mapped_column(ForeignKey("offers.id"), primary_key=True)
    city_id: Mapped[UUID] = mapped_column(ForeignKey("cities.id"), primary_key=True)


class OfferProvide(Base):
    __tablename__ = "offer_provides"
    __table_args__ = (
        CheckConstraint(
            "code IN ('chairs', 'tables', 'projector', 'screen', 'microphone', "
            "'sound_system', 'catering', 'video_recording', 'lighting')",
            name="ck_offer_provides_code",
        ),
        CheckConstraint(
            "quantity BETWEEN 1 AND 10000 AND "
            "(code NOT IN ('catering', 'video_recording') OR quantity = 1)",
            name="ck_offer_provides_quantity",
        ),
    )

    offer_id: Mapped[UUID] = mapped_column(ForeignKey("offers.id"), primary_key=True)
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    quantity: Mapped[int]


class Listing(VersionedEntity):
    __abstract__ = True

    company_id: Mapped[UUID] = mapped_column(ForeignKey("companies.id"))
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text)
    price_minor: Mapped[int] = mapped_column(BigInteger)
    power_watts: Mapped[int]
    status: Mapped[str] = mapped_column(String(9), server_default=text("'draft'"))


def listing_checks(table: str) -> tuple[CheckConstraint, ...]:
    return (
        CheckConstraint("char_length(title) BETWEEN 2 AND 160", name=f"ck_{table}_title"),
        CheckConstraint("char_length(description) <= 3000", name=f"ck_{table}_description"),
        CheckConstraint(f"price_minor BETWEEN 1 AND {MAX_MONEY}", name=f"ck_{table}_price_minor"),
        CheckConstraint("power_watts BETWEEN 0 AND 1000000", name=f"ck_{table}_power_watts"),
        CheckConstraint("status IN ('draft', 'published', 'archived')", name=f"ck_{table}_status"),
        CheckConstraint("version >= 1", name=f"ck_{table}_version"),
    )


class Venue(Listing):
    __tablename__ = "venues"
    __table_args__ = (
        *listing_checks("venues"),
        CheckConstraint("char_length(address) BETWEEN 3 AND 250", name="ck_venues_address"),
        CheckConstraint("capacity BETWEEN 1 AND 10000", name="ck_venues_capacity"),
        CheckConstraint("price_unit IN ('hour', 'day')", name="ck_venues_price_unit"),
        CheckConstraint(
            "setup_buffer_minutes BETWEEN 0 AND 360 AND teardown_buffer_minutes BETWEEN 0 AND 360",
            name="ck_venues_buffers",
        ),
        Index("ix_venues_city_status_capacity", "city_id", "status", "capacity"),
        Index("ix_venues_company_newest", "company_id", text("created_at DESC"), "id"),
    )

    city_id: Mapped[UUID] = mapped_column(ForeignKey("cities.id"))
    address: Mapped[str] = mapped_column(String(250))
    capacity: Mapped[int]
    price_unit: Mapped[str] = mapped_column(String(4))
    external_catering_allowed: Mapped[bool]
    setup_buffer_minutes: Mapped[int]
    teardown_buffer_minutes: Mapped[int]
    format_rows: Mapped[list[VenueFormat]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by=VenueFormat.format
    )
    included_items: Mapped[list[VenueIncludedItem]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by=VenueIncludedItem.code
    )

    @property
    def formats(self) -> list[str]:
        return [row.format for row in self.format_rows]


class Offer(Listing):
    __tablename__ = "offers"
    __table_args__ = (
        *listing_checks("offers"),
        CheckConstraint(
            "(category IN ('av', 'furniture') AND kind IN ('product', 'service') "
            "AND price_unit IN ('item', 'hour', 'day', 'flat')) OR "
            "(category = 'catering' AND kind = 'service' AND price_unit = 'person')",
            name="ck_offers_kind_category_price_unit",
        ),
        CheckConstraint("quantity_available BETWEEN 1 AND 10000", name="ck_offers_stock"),
        CheckConstraint(f"delivery_minor BETWEEN 0 AND {MAX_MONEY}", name="ck_offers_delivery"),
        CheckConstraint(
            "setup_minutes BETWEEN 0 AND 360 AND teardown_minutes BETWEEN 0 AND 360",
            name="ck_offers_buffers",
        ),
        Index("ix_offers_category_status", "category", "status"),
        Index("ix_offers_company_newest", "company_id", text("created_at DESC"), "id"),
    )

    kind: Mapped[str] = mapped_column(String(7))
    category: Mapped[str] = mapped_column(String(9))
    price_unit: Mapped[str] = mapped_column(String(6))
    quantity_available: Mapped[int]
    delivery_minor: Mapped[int] = mapped_column(BigInteger)
    setup_minutes: Mapped[int]
    teardown_minutes: Mapped[int]
    cities: Mapped[list[OfferCity]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by=OfferCity.city_id
    )
    provides: Mapped[list[OfferProvide]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by=OfferProvide.code
    )

    @property
    def city_ids(self) -> list[UUID]:
        return [city.city_id for city in self.cities]
