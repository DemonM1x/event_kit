use std::collections::{BTreeMap, BTreeSet, btree_map::Entry};

use uuid::Uuid;

use super::{
    EvaluationError,
    availability::Availability,
    compatibility::evaluate_selection,
    config::EngineConfig,
    eligibility::evaluate_offer_eligibility,
    engine::{SearchError, check_cancelled},
    pricing::{compute_billing_units, compute_offer_coverage},
    scoring::score,
    types::{
        BundleEvaluation, EventSpec, OfferSelection, OfferSpec, Priority, Quantities,
        RejectionReason, Requirement, RequirementCode, VenueEvaluation, VenueSpec, add_quantity,
    },
};

type Signature = Vec<(Uuid, u64)>;

pub(super) struct CandidateBundle {
    pub venue_id: Uuid,
    pub signature: Signature,
    pub evaluation: BundleEvaluation,
    pub score: u8,
}

pub(super) struct Search<'a> {
    pub event: &'a EventSpec,
    pub requirements: &'a [Requirement],
    pub offers: BTreeMap<Uuid, &'a OfferSpec>,
    pub config: &'a EngineConfig,
    pub cancelled: &'a dyn Fn() -> bool,
    pub expansions: usize,
    pub limited: bool,
    pub over_budget: bool,
}

struct CandidateOffer<'a> {
    offer: &'a OfferSpec,
    availability: Availability,
    unit_coverage: Quantities,
    unit_cost: i128,
}

struct Deficit<'a> {
    code: RequirementCode,
    quantity: u64,
    required: bool,
    offers: Vec<&'a CandidateOffer<'a>>,
}

#[derive(Clone)]
struct State {
    selections: Signature,
    coverage: Quantities,
    total_minor: i64,
    power: u64,
    suppliers: BTreeSet<Uuid>,
    available: bool,
}

impl State {
    fn remaining(&self, deficit: &Deficit<'_>) -> u64 {
        deficit
            .quantity
            .saturating_sub(self.coverage.get(&deficit.code).copied().unwrap_or(0))
    }

    fn covers_required(&self, deficits: &[Deficit<'_>]) -> bool {
        deficits
            .iter()
            .all(|need| !need.required || self.remaining(need) == 0)
    }

    fn with_offer(
        &self,
        candidate: &CandidateOffer<'_>,
        index: usize,
        quantity: u64,
        total_minor: i64,
    ) -> Result<Self, EvaluationError> {
        let offer = candidate.offer;
        let mut next = self.clone();
        next.selections.insert(index, (offer.id, quantity));
        next.total_minor = total_minor;
        // The caller has already checked the remaining power and budget.
        next.power += quantity * offer.power_watts;
        next.suppliers.insert(offer.company_id);
        next.available &= candidate.availability == Availability::Available;
        for (&code, &per_unit) in &candidate.unit_coverage {
            let covered = per_unit
                .checked_mul(quantity)
                .ok_or(EvaluationError::QuantityOverflow)?;
            add_quantity(&mut next.coverage, code, covered)?;
        }
        Ok(next)
    }
}

type StateRank = (u64, u64, bool, i64, usize, Signature);

#[derive(Default)]
struct Beam {
    states: BTreeMap<StateRank, (State, usize)>,
}

impl Beam {
    fn insert(
        &mut self,
        state: State,
        start: usize,
        deficits: &[Deficit<'_>],
        width: usize,
        limited: &mut bool,
    ) {
        let (mut required, mut optional) = (0, 0);
        for deficit in deficits {
            if deficit.required {
                required += state.remaining(deficit);
            } else {
                optional += state.remaining(deficit);
            }
        }
        let rank = (
            required,
            optional,
            !state.available,
            state.total_minor,
            state.suppliers.len(),
            state.selections.clone(),
        );
        match self.states.entry(rank) {
            Entry::Occupied(mut entry) => entry.get_mut().1 = entry.get().1.min(start),
            Entry::Vacant(entry) => {
                entry.insert((state, start));
            }
        }
        if self.states.len() > width {
            self.states.pop_last();
            *limited = true;
        }
    }
}

impl<'a> Search<'a> {
    pub fn exhausted(&self) -> bool {
        self.expansions >= self.config.max_expansions
    }

