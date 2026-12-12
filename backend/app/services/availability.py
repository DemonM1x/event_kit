from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.db.models.availability import AvailabilityIntervalRow, OfferAvailability, VenueAvailability
from app.db.models.catalog import Listing, Offer, Venue
from app.db.session import unit_of_work
from app.repositories.availability import AvailabilityRepository
from app.repositories.listings import ListingRepository
from app.repositories.scoping import make_page
from app.schemas.catalog import AvailabilityRead, AvailabilityWrite
from app.schemas.common import Page
from app.schemas.filters import Pagination
from app.services.seller import advance_version, check_version


class AvailabilityService:
    def __init__(
        self,
        session: AsyncSession,
        clock: Clock,
        company_id: UUID,
        listing: type[Venue] | type[Offer],
    ) -> None:
        self.session = session
        self.clock = clock
        self.company_id = company_id
        self.listings: ListingRepository[Listing]
        self.intervals: AvailabilityRepository[AvailabilityIntervalRow]
        if listing is Venue:
            self.listings = ListingRepository(session, Venue)
            self.intervals = AvailabilityRepository(
                session, VenueAvailability, VenueAvailability.venue_id
            )
        else:
            self.listings = ListingRepository(session, Offer)
            self.intervals = AvailabilityRepository(
                session, OfferAvailability, OfferAvailability.offer_id
            )

    async def list(self, listing_id: UUID, query: Pagination) -> Page[AvailabilityRead]:
        async with unit_of_work(self.session):
            await self.listings.get(self.company_id, listing_id)
            rows, total = await self.intervals.page(listing_id, query)
            return make_page(
                [AvailabilityRead.model_validate(row, from_attributes=True) for row in rows],
                total,
                query,
            )

    async def create(self, listing_id: UUID, body: AvailabilityWrite) -> AvailabilityRead:
        async with unit_of_work(self.session):
            listing = await self.listings.get(self.company_id, listing_id, lock=True)
            row = self.intervals.add(listing_id, body)
            advance_version(listing, self.clock())
            await self.session.flush()
            return AvailabilityRead.model_validate(row, from_attributes=True)

    async def delete(self, listing_id: UUID, interval_id: UUID, version: int) -> None:
        async with unit_of_work(self.session):
            listing = await self.listings.get(self.company_id, listing_id, lock=True)
            interval = await self.intervals.get(listing_id, interval_id)
            check_version(interval, version)
            await self.intervals.delete(interval)
            advance_version(listing, self.clock())
