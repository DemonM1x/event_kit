from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.core.config import read_json
from app.recommendation_engine.config import RulesConfig
from app.recommendation_engine.requirements import (
    USER_ONLY_REASON_CODE,
    derive_requirements,
    rules_from_config,
)
from app.recommendation_engine.types import (
    EventFormat,
    EventRequirementInput,
    EventSpec,
    EventType,
    Priority,
    RequirementCode,
)

ROOT = Path(__file__).resolve().parents[3]
RULES_V1 = rules_from_config(
    RulesConfig.model_validate(read_json(ROOT / "config" / "requirement_rules.v1.json"))
)
CITY_ID = UUID("10000000-0000-4000-8000-000000000001")
START = datetime(2027, 3, 15, 7, 0, tzinfo=UTC)


def make_event(
    *,
    event_type: EventType = EventType.CONFERENCE,
    event_format: EventFormat = EventFormat.TALKS,
    duration_minutes: int = 480,
    guests_count: int = 70,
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
        budget_minor=25_000_000,
        requirements=requirements,
    )


@pytest.mark.parametrize(
    ("event_type", "event_format", "expected_codes"),
    [
        (
            EventType.CONFERENCE,
            EventFormat.TALKS,
            {
                RequirementCode.CHAIRS: (70, Priority.REQUIRED),
                RequirementCode.WIFI: (1, Priority.REQUIRED),
                RequirementCode.PROJECTOR: (1, Priority.REQUIRED),
                RequirementCode.SCREEN: (1, Priority.REQUIRED),
                RequirementCode.MICROPHONE: (2, Priority.REQUIRED),
                RequirementCode.SOUND_SYSTEM: (1, Priority.REQUIRED),
                RequirementCode.CATERING: (70, Priority.OPTIONAL),
            },
        ),
        (
            EventType.CONFERENCE,
            EventFormat.WORKSHOP,
            {
                RequirementCode.CHAIRS: (70, Priority.REQUIRED),
                RequirementCode.TABLES: (12, Priority.REQUIRED),
                RequirementCode.WIFI: (1, Priority.REQUIRED),
                RequirementCode.PROJECTOR: (1, Priority.REQUIRED),
                RequirementCode.SCREEN: (1, Priority.REQUIRED),
                RequirementCode.MICROPHONE: (1, Priority.REQUIRED),
                RequirementCode.SOUND_SYSTEM: (1, Priority.REQUIRED),
            },
        ),
        (
            EventType.BIRTHDAY,
            EventFormat.BANQUET,
            {
                RequirementCode.CHAIRS: (70, Priority.REQUIRED),
                RequirementCode.TABLES: (12, Priority.REQUIRED),
                RequirementCode.SOUND_SYSTEM: (1, Priority.OPTIONAL),
                RequirementCode.CATERING: (70, Priority.REQUIRED),
            },
        ),
        (
            EventType.CORPORATE,
            EventFormat.PARTY,
            {
                RequirementCode.CHAIRS: (70, Priority.REQUIRED),
                RequirementCode.SOUND_SYSTEM: (1, Priority.REQUIRED),
                RequirementCode.MICROPHONE: (1, Priority.OPTIONAL),
                RequirementCode.LIGHTING: (1, Priority.OPTIONAL),
            },
        ),
    ],
)
def test_derive_requirements_all_base_rules(event_type, event_format, expected_codes):
    event = make_event(event_type=event_type, event_format=event_format)
    reqs = derive_requirements(event, RULES_V1)
    actual = {req.code: (req.quantity, req.priority) for req in reqs}
    assert actual == expected_codes


def test_user_flags_cannot_downgrade_required_and_add_user_only_defaults():
    event = make_event(
        duration_minutes=90,
        guests_count=13,
        requirements=(
            EventRequirementInput(RequirementCode.CHAIRS, Priority.OPTIONAL),
            EventRequirementInput(RequirementCode.CATERING, Priority.REQUIRED),
            EventRequirementInput(RequirementCode.VIDEO_RECORDING, Priority.REQUIRED),
        ),
    )
    reqs = derive_requirements(event, tuple(reversed(RULES_V1)))
    by_code = {req.code: req for req in reqs}

    assert by_code[RequirementCode.CHAIRS].priority == Priority.REQUIRED
    assert by_code[RequirementCode.CHAIRS].quantity == 13
    assert by_code[RequirementCode.CATERING].priority == Priority.REQUIRED
    assert by_code[RequirementCode.CATERING].quantity == 13
    assert by_code[RequirementCode.VIDEO_RECORDING].quantity == 2
    assert by_code[RequirementCode.VIDEO_RECORDING].reason_codes == (USER_ONLY_REASON_CODE,)
    assert by_code[RequirementCode.MICROPHONE].reason_codes == ("CONFERENCE_SPEECH", "TALKS_QA")
