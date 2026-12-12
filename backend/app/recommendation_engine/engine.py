from functools import partial
from uuid import UUID

from app.recommendation_engine.config import EngineConfig
from app.recommendation_engine.eligibility import evaluate_venue
from app.recommendation_engine.optimizer import (
    SearchCancelledError,
    SearchControl,
    search_venue_bundles,
)
from app.recommendation_engine.requirements import derive_requirements
from app.recommendation_engine.scoring import (
    DEFAULT_SCORE_WEIGHTS,
    compute_config_fingerprint,
    format_algorithm_version,
)
from app.recommendation_engine.types import (
    BundleEvaluation,
    BundleStrategy,
    RecommendationBundle,
    RecommendationDiagnostics,
    RecommendationInput,
    RecommendationResult,
    VenueEvaluation,
    VenueSpec,
)

DEFAULT_ENGINE_CONFIG = EngineConfig(
    schema_version=1,
    rules_version=1,
    beam_width=100,
    max_expansions=100_000,
    timeout_seconds=3.0,
    max_parallel_jobs=2,
    score_weights=DEFAULT_SCORE_WEIGHTS,
)

STRATEGY_ORDER: tuple[BundleStrategy, ...] = (
    BundleStrategy.CHEAPEST,
    BundleStrategy.BALANCED,
    BundleStrategy.FEWER_SUPPLIERS,
)

BundleUniqueKey = tuple[str, tuple[tuple[str, int], ...]]


def _bundle_unique_key(venue_id: UUID, evaluation: BundleEvaluation) -> BundleUniqueKey:
    offer_items = tuple(
        sorted(
            (str(line.listing_id), line.quantity)
            for line in evaluation.lines
            if line.listing_type == "offer"
        )
    )
    return (str(venue_id), offer_items)


def _strategy_sort_key(
    strategy: BundleStrategy, venue_id: UUID, evaluation: BundleEvaluation
) -> tuple[int, int, int, int, BundleUniqueKey]:
    avail_rank = 0 if evaluation.availability == "available" else 1
    sig = _bundle_unique_key(venue_id, evaluation)
    if strategy == BundleStrategy.CHEAPEST:
        return (
            avail_rank,
            evaluation.total_minor,
            -evaluation.score,
            evaluation.supplier_count,
            sig,
        )
    if strategy == BundleStrategy.BALANCED:
        return (
            avail_rank,
            -evaluation.score,
            evaluation.total_minor,
            evaluation.supplier_count,
            sig,
        )
    if strategy == BundleStrategy.FEWER_SUPPLIERS:
        return (
            avail_rank,
            evaluation.supplier_count,
            evaluation.total_minor,
            -evaluation.score,
            sig,
        )
    raise ValueError(f"unsupported bundle strategy: {strategy}")


def _candidate_strategy_key(
    pair: tuple[UUID, BundleEvaluation], strategy: BundleStrategy
) -> tuple[int, int, int, int, BundleUniqueKey]:
    return _strategy_sort_key(strategy, pair[0], pair[1])


