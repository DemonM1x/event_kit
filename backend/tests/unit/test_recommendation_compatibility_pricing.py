from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.recommendation_engine.availability import AvailabilityInterval
from app.recommendation_engine.compatibility import evaluate_bundle
from app.recommendation_engine.config import RulesConfig
from app.recommendation_engine.pricing import build_offer_line, compute_billing_units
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
    OfferSelection,
    OfferSpec,
    Priority,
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
CITY_ID = UUID("10000000-0000-4000-8000-000000000001")
START = datetime(2027, 3, 15, 7, 0, tzinfo=UTC)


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
    setup_buffer_minutes: int = 60,
    teardown_buffer_minutes: int = 60,
    intervals: tuple[AvailabilityInterval, ...] = (),
) -> VenueSpec:
    return VenueSpec(
        id=uuid4(),
        company_id=company_id or uuid4(),
        city_id=CITY_ID,
        title="Площадка",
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
        setup_buffer_minutes=setup_buffer_minutes,
        teardown_buffer_minutes=teardown_buffer_minutes,
        status=ListingStatus.PUBLISHED,
        availability_intervals=intervals,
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
    power_watts: int = 500,
    delivery_minor: int = 0,
    setup_minutes: int = 30,
    teardown_minutes: int = 30,
    intervals: tuple[AvailabilityInterval, ...] = (),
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
        setup_minutes=setup_minutes,
        teardown_minutes=teardown_minutes,
        status=ListingStatus.PUBLISHED,
        availability_intervals=intervals,
    )


@pytest.mark.parametrize(
    ("unit", "minutes", "expected"),
    [
        (VenuePriceUnit.HOUR, 60, 1),
        (VenuePriceUnit.HOUR, 90, 2),
        (VenuePriceUnit.DAY, 480, 1),
        (VenuePriceUnit.DAY, 1440, 1),
        (VenuePriceUnit.DAY, 1470, 2),
        (OfferPriceUnit.ITEM, 480, 1),
        (OfferPriceUnit.FLAT, 480, 1),
        (OfferPriceUnit.PERSON, 480, 1),
        (OfferPriceUnit.HOUR, 90, 2),
    ],
)
def test_billing_units_boundaries(unit, minutes, expected):
    assert compute_billing_units(unit, minutes) == expected


def test_coverage_distinguishes_hourly_video_from_other_time_based_offers():
    video = make_offer(
        kind=OfferKind.SERVICE,
        category=Category.AV,
        price_minor=250_000,
        price_unit=OfferPriceUnit.HOUR,
        provides=(ItemQuantity(RequirementCode.VIDEO_RECORDING, 1),),
    )
    video_line = build_offer_line(video, quantity=1, duration_minutes=480, availability="available")
    assert video_line.billing_units == 8
    assert video_line.total_minor == 2_000_000
    assert video_line.coverage == (ItemQuantity(RequirementCode.VIDEO_RECORDING, 8),)

    hourly_sound = make_offer(
        kind=OfferKind.SERVICE,
        category=Category.AV,
        price_minor=150_000,
        price_unit=OfferPriceUnit.HOUR,
        provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
    )
    sound_line = build_offer_line(
        hourly_sound, quantity=1, duration_minutes=480, availability="available"
    )
    assert sound_line.billing_units == 8
    assert sound_line.total_minor == 1_200_000
    assert sound_line.coverage == (ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),)


