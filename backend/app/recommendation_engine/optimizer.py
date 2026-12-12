from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from uuid import UUID

from app.recommendation_engine.availability import Availability
from app.recommendation_engine.compatibility import evaluate_bundle
from app.recommendation_engine.config import ScoreWeights
from app.recommendation_engine.eligibility import evaluate_offer_eligibility
from app.recommendation_engine.pricing import (
    ceil_div,
    compute_billing_units,
    compute_offer_coverage,
)
from app.recommendation_engine.scoring import DEFAULT_SCORE_WEIGHTS, compute_bundle_score
from app.recommendation_engine.types import (
    BundleEvaluation,
    EventSpec,
    OfferSelection,
    OfferSpec,
    Priority,
    Requirement,
    RequirementCode,
    VenueEvaluation,
    VenueSpec,
)

SelectionSignature = tuple[tuple[str, int], ...]


class SearchCancelledError(RuntimeError):
    """Raised when cooperative cancellation or an external deadline is triggered."""


@dataclass(frozen=True)
class SearchControl:
    check_cancelled: Callable[[], None] | None = None
    check_interval: int = 64


@dataclass(frozen=True)
class VenueSearchOutput:
    candidates: tuple[BundleEvaluation, ...]
    expansions_used: int
    search_limited: bool
    had_compatible_offers: bool
    had_budget_overflow: bool


@dataclass(frozen=True)
class _CandidateOffer:
    offer: OfferSpec
    availability: Availability
    avail_rank: int
    billing_units: int
    unit_coverage: dict[RequirementCode, int]


@dataclass(frozen=True)
class _SearchState:
    selections: tuple[tuple[UUID, int], ...]
    ext_coverage: tuple[tuple[RequirementCode, int], ...]
    total_cost: int
    total_power: int
    company_ids: frozenset[UUID]
    all_available: bool


def _state_signature(state: _SearchState) -> SelectionSignature:
    return tuple((str(oid), qty) for oid, qty in state.selections)


def _merge_selections(
    existing: tuple[tuple[UUID, int], ...], offer_id: UUID, quantity: int
) -> tuple[tuple[UUID, int], ...]:
    merged = list(existing)
    merged.append((offer_id, quantity))
    merged.sort(key=lambda pair: str(pair[0]))
    return tuple(merged)


def _merge_coverage(
    existing: tuple[tuple[RequirementCode, int], ...],
    unit_cov: Mapping[RequirementCode, int],
    quantity: int,
) -> tuple[tuple[RequirementCode, int], ...]:
    cov_dict = dict(existing)
    for code, per_unit in unit_cov.items():
        cov_dict[code] = cov_dict.get(code, 0) + per_unit * quantity
    return tuple(sorted(cov_dict.items(), key=lambda pair: pair[0].value))


def _evaluate_and_score_state(
    *,
    event: EventSpec,
    venue: VenueSpec,
    requirements: tuple[Requirement, ...],
    selections: tuple[tuple[UUID, int], ...],
    offers_by_id: Mapping[UUID, OfferSpec],
    weights: ScoreWeights,
) -> BundleEvaluation | None:
    offer_selections = tuple(OfferSelection(offer_id=oid, quantity=qty) for oid, qty in selections)
    eval_res = evaluate_bundle(event, venue, requirements, offer_selections, offers=offers_by_id)
    if not eval_res.eligible and "UNNECESSARY_OFFER" in eval_res.reason_codes and selections:
        for drop_idx in range(len(selections)):
            reduced = selections[:drop_idx] + selections[drop_idx + 1 :]
            pruned = _evaluate_and_score_state(
                event=event,
                venue=venue,
                requirements=requirements,
                selections=reduced,
                offers_by_id=offers_by_id,
                weights=weights,
            )
            if pruned is not None:
                return pruned
        return None
    if not eval_res.eligible:
        return None

    score = compute_bundle_score(
        budget_minor=event.budget_minor,
        total_minor=eval_res.total_minor,
        requirements=requirements,
        venue_breakdowns=eval_res.requirements,
        total_coverage=eval_res.coverage,
        supplier_count=eval_res.supplier_count,
        availability=eval_res.availability,
        weights=weights,
    )
    return replace(eval_res, score=score)


def _candidate_sort_key(
    cand: _CandidateOffer, code: RequirementCode, deficit: int
) -> tuple[int, int, str]:
    units_needed = min(cand.offer.quantity_available, ceil_div(deficit, cand.unit_coverage[code]))
    effective_cost = (
        units_needed * cand.billing_units * cand.offer.price_minor + cand.offer.delivery_minor
    )
    return (cand.avail_rank, effective_cost, str(cand.offer.id))


