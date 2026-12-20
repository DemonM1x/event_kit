import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from app.recommendation_engine.compatibility import evaluate_bundle
from app.recommendation_engine.config import EngineConfig, RulesConfig
from app.recommendation_engine.engine import generate
from app.recommendation_engine.optimizer import SearchCancelledError, SearchControl
from app.recommendation_engine.requirements import derive_requirements, rules_from_config
from app.recommendation_engine.scoring import compute_config_fingerprint, format_algorithm_version
from app.recommendation_engine.types import (
    EventSpec,
    OfferSelection,
    OfferSpec,
    RecommendationInput,
    VenueSpec,
)

HERE = Path(__file__).parent
CONFIG_DIR = HERE.parents[2] / "config"
BASE = json.loads((HERE / "engine_p8.json").read_text(encoding="utf-8"))
CASES = json.loads((HERE / "engine_p9.json").read_text(encoding="utf-8"))
EXPECTED = HERE / "engine_p9.expected.json"
RULES = RulesConfig.model_validate_json((CONFIG_DIR / "requirement_rules.v1.json").read_bytes())
CONFIG = json.loads((CONFIG_DIR / "recommendation.json").read_text(encoding="utf-8"))
DEFAULT_OFFERS = {name: {} for name in ("mic", "sound", "video", "catering")}


def build_input(case: dict[str, Any]) -> tuple[RecommendationInput, EngineConfig]:
    event = TypeAdapter(EventSpec).validate_python(BASE["event"] | case.get("event", {}))
    venues = TypeAdapter(tuple[VenueSpec, ...]).validate_python(
        [BASE["venue"] | changes for changes in case.get("venues", [{}])]
    )
    offers = TypeAdapter(tuple[OfferSpec, ...]).validate_python(
        [
            BASE["offers"][name] | changes
            for name, changes in case.get("offers", DEFAULT_OFFERS).items()
        ]
    )
    request = TypeAdapter(RecommendationInput).validate_python(
        {
            "event": event,
            "venues": venues,
            "offers": offers,
            "rules": rules_from_config(RULES),
            "selected_venue_id": case.get("selected_venue_id"),
            "max_bundles": case.get("max_bundles", 3),
        }
    )
    return request, EngineConfig.model_validate_json(json.dumps(CONFIG | case.get("config", {})))


def evaluate(request: RecommendationInput, config: EngineConfig) -> dict[str, Any]:
    result = generate(request, config=config)
    requirements = derive_requirements(request.event, request.rules)
    venues = {venue.id: venue for venue in request.venues}
    signatures = set()
    coverage = []
    for bundle in result.bundles:
        selections = tuple(
            OfferSelection(line.listing_id, line.quantity)
            for line in bundle.lines
            if line.listing_type == "offer"
        )
        signature = (bundle.venue_id, tuple((line.offer_id, line.quantity) for line in selections))
        assert signature not in signatures
        signatures.add(signature)
        assert len({line.offer_id for line in selections}) == len(selections)
        evaluation = evaluate_bundle(
            request.event, venues[bundle.venue_id], requirements, selections, request.offers
        )
        assert evaluation.eligible
        assert bundle.total_minor == sum(line.total_minor for line in bundle.lines)
        assert bundle.budget_reserve_minor == request.event.budget_minor - bundle.total_minor >= 0
        assert bundle.supplier_count == len({line.company_id for line in bundle.lines})
        assert 0 <= bundle.score <= 100
        coverage.append([asdict(item) for item in evaluation.coverage])
    return json.loads(
        json.dumps(
            {
                **asdict(result),
                "status": "ok" if result.bundles else "no_match",
                "algorithm_version": format_algorithm_version(config),
                "config_fingerprint": compute_config_fingerprint(config, RULES),
                "coverage": coverage,
            },
            default=str,
        )
    )


@pytest.mark.parametrize("name", CASES)
def test_p9_matches_shared_golden_and_input_permutations(name: str) -> None:
    request, config = build_input(CASES[name])
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))[name]
    assert evaluate(request, config) == expected
    reversed_input = replace(
        request, venues=request.venues[::-1], offers=request.offers[::-1], rules=request.rules[::-1]
    )
    assert evaluate(reversed_input, config) == expected


def test_p9_cancels_during_search() -> None:
    request, config = build_input(CASES["conference"])
    calls = 0

    def cancel_during_search() -> None:
        nonlocal calls
        calls += 1
        if calls == 4:
            raise SearchCancelledError

    with pytest.raises(SearchCancelledError):
        generate(request, config=config, control=SearchControl(cancel_during_search, 1))
    assert calls == 4


if __name__ == "__main__":
    goldens = ",\n".join(
        f"  {json.dumps(name)}: {json.dumps(evaluate(*build_input(case)), ensure_ascii=False)}"
        for name, case in CASES.items()
    )
    EXPECTED.write_text("{\n" + goldens + "\n}\n", encoding="utf-8")
