from collections.abc import Iterable, Mapping
from uuid import UUID

from app.recommendation_engine.availability import Availability
from app.recommendation_engine.eligibility import (
    evaluate_offer_eligibility,
    evaluate_venue,
)
from app.recommendation_engine.pricing import (
    build_offer_line,
    build_venue_line,
    compute_billing_units,
    compute_offer_coverage,
)
from app.recommendation_engine.types import (
    BundleEvaluation,
    CostLine,
    EventSpec,
    ItemQuantity,
    OfferSelection,
    OfferSpec,
    Priority,
    Requirement,
    RequirementCode,
    VenueSpec,
)

_CODE_ORDER: dict[RequirementCode, int] = {code: idx for idx, code in enumerate(RequirementCode)}


def _resolve_offers_map(
    selections: tuple[OfferSelection, ...],
    offers: Iterable[OfferSpec] | Mapping[UUID, OfferSpec],
) -> dict[UUID, OfferSpec]:
    resolved: dict[UUID, OfferSpec] = (
        dict(offers) if isinstance(offers, Mapping) else {offer.id: offer for offer in offers}
    )
    for selection in selections:
        if selection.offer is not None and selection.offer_id not in resolved:
            resolved[selection.offer_id] = selection.offer
    return resolved


def _sorted_item_quantities(totals: Mapping[RequirementCode, int]) -> tuple[ItemQuantity, ...]:
    return tuple(
        ItemQuantity(code=code, quantity=totals[code])
        for code in sorted(totals, key=lambda item: _CODE_ORDER[item])
    )


def _useful_coverage_sum(
    external_totals: Mapping[RequirementCode, int],
    initial_deficits: Mapping[RequirementCode, int],
) -> int:
    return sum(
        min(external_totals.get(code, 0), deficit) for code, deficit in initial_deficits.items()
    )


