use super::{
    EvaluationError,
    availability::Availability,
    types::{
        CostLine, ItemQuantity, ListingType, OfferSpec, PriceUnit, RequirementCode, VenueSpec,
    },
};

pub(super) const MINUTES_PER_HOUR: u32 = 60;
const MINUTES_PER_DAY: u32 = 24 * MINUTES_PER_HOUR;

pub fn compute_billing_units(
    price_unit: PriceUnit,
    duration_minutes: u32,
) -> Result<u32, EvaluationError> {
    if duration_minutes == 0 {
        return Err(EvaluationError::InvalidDuration);
    }
    Ok(match price_unit {
        PriceUnit::Hour => duration_minutes.div_ceil(MINUTES_PER_HOUR),
        PriceUnit::Day => duration_minutes.div_ceil(MINUTES_PER_DAY),
        PriceUnit::Item | PriceUnit::Person | PriceUnit::Flat => 1,
    })
}

fn line_total(
    quantity: u64,
    billing_units: u32,
    price_minor: i64,
    delivery_minor: i64,
) -> Result<i64, EvaluationError> {
    if price_minor <= 0 || delivery_minor < 0 {
        return Err(EvaluationError::InvalidPrice);
    }
    let quantity = i64::try_from(quantity).map_err(|_| EvaluationError::MoneyOverflow)?;
    quantity
        .checked_mul(i64::from(billing_units))
        .and_then(|units| units.checked_mul(price_minor))
        .and_then(|subtotal| subtotal.checked_add(delivery_minor))
        .ok_or(EvaluationError::MoneyOverflow)
}

pub fn compute_venue_cost(
    venue: &VenueSpec,
    duration_minutes: u32,
) -> Result<i64, EvaluationError> {
    let billing_units = compute_billing_units(venue.price_unit.into(), duration_minutes)?;
    line_total(1, billing_units, venue.price_minor, 0)
}

pub fn build_venue_line(
    venue: &VenueSpec,
    duration_minutes: u32,
    availability: Availability,
) -> Result<CostLine, EvaluationError> {
    let price_unit = venue.price_unit.into();
    let billing_units = compute_billing_units(price_unit, duration_minutes)?;
    Ok(CostLine {
        listing_type: ListingType::Venue,
        listing_id: venue.id,
        company_id: venue.company_id,
        title: venue.title.clone(),
        quantity: 1,
        price_unit,
        unit_price_minor: venue.price_minor,
        billing_units,
        delivery_minor: 0,
        total_minor: line_total(1, billing_units, venue.price_minor, 0)?,
        coverage: venue.included_items.clone(),
        availability,
    })
}

pub fn compute_offer_coverage(
    offer: &OfferSpec,
    quantity: u64,
    billing_units: u32,
) -> Result<Vec<ItemQuantity>, EvaluationError> {
    if quantity == 0 || billing_units == 0 {
        return Err(EvaluationError::InvalidQuantity);
    }
    offer
        .provides
        .iter()
        .map(|item| {
            let units_per_execution = if item.code == RequirementCode::VideoRecording
                && matches!(offer.price_unit, PriceUnit::Hour | PriceUnit::Day)
            {
                u64::from(billing_units)
            } else {
                1
            };
            let covered = item
                .quantity
                .checked_mul(quantity)
                .and_then(|units| units.checked_mul(units_per_execution))
                .ok_or(EvaluationError::QuantityOverflow)?;
            Ok(ItemQuantity {
                code: item.code,
                quantity: covered,
            })
        })
        .collect()
}

pub fn build_offer_line(
    offer: &OfferSpec,
    quantity: u64,
    duration_minutes: u32,
    availability: Availability,
) -> Result<CostLine, EvaluationError> {
    if quantity == 0 {
        return Err(EvaluationError::InvalidQuantity);
    }
    let billing_units = compute_billing_units(offer.price_unit, duration_minutes)?;
    Ok(CostLine {
        listing_type: ListingType::Offer,
        listing_id: offer.id,
        company_id: offer.company_id,
        title: offer.title.clone(),
        quantity,
        price_unit: offer.price_unit,
        unit_price_minor: offer.price_minor,
        billing_units,
        delivery_minor: offer.delivery_minor,
        total_minor: line_total(
            quantity,
            billing_units,
            offer.price_minor,
            offer.delivery_minor,
        )?,
        coverage: compute_offer_coverage(offer, quantity, billing_units)?,
        availability,
    })
}

pub fn compute_bundle_total(lines: &[CostLine]) -> Result<i64, EvaluationError> {
    lines.iter().try_fold(0i64, |total, line| {
        total
            .checked_add(line.total_minor)
            .ok_or(EvaluationError::MoneyOverflow)
    })
}

pub(super) fn budget_reserve(budget: i64, total: i64) -> Result<i64, EvaluationError> {
    budget
        .checked_sub(total)
        .ok_or(EvaluationError::MoneyOverflow)
}
