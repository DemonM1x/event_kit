from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, ErrorDetail, body_validation_error
from app.db.models.seller import Company, CompanyCity, VersionedEntity
from app.db.session import unit_of_work
from app.recommendation_engine.types import ALLOWED_FORMATS, EventFormat, EventType, RequirementCode
from app.repositories.seller import (
    active_cities,
    active_city_ids,
    get_company,
    has_listings_in_cities,
)
from app.schemas.auth import CityRead, CompanyRead, CompanyWrite, ReferenceRead
from app.schemas.common import DTO, Category, NonEmptyPatch


async def reference(session: AsyncSession) -> ReferenceRead:
    async with unit_of_work(session):
        return ReferenceRead(
            cities=[
                CityRead.model_validate(city, from_attributes=True)
                for city in await active_cities(session)
            ],
            event_types=list(EventType),
            event_formats=list(EventFormat),
            categories=list(Category),
            requirement_codes=list(RequirementCode),
            allowed_formats={event: list(formats) for event, formats in ALLOWED_FORMATS.items()},
            currency="RUB",
        )


def validated_write[Write: DTO](
    schema: type[Write], row: VersionedEntity, patch: NonEmptyPatch | None = None
) -> Write:
    values = {name: getattr(row, name) for name in schema.model_fields}
    if patch is not None:
        values.update(patch.model_dump(exclude_unset=True))
    try:
        return schema.model_validate(values, from_attributes=True)
    except ValidationError as error:
        raise body_validation_error(
            error.errors(include_input=False, include_context=False)
        ) from None


def check_version(row: VersionedEntity, expected_version: int) -> None:
    # Call while holding the row lock until commit, including updates to child rows.
    if row.version != expected_version:
        raise AppError(409, "VERSION_CONFLICT")


def advance_version(row: VersionedEntity, now: datetime) -> None:
    row.version += 1
    row.updated_at = now


async def require_active_cities(
    session: AsyncSession, city_ids: Iterable[UUID], field: str, *, within: set[UUID] | None = None
) -> None:
    ids = set(city_ids)
    available = await active_city_ids(session, ids if within is None else ids & within)
    if ids != available:
        raise AppError(
            422,
            details=[
                ErrorDetail(
                    field=f"body.{field}", code="INVALID_VALUE", message="Выберите доступные города"
                ),
            ],
        )


class CompanyService:
    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self.session = session
        self.clock = clock

    async def get(self, owner_id: UUID) -> CompanyRead:
        async with unit_of_work(self.session):
            company = await get_company(self.session, owner_id=owner_id)
            return CompanyRead.model_validate(company, from_attributes=True)

    async def create(self, owner_id: UUID, body: CompanyWrite) -> CompanyRead:
        async with unit_of_work(self.session):
            await require_active_cities(self.session, body.city_ids, "city_ids")
            company = Company(
                owner_id=owner_id,
                **body.model_dump(exclude={"city_ids"}),
                cities=[CompanyCity(city_id=city_id) for city_id in sorted(body.city_ids)],
            )
            # The unique constraint serializes competing creation requests for the same owner.
            self.session.add(company)
            await self.session.flush()
            return CompanyRead.model_validate(company, from_attributes=True)

    async def update(self, owner_id: UUID, patch: NonEmptyPatch, version: int) -> CompanyRead:
        async with unit_of_work(self.session):
            company = await get_company(self.session, owner_id=owner_id, lock=True)
            check_version(company, version)
            body = validated_write(CompanyWrite, company, patch)
            await require_active_cities(self.session, body.city_ids, "city_ids")
            existing = {city.city_id: city for city in company.cities}
            removed = existing.keys() - set(body.city_ids)
            if removed and await has_listings_in_cities(self.session, company.id, removed):
                raise AppError(
                    409,
                    details=[
                        ErrorDetail(
                            field="body.city_ids",
                            code="CITY_IN_USE",
                            message="Город используется в неархивированной карточке",
                        ),
                    ],
                )
            for name, value in body.model_dump(exclude={"city_ids"}).items():
                setattr(company, name, value)
            company.cities = [
                existing[city_id] if city_id in existing else CompanyCity(city_id=city_id)
                for city_id in sorted(body.city_ids)
            ]
            advance_version(company, self.clock())
            await self.session.flush()
            return CompanyRead.model_validate(company, from_attributes=True)
