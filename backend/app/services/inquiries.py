from collections import defaultdict
from collections.abc import Sequence, Set
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import RuntimeConfig
from app.core.errors import AppError
from app.db.models.events import Event
from app.db.models.inquiries import ACTIVE_BUNDLE_INDEX, Inquiry, InquiryItem
from app.db.models.recommendation import RecommendationBundle, RecommendationRun
from app.db.session import unit_of_work
from app.recommendation_engine.compatibility import evaluate_bundle
from app.recommendation_engine.requirements import derive_requirements
from app.recommendation_engine.types import OfferSelection
from app.repositories import events as events_repo
from app.repositories import inquiries as inquiries_repo
from app.repositories import recommendations as rec_repo
from app.repositories.scoping import make_page
from app.schemas.common import DTO, InquiryItemStatus, InquiryStatus, Page, Positive
from app.schemas.events import BundleRead, CostLine
from app.schemas.filters import InquiryFilters, SellerInquiryFilters
from app.schemas.inquiries import (
    EventSummary,
    InquiryCreate,
    InquiryEventSnapshot,
    InquiryItemRead,
    InquiryLinesSnapshot,
    InquiryRead,
    SellerDecision,
    SellerInquiryRead,
)
from app.services.events import is_future_start
from app.services.idempotency import IdempotencyService, compute_idempotency_fingerprint
from app.services.recommendations import (
    SNAPSHOT_SCHEMA_VERSION,
    cost_line_dto,
    event_to_spec,
    offer_to_spec,
    resolve_rules,
    venue_to_spec,
)
from app.services.seller import advance_version, check_version

CREATE_INQUIRY = "createInquiry"
STALE = "STALE_RECOMMENDATION"


class BundleSnapshot(BundleRead):
    schema_version: Literal[1]


class SourceVersions(DTO):
    event_version: Positive
    venue_id: UUID
    venue_version: Positive
    offer_versions: dict[UUID, Positive]
    rules_version: Positive
    config_fingerprint: str


def item_read(item: InquiryItem) -> InquiryItemRead:
    return InquiryItemRead(
        id=item.id,
        company_id=item.company_id,
        status=InquiryItemStatus(item.status),
        lines=InquiryLinesSnapshot.model_validate(item.lines_snapshot).lines,
        response_message=item.response_message,
        version=item.version,
        updated_at=item.updated_at,
    )


