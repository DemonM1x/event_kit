from abc import ABC, abstractmethod
from collections.abc import Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError
from app.db.models.catalog import (
    Listing,
    Offer,
    OfferCity,
    OfferProvide,
    Venue,
    VenueFormat,
    VenueIncludedItem,
)
from app.db.models.seller import Company
from app.db.session import unit_of_work
from app.repositories.listings import ListingRepository
from app.repositories.scoping import make_page
from app.repositories.seller import get_company
from app.schemas.auth import PublicCompanyRead
from app.schemas.catalog import IncludedItem, OfferRead, OfferWrite, VenueRead, VenueWrite
from app.schemas.common import DTO, ListingStatus, NonEmptyPatch, Page
from app.schemas.filters import ListingFilters
from app.services.seller import (
    advance_version,
    check_version,
    require_active_cities,
    validated_write,
)

TRANSITIONS = {
    ListingStatus.DRAFT: {ListingStatus.PUBLISHED, ListingStatus.ARCHIVED},
    ListingStatus.PUBLISHED: {ListingStatus.DRAFT, ListingStatus.ARCHIVED},
    ListingStatus.ARCHIVED: set(),
}


class ListingService[Row: Listing, Write: DTO, Read: DTO](ABC):
    model: type[Row]
    write_schema: type[Write]
    read_schema: type[Read]

    def __init__(self, session: AsyncSession, clock: Clock, company_id: UUID) -> None:
        self.session = session
        self.clock = clock
        self.company_id = company_id
        self.repo = ListingRepository(session, self.model)

    @abstractmethod
    def city_fields(self, body: Write) -> tuple[str, list[UUID]]: ...

    @abstractmethod
    def apply_write(self, row: Row, body: Write) -> None: ...

    def read(self, row: Row, company: PublicCompanyRead) -> Read:
        fields = self.write_schema.model_fields.keys() | {
            "id",
            "created_at",
            "updated_at",
            "version",
            "status",
        }
        data = {field: getattr(row, field) for field in fields}
        return self.read_schema.model_validate(data | {"company": company}, from_attributes=True)

    async def company(self, *, lock: bool = False) -> Company:
        # Always acquire company before listing on writes. City shrink uses the same lock.
        return await get_company(self.session, company_id=self.company_id, lock=lock)

    async def validate_cities(self, company: Company, body: Write) -> None:
        field, ids = self.city_fields(body)
        await require_active_cities(self.session, ids, field, within=set(company.city_ids))

    async def list(self, filters: ListingFilters) -> Page[Read]:
        async with unit_of_work(self.session):
            public = PublicCompanyRead.model_validate(await self.company(), from_attributes=True)
            rows, total = await self.repo.page(self.company_id, filters)
            return make_page([self.read(row, public) for row in rows], total, filters)

    async def get(self, listing_id: UUID) -> Read:
        async with unit_of_work(self.session):
            row = await self.repo.get(self.company_id, listing_id)
            public = PublicCompanyRead.model_validate(await self.company(), from_attributes=True)
            return self.read(row, public)

    async def create(self, body: Write) -> Read:
        async with unit_of_work(self.session):
            company = await self.company(lock=True)
            await self.validate_cities(company, body)
            row = self.model(company_id=self.company_id, status=ListingStatus.DRAFT)
            self.apply_write(row, body)
            self.session.add(row)
            await self.session.flush()
            return self.read(row, PublicCompanyRead.model_validate(company, from_attributes=True))

    async def update(self, listing_id: UUID, patch: NonEmptyPatch, version: int) -> Read:
        async with unit_of_work(self.session):
            company = await self.company(lock=True)
            row = await self.repo.get(self.company_id, listing_id, lock=True)
            check_version(row, version)
            if row.status == ListingStatus.ARCHIVED:
                raise AppError(409, "INVALID_TRANSITION")
            body = validated_write(self.write_schema, row, patch)
            await self.validate_cities(company, body)
            self.apply_write(row, body)
            advance_version(row, self.clock())
            await self.session.flush()
            return self.read(row, PublicCompanyRead.model_validate(company, from_attributes=True))

    async def set_status(self, listing_id: UUID, status: ListingStatus, version: int) -> Read:
        async with unit_of_work(self.session):
            company = await self.company(lock=True)
            row = await self.repo.get(self.company_id, listing_id, lock=True)
            check_version(row, version)
            if status not in TRANSITIONS[ListingStatus(row.status)]:
                raise AppError(409, "INVALID_TRANSITION")
            if status == ListingStatus.PUBLISHED:
                await self.validate_cities(company, validated_write(self.write_schema, row))
            row.status = status
            advance_version(row, self.clock())
            await self.session.flush()
            return self.read(row, PublicCompanyRead.model_validate(company, from_attributes=True))


def apply_items[Item: (VenueIncludedItem, OfferProvide)](
    existing: list[Item], entries: list[IncludedItem], new_item: Callable[[str, int], Item]
) -> list[Item]:
    by_code = {item.code: item for item in existing}
    items = []
    for entry in sorted(entries, key=lambda entry: entry.code):
        item = by_code.get(entry.code)
        if item is None:
            item = new_item(entry.code, entry.quantity)
        item.quantity = entry.quantity
        items.append(item)
    return items


class VenueService(ListingService[Venue, VenueWrite, VenueRead]):
    model = Venue
    write_schema = VenueWrite
    read_schema = VenueRead

    def city_fields(self, body: VenueWrite) -> tuple[str, list[UUID]]:
        return "city_id", [body.city_id]

    def apply_write(self, row: Venue, body: VenueWrite) -> None:
        for field, value in body.model_dump(exclude={"formats", "included_items"}).items():
            setattr(row, field, value)
        formats = {item.format: item for item in row.format_rows}
        row.format_rows = [
            formats[format_] if format_ in formats else VenueFormat(format=format_)
            for format_ in sorted(body.formats)
        ]
        row.included_items = apply_items(
            row.included_items,
            body.included_items,
            lambda code, quantity: VenueIncludedItem(code=code, quantity=quantity),
        )


class OfferService(ListingService[Offer, OfferWrite, OfferRead]):
    model = Offer
    write_schema = OfferWrite
    read_schema = OfferRead

    def city_fields(self, body: OfferWrite) -> tuple[str, list[UUID]]:
        return "city_ids", body.city_ids

    def apply_write(self, row: Offer, body: OfferWrite) -> None:
        for field, value in body.model_dump(exclude={"city_ids", "provides"}).items():
            setattr(row, field, value)
        cities = {item.city_id: item for item in row.cities}
        row.cities = [
            cities[city_id] if city_id in cities else OfferCity(city_id=city_id)
            for city_id in sorted(body.city_ids)
        ]
        row.provides = apply_items(
            row.provides,
            body.provides,
            lambda code, quantity: OfferProvide(code=code, quantity=quantity),
        )
