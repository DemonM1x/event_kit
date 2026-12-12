from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.seller import VersionedEntity


class AvailabilityIntervalRow(VersionedEntity):
    __abstract__ = True

    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(11))


def interval_constraints(
    table: str, parent: str
) -> tuple[CheckConstraint | ExcludeConstraint | Index, ...]:
    return (
        CheckConstraint(
            "ends_at > starts_at AND ends_at - starts_at <= interval '366 days'",
            name=f"ck_{table}_duration",
        ),
        CheckConstraint("status IN ('available', 'unavailable')", name=f"ck_{table}_status"),
        CheckConstraint("version >= 1", name=f"ck_{table}_version"),
        ExcludeConstraint(
            (parent, "="),
            (text("tstzrange(starts_at, ends_at, '[)')"), "&&"),
            using="gist",
            name=f"ex_{table}_overlap",
        ),
        Index(f"ix_{table}_order", parent, "starts_at", "id"),
    )


class VenueAvailability(AvailabilityIntervalRow):
    __tablename__ = "venue_availability"
    __table_args__ = interval_constraints("venue_availability", "venue_id")

    venue_id: Mapped[UUID] = mapped_column(ForeignKey("venues.id"))


class OfferAvailability(AvailabilityIntervalRow):
    __tablename__ = "offer_availability"
    __table_args__ = interval_constraints("offer_availability", "offer_id")

    offer_id: Mapped[UUID] = mapped_column(ForeignKey("offers.id"))