def inquiry_read(row: Inquiry, items: Sequence[InquiryItem]) -> InquiryRead:
    return InquiryRead(
        id=row.id,
        event_id=row.event_id,
        bundle_id=row.bundle_id,
        status=InquiryStatus(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        version=row.version,
        total_minor=row.total_minor,
        currency="RUB",
        items=[item_read(item) for item in items],
    )


def seller_inquiry_read(row: Inquiry, item: InquiryItem) -> SellerInquiryRead:
    event = InquiryEventSnapshot.model_validate(row.event_snapshot)
    return SellerInquiryRead(
        **item_read(item).model_dump(),
        inquiry_id=row.id,
        event_summary=EventSummary.model_validate(event, from_attributes=True),
        contact_name=row.contact_name,
        contact_email=row.contact_email,
        contact_phone=row.contact_phone,
        message=row.message or "",
    )


def aggregate_status(statuses: Set[InquiryItemStatus]) -> InquiryStatus:
    if len(statuses) == 1:
        return InquiryStatus(next(iter(statuses)))
    if statuses == {InquiryItemStatus.CANCELLED, InquiryItemStatus.REJECTED}:
        return InquiryStatus.CANCELLED
    return InquiryStatus.PARTIAL


class InquiryService:
    def __init__(self, session: AsyncSession, clock: Clock, config: RuntimeConfig) -> None:
        self.session = session
        self.clock = clock
        self.config = config
        self.idempotency = IdempotencyService(clock)

    def _require_current_run(self, event: Event, run: RecommendationRun, now: datetime) -> None:
        if (
            run.status != "ok"
            or run.expires_at <= now
            or run.event_version != event.version
            or not is_future_start(event.starts_at, now, self.config.backend.events)
        ):
            raise AppError(409, STALE)

    async def _verify_bundle(
        self, event: Event, run: RecommendationRun, bundle: RecommendationBundle
    ) -> BundleRead:
        try:
            snapshot = BundleSnapshot.model_validate(bundle.snapshot)
            versions = SourceVersions.model_validate(bundle.source_versions)
        except ValidationError:
            raise AppError(409, STALE) from None

        offer_lines = [line for line in snapshot.lines if line.listing_type == "offer"]
        if (
            bundle.snapshot_schema_version != SNAPSHOT_SCHEMA_VERSION
            or snapshot.id != bundle.id
            or snapshot.venue_id != bundle.venue_id
            or versions.venue_id != bundle.venue_id
            or versions.event_version != event.version
            or versions.config_fingerprint != run.config_fingerprint
            or set(versions.offer_versions) != {line.listing_id for line in offer_lines}
            or snapshot.total_minor != bundle.total_minor
        ):
            raise AppError(409, STALE)

        venues, offers = await rec_repo.lock_and_verify_listings(
            self.session,
            venue_versions={versions.venue_id: versions.venue_version},
            offer_versions=versions.offer_versions,
            conflict_code=STALE,
        )
        venue_calendars = await rec_repo.venue_availability_map(self.session, list(venues))
        offer_calendars = await rec_repo.offer_availability_map(self.session, list(offers))
        venue_id = bundle.venue_id
        event_spec = event_to_spec(event)
        rules = await resolve_rules(self.session, self.config)
        validation = evaluate_bundle(
            event_spec,
            venue_to_spec(venues[venue_id], venue_calendars[venue_id]),
            derive_requirements(event_spec, rules),
            tuple(
                OfferSelection(offer_id=line.listing_id, quantity=line.quantity)
                for line in offer_lines
            ),
            [offer_to_spec(offer, offer_calendars[offer_id]) for offer_id, offer in offers.items()],
        )
        if (
            not validation.eligible
            or validation.total_minor != snapshot.total_minor
            or [cost_line_dto(line) for line in validation.lines] != snapshot.lines
        ):
            raise AppError(409, STALE)
        return snapshot

    async def create(
        self, customer_id: UUID, event_id: UUID, body: InquiryCreate, key: UUID
    ) -> InquiryRead:
        fingerprint = compute_idempotency_fingerprint(
            user_id=customer_id,
            operation_id=CREATE_INQUIRY,
            scope={"event_id": str(event_id)},
            payload=body.model_dump(mode="json"),
        )
        async with unit_of_work(self.session, constraints={ACTIVE_BUNDLE_INDEX: (409, "CONFLICT")}):
            reservation = await self.idempotency.reserve_in_tx(
                self.session,
                user_id=customer_id,
                operation_id=CREATE_INQUIRY,
                key=key,
                fingerprint=fingerprint,
            )
            if reservation.snapshot is not None:
                return InquiryRead.model_validate(reservation.snapshot)

            event = await events_repo.get_event(self.session, customer_id, event_id, lock=True)
            run, bundle = await inquiries_repo.get_source(
                self.session, event_id, body.run_id, body.bundle_id
            )
            self._require_current_run(event, run, self.clock())
            snapshot = await self._verify_bundle(event, run, bundle)
            if await inquiries_repo.has_active_inquiry(self.session, customer_id, bundle.id):
                raise AppError(409)
            now = self.clock()
            self._require_current_run(event, run, now)

            grouped: dict[UUID, list[CostLine]] = defaultdict(list)
            for line in snapshot.lines:
                grouped[line.company_id].append(line)
            inquiry = Inquiry(
                customer_id=customer_id,
                event_id=event_id,
                run_id=run.id,
                bundle_id=bundle.id,
                status=InquiryStatus.PENDING,
                contact_name=body.contact_name,
                contact_email=body.contact_email,
                contact_phone=body.contact_phone,
                message=body.message or None,
                total_minor=snapshot.total_minor,
                currency="RUB",
                event_snapshot=InquiryEventSnapshot.model_validate(
                    event, from_attributes=True
                ).model_dump(mode="json"),
                created_at=now,
                updated_at=now,
                items=[
                    InquiryItem(
                        company_id=company_id,
                        status=InquiryItemStatus.PENDING,
                        lines_snapshot=InquiryLinesSnapshot(lines=lines).model_dump(mode="json"),
                        created_at=now,
                        updated_at=now,
                    )
                    for company_id, lines in sorted(grouped.items())
                ],
            )
            await inquiries_repo.add_inquiry(self.session, inquiry)
            response = inquiry_read(inquiry, inquiry.items)
            await self.idempotency.finalize_in_tx(
                self.session,
                user_id=customer_id,
                operation_id=CREATE_INQUIRY,
                key=key,
                fingerprint=fingerprint,
                response_status=201,
                response_snapshot=response.model_dump(mode="json"),
            )
            return response

    async def list(self, customer_id: UUID, query: InquiryFilters) -> Page[InquiryRead]:
        async with unit_of_work(self.session):
            rows, total = await inquiries_repo.list_inquiries(self.session, customer_id, query)
            return make_page([inquiry_read(row, row.items) for row in rows], total, query)

    async def get(self, customer_id: UUID, inquiry_id: UUID) -> InquiryRead:
        async with unit_of_work(self.session):
            row = await inquiries_repo.get_inquiry(self.session, customer_id, inquiry_id)
            return inquiry_read(row, row.items)

    async def cancel(self, customer_id: UUID, inquiry_id: UUID, version: int) -> InquiryRead:
        async with unit_of_work(self.session):
            scope = inquiries_repo.customer_inquiry(customer_id, inquiry_id)
            row = await inquiries_repo.lock_inquiry(self.session, scope)
            check_version(row, version)
            items = await inquiries_repo.lock_inquiry_items(self.session, row.id)
            pending = [item for item in items if item.status == InquiryItemStatus.PENDING]
            if not pending or any(item.status == InquiryItemStatus.ACCEPTED for item in items):
                raise AppError(409, "INVALID_TRANSITION")

            now = self.clock()
            for item in pending:
                item.status = InquiryItemStatus.CANCELLED
                advance_version(item, now)
            row.status = aggregate_status({InquiryItemStatus(item.status) for item in items})
            advance_version(row, now)
            return inquiry_read(row, items)

    async def list_seller(
        self, company_id: UUID, query: SellerInquiryFilters
    ) -> Page[SellerInquiryRead]:
        async with unit_of_work(self.session):
            items, total = await inquiries_repo.list_seller_inquiries(
                self.session, company_id, query
            )
            return make_page(
                [seller_inquiry_read(item.inquiry, item) for item in items], total, query
            )

    async def get_seller(self, company_id: UUID, item_id: UUID) -> SellerInquiryRead:
        async with unit_of_work(self.session):
            item = await inquiries_repo.get_seller_inquiry(self.session, company_id, item_id)
            return seller_inquiry_read(item.inquiry, item)

    async def decide(
        self, company_id: UUID, item_id: UUID, version: int, body: SellerDecision
    ) -> SellerInquiryRead:
        async with unit_of_work(self.session):
            row, item = await inquiries_repo.lock_seller_inquiry(self.session, company_id, item_id)
            check_version(item, version)
            if item.status != InquiryItemStatus.PENDING:
                raise AppError(409, "INVALID_TRANSITION")

            now = self.clock()
            status = InquiryItemStatus(body.status)
            item.status = status
            item.response_message = body.response_message
            item.accepted_at = now if status == InquiryItemStatus.ACCEPTED else None
            advance_version(item, now)
            await self.session.flush()
            row.status = aggregate_status(await inquiries_repo.item_statuses(self.session, row.id))
            advance_version(row, now)
            return seller_inquiry_read(row, item)
