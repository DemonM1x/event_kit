import asyncio
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import partial
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import RuntimeConfig
from app.core.errors import AppError
from app.db.models.availability import AvailabilityIntervalRow
from app.db.models.catalog import Offer, Venue
from app.db.models.events import Event
from app.db.models.recommendation import RecommendationRun, RequirementRuleRecord
from app.db.session import SessionFactory, unit_of_work
from app.recommendation_engine.availability import AvailabilityInterval
from app.recommendation_engine.eligibility import evaluate_venue
from app.recommendation_engine.engine import (
    SearchCancelledError,
    SearchControl,
    compute_config_fingerprint,
    format_algorithm_version,
    generate,
)
from app.recommendation_engine.requirements import derive_requirements, rules_from_config
from app.recommendation_engine.types import (
    Category,
    EventFormat,
    EventRequirementInput,
    EventSpec,
    EventType,
    ItemQuantity,
    ListingStatus,
    OfferKind,
    OfferPriceUnit,
    OfferSpec,
    Priority,
    RecommendationInput,
    RequirementCode,
    RequirementRule,
    RuleFormula,
    VenuePriceUnit,
    VenueRequirementBreakdown,
    VenueSpec,
)
from app.repositories import catalog as catalog_repo
from app.repositories import events as events_repo
from app.repositories import recommendations as rec_repo
from app.repositories.scoping import make_page
from app.schemas.auth import PublicCompanyRead
from app.schemas.catalog import IncludedItem, VenueRead
from app.schemas.common import Page
from app.schemas.events import (
    BundleRead,
    CostLine,
    Diagnostics,
    GenerateRequest,
    RecommendationRunRead,
    RequirementResult,
    VenueCandidate,
)
from app.schemas.filters import Pagination
from app.services.events import require_future_start
from app.services.idempotency import IdempotencyService, compute_idempotency_fingerprint
from app.services.listings import listing_read
from app.services.rate_limit import RateLimiter, Scope

SNAPSHOT_SCHEMA_VERSION = 1
RUN_TTL = timedelta(minutes=30)
STRATEGY_INDEX = {"cheapest": 0, "balanced": 1, "fewer_suppliers": 2}


def _to_intervals(rows: Sequence[AvailabilityIntervalRow]) -> tuple[AvailabilityInterval, ...]:
    return tuple(
        AvailabilityInterval(
            starts_at=row.starts_at,
            ends_at=row.ends_at,
            status="available" if row.status == "available" else "unavailable",
        )
        for row in rows
    )


def _event_to_spec(event: Event) -> EventSpec:
    return EventSpec(
        id=event.id,
        city_id=event.city_id,
        event_type=EventType(event.event_type),
        format=EventFormat(event.format),
        starts_at=event.starts_at,
        duration_minutes=event.duration_minutes,
        guests_count=event.guests_count,
        budget_minor=event.budget_minor,
        requirements=tuple(
            EventRequirementInput(
                code=RequirementCode(item.code),
                priority=Priority(item.priority),
            )
            for item in event.requirements
        ),
        version=event.version,
    )


def _venue_to_spec(
    venue: Venue, intervals: Sequence[AvailabilityIntervalRow]
) -> VenueSpec:
    return VenueSpec(
        id=venue.id,
        company_id=venue.company_id,
        city_id=venue.city_id,
        title=venue.title,
        capacity=venue.capacity,
        price_minor=venue.price_minor,
        price_unit=VenuePriceUnit(venue.price_unit),
        formats=tuple(EventFormat(row.format) for row in venue.format_rows),
        included_items=tuple(
            ItemQuantity(code=RequirementCode(item.code), quantity=item.quantity)
            for item in venue.included_items
        ),
        power_watts=venue.power_watts,
        external_catering_allowed=venue.external_catering_allowed,
        setup_buffer_minutes=venue.setup_buffer_minutes,
        teardown_buffer_minutes=venue.teardown_buffer_minutes,
        status=ListingStatus(venue.status),
        availability_intervals=_to_intervals(intervals),
        version=venue.version,
    )


