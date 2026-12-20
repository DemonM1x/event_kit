use std::{
    cell::Cell,
    collections::{BTreeMap, BTreeSet},
};

use eventkit_backend::recommendation_engine::{
    SearchError,
    compatibility::evaluate_bundle,
    config::EngineConfig,
    generate,
    requirements::{Ruleset, derive_requirements},
    types::{
        EventSpec, ListingType, OfferSelection, OfferSpec, RecommendationInput,
        RecommendationStatus, VenueSpec,
    },
};
use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Map, Value, json};
use uuid::Uuid;

const BASE: &str = include_str!("../../backend/tests/contracts/engine_p8.json");
const CASES: &str = include_str!("../../backend/tests/contracts/engine_p9.json");
const EXPECTED: &str = include_str!("../../backend/tests/contracts/engine_p9.expected.json");
const RULES: &str = include_str!("../../config/requirement_rules.v1.json");
const CONFIG: &str = include_str!("../../config/recommendation.json");

#[derive(Deserialize)]
struct Base {
    event: Map<String, Value>,
    venue: Map<String, Value>,
    offers: BTreeMap<String, Map<String, Value>>,
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    #[serde(default)]
    event: Map<String, Value>,
    venues: Option<Vec<Map<String, Value>>>,
    offers: Option<BTreeMap<String, Map<String, Value>>>,
    #[serde(default)]
    config: Map<String, Value>,
    selected_venue_id: Option<Uuid>,
    max_bundles: Option<usize>,
}

fn snapshot<T: DeserializeOwned>(base: &Map<String, Value>, changes: &Map<String, Value>) -> T {
    let mut snapshot = base.clone();
    snapshot.extend(changes.clone());
    serde_json::from_str(&Value::Object(snapshot).to_string()).unwrap()
}

fn evaluate(input: RecommendationInput<'_>, rules: &Ruleset, config: &EngineConfig) -> Value {
    let event = input.event;
    let offers_by_id = input
        .offers
        .iter()
        .cloned()
        .map(|offer| (offer.id, offer))
        .collect();
    let venues = input.venues;
    let result = generate(input, rules, config, &|| false).unwrap();
    let requirements = derive_requirements(event, rules).unwrap();
    let mut signatures = BTreeSet::new();
    let mut coverage = Vec::new();
    for bundle in &result.bundles {
        let venue = venues
            .iter()
            .find(|venue| venue.id == bundle.venue_id)
            .unwrap();
        let selections: Vec<_> = bundle
            .lines
            .iter()
            .filter(|line| line.listing_type == ListingType::Offer)
            .map(|line| OfferSelection {
                offer_id: line.listing_id,
                quantity: line.quantity as i64,
            })
            .collect();
        let signature = (
            bundle.venue_id,
            selections
                .iter()
                .map(|line| (line.offer_id, line.quantity))
                .collect::<Vec<_>>(),
        );
        assert!(signatures.insert(signature));
        let evaluation =
            evaluate_bundle(event, venue, &requirements, &selections, &offers_by_id).unwrap();
        assert!(evaluation.eligible);
        assert_eq!(
            bundle.total_minor,
            bundle
                .lines
                .iter()
                .map(|line| line.total_minor)
                .sum::<i64>()
        );
        assert_eq!(
            bundle.budget_reserve_minor,
            event.budget_minor - bundle.total_minor
        );
        assert!(bundle.budget_reserve_minor >= 0);
        assert_eq!(
            bundle.supplier_count,
            bundle
                .lines
                .iter()
                .map(|line| line.company_id)
                .collect::<BTreeSet<_>>()
                .len()
        );
        assert!(bundle.score <= 100);
        coverage.push(evaluation.coverage);
    }
    let mut view = json!(result);
    view["coverage"] = json!(coverage);
    view
}

