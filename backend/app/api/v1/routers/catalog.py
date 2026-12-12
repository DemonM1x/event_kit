from typing import Annotated
from uuid import UUID

from fastapi import Query, Response

from app.api.dependencies import Customer, Session, etag
from app.schemas.catalog import OfferRead, VenueRead
from app.schemas.common import Page
from app.schemas.filters import FavoriteFilters, OfferFilters, VenueFilters
from app.services.catalog import CatalogService


async def list_venues(session: Session, query: Annotated[VenueFilters, Query()]) -> Page[VenueRead]:
    return await CatalogService(session).list_venues(query)


async def get_venue(session: Session, venue_id: UUID, response: Response) -> VenueRead:
    venue = await CatalogService(session).get_venue(venue_id)
    response.headers["ETag"] = etag(venue.version)
    return venue


async def list_offers(session: Session, query: Annotated[OfferFilters, Query()]) -> Page[OfferRead]:
    return await CatalogService(session).list_offers(query)


async def get_offer(session: Session, offer_id: UUID, response: Response) -> OfferRead:
    offer = await CatalogService(session).get_offer(offer_id)
    response.headers["ETag"] = etag(offer.version)
    return offer


async def list_favorites(
    customer: Customer, session: Session, query: Annotated[FavoriteFilters, Query()]
) -> Page[VenueRead]:
    return await CatalogService(session).list_favorites(customer.id, query)


async def add_favorite(customer: Customer, session: Session, venue_id: UUID) -> None:
    await CatalogService(session).add_favorite(customer.id, venue_id)


async def remove_favorite(customer: Customer, session: Session, venue_id: UUID) -> None:
    await CatalogService(session).remove_favorite(customer.id, venue_id)
