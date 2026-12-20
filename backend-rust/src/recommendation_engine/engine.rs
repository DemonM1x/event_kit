use super::{
    EvaluationError,
    availability::Availability,
    config::EngineConfig,
    eligibility::evaluate_venue,
    optimizer::{CandidateBundle, Search},
    requirements::{Ruleset, derive_requirements},
    types::{
        BundleStrategy, DiagnosticReason, RecommendationBundle, RecommendationDiagnostics,
        RecommendationInput, RecommendationResult, RecommendationStatus, RejectionReason,
    },
};

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum SearchError {
    #[error("recommendation search cancelled")]
    Cancelled,
    #[error("event budget must be positive")]
    InvalidBudget,
    #[error("recommendation configuration and ruleset versions differ")]
    RulesVersionMismatch,
    #[error(transparent)]
    Evaluation(#[from] EvaluationError),
}

pub(super) fn check_cancelled(is_cancelled: &dyn Fn() -> bool) -> Result<(), SearchError> {
    if is_cancelled() {
        return Err(SearchError::Cancelled);
    }
    Ok(())
}

/// Search a single immutable catalog snapshot. The caller owns any deadline or cancellation
/// signal and supplies a predicate checked throughout the search. Cancellation discards the run.
pub fn generate(
    input: RecommendationInput<'_>,
    rules: &Ruleset,
    config: &EngineConfig,
    is_cancelled: &dyn Fn() -> bool,
) -> Result<RecommendationResult, SearchError> {
    check_cancelled(is_cancelled)?;
    if input.event.budget_minor <= 0 {
        return Err(SearchError::InvalidBudget);
    }
    if rules.version() != config.rules_version() {
        return Err(SearchError::RulesVersionMismatch);
    }

    let requirements = derive_requirements(input.event, rules)?;
    let mut venues = Vec::new();
    let mut over_budget = false;
    let mut unavailable = false;
    for venue in input
        .venues
        .iter()
        .filter(|venue| input.selected_venue_id.is_none_or(|id| id == venue.id))
    {
        check_cancelled(is_cancelled)?;
        match evaluate_venue(input.event, venue, &requirements) {
            Ok(evaluation) if evaluation.eligible => venues.push((venue, evaluation)),
            Ok(evaluation) => {
                over_budget |= evaluation
                    .reason_codes
                    .contains(&RejectionReason::BudgetExceeded);
                unavailable |= evaluation
                    .reason_codes
                    .contains(&RejectionReason::VenueUnavailable);
            }
            // An unrepresentable positive venue price necessarily exceeds this event's budget.
            Err(EvaluationError::MoneyOverflow) => over_budget = true,
            Err(error) => return Err(error.into()),
        }
    }
    venues.sort_unstable_by_key(|(venue, _)| venue.id);
    let eligible_venues = venues.len();
    let mut search = Search {
        event: input.event,
        requirements: &requirements,
        offers: input.offers.iter().map(|offer| (offer.id, offer)).collect(),
        config,
        cancelled: is_cancelled,
        expansions: 0,
        limited: false,
        over_budget: false,
    };
    let mut limited = false;
    let mut candidates = Vec::new();
    for (venue, evaluation) in venues {
        search.limited = false;
        candidates.extend(search.venue(venue, &evaluation)?);
        limited |= search.limited;
        if limited && search.exhausted() {
            break;
        }
    }

    let bundles = select_bundles(candidates, input.max_bundles, is_cancelled)?;
    let mut reason_codes = Vec::new();
    if eligible_venues == 0 {
        reason_codes.push(DiagnosticReason::NoVenue);
        if over_budget {
            reason_codes.push(DiagnosticReason::BudgetExceeded);
        }
        if unavailable {
            reason_codes.push(DiagnosticReason::AvailabilityUnknown);
        }
    } else if bundles.is_empty() {
        reason_codes.push(DiagnosticReason::NoCompatibleOffers);
        if search.over_budget {
            reason_codes.push(DiagnosticReason::BudgetExceeded);
        }
    } else if bundles
        .iter()
        .any(|bundle| bundle.availability == Availability::Unknown)
    {
        reason_codes.push(DiagnosticReason::AvailabilityUnknown);
    }
    if limited {
        reason_codes.push(DiagnosticReason::SearchLimit);
    }
    let result = RecommendationResult {
        algorithm_version: config.algorithm_version().to_owned(),
        config_fingerprint: config.fingerprint(Some(rules)),
        status: if bundles.is_empty() {
            RecommendationStatus::NoMatch
        } else {
            RecommendationStatus::Ok
        },
        bundles,
        diagnostics: RecommendationDiagnostics {
            eligible_venues,
            reason_codes,
        },
    };
    check_cancelled(is_cancelled)?;
    Ok(result)
}

const STRATEGIES: [BundleStrategy; 3] = [
    BundleStrategy::Cheapest,
    BundleStrategy::Balanced,
    BundleStrategy::FewerSuppliers,
];

fn select_bundles(
    mut candidates: Vec<CandidateBundle>,
    max_bundles: usize,
    is_cancelled: &dyn Fn() -> bool,
) -> Result<Vec<RecommendationBundle>, SearchError> {
    let mut bundles = Vec::new();
    for strategy in STRATEGIES.into_iter().take(max_bundles) {
        let Some((mut best, first)) = candidates.iter().enumerate().next() else {
            break;
        };
        let mut rank = strategy_rank(first, strategy);
        for (index, candidate) in candidates.iter().enumerate().skip(1) {
            check_cancelled(is_cancelled)?;
            let candidate_rank = strategy_rank(candidate, strategy);
            if candidate_rank < rank {
                best = index;
                rank = candidate_rank;
            }
        }
        let candidate = candidates.swap_remove(best);
        let bundle = candidate.evaluation;
        bundles.push(RecommendationBundle {
            venue_id: candidate.venue_id,
            strategy,
            score: candidate.score,
            requirements: bundle.requirements,
            lines: bundle.lines,
            unfulfilled_optional: bundle.unfulfilled_optional,
            total_minor: bundle.total_minor,
            budget_reserve_minor: bundle.budget_reserve_minor,
            supplier_count: bundle.supplier_count,
            availability: bundle.availability,
            explanations: bundle.explanations,
        });
    }
    Ok(bundles)
}

fn strategy_rank(
    candidate: &CandidateBundle,
    strategy: BundleStrategy,
) -> (bool, [u64; 3], uuid::Uuid, &[(uuid::Uuid, u64)]) {
    let bundle = &candidate.evaluation;
    let cost = bundle.total_minor as u64;
    let suppliers = bundle.supplier_count as u64;
    let score_rank = 100u64 - u64::from(candidate.score);
    let keys = match strategy {
        BundleStrategy::Cheapest => [cost, score_rank, suppliers],
        BundleStrategy::Balanced => [score_rank, cost, suppliers],
        BundleStrategy::FewerSuppliers => [suppliers, cost, score_rank],
    };
    (
        bundle.availability != Availability::Available,
        keys,
        candidate.venue_id,
        &candidate.signature,
    )
}