#[test]
fn p9_matches_shared_goldens_and_is_invariant_to_catalog_order() {
    let base: Base = serde_json::from_str(BASE).unwrap();
    let cases: BTreeMap<String, Case> = serde_json::from_str(CASES).unwrap();
    let expected: BTreeMap<String, Value> = serde_json::from_str(EXPECTED).unwrap();
    let rules: Ruleset = serde_json::from_str(RULES).unwrap();
    let config_template: Map<String, Value> = serde_json::from_str(CONFIG).unwrap();
    assert!(cases.keys().eq(expected.keys()));
    assert_eq!(
        expected["conference"]["bundles"][0]["total_minor"],
        15_650_000
    );
    assert_eq!(
        expected["conference"]["bundles"][0]["budget_reserve_minor"],
        9_350_000
    );
    for (name, case) in cases {
        let config: EngineConfig = snapshot(&config_template, &case.config);
        let event: EventSpec = snapshot(&base.event, &case.event);
        let mut venues: Vec<VenueSpec> = case
            .venues
            .unwrap_or_else(|| vec![Map::new()])
            .iter()
            .map(|change| snapshot(&base.venue, change))
            .collect();
        let mut offers: Vec<OfferSpec> = case
            .offers
            .unwrap_or_else(|| {
                ["mic", "sound", "video", "catering"]
                    .into_iter()
                    .map(|name| (name.to_owned(), Map::new()))
                    .collect()
            })
            .iter()
            .map(|(name, change)| snapshot(&base.offers[name], change))
            .collect();
        for _ in 0..2 {
            let input = RecommendationInput {
                event: &event,
                venues: &venues,
                offers: &offers,
                selected_venue_id: case.selected_venue_id,
                max_bundles: case.max_bundles.unwrap_or(3),
            };
            let result = evaluate(input, &rules, &config);
            assert!(
                result == expected[&name],
                "{name}\nactual: {result}\nexpected: {}",
                expected[&name]
            );
            venues.reverse();
            offers.reverse();
        }
    }
}

#[test]
fn p9_checks_cooperative_cancellation_and_can_retry() {
    let base: Base = serde_json::from_str(BASE).unwrap();
    let rules: Ruleset = serde_json::from_str(RULES).unwrap();
    let config: EngineConfig = serde_json::from_str(CONFIG).unwrap();
    let event = snapshot(&base.event, &Map::new());
    let venues = [snapshot(&base.venue, &Map::new())];
    let offers: Vec<_> = ["mic", "sound", "video", "catering"]
        .iter()
        .map(|name| snapshot(&base.offers[*name], &Map::new()))
        .collect();
    let input = || RecommendationInput {
        event: &event,
        venues: &venues,
        offers: &offers,
        selected_venue_id: None,
        max_bundles: 3,
    };
    assert_eq!(
        generate(input(), &rules, &config, &|| true).unwrap_err(),
        SearchError::Cancelled
    );
    let calls = Cell::new(0);
    let cancelled = || {
        calls.set(calls.get() + 1);
        calls.get() == 20
    };
    assert_eq!(
        generate(input(), &rules, &config, &cancelled).unwrap_err(),
        SearchError::Cancelled
    );
    assert_eq!(calls.get(), 20);
    assert_eq!(
        generate(input(), &rules, &config, &|| false)
            .unwrap()
            .status,
        RecommendationStatus::Ok
    );
}

#[test]
fn p9_rejects_invalid_configuration() {
    let base: Value = serde_json::from_str(CONFIG).unwrap();
    for (field, value) in [
        ("schema_version", json!(2)),
        ("beam_width", json!(0)),
        ("max_expansions", json!(1_000_001)),
        ("timeout_seconds", json!(0)),
        ("max_parallel_jobs", json!(33)),
        ("extra_key", json!(true)),
    ] {
        let mut config = base.clone();
        config[field] = value;
        assert!(
            serde_json::from_str::<EngineConfig>(&config.to_string()).is_err(),
            "{field}"
        );
    }
    for weight in [
        json!(-0.2),
        json!(1.1),
        json!("0.249999999999999999"),
        json!(false),
        json!("NaN"),
    ] {
        let mut config = base.clone();
        config["score_weights"]["budget_efficiency"] = weight;
        assert!(serde_json::from_str::<EngineConfig>(&config.to_string()).is_err());
    }
    let duplicate = CONFIG.replace(
        "\"beam_width\": 100",
        "\"beam_width\": 30, \"beam_width\": 100",
    );
    assert!(serde_json::from_str::<EngineConfig>(&duplicate).is_err());
}
