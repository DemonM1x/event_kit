from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.catalog import Listing, Offer, Venue
from app.db.session import unit_of_work
from app.repositories import catalog
from app.repositories.scoping import make_page
from app.schemas.auth import PublicCompanyRead
from app.schemas.catalog import OfferRead, VenueRead
from app.schemas.common import Page
from app.schemas.filters import FavoriteFilters, OfferFilters, VenueFilters
from app.services.listings import listing_read


class CatalogService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def read[Read: (VenueRead, OfferRead)](
        self, rows: Sequence[Listing], schema: type[Read]
    ) -> list[Read]:
        companies = await catalog.public_companies(self.session, {row.company_id for row in rows})
        public = {
            company.id: PublicCompanyRead.model_validate(company, from_attributes=True)
            for company in companies
        }
        return [listing_read(row, public[row.company_id], schema) for row in rows]

    async def list_venues(self, query: VenueFilters) -> Page[VenueRead]:
        async with unit_of_work(self.session):
            rows, total = await catalog.venue_page(self.session, query)
            return make_page(await self.read(rows, VenueRead), total, query)

    async def list_offers(self, query: OfferFilters) -> Page[OfferRead]:
        async with unit_of_work(self.session):
            rows, total = await catalog.offer_page(self.session, query)
            return make_page(await self.read(rows, OfferRead), total, query)

    async def get_venue(self, venue_id: UUID) -> VenueRead:
        async with unit_of_work(self.session):
            row = await catalog.public_listing(self.session, Venue, venue_id)
            return (await self.read([row], VenueRead))[0]

    async def get_offer(self, offer_id: UUID) -> OfferRead:
        async with unit_of_work(self.session):
            row = await catalog.public_listing(self.session, Offer, offer_id)
            return (await self.read([row], OfferRead))[0]

    async def list_favorites(self, user_id: UUID, query: FavoriteFilters) -> Page[VenueRead]:
        async with unit_of_work(self.session):
            rows, total = await catalog.favorite_page(self.session, user_id, query)
            return make_page(await self.read(rows, VenueRead), total, query)

    async def add_favorite(self, user_id: UUID, venue_id: UUID) -> None:
        async with unit_of_work(self.session):
            await catalog.add_favorite(self.session, user_id, venue_id)

    async def remove_favorite(self, user_id: UUID, venue_id: UUID) -> None:
        async with unit_of_work(self.session):
            await catalog.remove_favorite(self.session, user_id, venue_id)
