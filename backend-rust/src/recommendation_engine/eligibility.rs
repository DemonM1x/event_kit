use chrono::TimeDelta;

use super::{
    EvaluationError,
    availability::{Availability, AvailabilityInterval, evaluate_availability},
    pricing::compute_venue_cost,
    types::{
        Category, EventSpec, ListingStatus, OfferEligibility, OfferSpec, Priority, Quantities,
        RejectionReason, Requirement, RequirementCode, VenueEvaluation, VenueRequirementBreakdown,
        VenueSpec, add_quantity,
    },
};

fn listing_availability(
    event: &EventSpec,
    setup: u32,
    teardown: u32,
    intervals: &[AvailabilityInterval],
) -> Result<Availability, EvaluationError> {
    if event.duration_minutes == 0 {
        return Err(EvaluationError::InvalidDuration);
    }
    let start = event
        .starts_at
        .checked_sub_signed(TimeDelta::minutes(i64::from(setup)))
        .ok_or(EvaluationError::InvalidWindow)?;
    let end = event
        .starts_at
        .checked_add_signed(TimeDelta::minutes(
            i64::from(event.duration_minutes) + i64::from(teardown),
        ))
        .ok_or(EvaluationError::InvalidWindow)?;
    evaluate_availability(start, end, intervals).map_err(|_| EvaluationError::InvalidWindow)
}

pub fn evaluate_venue(
    event: &EventSpec,
    venue: &VenueSpec,
    requirements: &[Requirement],
) -> Result<VenueEvaluation, EvaluationError> {
    use RejectionReason::*;
    let mut reason_codes = Vec::new();
    if venue.status != ListingStatus::Published {
        reason_codes.push(VenueNotPublished);
    }
    if venue.city_id != event.city_id {
        reason_codes.push(CityMismatch);
    }
    if venue.capacity < event.guests_count {
        reason_codes.push(CapacityExceeded);
    }
    if !venue.formats.contains(&event.format) {
        reason_codes.push(FormatNotSupported);
    }

    let availability = listing_availability(
        event,
        venue.setup_buffer_minutes,
        venue.teardown_buffer_minutes,
        &venue.availability_intervals,
    )?;
    if availability == Availability::Unavailable {
        reason_codes.push(VenueUnavailable);
    }
    let venue_cost_minor = compute_venue_cost(venue, event.duration_minutes)?;
    if venue_cost_minor > event.budget_minor {
        reason_codes.push(BudgetExceeded);
    }

    let mut included = Quantities::new();
    for item in &venue.included_items {
        add_quantity(&mut included, item.code, item.quantity)?;
    }
    let breakdowns = requirements
        .iter()
        .map(|req| {
            let quantity_included = req
                .quantity
                .min(included.get(&req.code).copied().unwrap_or(0));
            let quantity_missing = req.quantity - quantity_included;
            if req.code == RequirementCode::Wifi
                && req.priority == Priority::Required
                && quantity_missing > 0
            {
                reason_codes.push(WifiRequiredMissing);
            }
            VenueRequirementBreakdown {
                code: req.code,
                quantity_required: req.quantity,
                priority: req.priority,
                quantity_included,
                quantity_missing,
                reason_codes: req.reason_codes.clone(),
                explanations: req.explanations.clone(),
            }
        })
        .collect();
    Ok(VenueEvaluation {
        eligible: reason_codes.is_empty(),
        reason_codes,
        requirements: breakdowns,
        availability,
        venue_cost_minor,
    })
}

pub fn evaluate_offer_eligibility(
    event: &EventSpec,
    venue: &VenueSpec,
    offer: &OfferSpec,
) -> Result<OfferEligibility, EvaluationError> {
    use RejectionReason::*;
    let mut reason_codes = Vec::new();
    if offer.status != ListingStatus::Published {
        reason_codes.push(OfferNotPublished);
    }
    if !offer.city_ids.contains(&event.city_id) {
        reason_codes.push(OfferCityMismatch);
    }
    if offer
        .provides
        .iter()
        .any(|item| item.code == RequirementCode::Wifi)
    {
        reason_codes.push(WifiOfferNotAllowed);
    }
    if !venue.external_catering_allowed
        && (offer.category == Category::Catering
            || offer
                .provides
                .iter()
                .any(|item| item.code == RequirementCode::Catering))
    {
        reason_codes.push(ExternalCateringForbidden);
    }
    if offer.setup_minutes > venue.setup_buffer_minutes
        || offer.teardown_minutes > venue.teardown_buffer_minutes
    {
        reason_codes.push(InsufficientVenueBuffers);
    }

    let availability = listing_availability(
        event,
        offer.setup_minutes,
        offer.teardown_minutes,
        &offer.availability_intervals,
    )?;
    if availability == Availability::Unavailable {
        reason_codes.push(OfferUnavailable);
    }
    Ok(OfferEligibility {
        eligible: reason_codes.is_empty(),
        reason_codes,
        availability,
    })
}