def test_delivery_charged_once_per_offer_card_not_per_quantity_or_supplier():
    shared_company = uuid4()
    chairs_offer = make_offer(
        company_id=shared_company,
        category=Category.FURNITURE,
        price_minor=50_000,
        price_unit=OfferPriceUnit.ITEM,
        quantity_available=50,
        provides=(ItemQuantity(RequirementCode.CHAIRS, 10),),
        delivery_minor=300_000,
    )
    tables_offer = make_offer(
        company_id=shared_company,
        category=Category.FURNITURE,
        price_minor=100_000,
        price_unit=OfferPriceUnit.ITEM,
        quantity_available=20,
        provides=(ItemQuantity(RequirementCode.TABLES, 1),),
        delivery_minor=200_000,
    )
    c1 = build_offer_line(chairs_offer, quantity=3, duration_minutes=240, availability="available")
    c2 = build_offer_line(tables_offer, quantity=2, duration_minutes=240, availability="available")
    assert c1.total_minor == 3 * 1 * 50_000 + 300_000
    assert c2.total_minor == 2 * 1 * 100_000 + 200_000


def test_evaluate_bundle_section_9_6_fixture_exact_totals():
    event = make_event(
        requirements=(
            EventRequirementInput(RequirementCode.VIDEO_RECORDING, Priority.REQUIRED),
            EventRequirementInput(RequirementCode.CATERING, Priority.REQUIRED),
        )
    )
    reqs = derive_requirements(event, RULES_V1)
    avail = (
        AvailabilityInterval(
            starts_at=START - timedelta(hours=2),
            ends_at=START + timedelta(hours=10),
            status="available",
        ),
    )
    venue = make_venue(intervals=avail)
    mic = make_offer(
        price_minor=250_000,
        price_unit=OfferPriceUnit.ITEM,
        provides=(ItemQuantity(RequirementCode.MICROPHONE, 1),),
        intervals=avail,
    )
    sound = make_offer(
        price_minor=1_200_000,
        price_unit=OfferPriceUnit.FLAT,
        provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
        intervals=avail,
    )
    video = make_offer(
        kind=OfferKind.SERVICE,
        price_minor=250_000,
        price_unit=OfferPriceUnit.HOUR,
        provides=(ItemQuantity(RequirementCode.VIDEO_RECORDING, 1),),
        intervals=avail,
    )
    catering = make_offer(
        kind=OfferKind.SERVICE,
        category=Category.CATERING,
        price_minor=60_000,
        price_unit=OfferPriceUnit.PERSON,
        quantity_available=100,
        provides=(ItemQuantity(RequirementCode.CATERING, 1),),
        power_watts=0,
        intervals=avail,
    )

    res = evaluate_bundle(
        event,
        venue,
        reqs,
        (
            OfferSelection(mic.id, 1),
            OfferSelection(sound.id, 1),
            OfferSelection(video.id, 1),
            OfferSelection(catering.id, 70),
        ),
        offers=(mic, sound, video, catering),
    )
    assert res.eligible is True
    assert res.total_minor == 15_650_000
    assert res.budget_reserve_minor == 9_350_000
    assert res.availability == "available"
    assert res.supplier_count == 5


def test_bundle_rejects_cumulative_power_stock_buffers_and_external_catering():
    event = make_event(
        event_type=EventType.BIRTHDAY,
        event_format=EventFormat.BANQUET,
        guests_count=30,
        requirements=(),
    )
    reqs = derive_requirements(event, RULES_V1)
    venue = make_venue(
        included_items=(ItemQuantity(RequirementCode.CHAIRS, 30),),
        power_watts=5000,
        external_catering_allowed=False,
        setup_buffer_minutes=30,
    )
    tables = make_offer(
        category=Category.FURNITURE,
        provides=(ItemQuantity(RequirementCode.TABLES, 1),),
        power_watts=3000,
        quantity_available=5,
        setup_minutes=30,
    )
    catering = make_offer(
        kind=OfferKind.SERVICE,
        category=Category.CATERING,
        price_unit=OfferPriceUnit.PERSON,
        provides=(ItemQuantity(RequirementCode.CATERING, 1),),
        power_watts=3000,
        quantity_available=50,
        setup_minutes=45,
    )

    sound = make_offer(
        provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
        power_watts=3000,
        setup_minutes=30,
    )
    power_res = evaluate_bundle(
        event,
        venue,
        reqs,
        (OfferSelection(tables.id, 1), OfferSelection(sound.id, 1)),
        offers=(tables, sound),
    )
    assert power_res.eligible is False
    assert "POWER_LIMIT_EXCEEDED" in power_res.reason_codes

    res = evaluate_bundle(
        event,
        venue,
        reqs,
        (OfferSelection(tables.id, 5), OfferSelection(catering.id, 30)),
        offers=(tables, catering),
    )
    assert res.eligible is False
    assert "EXTERNAL_CATERING_FORBIDDEN" in res.reason_codes
    assert "INSUFFICIENT_VENUE_BUFFERS" in res.reason_codes


