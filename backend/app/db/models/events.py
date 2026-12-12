from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.base import Base
from app.db.models.seller import VersionedEntity


class EventRequirement(Base):
    __tablename__ = "event_requirements"
    __table_args__ = (
        CheckConstraint(
            "code IN ('chairs', 'tables', 'projector', 'screen', 'microphone', 'sound_system', "
            "'wifi', 'catering', 'video_recording', 'lighting')",
            name="ck_event_requirements_code",
        ),
        CheckConstraint(
            "priority IN ('required', 'optional')", name="ck_event_requirements_priority"
        ),
    )

    event_id: Mapped[UUID] = mapped_column(ForeignKey("events.id"), primary_key=True)
    code: Mapped[str] = mapped_column(String(15), primary_key=True)
    priority: Mapped[str] = mapped_column(String(8))


class Event(VersionedEntity):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("char_length(title) BETWEEN 2 AND 120", name="ck_events_title"),
        CheckConstraint(
            "(event_type = 'conference' AND format IN ('talks', 'workshop', 'networking')) OR "
            "(event_type = 'birthday' AND format IN ('banquet', 'party')) OR "
            "(event_type = 'corporate' "
            "AND format IN ('talks', 'banquet', 'party', 'workshop', 'networking'))",
            name="ck_events_type_format",
        ),
        CheckConstraint(
            "duration_minutes BETWEEN 60 AND 1440 AND duration_minutes % 30 = 0",
            name="ck_events_duration",
        ),
        CheckConstraint("guests_count BETWEEN 1 AND 1000", name="ck_events_guests"),
        CheckConstraint("budget_minor BETWEEN 1 AND 100000000000", name="ck_events_budget"),
        CheckConstraint("version >= 1", name="ck_events_version"),
        Index("ix_events_city_id", "city_id"),
        Index(
            "ix_events_customer_newest",
            "customer_id",
            text("created_at DESC"),
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    customer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    city_id: Mapped[UUID] = mapped_column(ForeignKey("cities.id"))
    title: Mapped[str] = mapped_column(String(120))
    event_type: Mapped[str] = mapped_column(String(10))
    format: Mapped[str] = mapped_column(String(10))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_minutes: Mapped[int]
    guests_count: Mapped[int]
    budget_minor: Mapped[int] = mapped_column(BigInteger)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requirements: Mapped[list[EventRequirement]] = relationship(
        lazy="raise", cascade="all, delete-orphan", order_by=EventRequirement.code
    )

    @property
    def ends_at(self) -> datetime:
        return self.starts_at + timedelta(minutes=self.duration_minutes)
