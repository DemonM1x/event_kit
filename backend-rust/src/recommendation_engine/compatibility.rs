use std::collections::{BTreeMap, BTreeSet};

use uuid::Uuid;

use super::{
    EvaluationError,
    availability::Availability,
    eligibility::{evaluate_offer_eligibility, evaluate_venue},
    pricing::{budget_reserve, build_offer_line, build_venue_line, compute_bundle_total},
    types::{
        BundleEvaluation, EventSpec, ItemQuantity, OfferSelection, OfferSpec, Priority, Quantities,
        RejectionReason, Requirement, VenueEvaluation, VenueSpec, add_quantity,
    },
};

struct ResolvedOffer<'a> {
    offer: &'a OfferSpec,
    quantity: u64,
    availability: Availability,
}

fn rejected(
    event: &EventSpec,
    venue: VenueEvaluation,
    reason_codes: Vec<RejectionReason>,
) -> Result<BundleEvaluation, EvaluationError> {
    Ok(BundleEvaluation {
        eligible: false,
        reason_codes,
        coverage: Vec::new(),
        unfulfilled_optional: Vec::new(),
        total_minor: venue.venue_cost_minor,
        supplier_count: 1,
        availability: venue.availability,
        lines: Vec::new(),
        budget_reserve_minor: budget_reserve(event.budget_minor, venue.venue_cost_minor)?,
        requirements: venue.requirements,
        explanations: Vec::new(),
    })
}

fn add_reason(reasons: &mut Vec<RejectionReason>, reason: RejectionReason) {
    if !reasons.contains(&reason) {
        reasons.push(reason);
    }
}

/// Check a complete selection against a single immutable catalog snapshot.
///
/// The caller controls selection order, which determines line and rejection order.
pub fn evaluate_bundle(
    event: &EventSpec,
    venue: &VenueSpec,
    requirements: &[Requirement],
    selections: &[OfferSelection],
    offers: &BTreeMap<Uuid, OfferSpec>,
) -> Result<BundleEvaluation, EvaluationError> {
    evaluate_selection(event, venue, requirements, selections, |id| offers.get(&id))
}

