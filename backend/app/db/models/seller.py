from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.base import Base


class VersionedEntity(Base):
    __abstract__ = True

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    version: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class City(Base):
    __tablename__ = "cities"
    __table_args__ = (UniqueConstraint("name", name="uq_cities_name"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text)
    timezone: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(server_default=true())


class CompanyCity(Base):
    __tablename__ = "company_cities"
    __table_args__ = (Index("ix_company_cities_city_id", "city_id"),)

    company_id: Mapped[UUID] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    city_id: Mapped[UUID] = mapped_column(ForeignKey("cities.id"), primary_key=True)


class Company(VersionedEntity):
    __tablename__ = "companies"
    __table_args__ = (
        UniqueConstraint("owner_id", name="uq_companies_owner_id"),
        CheckConstraint("version >= 1", name="ck_companies_version"),
        CheckConstraint(
            "contact_email = lower(contact_email) AND contact_email = btrim(contact_email)",
            name="ck_companies_contact_email",
        ),
        CheckConstraint(
            "contact_phone ~ '^[+][1-9][0-9]{1,14}$'", name="ck_companies_contact_phone"
        ),
        CheckConstraint("char_length(name) BETWEEN 2 AND 160", name="ck_companies_name"),
        CheckConstraint("char_length(description) <= 3000", name="ck_companies_description"),
    )

    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text)
    contact_email: Mapped[str] = mapped_column(String(254))
    contact_phone: Mapped[str | None] = mapped_column(String(32))
    cities: Mapped[list[CompanyCity]] = relationship(
        lazy="raise", cascade="all, delete-orphan", order_by=CompanyCity.city_id
    )

    @property
    def city_ids(self) -> list[UUID]:
        return [city.city_id for city in self.cities]
