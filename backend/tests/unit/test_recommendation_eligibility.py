import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from app.core.config import read_json
from app.recommendation_engine.availability import AvailabilityInterval
from app.recommendation_engine.config import RulesConfig
from app.recommendation_engine.eligibility import evaluate_venue
from app.recommendation_engine.requirements import derive_requirements, rules_from_config
from app.recommendation_engine.types import (
    EventFormat,
    EventSpec,
    EventType,
    ItemQuantity,
    ListingStatus,
    RequirementCode,
    VenuePriceUnit,
    VenueSpec,
)

ROOT = Path(__file__).resolve().parents[3]
RULES_V1 = rules_from_config(
    RulesConfig.model_validate(read_json(ROOT / "config" / "requirement_rules.v1.json"))
)
CITY_ID = UUID("10000000-0000-4000-8000-000000000001")
OTHER_CITY_ID = UUID("20000000-0000-4000-8000-000000000002")
START = datetime(2027, 4, 10, 9, 0, tzinfo=UTC)


def build_event() -> EventSpec:
    return EventSpec(
        id=uuid4(),
        city_id=CITY_ID,
        event_type=EventType.CONFERENCE,
        format=EventFormat.TALKS,
        starts_at=START,
        duration_minutes=240,
        guests_count=50,
        budget_minor=10_000_000,
    )


def build_venue(**overrides) -> VenueSpec:
    base = {
        "id": uuid4(),
        "company_id": uuid4(),
        "city_id": CITY_ID,
        "title": "Конференц-зал",
        "capacity": 80,
        "price_minor": 1_000_000,
        "price_unit": VenuePriceUnit.HOUR,
        "formats": (EventFormat.TALKS, EventFormat.WORKSHOP),
        "included_items": (
            ItemQuantity(RequirementCode.CHAIRS, 60),
            ItemQuantity(RequirementCode.WIFI, 1),
        ),
        "power_watts": 10_000,
        "external_catering_allowed": True,
        "setup_buffer_minutes": 60,
        "teardown_buffer_minutes": 30,
        "status": ListingStatus.PUBLISHED,
        "availability_intervals": (),
    }
    base.update(overrides)
    return VenueSpec(**base)


def test_evaluate_venue_allows_missing_non_wifi_required_and_caps_included():
    event = build_event()
    reqs = derive_requirements(event, RULES_V1)
    venue = build_venue()

    result = evaluate_venue(event, venue, reqs)
    assert result.eligible is True
    assert result.reason_codes == ()
    assert result.availability == "unknown"
    assert result.venue_cost_minor == 4_000_000

    by_code = {item.code: item for item in result.requirements}
    assert by_code[RequirementCode.CHAIRS].quantity_included == 50
    assert by_code[RequirementCode.CHAIRS].quantity_missing == 0
    assert by_code[RequirementCode.PROJECTOR].quantity_included == 0
    assert by_code[RequirementCode.PROJECTOR].quantity_missing == 1


def test_evaluate_venue_rejects_missing_required_wifi():
    event = build_event()
    reqs = derive_requirements(event, RULES_V1)
    venue = build_venue(included_items=(ItemQuantity(RequirementCode.CHAIRS, 60),))

    result = evaluate_venue(event, venue, reqs)
    assert result.eligible is False
    assert "WIFI_REQUIRED_MISSING" in result.reason_codes


def test_evaluate_venue_checks_buffers_and_half_open_intervals():
    event = build_event()
    reqs = derive_requirements(event, RULES_V1)
    touching_before = AvailabilityInterval(
        starts_at=START - timedelta(hours=3),
        ends_at=START - timedelta(minutes=60),
        status="unavailable",
    )
    overlapping_teardown = AvailabilityInterval(
        starts_at=START + timedelta(minutes=260),
        ends_at=START + timedelta(minutes=300),
        status="unavailable",
    )

    ok_venue = build_venue(availability_intervals=(touching_before,))
    assert evaluate_venue(event, ok_venue, reqs).eligible is True

    blocked_venue = build_venue(availability_intervals=(overlapping_teardown,))
    blocked = evaluate_venue(event, blocked_venue, reqs)
    assert blocked.eligible is False
    assert "VENUE_UNAVAILABLE" in blocked.reason_codes


def test_evaluate_venue_hard_filters_city_capacity_format_budget():
    event = build_event()
    reqs = derive_requirements(event, RULES_V1)
    venue = build_venue(
        city_id=OTHER_CITY_ID,
        capacity=49,
        formats=(EventFormat.BANQUET,),
        price_minor=3_000_000,
    )
    result = evaluate_venue(event, venue, reqs)
    assert result.eligible is False
    assert set(result.reason_codes) == {
        "CITY_MISMATCH",
        "CAPACITY_EXCEEDED",
        "FORMAT_NOT_SUPPORTED",
        "BUDGET_EXCEEDED",
    }


def test_engine_modules_import_without_web_or_orm_dependencies():
    code = (
        "import sys; "
        "import app.recommendation_engine.compatibility, "
        "app.recommendation_engine.eligibility, "
        "app.recommendation_engine.pricing, "
        "app.recommendation_engine.requirements; "
        "assert 'fastapi' not in sys.modules; "
        "assert 'sqlalchemy' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
