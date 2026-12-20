import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from app.recommendation_engine.compatibility import evaluate_bundle
from app.recommendation_engine.config import RulesConfig
from app.recommendation_engine.eligibility import evaluate_offer_eligibility, evaluate_venue
from app.recommendation_engine.pricing import build_offer_line
from app.recommendation_engine.requirements import derive_requirements, rules_from_config
from app.recommendation_engine.types import EventSpec, OfferSelection, OfferSpec, VenueSpec

FIXTURES = Path(__file__).with_name("engine_p8.json")
EXPECTED = FIXTURES.with_name("engine_p8.expected.json")
RULES_PATH = FIXTURES.parents[3] / "config" / "requirement_rules.v1.json"
INPUTS = json.loads(FIXTURES.read_text(encoding="utf-8"))
EVENT = TypeAdapter(EventSpec)
VENUE = TypeAdapter(VenueSpec)
OFFER = TypeAdapter(OfferSpec)


def evaluate(case: dict[str, Any]) -> Any:
    event = EVENT.validate_python(INPUTS["event"] | case.get("event", {}))
    ruleset = RulesConfig.model_validate_json(RULES_PATH.read_text(encoding="utf-8"))
    assert ruleset.version == INPUTS["ruleset_version"]
    requirements = derive_requirements(event, rules_from_config(ruleset))
    if case["kind"] == "requirements":
        return [asdict(requirement) for requirement in requirements]

    venue = VENUE.validate_python(INPUTS["venue"] | case.get("venue", {}))
    if case["kind"] == "venue":
        return asdict(evaluate_venue(event, venue, requirements))

    offers = {
        name: OFFER.validate_python(
            base | (case.get("offer_changes", {}) if name == case.get("offer") else {})
        )
        for name, base in INPUTS["offers"].items()
    }
    if case["kind"] == "offer":
        return asdict(evaluate_offer_eligibility(event, venue, offers[case["offer"]]))
    if case["kind"] == "price":
        return asdict(
            build_offer_line(
                offers[case["offer"]], case["quantity"], event.duration_minutes, "available"
            )
        )

    assert case["kind"] == "bundle"
    selections = tuple(
        OfferSelection(offers[name].id, quantity) for name, quantity in case["selections"]
    )
    excluded = set(case.get("exclude_offers", []))
    catalog = [offer for name, offer in offers.items() if name not in excluded]
    outcome = asdict(evaluate_bundle(event, venue, requirements, selections, catalog))
    assert outcome.pop("score") == 0
    return outcome


@pytest.mark.parametrize("name", INPUTS["cases"])
def test_p8_matches_shared_golden(name: str) -> None:
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))[name]
    assert json.loads(json.dumps(evaluate(INPUTS["cases"][name]), default=str)) == expected


if __name__ == "__main__":
    goldens = ",\n".join(
        f"  {json.dumps(name)}: {json.dumps(evaluate(case), ensure_ascii=False, default=str)}"
        for name, case in INPUTS["cases"].items()
    )
    EXPECTED.write_text("{\n" + goldens + "\n}\n", encoding="utf-8")
