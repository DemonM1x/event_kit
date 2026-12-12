from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.recommendation_engine.availability import AvailabilityInterval, evaluate_availability
from app.schemas.catalog import AvailabilityWrite

START = datetime(2027, 1, 1, tzinfo=UTC)
WRITE = {
    "starts_at": "2027-01-01T10:00:00+03:00",
    "ends_at": "2027-01-01T09:00:00Z",
    "status": "available",
}


@pytest.mark.parametrize(
    ("intervals", "expected"),
    [
        ([], "unknown"),
        ([(-1, 5, "available")], "available"),
        ([(2, 4, "available"), (0, 2, "available")], "available"),
        ([(0, 1, "available"), (2, 4, "available")], "unknown"),
        ([(0, 4, "available"), (2, 3, "unavailable")], "unavailable"),
        ([(3, 5, "unavailable")], "unavailable"),
        ([(-3, 0, "unavailable"), (4, 5, "unavailable")], "unknown"),
        ([(0, 4, "available"), (4, 5, "unavailable")], "available"),
    ],
)
def test_half_open_availability(intervals, expected):
    rows = (
        AvailabilityInterval(START + timedelta(hours=start), START + timedelta(hours=end), status)
        for start, end, status in intervals
    )
    assert evaluate_availability(START, START + timedelta(hours=4), rows) == expected


@pytest.mark.parametrize(
    "values",
    [
        {"starts_at": "2027-01-01T10:00:00"},
        {"ends_at": "2027-01-01T09:00:00"},
        {"ends_at": "2027-04-31T09:00:00Z"},
        {"starts_at": "0001-01-01T00:00:00+03:00"},
        {"ends_at": "9999-12-31T23:59:59-03:00"},
        {"starts_at": 1800000000},
        {"ends_at": "2027-01-01T07:00:00Z"},
        {"ends_at": "2027-01-01T06:59:59Z"},
        {"ends_at": "2028-01-02T07:00:01Z"},
        {"status": "unknown"},
        {"version": 1},
    ],
)
def test_invalid_interval(values):
    with pytest.raises(ValidationError):
        AvailabilityWrite.model_validate(WRITE | values)


def test_max_interval_duration_and_utc():
    row = AvailabilityWrite.model_validate(WRITE | {"ends_at": "2028-01-02T04:00:00-03:00"})
    assert row.starts_at.isoformat() == "2027-01-01T07:00:00+00:00"
    assert row.ends_at - row.starts_at == timedelta(days=366)
