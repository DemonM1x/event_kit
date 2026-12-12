from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

IntervalStatus = Literal["available", "unavailable"]
Availability = Literal["available", "unavailable", "unknown"]


@dataclass(frozen=True)
class AvailabilityInterval:
    starts_at: datetime
    ends_at: datetime
    status: IntervalStatus


def evaluate_availability(
    starts_at: datetime, ends_at: datetime, intervals: Iterable[AvailabilityInterval]
) -> Availability:
    """Evaluate a nonempty half-open window using aware UTC timestamps."""
    if ends_at <= starts_at:
        raise ValueError("availability window must be nonempty")

    overlapping = []
    for interval in intervals:
        if interval.ends_at <= starts_at or interval.starts_at >= ends_at:
            continue
        if interval.status == "unavailable":
            return "unavailable"
        overlapping.append(interval)

    covered_until = starts_at
    for interval in sorted(overlapping, key=lambda row: row.starts_at):
        if interval.starts_at > covered_until:
            break
        covered_until = max(covered_until, interval.ends_at)
        if covered_until >= ends_at:
            return "available"
    return "unknown"
