import random
from datetime import UTC, datetime, timedelta
from itertools import combinations
from pathlib import Path
from uuid import UUID, uuid4

from app.recommendation_engine.availability import AvailabilityInterval
from app.recommendation_engine.compatibility import evaluate_bundle
from app.recommendation_engine.config import EngineConfig, RulesConfig
from app.recommendation_engine.engine import STRATEGY_ORDER, _strategy_sort_key, generate
from app.recommendation_engine.requirements import derive_requirements, rules_from_config
from app.recommendation_engine.scoring import compute_bundle_score
from app.recommendation_engine.types import (
    BundleEvaluation,
    Category,
    EventFormat,
    EventSpec,
    EventType,
    ItemQuantity,
    ListingStatus,
    OfferKind,
    OfferPriceUnit,
    OfferSelection,
    OfferSpec,
    Priority,
    RecommendationInput,
    RequirementCode,
    VenuePriceUnit,
    VenueSpec,
)

ROOT = Path(__file__).resolve().parents[3]
RULES_V1 = rules_from_config(
    RulesConfig.model_validate_json(
        (ROOT / "config" / "requirement_rules.v1.json").read_text(encoding="utf-8")
    )
)
ENGINE_CONFIG = EngineConfig.model_validate_json(
    (ROOT / "config" / "recommendation.json").read_text(encoding="utf-8")
)
CITY_ID = UUID("10000000-0000-4000-8000-000000000001")
START = datetime(2027, 5, 20, 8, 0, tzinfo=UTC)


def test_seeded_property_invariants_across_40_scenarios():
    rng = random.Random(20260520)
    avail = (
        AvailabilityInterval(
            starts_at=START - timedelta(hours=3),
            ends_at=START + timedelta(hours=12),
            status="available",
        ),
    )
    event_pairs = [
        (EventType.CONFERENCE, EventFormat.TALKS),
        (EventType.CONFERENCE, EventFormat.WORKSHOP),
        (EventType.BIRTHDAY, EventFormat.BANQUET),
        (EventType.CORPORATE, EventFormat.PARTY),
    ]
    offer_codes = [
        RequirementCode.MICROPHONE,
        RequirementCode.SOUND_SYSTEM,
        RequirementCode.PROJECTOR,
        RequirementCode.SCREEN,
        RequirementCode.TABLES,
        RequirementCode.LIGHTING,
    ]

    for _ in range(40):
        ev_type, ev_fmt = rng.choice(event_pairs)
        guests = rng.randint(10, 60)
        budget = rng.randint(5_000_000, 30_000_000)
        event = EventSpec(
            id=uuid4(),
            city_id=CITY_ID,
            event_type=ev_type,
            format=ev_fmt,
            starts_at=START,
            duration_minutes=rng.choice([120, 240, 360]),
            guests_count=guests,
            budget_minor=budget,
        )
        reqs = derive_requirements(event, RULES_V1)

        venues = tuple(
            VenueSpec(
                id=uuid4(),
                company_id=uuid4(),
                city_id=CITY_ID,
                title=f"Зал {idx}",
                capacity=rng.randint(50, 120),
                price_minor=rng.randint(1_000_000, 4_000_000),
                price_unit=VenuePriceUnit.DAY,
                formats=(ev_fmt,),
                included_items=(
                    ItemQuantity(RequirementCode.CHAIRS, 100),
                    ItemQuantity(RequirementCode.WIFI, 1),
                ),
                power_watts=rng.randint(5_000, 20_000),
                external_catering_allowed=True,
                setup_buffer_minutes=60,
                teardown_buffer_minutes=60,
                status=ListingStatus.PUBLISHED,
                availability_intervals=avail if rng.random() > 0.3 else (),
            )
            for idx in range(2)
        )

        offers_list: list[OfferSpec] = [
            OfferSpec(
                id=uuid4(),
                company_id=uuid4(),
                title="Кейтеринг",
                kind=OfferKind.SERVICE,
                category=Category.CATERING,
                city_ids=(CITY_ID,),
                price_minor=rng.randint(20_000, 50_000),
                price_unit=OfferPriceUnit.PERSON,
                quantity_available=100,
                provides=(ItemQuantity(RequirementCode.CATERING, 1),),
                power_watts=0,
                delivery_minor=0,
                setup_minutes=30,
                teardown_minutes=30,
                status=ListingStatus.PUBLISHED,
                availability_intervals=avail,
            )
        ]
        for idx in range(8):
            code = offer_codes[idx % len(offer_codes)]
            offers_list.append(
                OfferSpec(
                    id=uuid4(),
                    company_id=uuid4(),
                    title=f"Оффер {idx}",
                    kind=OfferKind.PRODUCT,
                    category=(
                        Category.FURNITURE
                        if code == RequirementCode.TABLES
                        else Category.AV
                    ),
                    city_ids=(CITY_ID,),
                    price_minor=rng.randint(100_000, 900_000),
                    price_unit=OfferPriceUnit.FLAT,
                    quantity_available=rng.randint(1, 5),
                    provides=(ItemQuantity(code, 1),),
                    power_watts=rng.randint(100, 1000),
                    delivery_minor=rng.randint(0, 100_000),
                    setup_minutes=30,
                    teardown_minutes=30,
                    status=ListingStatus.PUBLISHED,
                    availability_intervals=avail if rng.random() > 0.25 else (),
                )
            )

        result = generate(
            RecommendationInput(
                event=event,
                venues=venues,
                offers=tuple(offers_list),
                rules=RULES_V1,
            ),
            config=ENGINE_CONFIG,
        )

        seen_signatures: set[tuple[UUID, tuple[tuple[UUID, int], ...]]] = set()
        venues_by_id = {v.id: v for v in venues}
        offers_by_id = {o.id: o for o in offers_list}

        for bundle in result.bundles:
            assert 0 <= bundle.score <= 100
            assert bundle.total_minor == sum(line.total_minor for line in bundle.lines)
            assert bundle.budget_reserve_minor == event.budget_minor - bundle.total_minor
            assert bundle.budget_reserve_minor >= 0

            venue = venues_by_id[bundle.venue_id]
            total_power = 0
            offer_pairs: list[tuple[UUID, int]] = []
            coverage_totals: dict[RequirementCode, int] = {}

            for line in bundle.lines:
                for cov_item in line.coverage:
                    coverage_totals[cov_item.code] = (
                        coverage_totals.get(cov_item.code, 0) + cov_item.quantity
                    )
                if line.listing_type == "offer":
                    offer = offers_by_id[line.listing_id]
                    assert offer.status == ListingStatus.PUBLISHED
                    assert 1 <= line.quantity <= offer.quantity_available
                    total_power += line.quantity * offer.power_watts
                    offer_pairs.append((offer.id, line.quantity))

            assert total_power <= venue.power_watts
            for req in reqs:
                if req.priority == Priority.REQUIRED:
                    assert coverage_totals.get(req.code, 0) >= req.quantity

            sig = (bundle.venue_id, tuple(sorted(offer_pairs, key=lambda p: str(p[0]))))
            assert sig not in seen_signatures
            seen_signatures.add(sig)


