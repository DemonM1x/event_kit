from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, raiseload

from app.core.errors import AppError
from app.db.models.inquiries import ACTIVE_INQUIRY_STATUSES, Inquiry, InquiryItem
from app.db.models.recommendation import RecommendationBundle, RecommendationRun
from app.repositories.scoping import page_rows, require_one
from app.schemas.common import InquiryItemStatus
from app.schemas.filters import InquiryFilters


async def get_source(
    session: AsyncSession, event_id: UUID, run_id: UUID, bundle_id: UUID
) -> tuple[RecommendationRun, RecommendationBundle]:
    statement = (
        select(RecommendationRun, RecommendationBundle)
        .join(RecommendationBundle, RecommendationBundle.run_id == RecommendationRun.id)
        .options(raiseload(RecommendationRun.bundles))
        .where(
            RecommendationRun.event_id == event_id,
            RecommendationRun.id == run_id,
            RecommendationBundle.id == bundle_id,
        )
    )
    row = (await session.execute(statement)).one_or_none()
    if row is None:
        raise AppError(404)
    run, bundle = row
    return run, bundle


async def has_active_inquiry(session: AsyncSession, customer_id: UUID, bundle_id: UUID) -> bool:
    statement = select(Inquiry.id).where(
        Inquiry.customer_id == customer_id,
        Inquiry.bundle_id == bundle_id,
        Inquiry.status.in_(ACTIVE_INQUIRY_STATUSES)
        | Inquiry.items.any(
            InquiryItem.status.in_((InquiryItemStatus.PENDING, InquiryItemStatus.ACCEPTED))
        ),
    )
    return bool(await session.scalar(select(statement.exists())))


async def add_inquiry(session: AsyncSession, inquiry: Inquiry) -> None:
    session.add(inquiry)
    await session.flush()


async def list_inquiries(
    session: AsyncSession, customer_id: UUID, query: InquiryFilters
) -> tuple[Sequence[Inquiry], int]:
    statement = (
        select(Inquiry).where(Inquiry.customer_id == customer_id).options(joinedload(Inquiry.items))
    )
    if query.status is not None:
        statement = statement.where(Inquiry.status == query.status)
    return await page_rows(
        session, statement, query, stable_order=(Inquiry.created_at.desc(), Inquiry.id)
    )


async def get_inquiry(session: AsyncSession, customer_id: UUID, inquiry_id: UUID) -> Inquiry:
    return await require_one(
        session,
        select(Inquiry)
        .where(Inquiry.customer_id == customer_id, Inquiry.id == inquiry_id)
        .options(joinedload(Inquiry.items)),
    )