def generate(
    input: RecommendationInput,
    *,
    config: EngineConfig | None = None,
    control: SearchControl | None = None,
) -> RecommendationResult:
    """Generate up to max_bundles deterministic, explained bundles from domain snapshots."""
    if control is not None and control.check_cancelled is not None:
        control.check_cancelled()

    if input.max_bundles < 0:
        raise ValueError("max_bundles must be non-negative")

    active_config = config or DEFAULT_ENGINE_CONFIG
    target_bundles = min(input.max_bundles, 3)

    requirements = derive_requirements(input.event, input.rules)

    if input.selected_venue_id is not None:
        candidate_venues = tuple(
            venue for venue in input.venues if venue.id == input.selected_venue_id
        )
    else:
        candidate_venues = tuple(sorted(input.venues, key=lambda venue: str(venue.id)))

    eligible_venues: list[tuple[VenueSpec, VenueEvaluation]] = []
    venue_failure_reasons: set[str] = set()
    for venue in candidate_venues:
        venue_eval = evaluate_venue(input.event, venue, requirements)
        if venue_eval.eligible:
            eligible_venues.append((venue, venue_eval))
        else:
            venue_failure_reasons.update(venue_eval.reason_codes)

    if not eligible_venues:
        no_venue_reasons: list[str] = ["NO_VENUE"]
        if "BUDGET_EXCEEDED" in venue_failure_reasons:
            no_venue_reasons.append("BUDGET_EXCEEDED")
        if "VENUE_UNAVAILABLE" in venue_failure_reasons:
            no_venue_reasons.append("AVAILABILITY_UNKNOWN")
        return RecommendationResult(
            bundles=(),
            diagnostics=RecommendationDiagnostics(
                eligible_venues=0,
                reason_codes=tuple(no_venue_reasons),
            ),
        )

    expansions_used = 0
    search_limited = False
    any_compatible_offers = False
    any_budget_overflow = False
    all_candidates: list[tuple[UUID, BundleEvaluation]] = []

    for venue, venue_eval in eligible_venues:
        search_out = search_venue_bundles(
            event=input.event,
            venue=venue,
            venue_eval=venue_eval,
            requirements=requirements,
            offers=input.offers,
            beam_width=active_config.beam_width,
            max_expansions=active_config.max_expansions,
            initial_expansions=expansions_used,
            weights=active_config.score_weights,
            control=control,
        )
        expansions_used = search_out.expansions_used
        search_limited = search_limited or search_out.search_limited
        any_compatible_offers = any_compatible_offers or search_out.had_compatible_offers
        any_budget_overflow = any_budget_overflow or search_out.had_budget_overflow

        for candidate in search_out.candidates:
            all_candidates.append((venue.id, candidate))

        if search_limited and expansions_used >= active_config.max_expansions:
            break

    if not all_candidates or target_bundles == 0:
        no_match_reasons: list[str] = ["NO_COMPATIBLE_OFFERS"]
        if any_budget_overflow:
            no_match_reasons.append("BUDGET_EXCEEDED")
        if search_limited:
            no_match_reasons.append("SEARCH_LIMIT")
        return RecommendationResult(
            bundles=(),
            diagnostics=RecommendationDiagnostics(
                eligible_venues=len(eligible_venues),
                reason_codes=tuple(no_match_reasons),
            ),
        )

    picked_keys: set[BundleUniqueKey] = set()
    selected_bundles: list[RecommendationBundle] = []

    for strategy in STRATEGY_ORDER:
        if len(selected_bundles) >= target_bundles:
            break
        ordered = sorted(all_candidates, key=partial(_candidate_strategy_key, strategy=strategy))
        for venue_id, evaluation in ordered:
            unique_key = _bundle_unique_key(venue_id, evaluation)
            if unique_key in picked_keys:
                continue
            picked_keys.add(unique_key)
            selected_bundles.append(
                RecommendationBundle(
                    venue_id=venue_id,
                    strategy=strategy,
                    score=evaluation.score,
                    requirements=evaluation.requirements,
                    lines=evaluation.lines,
                    unfulfilled_optional=evaluation.unfulfilled_optional,
                    total_minor=evaluation.total_minor,
                    budget_reserve_minor=evaluation.budget_reserve_minor,
                    supplier_count=evaluation.supplier_count,
                    availability=evaluation.availability,
                    explanations=evaluation.explanations,
                )
            )
            break

    ok_reasons: list[str] = []
    if any(bundle.availability == "unknown" for bundle in selected_bundles):
        ok_reasons.append("AVAILABILITY_UNKNOWN")
    if search_limited:
        ok_reasons.append("SEARCH_LIMIT")

    return RecommendationResult(
        bundles=tuple(selected_bundles),
        diagnostics=RecommendationDiagnostics(
            eligible_venues=len(eligible_venues),
            reason_codes=tuple(ok_reasons),
        ),
    )


__all__ = [
    "DEFAULT_ENGINE_CONFIG",
    "SearchCancelledError",
    "SearchControl",
    "compute_config_fingerprint",
    "format_algorithm_version",
    "generate",
]
