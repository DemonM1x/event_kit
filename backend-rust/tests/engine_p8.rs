use std::collections::BTreeMap;

use eventkit_backend::recommendation_engine::{
    EvaluationError,
    availability::Availability,
    compatibility::evaluate_bundle,
    eligibility::{evaluate_offer_eligibility, evaluate_venue},
    pricing::{build_offer_line, build_venue_line, compute_bundle_total, compute_venue_cost},
    requirements::{Ruleset, derive_requirements},
    types::{
        EventSpec, OfferSelection, OfferSpec, PriceUnit, RequirementCode, VenuePriceUnit, VenueSpec,
    },
};
use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Map, Value, json};

const INPUTS: &str = include_str!("../../backend/tests/contracts/engine_p8.json");
const EXPECTED: &str = include_str!("../../backend/tests/contracts/engine_p8.expected.json");
const RULES: &str = include_str!("../../config/requirement_rules.v1.json");

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Inputs {
    ruleset_version: u32,
    event: Map<String, Value>,
    venue: Map<String, Value>,
    offers: BTreeMap<String, Map<String, Value>>,
    cases: BTreeMap<String, Case>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum CaseKind {
    Requirements,
    Venue,
    Offer,
    Price,
    Bundle,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    kind: CaseKind,
    #[serde(default)]
    event: Map<String, Value>,
    #[serde(default)]
    venue: Map<String, Value>,
    offer: Option<String>,
    #[serde(default)]
    offer_changes: Map<String, Value>,
    quantity: Option<u64>,
    #[serde(default)]
    selections: Vec<(String, i64)>,
    #[serde(default)]
    exclude_offers: Vec<String>,
}

fn snapshot<T: DeserializeOwned>(base: &Map<String, Value>, changes: &Map<String, Value>) -> T {
    let mut snapshot = base.clone();
    snapshot.extend(changes.clone());
    serde_json::from_value(Value::Object(snapshot)).unwrap()
}

fn evaluate(inputs: &Inputs, case: &Case, ruleset: &Ruleset) -> Result<Value, EvaluationError> {
    let event: EventSpec = snapshot(&inputs.event, &case.event);
    let requirements = derive_requirements(&event, ruleset)?;
    if matches!(case.kind, CaseKind::Requirements) {
        return Ok(json!(requirements));
    }

    let venue: VenueSpec = snapshot(&inputs.venue, &case.venue);
    if matches!(case.kind, CaseKind::Venue) {
        return Ok(json!(evaluate_venue(&event, &venue, &requirements)?));
    }

    let empty = Map::new();
    let offers: BTreeMap<_, OfferSpec> = inputs
        .offers
        .iter()
        .map(|(name, base)| {
            let changes = match case.offer.as_ref() {
                Some(selected) if selected == name => &case.offer_changes,
                _ => &empty,
            };
            (name, snapshot(base, changes))
        })
        .collect();
    let outcome = match case.kind {
        CaseKind::Offer => json!(evaluate_offer_eligibility(
            &event,
            &venue,
            &offers[case.offer.as_ref().unwrap()],
        )?),
        CaseKind::Price => json!(build_offer_line(
            &offers[case.offer.as_ref().unwrap()],
            case.quantity.unwrap(),
            event.duration_minutes,
            Availability::Available,
        )?),
        CaseKind::Bundle => {
            let selections: Vec<_> = case
                .selections
                .iter()
                .map(|(name, quantity)| OfferSelection {
                    offer_id: offers[name].id,
                    quantity: *quantity,
                })
                .collect();
            let catalog = offers
                .into_iter()
                .filter(|(name, _)| !case.exclude_offers.contains(name))
                .map(|(_, offer)| (offer.id, offer))
                .collect();
            json!(evaluate_bundle(
                &event,
                &venue,
                &requirements,
                &selections,
                &catalog,
            )?)
        }
        CaseKind::Requirements | CaseKind::Venue => unreachable!(),
    };
    Ok(outcome)
}

#[test]
fn p8_matches_shared_python_goldens() {
    let inputs: Inputs = serde_json::from_str(INPUTS).unwrap();
    let expected: BTreeMap<String, Value> = serde_json::from_str(EXPECTED).unwrap();
    let ruleset: Ruleset = serde_json::from_str(RULES).unwrap();
    assert_eq!(ruleset.version(), inputs.ruleset_version);
    assert!(inputs.cases.keys().eq(expected.keys()));
    for (name, case) in &inputs.cases {
        assert_eq!(
            evaluate(&inputs, case, &ruleset).unwrap_or_else(|error| panic!("{name}: {error}")),
            expected[name],
            "{name}"
        );
    }
}

#[test]
fn invalid_rules_are_rejected_before_derivation() {
    let rules: Value = serde_json::from_str(RULES).unwrap();

    let mut unsupported = rules.clone();
    unsupported["version"] = json!(2);
    let mut conflict = rules.clone();
    conflict["rules"][1] = rules["rules"][0].clone();
    let mut missing_default = rules.clone();
    missing_default["defaults"].as_array_mut().unwrap().pop();
    let mut invalid_divisor = rules.clone();
    invalid_divisor["defaults"][1]["base_quantity"] = json!(0);
    let mut missing_base = rules.clone();
    missing_base["defaults"][0]
        .as_object_mut()
        .unwrap()
        .remove("base_quantity");
    let mut invalid_format = rules.clone();
    invalid_format["rules"][1]["format"] = json!("party");
    let mut extra_key = rules;
    extra_key["rules"][0]["unexpected"] = json!(true);

    for config in [
        unsupported,
        conflict,
        missing_default,
        invalid_divisor,
        missing_base,
        invalid_format,
        extra_key,
    ] {
        assert!(serde_json::from_value::<Ruleset>(config).is_err());
    }
}

#[test]
fn rule_order_is_stable_and_duplicate_user_codes_fail() {
    let inputs: Inputs = serde_json::from_str(INPUTS).unwrap();
    let mut event: EventSpec = snapshot(&inputs.event, &Map::new());
    let mut config: Value = serde_json::from_str(RULES).unwrap();
    config["rules"].as_array_mut().unwrap().reverse();
    let reordered: Ruleset = serde_json::from_value(config).unwrap();
    let original: Ruleset = serde_json::from_str(RULES).unwrap();
    assert_eq!(
        derive_requirements(&event, &original),
        derive_requirements(&event, &reordered),
    );
    event.requirements.push(event.requirements[0]);
    assert_eq!(
        derive_requirements(&event, &original),
        Err(EvaluationError::DuplicateRequirement(
            RequirementCode::VideoRecording
        ))
    );
}

#[test]
fn pricing_rejects_overflow_at_each_bigint_boundary() {
    let inputs: Inputs = serde_json::from_str(INPUTS).unwrap();
    let mut venue: VenueSpec = snapshot(&inputs.venue, &Map::new());
    let mut offer: OfferSpec = snapshot(&inputs.offers["mic"], &Map::new());
    let availability = Availability::Unknown;
    venue.price_unit = VenuePriceUnit::Hour;
    venue.price_minor = i64::MAX;
    assert_eq!(compute_venue_cost(&venue, 60), Ok(i64::MAX));
    assert_eq!(
        compute_venue_cost(&venue, 61),
        Err(EvaluationError::MoneyOverflow)
    );

    offer.price_unit = PriceUnit::Hour;
    offer.price_minor = i64::MAX / 2;
    offer.delivery_minor = 1;
    let line = build_offer_line(&offer, 1, 120, availability).unwrap();
    assert_eq!(line.total_minor, i64::MAX);
    assert_eq!(compute_bundle_total(&[line]), Ok(i64::MAX));
    assert_eq!(
        build_offer_line(&offer, 2, 120, availability),
        Err(EvaluationError::MoneyOverflow)
    );
    offer.delivery_minor = 2;
    assert_eq!(
        build_offer_line(&offer, 1, 120, availability),
        Err(EvaluationError::MoneyOverflow)
    );
    offer.price_minor = 1;
    let venue_line = build_venue_line(&venue, 60, availability).unwrap();
    let offer_line = build_offer_line(&offer, 1, 60, availability).unwrap();
    assert_eq!(
        compute_bundle_total(&[venue_line, offer_line]),
        Err(EvaluationError::MoneyOverflow)
    );
}
