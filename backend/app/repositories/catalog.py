from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from app.core.errors import AppError
from app.db.models.catalog import Listing, Offer, OfferCity, Venue, VenueFormat
from app.db.models.favorites import Favorite
from app.db.models.seller import Company
from app.repositories.scoping import page_rows, require_one
from app.schemas.common import ListingStatus
from app.schemas.filters import CatalogFilters, FavoriteFilters, OfferFilters, VenueFilters


def published[Row: Listing](model: type[Row]) -> Select[tuple[Row]]:
    return select(model).where(model.status == ListingStatus.PUBLISHED)


async def public_listing[Row: Listing](
    session: AsyncSession, model: type[Row], listing_id: UUID
) -> Row:
    return await require_one(session, published(model).where(model.id == listing_id))


async def public_companies(session: AsyncSession, ids: set[UUID]) -> Sequence[Company]:
    if not ids:
        return []
    statement = (
        select(Company)
        .where(Company.id.in_(ids))
        .options(
            load_only(Company.id, Company.name, Company.description, raiseload=True),
            selectinload(Company.cities),
        )
    )
    return (await session.scalars(statement)).all()


async def catalog_page[Row: Listing](
    session: AsyncSession,
    statement: Select[tuple[Row]],
    model: type[Row],
    query: CatalogFilters,
) -> tuple[Sequence[Row], int]:
    if query.max_price_minor is not None:
        statement = statement.where(model.price_minor <= query.max_price_minor)
    if query.q is not None:
        statement = statement.where(model.title.icontains(query.q, autoescape=True))
    order = {
        "newest": model.created_at.desc(),
        "price_asc": model.price_minor.asc(),
        "price_desc": model.price_minor.desc(),
    }
    return await page_rows(session, statement, query, stable_order=(order[query.sort], model.id))


async def venue_page(session: AsyncSession, query: VenueFilters) -> tuple[Sequence[Venue], int]:
    statement = published(Venue)
    if query.city_id is not None:
        statement = statement.where(Venue.city_id == query.city_id)
    if query.guests_count is not None:
        statement = statement.where(Venue.capacity >= query.guests_count)
    if query.format is not None:
        statement = statement.where(Venue.format_rows.any(VenueFormat.format == query.format))
    return await catalog_page(session, statement, Venue, query)


async def offer_page(session: AsyncSession, query: OfferFilters) -> tuple[Sequence[Offer], int]:
    statement = published(Offer)
    if query.city_id is not None:
        statement = statement.where(Offer.cities.any(OfferCity.city_id == query.city_id))
    if query.kind is not None:
        statement = statement.where(Offer.kind == query.kind)
    if query.category is not None:
        statement = statement.where(Offer.category == query.category)
    return await catalog_page(session, statement, Offer, query)


async def favorite_page(
    session: AsyncSession, user_id: UUID, query: FavoriteFilters
) -> tuple[Sequence[Venue], int]:
    statement = published(Venue).join(Favorite, Favorite.venue_id == Venue.id)
    return await page_rows(
        session,
        statement.where(Favorite.user_id == user_id),
        query,
        stable_order=(Favorite.created_at.desc(), Venue.id),
    )


async def add_favorite(session: AsyncSession, user_id: UUID, venue_id: UUID) -> None:
    # Share-lock publication state through commit. Concurrent PUTs can acquire this lock
    # together, while an update to the venue status must wait.
    published_id = (
        select(Venue.id)
        .where(Venue.id == venue_id, Venue.status == ListingStatus.PUBLISHED)
        .with_for_update(read=True)
    )
    if await session.scalar(published_id) is None:
        raise AppError(404)
    await session.execute(
        insert(Favorite)
        .values(user_id=user_id, venue_id=venue_id)
        .on_conflict_do_nothing(index_elements=[Favorite.user_id, Favorite.venue_id])
    )


async def remove_favorite(session: AsyncSession, user_id: UUID, venue_id: UUID) -> None:
    await session.execute(
        delete(Favorite).where(Favorite.user_id == user_id, Favorite.venue_id == venue_id)
    )
