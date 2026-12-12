from typing import Annotated
from uuid import UUID

from fastapi import Query, Response

from app.api.dependencies import CompanyScope, RequestClock, Seller, Session, Version, etag
from app.schemas.auth import CompanyPatch, CompanyRead, CompanyWrite, ReferenceRead
from app.schemas.catalog import (
    ListingStatusWrite,
    OfferPatch,
    OfferRead,
    OfferWrite,
    VenuePatch,
    VenueRead,
    VenueWrite,
)
from app.schemas.common import Page
from app.schemas.filters import ListingFilters
from app.services.listings import OfferService, VenueService
from app.services.seller import CompanyService, reference

Filters = Annotated[ListingFilters, Query()]


async def get_reference(session: Session) -> ReferenceRead:
    return await reference(session)


async def get_company(
    seller: Seller, session: Session, clock: RequestClock, response: Response
) -> CompanyRead:
    company = await CompanyService(session, clock).get(seller.id)
    response.headers["ETag"] = etag(company.version)
    return company


async def create_company(
    seller: Seller, session: Session, clock: RequestClock, body: CompanyWrite
) -> CompanyRead:
    return await CompanyService(session, clock).create(seller.id, body)


async def update_company(
    seller: Seller,
    session: Session,
    clock: RequestClock,
    version: Version,
    body: CompanyPatch,  # type: ignore[valid-type]
) -> CompanyRead:
    return await CompanyService(session, clock).update(seller.id, body, version)


async def list_venues(
    company: CompanyScope, session: Session, clock: RequestClock, query: Filters
) -> Page[VenueRead]:
    return await VenueService(session, clock, company).list(query)


async def create_venue(
    company: CompanyScope, session: Session, clock: RequestClock, body: VenueWrite
) -> VenueRead:
    return await VenueService(session, clock, company).create(body)


async def get_venue(
    company: CompanyScope, session: Session, clock: RequestClock, venue_id: UUID, response: Response
) -> VenueRead:
    listing = await VenueService(session, clock, company).get(venue_id)
    response.headers["ETag"] = etag(listing.version)
    return listing


async def update_venue(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    venue_id: UUID,
    version: Version,
    body: VenuePatch,  # type: ignore[valid-type]
) -> VenueRead:
    return await VenueService(session, clock, company).update(venue_id, body, version)


async def set_venue_status(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    venue_id: UUID,
    version: Version,
    body: ListingStatusWrite,
) -> VenueRead:
    return await VenueService(session, clock, company).set_status(venue_id, body.status, version)


async def list_offers(
    company: CompanyScope, session: Session, clock: RequestClock, query: Filters
) -> Page[OfferRead]:
    return await OfferService(session, clock, company).list(query)


async def create_offer(
    company: CompanyScope, session: Session, clock: RequestClock, body: OfferWrite
) -> OfferRead:
    return await OfferService(session, clock, company).create(body)


async def get_offer(
    company: CompanyScope, session: Session, clock: RequestClock, offer_id: UUID, response: Response
) -> OfferRead:
    listing = await OfferService(session, clock, company).get(offer_id)
    response.headers["ETag"] = etag(listing.version)
    return listing


async def update_offer(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    offer_id: UUID,
    version: Version,
    body: OfferPatch,  # type: ignore[valid-type]
) -> OfferRead:
    return await OfferService(session, clock, company).update(offer_id, body, version)


async def set_offer_status(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    offer_id: UUID,
    version: Version,
    body: ListingStatusWrite,
) -> OfferRead:
    return await OfferService(session, clock, company).set_status(offer_id, body.status, version)