def test_small_fixture_matches_exhaustive_brute_force_oracle():
    avail = (
        AvailabilityInterval(
            starts_at=START - timedelta(hours=2),
            ends_at=START + timedelta(hours=8),
            status="available",
        ),
    )
    event = EventSpec(
        id=uuid4(),
        city_id=CITY_ID,
        event_type=EventType.CORPORATE,
        format=EventFormat.PARTY,
        starts_at=START,
        duration_minutes=240,
        guests_count=15,
        budget_minor=15_000_000,
    )
    reqs = derive_requirements(event, RULES_V1)
    venue = VenueSpec(
        id=uuid4(),
        company_id=uuid4(),
        city_id=CITY_ID,
        title="Лофт",
        capacity=40,
        price_minor=3_000_000,
        price_unit=VenuePriceUnit.DAY,
        formats=(EventFormat.PARTY,),
        included_items=(ItemQuantity(RequirementCode.CHAIRS, 20),),
        power_watts=10_000,
        external_catering_allowed=True,
        setup_buffer_minutes=60,
        teardown_buffer_minutes=60,
        status=ListingStatus.PUBLISHED,
        availability_intervals=avail,
    )
    offers = tuple(
        OfferSpec(
            id=uuid4(),
            company_id=uuid4(),
            title=f"Позиция {idx}",
            kind=OfferKind.PRODUCT,
            category=Category.AV,
            city_ids=(CITY_ID,),
            price_minor=price,
            price_unit=OfferPriceUnit.FLAT,
            quantity_available=1,
            provides=(ItemQuantity(code, 1),),
            power_watts=300,
            delivery_minor=delivery,
            setup_minutes=30,
            teardown_minutes=30,
            status=ListingStatus.PUBLISHED,
            availability_intervals=avail,
        )
        for idx, (code, price, delivery) in enumerate(
            [
                (RequirementCode.SOUND_SYSTEM, 500_000, 100_000),
                (RequirementCode.SOUND_SYSTEM, 700_000, 0),
                (RequirementCode.MICROPHONE, 200_000, 50_000),
                (RequirementCode.LIGHTING, 350_000, 0),
            ]
        )
    )

    # Exhaustive brute-force over all 2^4 subsets
    brute_candidates: list[tuple[UUID, BundleEvaluation]] = []
    for r in range(len(offers) + 1):
        for subset in combinations(offers, r):
            selections = tuple(OfferSelection(o.id, 1) for o in subset)
            ev = evaluate_bundle(event, venue, reqs, selections, offers=offers)
            if ev.eligible:
                score = compute_bundle_score(
                    budget_minor=event.budget_minor,
                    total_minor=ev.total_minor,
                    requirements=reqs,
                    venue_breakdowns=ev.requirements,
                    total_coverage=ev.coverage,
                    supplier_count=ev.supplier_count,
                    availability=ev.availability,
                    weights=ENGINE_CONFIG.score_weights,
                )
                from dataclasses import replace

                brute_candidates.append((venue.id, replace(ev, score=score)))

    picked: set[tuple[str, tuple[tuple[str, int], ...]]] = set()
    expected_signatures = []
    for strategy in STRATEGY_ORDER:
        ordered = sorted(
            brute_candidates,
            key=lambda pair, s=strategy: _strategy_sort_key(s, pair[0], pair[1]),
        )
        for vid, ev in ordered:
            key = (
                str(vid),
                tuple(
                    sorted(
                        (str(line.listing_id), line.quantity)
                        for line in ev.lines
                        if line.listing_type == "offer"
                    )
                ),
            )
            if key not in picked:
                picked.add(key)
                expected_signatures.append((strategy, key, ev.total_minor, ev.score))
                break

    result = generate(
        RecommendationInput(
            event=event,
            venues=(venue,),
            offers=offers,
            rules=RULES_V1,
        ),
        config=ENGINE_CONFIG,
    )
    assert "SEARCH_LIMIT" not in result.diagnostics.reason_codes
    actual_signatures = [
        (
            b.strategy,
            (
                str(b.venue_id),
                tuple(
                    sorted(
                        (str(line.listing_id), line.quantity)
                        for line in b.lines
                        if line.listing_type == "offer"
                    )
                ),
            ),
            b.total_minor,
            b.score,
        )
        for b in result.bundles
    ]
    assert actual_signatures == expected_signatures