def _offer_to_spec(
    offer: Offer, intervals: Sequence[AvailabilityIntervalRow]
) -> OfferSpec:
    return OfferSpec(
        id=offer.id,
        company_id=offer.company_id,
        title=offer.title,
        kind=OfferKind(offer.kind),
        category=Category(offer.category),
        city_ids=tuple(row.city_id for row in offer.cities),
        price_minor=offer.price_minor,
        price_unit=OfferPriceUnit(offer.price_unit),
        quantity_available=offer.quantity_available,
        provides=tuple(
            ItemQuantity(code=RequirementCode(item.code), quantity=item.quantity)
            for item in offer.provides
        ),
        power_watts=offer.power_watts,
        delivery_minor=offer.delivery_minor,
        setup_minutes=offer.setup_minutes,
        teardown_minutes=offer.teardown_minutes,
        status=ListingStatus(offer.status),
        availability_intervals=_to_intervals(intervals),
        version=offer.version,
    )


def _rules_from_records(records: Sequence[RequirementRuleRecord]) -> tuple[RequirementRule, ...]:
    result: list[RequirementRule] = []
    for row in records:
        formula = RuleFormula(row.formula)
        effective_base = (
            row.divisor
            if formula == RuleFormula.CEIL_GUESTS_DIVISOR and row.divisor is not None
            else row.base_quantity
        )
        result.append(
            RequirementRule(
                code=RequirementCode(row.code),
                priority=Priority(row.priority),
                formula=formula,
                base_quantity=effective_base,
                reason_code=row.reason_code,
                explanation=row.explanation,
                event_type=EventType(row.event_type) if row.event_type is not None else None,
                format=EventFormat(row.format) if row.format is not None else None,
                ruleset_version=row.ruleset_version,
            )
        )
    return tuple(result)


def _requirement_dto(item: VenueRequirementBreakdown) -> RequirementResult:
    return RequirementResult(
        code=item.code,
        quantity_required=item.quantity_required,
        priority=item.priority,
        quantity_included=item.quantity_included,
        quantity_missing=item.quantity_missing,
        reason_code=item.reason_code,
        explanation=item.explanation,
    )


def _run_dto_from_model(run: RecommendationRun) -> RecommendationRunRead:
    ordered_bundles = sorted(
        run.bundles,
        key=lambda b: (STRATEGY_INDEX.get(b.strategy, 99), str(b.id)),
    )
    bundles: list[BundleRead] = []
    for bundle in ordered_bundles:
        raw = dict(bundle.snapshot)
        raw.pop("schema_version", None)
        bundles.append(BundleRead.model_validate(raw))
    return RecommendationRunRead(
        id=run.id,
        event_id=run.event_id,
        event_version=run.event_version,
        algorithm_version=run.algorithm_version,
        created_at=run.created_at,
        expires_at=run.expires_at,
        status="ok" if run.status == "ok" else "no_match",
        bundles=bundles,
        diagnostics=Diagnostics.model_validate(run.diagnostics),
    )


