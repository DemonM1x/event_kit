import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.recommendation_engine.availability import AvailabilityInterval
from app.recommendation_engine.config import EngineConfig, RulesConfig
from app.recommendation_engine.engine import (
    SearchCancelledError,
    SearchControl,
    compute_config_fingerprint,
    format_algorithm_version,
    generate,
)
from app.recommendation_engine.requirements import rules_from_config
from app.recommendation_engine.scoring import compute_bundle_score, round_half_up_fraction
from app.recommendation_engine.types import (
    BundleStrategy,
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
    VenuePriceUnit,
    VenueSpec,
)

ROOT = Path(__file__).resolve().parents[3]
RULES_CONFIG = RulesConfig.model_validate_json(
    (ROOT / "config" / "requirement_rules.v1.json").read_text(encoding="utf-8")
)
ENGINE_CONFIG = EngineConfig.model_validate_json(
    (ROOT / "config" / "recommendation.json").read_text(encoding="utf-8")
)
RULES_V1 = rules_from_config(RULES_CONFIG)
CITY_ID = UUID("10000000-0000-4000-8000-000000000001")
START = datetime(2027, 3, 15, 7, 0, tzinfo=UTC)


def make_avail() -> tuple[AvailabilityInterval, ...]:
    return (
        AvailabilityInterval(
            starts_at=START - timedelta(hours=3),
            ends_at=START + timedelta(hours=11),
            status="available",
        ),
    )


def make_event(
    *,
    event_type: EventType = EventType.CONFERENCE,
    event_format: EventFormat = EventFormat.TALKS,
    duration_minutes: int = 480,
    guests_count: int = 70,
    budget_minor: int = 25_000_000,
    requirements: tuple[EventRequirementInput, ...] = (),
) -> EventSpec:
    return EventSpec(
        id=uuid4(),
        city_id=CITY_ID,
        event_type=event_type,
        format=event_format,
        starts_at=START,
        duration_minutes=duration_minutes,
        guests_count=guests_count,
        budget_minor=budget_minor,
        requirements=requirements,
    )


def make_venue(
    *,
    company_id: UUID | None = None,
    price_minor: int = 8_000_000,
    price_unit: VenuePriceUnit = VenuePriceUnit.DAY,
    included_items: tuple[ItemQuantity, ...] = (
        ItemQuantity(RequirementCode.CHAIRS, 100),
        ItemQuantity(RequirementCode.WIFI, 1),
        ItemQuantity(RequirementCode.PROJECTOR, 1),
        ItemQuantity(RequirementCode.SCREEN, 1),
        ItemQuantity(RequirementCode.MICROPHONE, 1),
    ),
    power_watts: int = 10_000,
    external_catering_allowed: bool = True,
    intervals: tuple[AvailabilityInterval, ...] | None = None,
) -> VenueSpec:
    return VenueSpec(
        id=uuid4(),
        company_id=company_id or uuid4(),
        city_id=CITY_ID,
        title="Конференц-площадка",
        capacity=120,
        price_minor=price_minor,
        price_unit=price_unit,
        formats=(
            EventFormat.TALKS,
            EventFormat.WORKSHOP,
            EventFormat.BANQUET,
            EventFormat.PARTY,
            EventFormat.NETWORKING,
        ),
        included_items=included_items,
        power_watts=power_watts,
        external_catering_allowed=external_catering_allowed,
        setup_buffer_minutes=60,
        teardown_buffer_minutes=60,
        status=ListingStatus.PUBLISHED,
        availability_intervals=make_avail() if intervals is None else intervals,
    )


