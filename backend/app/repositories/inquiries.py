from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, raiseload

from app.core.errors import AppError
from app.db.models.events import Event
from app.db.models.inquiries import ACTIVE_INQUIRY_STATUSES, Inquiry, InquiryItem
from app.db.models.recommendation import RecommendationBundle, RecommendationRun
from app.repositories.scoping import page_rows, require_one
from app.schemas.common import InquiryItemStatus
from app.schemas.filters import InquiryFilters, SellerInquiryFilters

ACTIVE_ITEM_STATUSES = (InquiryItemStatus.PENDING, InquiryItemStatus.ACCEPTED)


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
        | Inquiry.items.any(InquiryItem.status.in_(ACTIVE_ITEM_STATUSES)),
    )
    return bool(await session.scalar(select(statement.exists())))


async def has_active_event_items(session: AsyncSession, event_id: UUID) -> bool:
    statement = select(Inquiry.id).where(
        Inquiry.event_id == event_id,
        Inquiry.items.any(InquiryItem.status.in_(ACTIVE_ITEM_STATUSES)),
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
        customer_inquiry(customer_id, inquiry_id).options(joinedload(Inquiry.items)),
    )


def customer_inquiry(customer_id: UUID, inquiry_id: UUID) -> Select[tuple[Inquiry]]:
    return select(Inquiry).where(Inquiry.customer_id == customer_id, Inquiry.id == inquiry_id)


def company_items(company_id: UUID) -> Select[tuple[InquiryItem]]:
    return select(InquiryItem).where(InquiryItem.company_id == company_id)


def company_item(company_id: UUID, item_id: UUID) -> Select[tuple[InquiryItem]]:
    return company_items(company_id).where(InquiryItem.id == item_id)


async def list_seller_inquiries(
    session: AsyncSession, company_id: UUID, query: SellerInquiryFilters
) -> tuple[Sequence[InquiryItem], int]:
    statement = company_items(company_id).options(joinedload(InquiryItem.inquiry, innerjoin=True))
    if query.status is not None:
        statement = statement.where(InquiryItem.status == query.status)
    return await page_rows(
        session, statement, query, stable_order=(InquiryItem.created_at.desc(), InquiryItem.id)
    )


async def get_seller_inquiry(session: AsyncSession, company_id: UUID, item_id: UUID) -> InquiryItem:
    return await require_one(
        session,
        company_item(company_id, item_id).options(joinedload(InquiryItem.inquiry, innerjoin=True)),
    )


async def lock_inquiry(session: AsyncSession, scope: Select[tuple[Inquiry]]) -> Inquiry:
    # Creation and deletion take this same event lock. Keep historical inquiries addressable
    # after soft deletion so terminal items still follow the normal transition rules.
    event_id = scope.with_only_columns(Inquiry.event_id).scalar_subquery()
    await require_one(session, select(Event).where(Event.id == event_id).with_for_update())
    return await require_one(session, scope.with_for_update())


async def lock_seller_inquiry(
    session: AsyncSession, company_id: UUID, item_id: UUID
) -> tuple[Inquiry, InquiryItem]:
    item_scope = company_item(company_id, item_id)
    inquiry_id = item_scope.with_only_columns(InquiryItem.inquiry_id).scalar_subquery()
    inquiry = await lock_inquiry(session, select(Inquiry).where(Inquiry.id == inquiry_id))
    item = await require_one(session, item_scope.with_for_update())
    return inquiry, item


async def lock_inquiry_items(session: AsyncSession, inquiry_id: UUID) -> Sequence[InquiryItem]:
    statement = (
        select(InquiryItem)
        .where(InquiryItem.inquiry_id == inquiry_id)
        .order_by(InquiryItem.company_id)
        .with_for_update()
    )
    return (await session.scalars(statement)).all()


async def item_statuses(session: AsyncSession, inquiry_id: UUID) -> set[InquiryItemStatus]:
    statuses = await session.scalars(
        select(InquiryItem.status).where(InquiryItem.inquiry_id == inquiry_id)
    )
    return {InquiryItemStatus(status) for status in statuses}