def evaluate_bundle(
    event: EventSpec,
    venue: VenueSpec,
    requirements: tuple[Requirement, ...],
    selections: tuple[OfferSelection, ...],
    offers: Iterable[OfferSpec] | Mapping[UUID, OfferSpec] = (),
) -> BundleEvaluation:
    """Validate a complete bundle of venue and external offer selections."""
    venue_eval = evaluate_venue(event, venue, requirements)
    if not venue_eval.eligible:
        return BundleEvaluation(
            eligible=False,
            reason_codes=venue_eval.reason_codes,
            coverage=(),
            unfulfilled_optional=(),
            total_minor=venue_eval.venue_cost_minor,
            supplier_count=1,
            availability=venue_eval.availability,
            score=0,
            lines=(),
            budget_reserve_minor=event.budget_minor - venue_eval.venue_cost_minor,
            requirements=venue_eval.requirements,
            explanations=(),
        )

    seen_offer_ids: set[UUID] = set()
    for selection in selections:
        if selection.offer_id in seen_offer_ids:
            return BundleEvaluation(
                eligible=False,
                reason_codes=("DUPLICATE_OFFER",),
                coverage=(),
                unfulfilled_optional=(),
                total_minor=venue_eval.venue_cost_minor,
                supplier_count=1,
                availability=venue_eval.availability,
                score=0,
                lines=(),
                budget_reserve_minor=event.budget_minor - venue_eval.venue_cost_minor,
                requirements=venue_eval.requirements,
                explanations=(),
            )
        seen_offer_ids.add(selection.offer_id)
        if selection.quantity < 1:
            return BundleEvaluation(
                eligible=False,
                reason_codes=("INVALID_QUANTITY",),
                coverage=(),
                unfulfilled_optional=(),
                total_minor=venue_eval.venue_cost_minor,
                supplier_count=1,
                availability=venue_eval.availability,
                score=0,
                lines=(),
                budget_reserve_minor=event.budget_minor - venue_eval.venue_cost_minor,
                requirements=venue_eval.requirements,
                explanations=(),
            )

    offers_by_id = _resolve_offers_map(selections, offers)
    failure_reasons: list[str] = []
    resolved_selections: list[tuple[OfferSelection, OfferSpec, Availability]] = []

    for selection in selections:
        offer = offers_by_id.get(selection.offer_id)
        if offer is None:
            if "OFFER_NOT_FOUND" not in failure_reasons:
                failure_reasons.append("OFFER_NOT_FOUND")
            continue
        if selection.offer is not None and selection.offer.id != selection.offer_id:
            if "OFFER_MISMATCH" not in failure_reasons:
                failure_reasons.append("OFFER_MISMATCH")
            continue

        offer_eval = evaluate_offer_eligibility(event, venue, offer)
        if not offer_eval.eligible:
            for code in offer_eval.reason_codes:
                if code not in failure_reasons:
                    failure_reasons.append(code)

        if selection.quantity > offer.quantity_available:
            if "INSUFFICIENT_STOCK" not in failure_reasons:
                failure_reasons.append("INSUFFICIENT_STOCK")

        resolved_selections.append((selection, offer, offer_eval.availability))

    if failure_reasons:
        return BundleEvaluation(
            eligible=False,
            reason_codes=tuple(failure_reasons),
            coverage=(),
            unfulfilled_optional=(),
            total_minor=venue_eval.venue_cost_minor,
            supplier_count=1,
            availability=venue_eval.availability,
            score=0,
            lines=(),
            budget_reserve_minor=event.budget_minor - venue_eval.venue_cost_minor,
            requirements=venue_eval.requirements,
            explanations=(),
        )

    total_power = sum(sel.quantity * offer.power_watts for sel, offer, _ in resolved_selections)
    if total_power > venue.power_watts:
        failure_reasons.append("POWER_LIMIT_EXCEEDED")

    initial_deficits: dict[RequirementCode, int] = {
        item.code: item.quantity_missing for item in venue_eval.requirements
    }
    included_by_code: dict[RequirementCode, int] = {
        item.code: item.quantity_included for item in venue_eval.requirements
    }

    venue_line = build_venue_line(venue, event.duration_minutes, venue_eval.availability)
    offer_lines: list[CostLine] = []
    line_coverages: list[dict[RequirementCode, int]] = []
    unit_coverages: list[dict[RequirementCode, int]] = []
    external_totals: dict[RequirementCode, int] = {}

    for selection, offer, offer_avail in resolved_selections:
        line = build_offer_line(offer, selection.quantity, event.duration_minutes, offer_avail)
        offer_lines.append(line)
        cov_map = {item.code: item.quantity for item in line.coverage}
        line_coverages.append(cov_map)
        for code, qty in cov_map.items():
            external_totals[code] = external_totals.get(code, 0) + qty

        billing_units = compute_billing_units(offer.price_unit, event.duration_minutes)
        one_unit_cov = compute_offer_coverage(offer, 1, billing_units)
        unit_coverages.append({item.code: item.quantity for item in one_unit_cov})

    useful_total = _useful_coverage_sum(external_totals, initial_deficits)
    has_surplus = False

    for idx, (selection, _offer, _) in enumerate(resolved_selections):
        cov_map = line_coverages[idx]
        if not any(initial_deficits.get(code, 0) > 0 for code in cov_map):
            if "UNNECESSARY_OFFER" not in failure_reasons:
                failure_reasons.append("UNNECESSARY_OFFER")
            continue

        without_line = {
            code: total - cov_map.get(code, 0) for code, total in external_totals.items()
        }
        if _useful_coverage_sum(without_line, initial_deficits) == useful_total:
            if "UNNECESSARY_OFFER" not in failure_reasons:
                failure_reasons.append("UNNECESSARY_OFFER")
            continue

        if selection.quantity > 1:
            unit_map = unit_coverages[idx]
            with_one_less = {
                code: total - unit_map.get(code, 0) for code, total in external_totals.items()
            }
            if _useful_coverage_sum(with_one_less, initial_deficits) == useful_total:
                if "EXCESS_OFFER_QUANTITY" not in failure_reasons:
                    failure_reasons.append("EXCESS_OFFER_QUANTITY")

        for code in cov_map:
            if external_totals.get(code, 0) > initial_deficits.get(code, 0):
                has_surplus = True

    unfulfilled_optional: list[ItemQuantity] = []
    total_coverage_map: dict[RequirementCode, int] = dict(included_by_code)
    for code, ext_qty in external_totals.items():
        total_coverage_map[code] = total_coverage_map.get(code, 0) + ext_qty

    for req in requirements:
        fulfilled = total_coverage_map.get(req.code, 0)
        if req.priority == Priority.REQUIRED and fulfilled < req.quantity:
            if "REQUIRED_DEFICIT_UNFULFILLED" not in failure_reasons:
                failure_reasons.append("REQUIRED_DEFICIT_UNFULFILLED")
        elif req.priority == Priority.OPTIONAL and fulfilled < req.quantity:
            unfulfilled_optional.append(
                ItemQuantity(code=req.code, quantity=req.quantity - fulfilled)
            )

    all_lines: tuple[CostLine, ...] = (venue_line, *offer_lines)
    total_minor = sum(line.total_minor for line in all_lines)
    budget_reserve_minor = event.budget_minor - total_minor
    if total_minor > event.budget_minor:
        if "BUDGET_EXCEEDED" not in failure_reasons:
            failure_reasons.append("BUDGET_EXCEEDED")

    supplier_count = len({line.company_id for line in all_lines})
    bundle_availability: Availability = (
        "available" if all(line.availability == "available" for line in all_lines) else "unknown"
    )

    explanations: list[str] = []
    for req in requirements:
        for text in req.explanations:
            if text not in explanations:
                explanations.append(text)
    if has_surplus:
        explanations.append(
            "Избыточное покрытие по отдельным позициям связано с неделимой комплектацией "
            "или кратностью единиц предложения"
        )
    if bundle_availability == "unknown":
        explanations.append("Наличие отдельных позиций требует подтверждения поставщиком")

    return BundleEvaluation(
        eligible=len(failure_reasons) == 0,
        reason_codes=tuple(failure_reasons),
        coverage=_sorted_item_quantities(total_coverage_map),
        unfulfilled_optional=tuple(unfulfilled_optional),
        total_minor=total_minor,
        supplier_count=supplier_count,
        availability=bundle_availability,
        score=0,
        lines=all_lines,
        budget_reserve_minor=budget_reserve_minor,
        requirements=venue_eval.requirements,
        explanations=tuple(explanations),
    )