def make_offer(
    *,
    company_id: UUID | None = None,
    kind: OfferKind = OfferKind.PRODUCT,
    category: Category = Category.AV,
    price_minor: int = 250_000,
    price_unit: OfferPriceUnit = OfferPriceUnit.ITEM,
    quantity_available: int = 10,
    provides: tuple[ItemQuantity, ...] = (ItemQuantity(RequirementCode.MICROPHONE, 1),),
    power_watts: int = 200,
    delivery_minor: int = 0,
    intervals: tuple[AvailabilityInterval, ...] | None = None,
) -> OfferSpec:
    return OfferSpec(
        id=uuid4(),
        company_id=company_id or uuid4(),
        title="Предложение",
        kind=kind,
        category=category,
        city_ids=(CITY_ID,),
        price_minor=price_minor,
        price_unit=price_unit,
        quantity_available=quantity_available,
        provides=provides,
        power_watts=power_watts,
        delivery_minor=delivery_minor,
        setup_minutes=30,
        teardown_minutes=30,
        status=ListingStatus.PUBLISHED,
        availability_intervals=make_avail() if intervals is None else intervals,
    )


def test_golden_section_9_6_end_to_end_and_variants():
    event = make_event(
        requirements=(
            EventRequirementInput(RequirementCode.VIDEO_RECORDING, Priority.REQUIRED),
            EventRequirementInput(RequirementCode.CATERING, Priority.REQUIRED),
        )
    )
    venue = make_venue()
    mic = make_offer(
        price_minor=250_000,
        price_unit=OfferPriceUnit.ITEM,
        provides=(ItemQuantity(RequirementCode.MICROPHONE, 1),),
    )
    sound = make_offer(
        price_minor=1_200_000,
        price_unit=OfferPriceUnit.FLAT,
        provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
    )
    video = make_offer(
        kind=OfferKind.SERVICE,
        price_minor=250_000,
        price_unit=OfferPriceUnit.HOUR,
        provides=(ItemQuantity(RequirementCode.VIDEO_RECORDING, 1),),
    )
    catering = make_offer(
        kind=OfferKind.SERVICE,
        category=Category.CATERING,
        price_minor=60_000,
        price_unit=OfferPriceUnit.PERSON,
        quantity_available=100,
        provides=(ItemQuantity(RequirementCode.CATERING, 1),),
        power_watts=0,
    )
    offers = (mic, sound, video, catering)

    result = generate(
        RecommendationInput(
            event=event,
            venues=(venue,),
            offers=offers,
            rules=RULES_V1,
            max_bundles=3,
        ),
        config=ENGINE_CONFIG,
    )
    assert result.diagnostics.eligible_venues == 1
    assert result.diagnostics.reason_codes == ()
    assert len(result.bundles) == 1

    bundle = result.bundles[0]
    assert bundle.strategy == BundleStrategy.CHEAPEST
    assert bundle.total_minor == 15_650_000
    assert bundle.budget_reserve_minor == 9_350_000
    assert bundle.score == 61
    assert bundle.supplier_count == 5
    assert bundle.availability == "available"
    assert bundle.unfulfilled_optional == ()

    missing_before_external = {
        item.code: item.quantity_missing for item in bundle.requirements if item.quantity_missing > 0
    }
    assert missing_before_external == {
        RequirementCode.MICROPHONE: 1,
        RequirementCode.SOUND_SYSTEM: 1,
        RequirementCode.VIDEO_RECORDING: 8,
        RequirementCode.CATERING: 70,
    }

    # Under budget threshold -> no_match
    under_budget = generate(
        RecommendationInput(
            event=make_event(
                budget_minor=15_649_999,
                requirements=(
                    EventRequirementInput(RequirementCode.VIDEO_RECORDING, Priority.REQUIRED),
                    EventRequirementInput(RequirementCode.CATERING, Priority.REQUIRED),
                ),
            ),
            venues=(venue,),
            offers=offers,
            rules=RULES_V1,
        ),
        config=ENGINE_CONFIG,
    )
    assert under_budget.bundles == ()
    assert "BUDGET_EXCEEDED" in under_budget.diagnostics.reason_codes

    # Included sound in venue -> sound offer is not purchased
    venue_with_sound = make_venue(
        included_items=(
            ItemQuantity(RequirementCode.CHAIRS, 100),
            ItemQuantity(RequirementCode.WIFI, 1),
            ItemQuantity(RequirementCode.PROJECTOR, 1),
            ItemQuantity(RequirementCode.SCREEN, 1),
            ItemQuantity(RequirementCode.MICROPHONE, 1),
            ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),
        )
    )
    with_sound_res = generate(
        RecommendationInput(
            event=event,
            venues=(venue_with_sound,),
            offers=offers,
            rules=RULES_V1,
        ),
        config=ENGINE_CONFIG,
    )
    assert len(with_sound_res.bundles) == 1
    assert with_sound_res.bundles[0].total_minor == 14_450_000
    purchased_ids = {
        line.listing_id
        for line in with_sound_res.bundles[0].lines
        if line.listing_type == "offer"
    }
    assert sound.id not in purchased_ids

    # External catering forbidden and none included -> no_match
    no_ext_catering_venue = make_venue(external_catering_allowed=False)
    no_catering_res = generate(
        RecommendationInput(
            event=event,
            venues=(no_ext_catering_venue,),
            offers=offers,
            rules=RULES_V1,
        ),
        config=ENGINE_CONFIG,
    )
    assert no_catering_res.bundles == ()
    assert "NO_COMPATIBLE_OFFERS" in no_catering_res.diagnostics.reason_codes


