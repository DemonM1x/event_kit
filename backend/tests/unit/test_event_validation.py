from datetime import UTC, datetime, timedelta
from itertools import product

import pytest
from pydantic import ValidationError

from app.core.config import EventConfig
from app.core.errors import AppError
from app.schemas.events import EventWrite
from app.scripts.export_contract_fixtures import event_write
from app.services.events import require_future_start

FORMATS = {"talks", "banquet", "party", "workshop", "networking"}
ALLOWED = {
    "conference": {"talks", "workshop", "networking"},
    "birthday": {"banquet", "party"},
    "corporate": FORMATS,
}


@pytest.mark.parametrize(("event_type", "format_"), product(ALLOWED, sorted(FORMATS)))
def test_event_type_and_format(event_type, format_):
    values = event_write | {"event_type": event_type, "format": format_}
    if format_ in ALLOWED[event_type]:
        assert EventWrite.model_validate(values).format == format_
    else:
        with pytest.raises(ValidationError):
            EventWrite.model_validate(values)


@pytest.mark.parametrize(("guests", "budget", "duration"), [(1, 1, 60), (1000, 100000000000, 1440)])
def test_valid_event_ranges_and_empty_requirements(guests, budget, duration):
    body = EventWrite.model_validate(
        event_write
        | {
            "guests_count": guests,
            "budget_minor": budget,
            "duration_minutes": duration,
            "requirements": [],
        }
    )
    assert (body.guests_count, body.budget_minor, body.duration_minutes) == (
        guests,
        budget,
        duration,
    )
    assert body.requirements == []


@pytest.mark.parametrize(
    ("field", "minimum", "maximum"),
    [("guests_count", 1, 1000), ("budget_minor", 1, 100000000000), ("duration_minutes", 60, 1440)],
)
def test_event_numbers_are_strict_and_bounded(field, minimum, maximum):
    for bad in (minimum - 1, maximum + 1, str(minimum), float(minimum), True):
        with pytest.raises(ValidationError):
            EventWrite.model_validate(event_write | {field: bad})


@pytest.mark.parametrize(
    ("delta", "valid"),
    [
        (timedelta(microseconds=-1), False),
        (timedelta(), False),
        (timedelta(microseconds=1), True),
        (timedelta(days=365), True),
        (timedelta(days=365, microseconds=1), False),
    ],
)
def test_event_start_window(delta, valid):
    now = datetime(2027, 3, 14, tzinfo=UTC)
    config = EventConfig(max_start_days=365)
    if valid:
        require_future_start(now + delta, now, config)
    else:
        with pytest.raises(AppError) as caught:
            require_future_start(now + delta, now, config)
        assert caught.value.status == 422
        assert caught.value.details[0].field == "body.starts_at"