class RecommendationService:
    def __init__(
        self,
        session: AsyncSession,
        sessions: SessionFactory,
        config: RuntimeConfig,
        clock: Clock,
        limiter: RateLimiter,
        executor: ThreadPoolExecutor,
        semaphore: asyncio.Semaphore,
    ) -> None:
        self.session = session
        self.sessions = sessions
        self.config = config
        self.clock = clock
        self.limiter = limiter
        self.executor = executor
        self.semaphore = semaphore
        self.idempotency = IdempotencyService(clock)

    async def _resolve_rules(self, read_session: AsyncSession) -> tuple[RequirementRule, ...]:
        records = await rec_repo.load_rules_records(
            read_session, self.config.engine.rules_version
        )
        if records:
            return _rules_from_records(records)
        return rules_from_config(self.config.rules)

    async def list_venue_candidates(
        self, customer_id: UUID, event_id: UUID, query: Pagination
    ) -> Page[VenueCandidate]:
        async with unit_of_work(self.session):
            event = await events_repo.get_event(self.session, customer_id, event_id)
            require_future_start(event.starts_at, self.clock(), self.config.backend.events)
            rules = await self._resolve_rules(self.session)
            event_spec = _event_to_spec(event)
            requirements = derive_requirements(event_spec, rules)

            venues = await rec_repo.published_city_venues(self.session, event.city_id)
            avail_map = await rec_repo.venue_availability_map(
                self.session, [venue.id for venue in venues]
            )

            eligible_rows: list[tuple[int, int, str, Venue, Any]] = []
            for venue in venues:
                spec = _venue_to_spec(venue, avail_map.get(venue.id, ()))
                ev = evaluate_venue(event_spec, spec, requirements)
                if ev.eligible:
                    avail_rank = 0 if ev.availability == "available" else 1
                    eligible_rows.append(
                        (avail_rank, ev.venue_cost_minor, str(venue.id), venue, ev)
                    )

            eligible_rows.sort(key=lambda row: (row[0], row[1], row[2]))
            total = len(eligible_rows)
            window_rows = eligible_rows[query.offset : query.offset + query.limit]

            companies = await catalog_repo.public_companies(
                self.session, {row[3].company_id for row in window_rows}
            )
            public_companies = {
                company.id: PublicCompanyRead.model_validate(company, from_attributes=True)
                for company in companies
            }

            items: list[VenueCandidate] = []
            for _, _, _, venue, ev in window_rows:
                venue_dto = listing_read(venue, public_companies[venue.company_id], VenueRead)
                missing = [
                    _requirement_dto(req)
                    for req in ev.requirements
                    if req.quantity_missing > 0
                ]
                items.append(
                    VenueCandidate(
                        venue=venue_dto,
                        availability=ev.availability,
                        estimated_venue_cost_minor=ev.venue_cost_minor,
                        missing_requirements=missing,
                    )
                )
            return make_page(items, total, query)

    async def generate(
        self,
        customer_id: UUID,
        event_id: UUID,
        body: GenerateRequest,
        key: UUID,
    ) -> RecommendationRunRead:
        await self.limiter.enforce(Scope.RECOMMENDATIONS_USER, str(customer_id))

        async with unit_of_work(self.session):
            event = await events_repo.get_event(self.session, customer_id, event_id)
            require_future_start(event.starts_at, self.clock(), self.config.backend.events)
            if body.venue_id is not None:
                await rec_repo.published_venue_by_id(self.session, body.venue_id)

        fingerprint = compute_idempotency_fingerprint(
            user_id=customer_id,
            operation_id="generateRecommendations",
            scope={"event_id": str(event_id)},
            payload=body.model_dump(mode="json"),
        )
        lease_seconds = max(10, int(self.config.engine.timeout_seconds) + 10)
        reservation = await self.idempotency.reserve(
            self.session,
            user_id=customer_id,
            operation_id="generateRecommendations",
            key=key,
            fingerprint=fingerprint,
            lease_seconds=lease_seconds,
            single_flight_per_user=True,
        )
        if reservation.replayed and reservation.snapshot is not None:
            return RecommendationRunRead.model_validate(reservation.snapshot)

        try:
            # Read consistent snapshot in REPEATABLE READ and close DB transaction before CPU.
            async with self.sessions() as read_session:
                await read_session.connection(
                    execution_options={"isolation_level": "REPEATABLE READ"}
                )
                async with read_session.begin():
                    snap_event = await events_repo.get_event(
                        read_session, customer_id, event_id
                    )
                    require_future_start(
                        snap_event.starts_at, self.clock(), self.config.backend.events
                    )
                    rules = await self._resolve_rules(read_session)

                    if body.venue_id is not None:
                        target_venue = await rec_repo.published_venue_by_id(
                            read_session, body.venue_id
                        )
                        snap_venues: Sequence[Venue] = (
                            [target_venue] if target_venue.city_id == snap_event.city_id else []
                        )
                    else:
                        snap_venues = await rec_repo.published_city_venues(
                            read_session, snap_event.city_id
                        )

                    snap_offers = await rec_repo.published_city_offers(
                        read_session, snap_event.city_id
                    )
                    v_avail = await rec_repo.venue_availability_map(
                        read_session, [v.id for v in snap_venues]
                    )
                    o_avail = await rec_repo.offer_availability_map(
                        read_session, [o.id for o in snap_offers]
                    )

                    event_spec = _event_to_spec(snap_event)
                    venue_specs = tuple(
                        _venue_to_spec(v, v_avail.get(v.id, ())) for v in snap_venues
                    )
                    offer_specs = tuple(
                        _offer_to_spec(o, o_avail.get(o.id, ())) for o in snap_offers
                    )

            algo_version = format_algorithm_version(self.config.engine)
            cfg_fingerprint = compute_config_fingerprint(
                self.config.engine, self.config.rules
            )
            engine_input = RecommendationInput(
                event=event_spec,
                venues=venue_specs,
                offers=offer_specs,
                rules=rules,
                selected_venue_id=body.venue_id,
                max_bundles=body.max_bundles,
                algorithm_version=algo_version,
            )

            if self.semaphore.locked():
                raise AppError(503)

            cancel_event = threading.Event()

            def check_cancelled() -> None:
                if cancel_event.is_set():
                    raise SearchCancelledError("recommendation timeout")

            control = SearchControl(check_cancelled=check_cancelled)
            loop = asyncio.get_running_loop()

            async with self.semaphore:
                try:
                    async with asyncio.timeout(self.config.engine.timeout_seconds):
                        result = await loop.run_in_executor(
                            self.executor,
                            partial(
                                generate,
                                engine_input,
                                config=self.config.engine,
                                control=control,
                            ),
                        )
                except (TimeoutError, SearchCancelledError):
                    cancel_event.set()
                    raise AppError(503) from None

            venue_ver_by_id = {v.id: v.version for v in venue_specs}
            offer_ver_by_id = {o.id: o.version for o in offer_specs}
            used_venue_versions: dict[UUID, int] = {}
            used_offer_versions: dict[UUID, int] = {}

            if body.venue_id is not None and body.venue_id in venue_ver_by_id:
                used_venue_versions[body.venue_id] = venue_ver_by_id[body.venue_id]

            for bundle in result.bundles:
                used_venue_versions[bundle.venue_id] = venue_ver_by_id[bundle.venue_id]
                for line in bundle.lines:
                    if line.listing_type == "offer":
                        used_offer_versions[line.listing_id] = offer_ver_by_id[
                            line.listing_id
                        ]

            async with unit_of_work(self.session):
                locked_event = await events_repo.get_event(
                    self.session, customer_id, event_id, lock=True
                )
                if locked_event.version != event_spec.version:
                    raise AppError(409, "VERSION_CONFLICT")

                await rec_repo.lock_and_verify_listings(
                    self.session,
                    venue_versions=used_venue_versions,
                    offer_versions=used_offer_versions,
                )

                created_at = self.clock()
                expires_at = created_at + RUN_TTL
                run_id = uuid4()
                status = "ok" if result.bundles else "no_match"
                diagnostics_dto = Diagnostics(
                    eligible_venues=result.diagnostics.eligible_venues,
                    reason_codes=list(result.diagnostics.reason_codes),
                )

                bundle_dtos: list[BundleRead] = []
                bundle_rows: list[dict[str, Any]] = []
                for bundle in result.bundles:
                    bundle_id = uuid4()
                    bundle_offer_versions: dict[str, int] = {}
                    line_dtos: list[CostLine] = []
                    for line in bundle.lines:
                        if line.listing_type == "offer":
                            bundle_offer_versions[str(line.listing_id)] = offer_ver_by_id[
                                line.listing_id
                            ]
                        line_dtos.append(
                            CostLine(
                                listing_type="venue"
                                if line.listing_type == "venue"
                                else "offer",
                                listing_id=line.listing_id,
                                company_id=line.company_id,
                                title=line.title,
                                quantity=line.quantity,
                                price_unit=line.price_unit.value,  # type: ignore[arg-type]
                                unit_price_minor=line.unit_price_minor,
                                billing_units=line.billing_units,
                                delivery_minor=line.delivery_minor,
                                total_minor=line.total_minor,
                                coverage=[
                                    IncludedItem(code=item.code, quantity=item.quantity)
                                    for item in line.coverage
                                ],
                                availability=line.availability,
                            )
                        )

                    b_dto = BundleRead(
                        id=bundle_id,
                        venue_id=bundle.venue_id,
                        strategy=bundle.strategy.value,  # type: ignore[arg-type]
                        score=bundle.score,
                        requirements=[
                            _requirement_dto(req) for req in bundle.requirements
                        ],
                        lines=line_dtos,
                        unfulfilled_optional=[
                            IncludedItem(code=item.code, quantity=item.quantity)
                            for item in bundle.unfulfilled_optional
                        ],
                        total_minor=bundle.total_minor,
                        budget_reserve_minor=bundle.budget_reserve_minor,
                        supplier_count=bundle.supplier_count,
                        availability=bundle.availability,
                        explanations=list(bundle.explanations),
                    )
                    bundle_dtos.append(b_dto)
                    bundle_rows.append(
                        {
                            "id": bundle_id,
                            "venue_id": bundle.venue_id,
                            "strategy": bundle.strategy.value,
                            "score": bundle.score,
                            "total_minor": bundle.total_minor,
                            "budget_reserve_minor": bundle.budget_reserve_minor,
                            "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
                            "snapshot": b_dto.model_dump(mode="json")
                            | {"schema_version": SNAPSHOT_SCHEMA_VERSION},
                            "source_versions": {
                                "event_version": locked_event.version,
                                "venue_id": str(bundle.venue_id),
                                "venue_version": venue_ver_by_id[bundle.venue_id],
                                "offer_versions": bundle_offer_versions,
                                "rules_version": self.config.engine.rules_version,
                                "config_fingerprint": cfg_fingerprint,
                            },
                        }
                    )

                run_dto = RecommendationRunRead(
                    id=run_id,
                    event_id=locked_event.id,
                    event_version=locked_event.version,
                    algorithm_version=algo_version,
                    created_at=created_at,
                    expires_at=expires_at,
                    status=status,  # type: ignore[arg-type]
                    bundles=bundle_dtos,
                    diagnostics=diagnostics_dto,
                )
                rec_repo.add_recommendation_run(
                    self.session,
                    run_id=run_id,
                    event_id=locked_event.id,
                    event_version=locked_event.version,
                    algorithm_version=algo_version,
                    config_fingerprint=cfg_fingerprint,
                    created_at=created_at,
                    expires_at=expires_at,
                    status=status,
                    diagnostics=diagnostics_dto.model_dump(mode="json"),
                    bundle_rows=bundle_rows,
                )
                await self.idempotency.finalize_in_tx(
                    self.session,
                    user_id=customer_id,
                    operation_id="generateRecommendations",
                    key=key,
                    fingerprint=fingerprint,
                    response_status=201,
                    response_snapshot=run_dto.model_dump(mode="json"),
                )
                return run_dto
        except BaseException:
            await self.idempotency.release(
                self.session,
                user_id=customer_id,
                operation_id="generateRecommendations",
                key=key,
                fingerprint=fingerprint,
            )
            raise

    async def list_runs(
        self, customer_id: UUID, event_id: UUID, query: Pagination
    ) -> Page[RecommendationRunRead]:
        async with unit_of_work(self.session):
            await events_repo.get_event(self.session, customer_id, event_id)
            rows, total = await rec_repo.list_recommendation_runs(
                self.session, event_id, query
            )
            return make_page([_run_dto_from_model(row) for row in rows], total, query)

    async def get_run(
        self, customer_id: UUID, event_id: UUID, run_id: UUID
    ) -> RecommendationRunRead:
        async with unit_of_work(self.session):
            await events_repo.get_event(self.session, customer_id, event_id)
            row = await rec_repo.get_recommendation_run(self.session, event_id, run_id)
            return _run_dto_from_model(row)
