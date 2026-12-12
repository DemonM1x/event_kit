from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError
from app.db.models.availability import OfferAvailability, VenueAvailability
from app.db.models.catalog import Offer, OfferCity, Venue
from app.db.models.recommendation import (
    RecommendationBundle,
    RecommendationRun,
    RequirementRuleRecord,
)
from app.repositories.scoping import page_rows, require_one
from app.schemas.common import ListingStatus
from app.schemas.filters import Pagination


async def load_rules_records(
    session: AsyncSession, ruleset_version: int
) -> Sequence[RequirementRuleRecord]:
    statement = select(RequirementRuleRecord).where(
        RequirementRuleRecord.ruleset_version == ruleset_version
    )
    return (await session.scalars(statement)).all()


async def published_city_venues(session: AsyncSession, city_id: UUID) -> Sequence[Venue]:
    statement = (
        select(Venue)
        .where(Venue.city_id == city_id, Venue.status == ListingStatus.PUBLISHED)
        .options(selectinload(Venue.format_rows), selectinload(Venue.included_items))
        .order_by(Venue.id.asc())
    )
    return (await session.scalars(statement)).all()


async def published_venue_by_id(session: AsyncSession, venue_id: UUID) -> Venue:
    statement = (
        select(Venue)
        .where(Venue.id == venue_id, Venue.status == ListingStatus.PUBLISHED)
        .options(selectinload(Venue.format_rows), selectinload(Venue.included_items))
    )
    return await require_one(session, statement)


async def published_city_offers(session: AsyncSession, city_id: UUID) -> Sequence[Offer]:
    statement = (
        select(Offer)
        .where(
            Offer.status == ListingStatus.PUBLISHED,
            Offer.cities.any(OfferCity.city_id == city_id),
        )
        .options(selectinload(Offer.cities), selectinload(Offer.provides))
        .order_by(Offer.id.asc())
    )
    return (await session.scalars(statement)).all()


async def venue_availability_map(
    session: AsyncSession, venue_ids: Sequence[UUID]
) -> dict[UUID, list[VenueAvailability]]:
    if not venue_ids:
        return {}
    statement = (
        select(VenueAvailability)
        .where(VenueAvailability.venue_id.in_(venue_ids))
        .order_by(VenueAvailability.starts_at.asc(), VenueAvailability.id.asc())
    )
    grouped: dict[UUID, list[VenueAvailability]] = {vid: [] for vid in venue_ids}
    for row in (await session.scalars(statement)).all():
        grouped[row.venue_id].append(row)
    return grouped


async def offer_availability_map(
    session: AsyncSession, offer_ids: Sequence[UUID]
) -> dict[UUID, list[OfferAvailability]]:
    if not offer_ids:
        return {}
    statement = (
        select(OfferAvailability)
        .where(OfferAvailability.offer_id.in_(offer_ids))
        .order_by(OfferAvailability.starts_at.asc(), OfferAvailability.id.asc())
    )
    grouped: dict[UUID, list[OfferAvailability]] = {oid: [] for oid in offer_ids}
    for row in (await session.scalars(statement)).all():
        grouped[row.offer_id].append(row)
    return grouped


async def lock_and_verify_listings(
    session: AsyncSession,
    *,
    venue_versions: dict[UUID, int],
    offer_versions: dict[UUID, int],
) -> None:
    """Lock selected venues and offers in sorted UUID order and verify published versions."""
    for venue_id in sorted(venue_versions, key=str):
        venue_row = (
            await session.scalars(
                select(Venue)
                .where(Venue.id == venue_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if (
            venue_row is None
            or venue_row.status != ListingStatus.PUBLISHED
            or venue_row.version != venue_versions[venue_id]
        ):
            raise AppError(409, "VERSION_CONFLICT")

    for offer_id in sorted(offer_versions, key=str):
        offer_row = (
            await session.scalars(
                select(Offer)
                .where(Offer.id == offer_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if (
            offer_row is None
            or offer_row.status != ListingStatus.PUBLISHED
            or offer_row.version != offer_versions[offer_id]
        ):
            raise AppError(409, "VERSION_CONFLICT")


def add_recommendation_run(
    session: AsyncSession,
    *,
    run_id: UUID,
    event_id: UUID,
    event_version: int,
    algorithm_version: str,
    config_fingerprint: str,
    created_at: datetime,
    expires_at: datetime,
    status: str,
    diagnostics: dict[str, Any],
    bundle_rows: Sequence[dict[str, Any]],
) -> RecommendationRun:
    run = RecommendationRun(
        id=run_id,
        event_id=event_id,
        event_version=event_version,
        algorithm_version=algorithm_version,
        config_fingerprint=config_fingerprint,
        created_at=created_at,
        expires_at=expires_at,
        status=status,
        diagnostics=diagnostics,
        bundles=[RecommendationBundle(**item) for item in bundle_rows],
    )
    session.add(run)
    return run


async def list_recommendation_runs(
    session: AsyncSession, event_id: UUID, query: Pagination
) -> tuple[Sequence[RecommendationRun], int]:
    statement = (
        select(RecommendationRun)
        .where(RecommendationRun.event_id == event_id)
        .options(selectinload(RecommendationRun.bundles))
    )
    return await page_rows(
        session,
        statement,
        query,
        stable_order=(RecommendationRun.created_at.desc(), RecommendationRun.id.asc()),
    )


async def get_recommendation_run(
    session: AsyncSession, event_id: UUID, run_id: UUID
) -> RecommendationRun:
    statement = (
        select(RecommendationRun)
        .where(RecommendationRun.id == run_id, RecommendationRun.event_id == event_id)
        .options(selectinload(RecommendationRun.bundles))
    )
    return await require_one(session, statement)