def search_venue_bundles(
    *,
    event: EventSpec,
    venue: VenueSpec,
    venue_eval: VenueEvaluation,
    requirements: tuple[Requirement, ...],
    offers: tuple[OfferSpec, ...],
    beam_width: int = 100,
    max_expansions: int = 100_000,
    initial_expansions: int = 0,
    weights: ScoreWeights = DEFAULT_SCORE_WEIGHTS,
    control: SearchControl | None = None,
) -> VenueSearchOutput:
    """Run bounded deterministic beam search for a single eligible venue."""
    if not venue_eval.eligible:
        return VenueSearchOutput(
            candidates=(),
            expansions_used=initial_expansions,
            search_limited=False,
            had_compatible_offers=False,
            had_budget_overflow=False,
        )

    expansions = initial_expansions
    search_limited = False
    had_budget_overflow = False

    if control is not None and control.check_cancelled is not None:
        control.check_cancelled()

    offers_by_id: dict[UUID, OfferSpec] = {offer.id: offer for offer in offers}
    initial_deficits: dict[RequirementCode, int] = {
        item.code: item.quantity_missing
        for item in venue_eval.requirements
        if item.quantity_missing > 0
    }

    if not initial_deficits:
        venue_only = _evaluate_and_score_state(
            event=event,
            venue=venue,
            requirements=requirements,
            selections=(),
            offers_by_id=offers_by_id,
            weights=weights,
        )
        return VenueSearchOutput(
            candidates=(venue_only,) if venue_only is not None else (),
            expansions_used=expansions,
            search_limited=False,
            had_compatible_offers=True,
            had_budget_overflow=False,
        )

    eligible_offers: list[_CandidateOffer] = []
    remaining_budget = event.budget_minor - venue_eval.venue_cost_minor
    for offer in sorted(offers, key=lambda item: str(item.id)):
        offer_eval = evaluate_offer_eligibility(event, venue, offer)
        if not offer_eval.eligible or offer.quantity_available < 1:
            continue
        billing_units = compute_billing_units(offer.price_unit, event.duration_minutes)
        unit_cov_items = compute_offer_coverage(offer, 1, billing_units)
        unit_cov = {item.code: item.quantity for item in unit_cov_items}
        if not any(initial_deficits.get(code, 0) > 0 for code in unit_cov):
            continue
        min_cost = billing_units * offer.price_minor + offer.delivery_minor
        if min_cost > remaining_budget:
            had_budget_overflow = True
            continue
        if offer.power_watts > venue.power_watts:
            continue
        eligible_offers.append(
            _CandidateOffer(
                offer=offer,
                availability=offer_eval.availability,
                avail_rank=0 if offer_eval.availability == "available" else 1,
                billing_units=billing_units,
                unit_coverage=unit_cov,
            )
        )

    had_compatible_offers = len(eligible_offers) > 0
    req_by_code: dict[RequirementCode, Requirement] = {req.code: req for req in requirements}

    candidates_by_code: dict[RequirementCode, list[_CandidateOffer]] = {}
    for code, deficit in initial_deficits.items():
        covering = [cand for cand in eligible_offers if cand.unit_coverage.get(code, 0) > 0]
        covering.sort(key=partial(_candidate_sort_key, code=code, deficit=deficit))
        candidates_by_code[code] = covering

    ordered_codes = sorted(
        initial_deficits.keys(),
        key=lambda code: (
            0 if req_by_code[code].priority == Priority.REQUIRED else 1,
            len(candidates_by_code[code]),
            code.value,
        ),
    )

    required_codes = tuple(
        code for code in ordered_codes if req_by_code[code].priority == Priority.REQUIRED
    )
    optional_codes = tuple(
        code for code in ordered_codes if req_by_code[code].priority == Priority.OPTIONAL
    )

    for code in required_codes:
        if not candidates_by_code[code]:
            return VenueSearchOutput(
                candidates=(),
                expansions_used=expansions,
                search_limited=False,
                had_compatible_offers=had_compatible_offers,
                had_budget_overflow=had_budget_overflow,
            )

    def state_rank_key(state: _SearchState) -> tuple[int, int, int, int, int, SelectionSignature]:
        cov_dict = dict(state.ext_coverage)
        req_rem = sum(max(0, initial_deficits[c] - cov_dict.get(c, 0)) for c in required_codes)
        opt_rem = sum(max(0, initial_deficits[c] - cov_dict.get(c, 0)) for c in optional_codes)
        avail_rank = 0 if state.all_available else 1
        return (
            req_rem,
            opt_rem,
            avail_rank,
            state.total_cost,
            len(state.company_ids),
            _state_signature(state),
        )

    root_state = _SearchState(
        selections=(),
        ext_coverage=(),
        total_cost=venue_eval.venue_cost_minor,
        total_power=0,
        company_ids=frozenset({venue.company_id}),
        all_available=venue_eval.availability == "available",
    )
    states: list[_SearchState] = [root_state]
    terminal_states: dict[SelectionSignature, _SearchState] = {}
    if not required_codes:
        terminal_states[_state_signature(root_state)] = root_state

    check_step = max(1, control.check_interval) if control is not None else 64

    for code in ordered_codes:
        is_required = req_by_code[code].priority == Priority.REQUIRED
        code_candidates = candidates_by_code[code]
        deficit_target = initial_deficits[code]

        completed_for_code: dict[SelectionSignature, _SearchState] = {}
        frontier: list[tuple[_SearchState, int]] = []

        for state in states:
            cov_dict = dict(state.ext_coverage)
            if cov_dict.get(code, 0) >= deficit_target:
                completed_for_code[_state_signature(state)] = state
            else:
                if not is_required:
                    completed_for_code[_state_signature(state)] = state
                if code_candidates:
                    frontier.append((state, 0))

        while frontier:
            next_frontier: dict[SelectionSignature, tuple[_SearchState, int]] = {}
            frontier.sort(key=lambda item: (state_rank_key(item[0]), item[1]))

            for state, start_idx in frontier:
                if (
                    control is not None
                    and control.check_cancelled is not None
                    and expansions % check_step == 0
                ):
                    control.check_cancelled()
                if expansions >= max_expansions:
                    search_limited = True
                    break
                expansions += 1

                cov_dict = dict(state.ext_coverage)
                rem_deficit = deficit_target - cov_dict.get(code, 0)
                if rem_deficit <= 0:
                    completed_for_code[_state_signature(state)] = state
                    continue

                selected_ids = {oid for oid, _ in state.selections}
                for cand_idx in range(start_idx, len(code_candidates)):
                    cand = code_candidates[cand_idx]
                    offer = cand.offer
                    if offer.id in selected_ids:
                        continue
                    per_unit = cand.unit_coverage[code]
                    max_q = min(offer.quantity_available, ceil_div(rem_deficit, per_unit))
                    for qty in range(1, max_q + 1):
                        new_power = state.total_power + qty * offer.power_watts
                        if new_power > venue.power_watts:
                            break
                        new_cost = (
                            state.total_cost
                            + qty * cand.billing_units * offer.price_minor
                            + offer.delivery_minor
                        )
                        if new_cost > event.budget_minor:
                            had_budget_overflow = True
                            break

                        new_state = _SearchState(
                            selections=_merge_selections(state.selections, offer.id, qty),
                            ext_coverage=_merge_coverage(
                                state.ext_coverage, cand.unit_coverage, qty
                            ),
                            total_cost=new_cost,
                            total_power=new_power,
                            company_ids=state.company_ids | {offer.company_id},
                            all_available=state.all_available and cand.availability == "available",
                        )
                        sig = _state_signature(new_state)
                        new_rem = deficit_target - (cov_dict.get(code, 0) + qty * per_unit)
                        if new_rem <= 0:
                            completed_for_code[sig] = new_state
                        else:
                            if not is_required:
                                completed_for_code[sig] = new_state
                            if cand_idx + 1 < len(code_candidates):
                                prev = next_frontier.get(sig)
                                if prev is None or cand_idx + 1 < prev[1]:
                                    next_frontier[sig] = (new_state, cand_idx + 1)

            if search_limited and expansions >= max_expansions:
                break

            if not next_frontier:
                break

            sorted_next = sorted(
                next_frontier.values(), key=lambda item: (state_rank_key(item[0]), item[1])
            )
            if len(sorted_next) > beam_width:
                search_limited = True
                sorted_next = sorted_next[:beam_width]
            frontier = sorted_next

        if not completed_for_code:
            states = []
            break

        layer_states = sorted(completed_for_code.values(), key=state_rank_key)
        if len(layer_states) > beam_width:
            search_limited = True
            layer_states = layer_states[:beam_width]
        states = layer_states

        if not is_required:
            for state in states:
                terminal_states[_state_signature(state)] = state

        if search_limited and expansions >= max_expansions:
            break

    for state in states:
        cov_dict = dict(state.ext_coverage)
        if all(cov_dict.get(c, 0) >= initial_deficits[c] for c in required_codes):
            terminal_states[_state_signature(state)] = state

    valid_bundles: dict[SelectionSignature, BundleEvaluation] = {}
    for sig in sorted(terminal_states.keys()):
        state = terminal_states[sig]
        scored = _evaluate_and_score_state(
            event=event,
            venue=venue,
            requirements=requirements,
            selections=state.selections,
            offers_by_id=offers_by_id,
            weights=weights,
        )
        if scored is not None:
            clean_sig = tuple(
                (str(line.listing_id), line.quantity)
                for line in scored.lines
                if line.listing_type == "offer"
            )
            valid_bundles[clean_sig] = scored

    return VenueSearchOutput(
        candidates=tuple(valid_bundles[sig] for sig in sorted(valid_bundles.keys())),
        expansions_used=expansions,
        search_limited=search_limited,
        had_compatible_offers=had_compatible_offers,
        had_budget_overflow=had_budget_overflow,
    )