    fn compatible_offers(
        &mut self,
        venue: &VenueSpec,
        evaluation: &VenueEvaluation,
    ) -> Result<Vec<CandidateOffer<'a>>, SearchError> {
        let mut candidates = Vec::new();
        let budget = i128::from(self.event.budget_minor - evaluation.venue_cost_minor);
        for &offer in self.offers.values() {
            check_cancelled(self.cancelled)?;
            let eligibility = evaluate_offer_eligibility(self.event, venue, offer)?;
            if !eligibility.eligible || offer.quantity_available == 0 {
                continue;
            }
            let units = compute_billing_units(offer.price_unit, self.event.duration_minutes)?;
            let mut unit_coverage = Quantities::new();
            for item in compute_offer_coverage(offer, 1, units)? {
                add_quantity(&mut unit_coverage, item.code, item.quantity)?;
            }
            if !evaluation.requirements.iter().any(|need| {
                need.quantity_missing > 0
                    && unit_coverage.get(&need.code).is_some_and(|qty| *qty > 0)
            }) {
                continue;
            }
            if offer.price_minor <= 0 || offer.delivery_minor < 0 {
                return Err(EvaluationError::InvalidPrice.into());
            }
            let unit_cost = i128::from(units) * i128::from(offer.price_minor);
            if unit_cost + i128::from(offer.delivery_minor) > budget {
                self.over_budget = true;
                continue;
            }
            if offer.power_watts <= venue.power_watts {
                candidates.push(CandidateOffer {
                    offer,
                    unit_coverage,
                    unit_cost,
                    availability: eligibility.availability,
                });
            }
        }
        Ok(candidates)
    }

    pub fn venue(
        &mut self,
        venue: &VenueSpec,
        evaluation: &VenueEvaluation,
    ) -> Result<Vec<CandidateBundle>, SearchError> {
        check_cancelled(self.cancelled)?;
        if evaluation
            .requirements
            .iter()
            .all(|need| need.quantity_missing == 0)
        {
            return Ok(self.evaluate(venue, &[])?.into_iter().collect());
        }
        let offers = self.compatible_offers(venue, evaluation)?;
        let mut deficits: Vec<_> = evaluation
            .requirements
            .iter()
            .filter(|need| need.quantity_missing > 0)
            .map(|need| {
                let mut covering: Vec<_> = offers
                    .iter()
                    .filter(|cand| {
                        cand.unit_coverage
                            .get(&need.code)
                            .is_some_and(|qty| *qty > 0)
                    })
                    .collect();
                covering.sort_by_key(|cand| {
                    let qty = cand.offer.quantity_available.min(
                        need.quantity_missing
                            .div_ceil(cand.unit_coverage[&need.code]),
                    );
                    (
                        cand.availability != Availability::Available,
                        i128::from(qty) * cand.unit_cost + i128::from(cand.offer.delivery_minor),
                        cand.offer.id,
                    )
                });
                Deficit {
                    code: need.code,
                    quantity: need.quantity_missing,
                    required: need.priority == Priority::Required,
                    offers: covering,
                }
            })
            .collect();
        // This order uses the wire code, independently of the breakdown's display order.
        deficits.sort_by_cached_key(|need| {
            (
                !need.required,
                need.offers.len(),
                serde_json::to_string(&need.code).expect("requirement code is a string"),
            )
        });
        if deficits
            .iter()
            .any(|need| need.required && need.offers.is_empty())
        {
            return Ok(Vec::new());
        }
        let root = State {
            selections: Vec::new(),
            coverage: Quantities::new(),
            total_minor: evaluation.venue_cost_minor,
            power: 0,
            suppliers: BTreeSet::from([venue.company_id]),
            available: evaluation.availability == Availability::Available,
        };
        let mut terminal = BTreeSet::new();
        if root.covers_required(&deficits) {
            terminal.insert(root.selections.clone());
        }
        let mut layer = vec![root];
        for deficit in &deficits {
            check_cancelled(self.cancelled)?;
            layer = self.cover_deficit(venue, layer, deficit, &deficits)?;
            if !deficit.required {
                terminal.extend(layer.iter().map(|state| state.selections.clone()));
            }
            if layer.is_empty() || (self.limited && self.exhausted()) {
                break;
            }
        }
        terminal.extend(
            layer
                .into_iter()
                .filter(|state| state.covers_required(&deficits))
                .map(|state| state.selections),
        );

        let mut bundles = BTreeMap::new();
        for signature in terminal {
            let selections: Vec<_> = signature
                .into_iter()
                .map(|(offer_id, quantity)| OfferSelection {
                    offer_id,
                    // Each unit costs at least one kopeck and the total fits in i64.
                    quantity: i64::try_from(quantity)
                        .expect("affordable offer quantity fits in i64"),
                })
                .collect();
            if let Some(bundle) = self.evaluate(venue, &selections)? {
                bundles.insert(bundle.signature.clone(), bundle);
            }
        }
        Ok(bundles.into_values().collect())
    }

