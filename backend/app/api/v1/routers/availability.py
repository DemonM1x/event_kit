from typing import Annotated
from uuid import UUID

from fastapi import Query

from app.api.dependencies import CompanyScope, RequestClock, Session, Version
from app.db.models.catalog import Offer, Venue
from app.schemas.catalog import AvailabilityRead, AvailabilityWrite
from app.schemas.common import Page
from app.schemas.filters import Pagination
from app.services.availability import AvailabilityService

CalendarQuery = Annotated[Pagination, Query()]


async def list_venue_availability(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    venue_id: UUID,
    query: CalendarQuery,
) -> Page[AvailabilityRead]:
    return await AvailabilityService(session, clock, company, Venue).list(venue_id, query)


async def create_venue_availability(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    venue_id: UUID,
    body: AvailabilityWrite,
) -> AvailabilityRead:
    return await AvailabilityService(session, clock, company, Venue).create(venue_id, body)


async def delete_venue_availability(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    venue_id: UUID,
    interval_id: UUID,
    version: Version,
) -> None:
    await AvailabilityService(session, clock, company, Venue).delete(venue_id, interval_id, version)


async def list_offer_availability(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    offer_id: UUID,
    query: CalendarQuery,
) -> Page[AvailabilityRead]:
    return await AvailabilityService(session, clock, company, Offer).list(offer_id, query)


async def create_offer_availability(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    offer_id: UUID,
    body: AvailabilityWrite,
) -> AvailabilityRead:
    return await AvailabilityService(session, clock, company, Offer).create(offer_id, body)


async def delete_offer_availability(
    company: CompanyScope,
    session: Session,
    clock: RequestClock,
    offer_id: UUID,
    interval_id: UUID,
    version: Version,
) -> None:
    await AvailabilityService(session, clock, company, Offer).delete(offer_id, interval_id, version)
