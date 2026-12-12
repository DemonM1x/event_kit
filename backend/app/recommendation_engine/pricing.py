from app.recommendation_engine.availability import Availability
from app.recommendation_engine.types import (
    CostLine,
    ItemQuantity,
    OfferPriceUnit,
    OfferSpec,
    PriceUnit,
    RequirementCode,
    VenuePriceUnit,
    VenueSpec,
)


def ceil_div(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    return (numerator + denominator - 1) // denominator


def compute_billing_units(price_unit: PriceUnit, duration_minutes: int) -> int:
    """Compute billing units for a listing price unit and event duration in minutes."""
    if duration_minutes <= 0:
        raise ValueError("duration_minutes must be positive")
    if price_unit in (VenuePriceUnit.HOUR, OfferPriceUnit.HOUR):
        return ceil_div(duration_minutes, 60)
    if price_unit in (VenuePriceUnit.DAY, OfferPriceUnit.DAY):
        return ceil_div(duration_minutes, 1440)
    if price_unit in (OfferPriceUnit.ITEM, OfferPriceUnit.PERSON, OfferPriceUnit.FLAT):
        return 1
    raise ValueError(f"unsupported price unit: {price_unit}")


def compute_venue_cost(venue: VenueSpec, duration_minutes: int) -> int:
    """Compute venue rental cost in minor currency units."""
    billing_units = compute_billing_units(venue.price_unit, duration_minutes)
    return billing_units * venue.price_minor


def build_venue_line(
    venue: VenueSpec, duration_minutes: int, availability: Availability
) -> CostLine:
    """Build a CostLine for a venue."""
    billing_units = compute_billing_units(venue.price_unit, duration_minutes)
    total_minor = billing_units * venue.price_minor
    return CostLine(
        listing_type="venue",
        listing_id=venue.id,
        company_id=venue.company_id,
        title=venue.title,
        quantity=1,
        price_unit=venue.price_unit,
        unit_price_minor=venue.price_minor,
        billing_units=billing_units,
        delivery_minor=0,
        total_minor=total_minor,
        coverage=venue.included_items,
        availability=availability,
    )


def compute_offer_coverage(
    offer: OfferSpec, quantity: int, billing_units: int
) -> tuple[ItemQuantity, ...]:
    """Compute requirement coverage provided by an offer selection."""
    if quantity < 1:
        raise ValueError("offer quantity must be at least 1")
    if billing_units < 1:
        raise ValueError("billing_units must be at least 1")

    coverage: list[ItemQuantity] = []
    is_time_based = offer.price_unit in (OfferPriceUnit.HOUR, OfferPriceUnit.DAY)
    for item in offer.provides:
        if item.code == RequirementCode.VIDEO_RECORDING and is_time_based:
            covered_qty = item.quantity * quantity * billing_units
        else:
            covered_qty = item.quantity * quantity
        coverage.append(ItemQuantity(code=item.code, quantity=covered_qty))
    return tuple(coverage)


def build_offer_line(
    offer: OfferSpec,
    quantity: int,
    duration_minutes: int,
    availability: Availability,
) -> CostLine:
    """Build a CostLine for an external offer selection."""
    if quantity < 1:
        raise ValueError("offer quantity must be at least 1")
    billing_units = compute_billing_units(offer.price_unit, duration_minutes)
    total_minor = quantity * billing_units * offer.price_minor + offer.delivery_minor
    coverage = compute_offer_coverage(offer, quantity, billing_units)
    return CostLine(
        listing_type="offer",
        listing_id=offer.id,
        company_id=offer.company_id,
        title=offer.title,
        quantity=quantity,
        price_unit=offer.price_unit,
        unit_price_minor=offer.price_minor,
        billing_units=billing_units,
        delivery_minor=offer.delivery_minor,
        total_minor=total_minor,
        coverage=coverage,
        availability=availability,
    )


def compute_bundle_total(lines: tuple[CostLine, ...]) -> int:
    """Compute exact integer total cost in minor currency units across all lines."""
    return sum(line.total_minor for line in lines)
