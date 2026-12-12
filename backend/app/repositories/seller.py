from uuid import UUID

from sqlalchemy import Select, select, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError
from app.db.models.catalog import Offer, OfferCity, Venue
from app.db.models.seller import City, Company
from app.repositories.scoping import require_one
from app.schemas.common import ListingStatus


async def active_cities(session: AsyncSession) -> list[City]:
    statement = select(City).where(City.is_active).order_by(City.name, City.id)
    return list(await session.scalars(statement))


async def active_city_ids(session: AsyncSession, city_ids: set[UUID]) -> set[UUID]:
    statement = select(City.id).where(City.id.in_(city_ids), City.is_active)
    return set(await session.scalars(statement))


async def owned_company_id(session: AsyncSession, owner_id: UUID) -> UUID:
    company_id = await session.scalar(select(Company.id).where(Company.owner_id == owner_id))
    if company_id is None:
        raise AppError(409, "COMPANY_REQUIRED")
    return company_id


async def get_company(
    session: AsyncSession,
    *,
    owner_id: UUID | None = None,
    company_id: UUID | None = None,
    lock: bool = False,
) -> Company:
    if owner_id is None and company_id is None:
        raise ValueError("company scope is required")
    statement: Select[tuple[Company]] = select(Company).options(selectinload(Company.cities))
    if owner_id is not None:
        statement = statement.where(Company.owner_id == owner_id)
    if company_id is not None:
        statement = statement.where(Company.id == company_id)
    if lock:
        # Serialize company/listing writers while allowing inquiry item FK checks.
        statement = statement.with_for_update(key_share=True).execution_options(
            populate_existing=True
        )
    return await require_one(session, statement)


async def has_listings_in_cities(
    session: AsyncSession, company_id: UUID, city_ids: set[UUID]
) -> bool:
    venues = select(Venue.city_id).where(
        Venue.company_id == company_id,
        Venue.status != ListingStatus.ARCHIVED,
        Venue.city_id.in_(city_ids),
    )
    offers = (
        select(OfferCity.city_id)
        .join(Offer, Offer.id == OfferCity.offer_id)
        .where(
            Offer.company_id == company_id,
            Offer.status != ListingStatus.ARCHIVED,
            OfferCity.city_id.in_(city_ids),
        )
    )
    return bool(await session.scalar(select(union(venues, offers).exists())))