def test_bundle_rejects_over_budget_stock_and_missing_required():
    event = make_event(budget_minor=8_100_000)
    reqs = derive_requirements(event, RULES_V1)
    venue = make_venue(price_minor=8_000_000)
    mic = make_offer(
        price_minor=250_000,
        quantity_available=1,
        provides=(ItemQuantity(RequirementCode.MICROPHONE, 1),),
    )
    sound = make_offer(
        price_minor=500_000,
        provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
    )

    over_budget = evaluate_bundle(
        event,
        venue,
        reqs,
        (OfferSelection(mic.id, 1), OfferSelection(sound.id, 1)),
        offers=(mic, sound),
    )
    assert over_budget.eligible is False
    assert "BUDGET_EXCEEDED" in over_budget.reason_codes

    out_of_stock = evaluate_bundle(
        event,
        venue,
        reqs,
        (OfferSelection(mic.id, 2),),
        offers=(mic,),
    )
    assert out_of_stock.eligible is False
    assert "INSUFFICIENT_STOCK" in out_of_stock.reason_codes

    missing_req = evaluate_bundle(
        event,
        venue,
        reqs,
        (OfferSelection(mic.id, 1),),
        offers=(mic,),
    )
    assert missing_req.eligible is False
    assert "REQUIRED_DEFICIT_UNFULFILLED" in missing_req.reason_codes

    with pytest.raises(FrozenInstanceError):
        event.guests_count = 99  # type: ignore[misc]


def test_bundle_allows_indivisible_multi_provide_surplus_but_rejects_unnecessary_offers():
    event = make_event(
        event_type=EventType.CONFERENCE,
        event_format=EventFormat.NETWORKING,
        guests_count=20,
    )
    reqs = derive_requirements(event, RULES_V1)
    venue = make_venue(
        included_items=(
            ItemQuantity(RequirementCode.CHAIRS, 20),
            ItemQuantity(RequirementCode.WIFI, 1),
            ItemQuantity(RequirementCode.SCREEN, 1),
            ItemQuantity(RequirementCode.MICROPHONE, 1),
            ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),
        )
    )
    combo_av = make_offer(
        provides=(
            ItemQuantity(RequirementCode.PROJECTOR, 1),
            ItemQuantity(RequirementCode.SCREEN, 1),
        ),
        price_minor=400_000,
    )
    extra_sound = make_offer(
        provides=(ItemQuantity(RequirementCode.SOUND_SYSTEM, 1),),
        price_minor=300_000,
    )

    valid_combo = evaluate_bundle(
        event, venue, reqs, (OfferSelection(combo_av.id, 1),), offers=(combo_av,)
    )
    assert valid_combo.eligible is True

    over_qty = evaluate_bundle(
        event, venue, reqs, (OfferSelection(combo_av.id, 2),), offers=(combo_av,)
    )
    assert over_qty.eligible is False
    assert "EXCESS_OFFER_QUANTITY" in over_qty.reason_codes

    unnecessary = evaluate_bundle(
        event,
        venue,
        reqs,
        (OfferSelection(combo_av.id, 1), OfferSelection(extra_sound.id, 1)),
        offers=(combo_av, extra_sound),
    )
    assert unnecessary.eligible is False
    assert "UNNECESSARY_OFFER" in unnecessary.reason_codes