def test_strategies_available_priority_and_supplier_dedup():
    event = make_event(
        event_type=EventType.CORPORATE,
        event_format=EventFormat.PARTY,
        guests_count=20,
        budget_minor=20_000_000,
    )
    shared_company = uuid4()
    # Venue A: cheap, external sound from different company (2 suppliers total)
    venue_a = make_venue(
        price_minor=2_000_000,
        included_items=(ItemQuantity(RequirementCode.CHAIRS, 20),),
    )
    # Venue B: slightly more expensive, same company as sound offer (1 supplier total!)
    venue_b = make_venue(
        company_id=shared_company,
        price_minor=2_500_000,
        included_items=(ItemQuantity(RequirementCode.CHAIRS, 20),),
    )
    # Venue C: cheapest overall, but unknown availability -> must rank after available!
    venue_c = make_venue(
        price_minor=1_000_000,
        included_items=(ItemQuantity(RequirementCode.CHAIRS, 20),),
        intervals=(),
    )

    sound_same_company = make_offer(
        company_id=shared_company,
        price_minor=800_000,
        price_unit=OfferPriceUnit.FLAT,
        provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
    )
    sound_cheap = make_offer(
        price_minor=400_000,
        price_unit=OfferPriceUnit.FLAT,
        provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
    )
    # Optional mic + lighting combo with high optional coverage to win balanced
    combo_optional = make_offer(
        price_minor=900_000,
        price_unit=OfferPriceUnit.FLAT,
        provides=(
            ItemQuantity(RequirementCode.MICROPHONE, 1),
            ItemQuantity(RequirementCode.LIGHTING, 1),
        ),
    )

    res = generate(
        RecommendationInput(
            event=event,
            venues=(venue_c, venue_b, venue_a),
            offers=(sound_same_company, sound_cheap, combo_optional),
            rules=RULES_V1,
            max_bundles=3,
        ),
        config=ENGINE_CONFIG,
    )
    assert len(res.bundles) == 3
    by_strategy = {b.strategy: b for b in res.bundles}

    # All 3 selected bundles must prefer available venues over unknown venue_c
    assert all(b.availability == "available" for b in res.bundles)
    assert all(b.venue_id != venue_c.id for b in res.bundles)

    # Cheapest: venue_a (2_000_000) + sound_cheap (400_000) = 2_400_000
    assert by_strategy[BundleStrategy.CHEAPEST].venue_id == venue_a.id
    assert by_strategy[BundleStrategy.CHEAPEST].total_minor == 2_400_000

    # Balanced: includes optional mic + lighting for higher score
    assert by_strategy[BundleStrategy.BALANCED].unfulfilled_optional == ()

    # Fewer suppliers: venue_b + sound_same_company -> supplier_count == 1
    assert by_strategy[BundleStrategy.FEWER_SUPPLIERS].venue_id == venue_b.id
    assert by_strategy[BundleStrategy.FEWER_SUPPLIERS].supplier_count == 1

    # max_bundles=1 cap respected
    one_res = generate(
        RecommendationInput(
            event=event,
            venues=(venue_a, venue_b),
            offers=(sound_same_company, sound_cheap, combo_optional),
            rules=RULES_V1,
            max_bundles=1,
        ),
        config=ENGINE_CONFIG,
    )
    assert len(one_res.bundles) == 1
    assert one_res.bundles[0].strategy == BundleStrategy.CHEAPEST