    fn cover_deficit(
        &mut self,
        venue: &VenueSpec,
        layer: Vec<State>,
        deficit: &Deficit<'_>,
        deficits: &[Deficit<'_>],
    ) -> Result<Vec<State>, SearchError> {
        let mut completed = Beam::default();
        let mut frontier = Beam::default();
        let width = self.config.beam_width;
        for state in layer {
            if state.remaining(deficit) == 0 {
                completed.insert(state, 0, deficits, width, &mut self.limited);
                continue;
            }
            if !deficit.required {
                completed.insert(state.clone(), 0, deficits, width, &mut self.limited);
            }
            if !deficit.offers.is_empty() {
                frontier.insert(state, 0, deficits, width, &mut self.limited);
            }
        }
        while !frontier.states.is_empty() {
            let mut next_frontier = Beam::default();
            for (state, start) in frontier.states.into_values() {
                check_cancelled(self.cancelled)?;
                if self.exhausted() {
                    self.limited = true;
                    break;
                }
                self.expansions += 1;
                let remaining = state.remaining(deficit);
                for (idx, candidate) in deficit.offers.iter().enumerate().skip(start) {
                    check_cancelled(self.cancelled)?;
                    let offer = candidate.offer;
                    // The pinned Python engine does not revisit an already selected card for another code.
                    let Err(index) = state
                        .selections
                        .binary_search_by_key(&offer.id, |(id, _)| *id)
                    else {
                        continue;
                    };
                    let per_unit = candidate.unit_coverage[&deficit.code];
                    let max = offer.quantity_available.min(remaining.div_ceil(per_unit));
                    for quantity in 1..=max {
                        check_cancelled(self.cancelled)?;
                        if offer.power_watts > (venue.power_watts - state.power) / quantity {
                            break;
                        }
                        let base_cost =
                            i128::from(state.total_minor) + i128::from(offer.delivery_minor);
                        let money_left = i128::from(self.event.budget_minor) - base_cost;
                        if i128::from(quantity) * candidate.unit_cost > money_left {
                            self.over_budget = true;
                            break;
                        }
                        let cost = base_cost + i128::from(quantity) * candidate.unit_cost;
                        let cost = i64::try_from(cost).expect("cost fits the event budget");
                        let new_state = state.with_offer(candidate, index, quantity, cost)?;
                        if new_state.remaining(deficit) == 0 {
                            completed.insert(new_state, 0, deficits, width, &mut self.limited);
                        } else {
                            if !deficit.required {
                                completed.insert(
                                    new_state.clone(),
                                    0,
                                    deficits,
                                    width,
                                    &mut self.limited,
                                );
                            }
                            if idx + 1 < deficit.offers.len() {
                                next_frontier.insert(
                                    new_state,
                                    idx + 1,
                                    deficits,
                                    width,
                                    &mut self.limited,
                                );
                            }
                        }
                    }
                }
            }
            if self.limited && self.exhausted() {
                break;
            }
            frontier = next_frontier;
        }
        Ok(completed
            .states
            .into_values()
            .map(|(state, _)| state)
            .collect())
    }

    fn evaluate(
        &self,
        venue: &VenueSpec,
        selections: &[OfferSelection],
    ) -> Result<Option<CandidateBundle>, SearchError> {
        check_cancelled(self.cancelled)?;
        let evaluation =
            evaluate_selection(self.event, venue, self.requirements, selections, |id| {
                self.offers.get(&id).copied()
            })?;
        if evaluation.eligible {
            return Ok(Some(CandidateBundle {
                venue_id: venue.id,
                score: score(
                    &evaluation,
                    self.event.budget_minor as u64,
                    &self.config.score_weights,
                ),
                signature: selections
                    .iter()
                    .map(|sel| (sel.offer_id, sel.quantity as u64))
                    .collect(),
                evaluation,
            }));
        }
        if evaluation
            .reason_codes
            .contains(&RejectionReason::UnnecessaryOffer)
            && !evaluation
                .reason_codes
                .contains(&RejectionReason::RequiredDeficitUnfulfilled)
        {
            for index in 0..selections.len() {
                let mut reduced = selections.to_vec();
                reduced.remove(index);
                if let Some(bundle) = self.evaluate(venue, &reduced)? {
                    return Ok(Some(bundle));
                }
            }
        }
        Ok(None)
    }
}
