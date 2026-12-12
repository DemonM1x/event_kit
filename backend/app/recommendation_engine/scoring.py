import hashlib
import json
from collections.abc import Mapping
from decimal import Decimal
from fractions import Fraction

from app.recommendation_engine.availability import Availability
from app.recommendation_engine.config import EngineConfig, RulesConfig, ScoreWeights
from app.recommendation_engine.types import (
    ItemQuantity,
    Priority,
    Requirement,
    RequirementCode,
    VenueRequirementBreakdown,
)

DEFAULT_SCORE_WEIGHTS = ScoreWeights(
    budget_efficiency=Decimal("0.25"),
    included_coverage=Decimal("0.25"),
    optional_coverage=Decimal("0.20"),
    supplier_efficiency=Decimal("0.15"),
    availability_factor=Decimal("0.15"),
)


def round_half_up_fraction(value: Fraction) -> int:
    """Round a non-negative exact Fraction to the nearest integer using ROUND_HALF_UP."""
    if value <= 0:
        return 0
    whole, remainder = divmod(value.numerator, value.denominator)
    if remainder * 2 >= value.denominator:
        return whole + 1
    return whole


def compute_bundle_score(
    *,
    budget_minor: int,
    total_minor: int,
    requirements: tuple[Requirement, ...],
    venue_breakdowns: tuple[VenueRequirementBreakdown, ...],
    total_coverage: tuple[ItemQuantity, ...],
    supplier_count: int,
    availability: Availability,
    weights: ScoreWeights = DEFAULT_SCORE_WEIGHTS,
) -> int:
    """Compute deterministic 0..100 match score using exact rational arithmetic."""
    if budget_minor <= 0:
        raise ValueError("budget_minor must be positive")
    if supplier_count < 1:
        raise ValueError("supplier_count must be at least 1")

    clamped_reserve = max(0, min(budget_minor, budget_minor - total_minor))
    budget_eff = Fraction(clamped_reserve, budget_minor)

    included_by_code: Mapping[RequirementCode, int] = {
        item.code: item.quantity_included for item in venue_breakdowns
    }
    total_by_code: Mapping[RequirementCode, int] = {
        item.code: item.quantity for item in total_coverage
    }

    if requirements:
        inc_sum = sum(
            (
                Fraction(min(included_by_code.get(req.code, 0), req.quantity), req.quantity)
                for req in requirements
            ),
            Fraction(0),
        )
        included_cov = inc_sum / len(requirements)
    else:
        included_cov = Fraction(1)

    optional_reqs = [req for req in requirements if req.priority == Priority.OPTIONAL]
    if optional_reqs:
        opt_sum = sum(
            (
                Fraction(min(total_by_code.get(req.code, 0), req.quantity), req.quantity)
                for req in optional_reqs
            ),
            Fraction(0),
        )
        optional_cov = opt_sum / len(optional_reqs)
    else:
        optional_cov = Fraction(1)

    supplier_eff = Fraction(1, supplier_count)
    avail_factor = Fraction(1) if availability == "available" else Fraction(0)

    weighted = (
        Fraction(weights.budget_efficiency) * budget_eff
        + Fraction(weights.included_coverage) * included_cov
        + Fraction(weights.optional_coverage) * optional_cov
        + Fraction(weights.supplier_efficiency) * supplier_eff
        + Fraction(weights.availability_factor) * avail_factor
    )
    raw_score = round_half_up_fraction(weighted * 100)
    return max(0, min(100, raw_score))


def format_algorithm_version(engine_config: EngineConfig) -> str:
    """Format canonical algorithm version string from validated EngineConfig."""
    return f"rules-{engine_config.rules_version}/engine-{engine_config.schema_version}"


def compute_config_fingerprint(
    engine_config: EngineConfig, rules_config: RulesConfig | None = None
) -> str:
    """Compute deterministic SHA-256 fingerprint for engine and optional rules configs."""
    payload: dict[str, object] = {
        "engine": json.loads(engine_config.model_dump_json()),
    }
    if rules_config is not None:
        payload["rules"] = json.loads(rules_config.model_dump_json())
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