def test_round_half_up_score_and_config_fingerprint():
    assert round_half_up_fraction(Fraction(151, 2)) == 76
    assert round_half_up_fraction(Fraction(149, 2)) == 75
    assert round_half_up_fraction(Fraction(754999, 10000)) == 75

    # Empty requirements -> included_coverage = 1, optional_coverage = 1
    score = compute_bundle_score(
        budget_minor=10_000_000,
        total_minor=5_000_000,
        requirements=(),
        venue_breakdowns=(),
        total_coverage=(),
        supplier_count=2,
        availability="available",
    )
    # 100 * (0.25*0.5 + 0.25*1 + 0.20*1 + 0.15*0.5 + 0.15*1) = 100 * 0.80 = 80
    assert score == 80

    assert format_algorithm_version(ENGINE_CONFIG) == "rules-1/engine-1"
    fp1 = compute_config_fingerprint(ENGINE_CONFIG, RULES_CONFIG)
    fp2 = compute_config_fingerprint(ENGINE_CONFIG, RULES_CONFIG)
    assert len(fp1) == 64
    assert fp1 == fp2


def test_beam_pruning_search_limit_determinism_and_cancellation():
    event = make_event(
        event_type=EventType.CORPORATE,
        event_format=EventFormat.PARTY,
        guests_count=10,
        budget_minor=50_000_000,
    )
    venue = make_venue(included_items=(ItemQuantity(RequirementCode.CHAIRS, 10),))
    offers = tuple(
        make_offer(
            price_minor=100_000 + i * 10_000,
            price_unit=OfferPriceUnit.FLAT,
            provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
        )
        for i in range(5)
    )

    tight_config = ENGINE_CONFIG.model_copy(update={"beam_width": 1})
    limited_res = generate(
        RecommendationInput(
            event=event,
            venues=(venue,),
            offers=offers,
            rules=RULES_V1,
        ),
        config=tight_config,
    )
    assert "SEARCH_LIMIT" in limited_res.diagnostics.reason_codes
    assert len(limited_res.bundles) == 1

    # Permuting venues, offers, and rules produces identical output
    permuted_res = generate(
        RecommendationInput(
            event=event,
            venues=(venue,),
            offers=tuple(reversed(offers)),
            rules=tuple(reversed(RULES_V1)),
        ),
        config=tight_config,
    )
    assert permuted_res == limited_res

    # Cooperative cancellation triggers SearchCancelledError
    def cancel_immediately() -> None:
        raise SearchCancelledError("deadline exceeded")

    with pytest.raises(SearchCancelledError):
        generate(
            RecommendationInput(
                event=event,
                venues=(venue,),
                offers=offers,
                rules=RULES_V1,
            ),
            config=ENGINE_CONFIG,
            control=SearchControl(check_cancelled=cancel_immediately, check_interval=1),
        )


def test_p9_engine_modules_import_without_web_or_orm():
    code = (
        "import sys; "
        "import app.recommendation_engine.scoring, "
        "app.recommendation_engine.optimizer, "
        "app.recommendation_engine.engine; "
        "assert 'fastapi' not in sys.modules; "
        "assert 'sqlalchemy' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
