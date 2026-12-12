from dataclasses import dataclass
from datetime import timedelta

from app.recommendation_engine.availability import Availability, evaluate_availability
from app.recommendation_engine.pricing import compute_venue_cost
from app.recommendation_engine.types import (
    Category,
    EventSpec,
    ListingStatus,
    OfferSpec,
    Priority,
    Requirement,
    RequirementCode,
    VenueEvaluation,
    VenueRequirementBreakdown,
    VenueSpec,
)


@dataclass(frozen=True)
class OfferEligibility:
    eligible: bool
    reason_codes: tuple[str, ...]
    availability: Availability


def evaluate_venue(
    event: EventSpec, venue: VenueSpec, requirements: tuple[Requirement, ...]
) -> VenueEvaluation:
    """Evaluate venue hard constraints, availability window, included items, and base cost."""
    reason_codes: list[str] = []

    if venue.status != ListingStatus.PUBLISHED:
        reason_codes.append("VENUE_NOT_PUBLISHED")
    if venue.city_id != event.city_id:
        reason_codes.append("CITY_MISMATCH")
    if venue.capacity < event.guests_count:
        reason_codes.append("CAPACITY_EXCEEDED")
    if event.format not in venue.formats:
        reason_codes.append("FORMAT_NOT_SUPPORTED")

    window_start = event.starts_at - timedelta(minutes=venue.setup_buffer_minutes)
    window_end = event.ends_at + timedelta(minutes=venue.teardown_buffer_minutes)
    availability = evaluate_availability(window_start, window_end, venue.availability_intervals)
    if availability == "unavailable":
        reason_codes.append("VENUE_UNAVAILABLE")

    venue_cost_minor = compute_venue_cost(venue, event.duration_minutes)
    if venue_cost_minor > event.budget_minor:
        reason_codes.append("BUDGET_EXCEEDED")

    included_by_code: dict[RequirementCode, int] = {}
    for item in venue.included_items:
        included_by_code[item.code] = included_by_code.get(item.code, 0) + item.quantity

    breakdowns: list[VenueRequirementBreakdown] = []
    for req in requirements:
        included = min(req.quantity, included_by_code.get(req.code, 0))
        missing = max(req.quantity - included, 0)
        breakdowns.append(
            VenueRequirementBreakdown(
                code=req.code,
                quantity_required=req.quantity,
                priority=req.priority,
                quantity_included=included,
                quantity_missing=missing,
                reason_codes=req.reason_codes,
                explanations=req.explanations,
            )
        )
        if (
            req.code == RequirementCode.WIFI
            and req.priority == Priority.REQUIRED
            and missing > 0
        ):
            reason_codes.append("WIFI_REQUIRED_MISSING")

    return VenueEvaluation(
        eligible=len(reason_codes) == 0,
        reason_codes=tuple(reason_codes),
        requirements=tuple(breakdowns),
        availability=availability,
        venue_cost_minor=venue_cost_minor,
    )


def evaluate_offer_eligibility(
    event: EventSpec, venue: VenueSpec, offer: OfferSpec
) -> OfferEligibility:
    """Evaluate single external offer compatibility with the event and venue."""
    reason_codes: list[str] = []

    if offer.status != ListingStatus.PUBLISHED:
        reason_codes.append("OFFER_NOT_PUBLISHED")
    if event.city_id not in offer.city_ids:
        reason_codes.append("OFFER_CITY_MISMATCH")
    if any(item.code == RequirementCode.WIFI for item in offer.provides):
        reason_codes.append("WIFI_OFFER_NOT_ALLOWED")
    if not venue.external_catering_allowed and (
        offer.category == Category.CATERING
        or any(item.code == RequirementCode.CATERING for item in offer.provides)
    ):
        reason_codes.append("EXTERNAL_CATERING_FORBIDDEN")
    if (
        offer.setup_minutes > venue.setup_buffer_minutes
        or offer.teardown_minutes > venue.teardown_buffer_minutes
    ):
        reason_codes.append("INSUFFICIENT_VENUE_BUFFERS")

    window_start = event.starts_at - timedelta(minutes=offer.setup_minutes)
    window_end = event.ends_at + timedelta(minutes=offer.teardown_minutes)
    availability = evaluate_availability(window_start, window_end, offer.availability_intervals)
    if availability == "unavailable":
        reason_codes.append("OFFER_UNAVAILABLE")

    return OfferEligibility(
        eligible=len(reason_codes) == 0,
        reason_codes=tuple(reason_codes),
        availability=availability,
    )