pub(super) fn evaluate_selection<'a>(
    event: &EventSpec,
    venue: &VenueSpec,
    requirements: &[Requirement],
    selections: &[OfferSelection],
    offer_by_id: impl Fn(Uuid) -> Option<&'a OfferSpec>,
) -> Result<BundleEvaluation, EvaluationError> {
    use RejectionReason::*;
    let mut venue_eval = evaluate_venue(event, venue, requirements)?;
    if !venue_eval.eligible {
        let reasons = std::mem::take(&mut venue_eval.reason_codes);
        return rejected(event, venue_eval, reasons);
    }

    let mut seen = BTreeSet::new();
    for selection in selections {
        if !seen.insert(selection.offer_id) {
            return rejected(event, venue_eval, vec![DuplicateOffer]);
        }
        if selection.quantity <= 0 {
            return rejected(event, venue_eval, vec![InvalidQuantity]);
        }
    }

    let mut reasons = Vec::new();
    let mut resolved = Vec::with_capacity(selections.len());
    for selection in selections {
        let Some(offer) = offer_by_id(selection.offer_id) else {
            add_reason(&mut reasons, OfferNotFound);
            continue;
        };
        if offer.id != selection.offer_id {
            add_reason(&mut reasons, OfferMismatch);
            continue;
        }
        let eligibility = evaluate_offer_eligibility(event, venue, offer)?;
        for reason in eligibility.reason_codes {
            add_reason(&mut reasons, reason);
        }
        let quantity =
            u64::try_from(selection.quantity).map_err(|_| EvaluationError::InvalidQuantity)?;
        if quantity > offer.quantity_available {
            add_reason(&mut reasons, InsufficientStock);
        }
        resolved.push(ResolvedOffer {
            offer,
            quantity,
            availability: eligibility.availability,
        });
    }
    if !reasons.is_empty() {
        return rejected(event, venue_eval, reasons);
    }

    let total_power = resolved.iter().try_fold(0u64, |total, selected| {
        selected
            .quantity
            .checked_mul(selected.offer.power_watts)
            .and_then(|power| total.checked_add(power))
            .ok_or(EvaluationError::QuantityOverflow)
    })?;
    if total_power > venue.power_watts {
        reasons.push(PowerLimitExceeded);
    }

    let deficits: Quantities = venue_eval
        .requirements
        .iter()
        .map(|req| (req.code, req.quantity_missing))
        .collect();
    let mut fulfilled: Quantities = venue_eval
        .requirements
        .iter()
        .map(|req| (req.code, req.quantity_included))
        .collect();
    let mut lines = Vec::with_capacity(resolved.len() + 1);
    lines.push(build_venue_line(
        venue,
        event.duration_minutes,
        venue_eval.availability,
    )?);
    let mut external = Quantities::new();
    let mut line_coverages = Vec::with_capacity(resolved.len());
    for selected in resolved {
        let line = build_offer_line(
            selected.offer,
            selected.quantity,
            event.duration_minutes,
            selected.availability,
        )?;
        let coverage: Quantities = line
            .coverage
            .iter()
            .map(|item| (item.code, item.quantity))
            .collect();
        for (&code, &quantity) in &coverage {
            add_quantity(&mut external, code, quantity)?;
            add_quantity(&mut fulfilled, code, quantity)?;
        }
        line_coverages.push(coverage);
        lines.push(line);
    }

    let mut has_surplus = false;
    for (line, coverage) in lines[1..].iter().zip(&line_coverages) {
        // Removing a line cannot increase useful coverage. It is necessary if
        // removal reduces coverage for at least one of the initial deficits.
        let needed = |quantity_divisor| {
            coverage.iter().any(|(code, quantity)| {
                let removed = quantity / quantity_divisor;
                removed > 0 && external[code] - removed < deficits.get(code).copied().unwrap_or(0)
            })
        };
        if !needed(1) {
            add_reason(&mut reasons, UnnecessaryOffer);
            continue;
        }
        if line.quantity > 1 && !needed(line.quantity) {
            add_reason(&mut reasons, ExcessOfferQuantity);
        }
        has_surplus |= coverage
            .keys()
            .any(|code| external[code] > deficits.get(code).copied().unwrap_or(0));
    }

    let mut unfulfilled_optional = Vec::new();
    let mut explanations = Vec::new();
    for req in requirements {
        let missing = req.quantity.saturating_sub(fulfilled[&req.code]);
        if missing > 0 {
            match req.priority {
                Priority::Required => add_reason(&mut reasons, RequiredDeficitUnfulfilled),
                Priority::Optional => unfulfilled_optional.push(ItemQuantity {
                    code: req.code,
                    quantity: missing,
                }),
            }
        }
        for text in &req.explanations {
            if !explanations.contains(text) {
                explanations.push(text.clone());
            }
        }
    }

    let total_minor = compute_bundle_total(&lines)?;
    if total_minor > event.budget_minor {
        reasons.push(BudgetExceeded);
    }
    let supplier_count = lines
        .iter()
        .map(|line| line.company_id)
        .collect::<BTreeSet<_>>()
        .len();
    let availability = if lines
        .iter()
        .all(|line| line.availability == Availability::Available)
    {
        Availability::Available
    } else {
        Availability::Unknown
    };
    if has_surplus {
        explanations.push(
            "Избыточное покрытие по отдельным позициям связано с неделимой комплектацией или кратностью единиц предложения".to_owned(),
        );
    }
    if availability == Availability::Unknown {
        explanations.push("Наличие отдельных позиций требует подтверждения поставщиком".to_owned());
    }

    Ok(BundleEvaluation {
        eligible: reasons.is_empty(),
        reason_codes: reasons,
        coverage: fulfilled
            .into_iter()
            .map(|(code, quantity)| ItemQuantity { code, quantity })
            .collect(),
        unfulfilled_optional,
        total_minor,
        supplier_count,
        availability,
        lines,
        budget_reserve_minor: budget_reserve(event.budget_minor, total_minor)?,
        requirements: venue_eval.requirements,
        explanations,
    })
}
