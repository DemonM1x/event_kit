use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::{
    EvaluationError,
    pricing::MINUTES_PER_HOUR,
    types::{EventFormat, EventSpec, EventType, Priority, Requirement, RequirementCode},
};

#[derive(Clone, Copy)]
enum QuantityFormula {
    Fixed(u32),
    Guests,
    CeilGuestsDivisor(u32),
    CeilHours,
}

impl QuantityFormula {
    fn evaluate(self, event: &EventSpec) -> u64 {
        u64::from(match self {
            Self::Fixed(quantity) => quantity,
            Self::Guests => event.guests_count,
            Self::CeilGuestsDivisor(divisor) => event.guests_count.div_ceil(divisor),
            Self::CeilHours => event.duration_minutes.div_ceil(MINUTES_PER_HOUR),
        })
    }
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum FormulaName {
    Fixed,
    Guests,
    CeilGuestsDivisor,
    CeilHours,
}

fn parse_formula(
    formula: FormulaName,
    base_quantity: Option<u32>,
) -> Result<QuantityFormula, &'static str> {
    match (formula, base_quantity) {
        (FormulaName::Fixed, Some(value @ 1..=1000)) => Ok(QuantityFormula::Fixed(value)),
        (FormulaName::CeilGuestsDivisor, Some(value @ 1..=1000)) => {
            Ok(QuantityFormula::CeilGuestsDivisor(value))
        }
        (FormulaName::Guests, None) => Ok(QuantityFormula::Guests),
        (FormulaName::CeilHours, None) => Ok(QuantityFormula::CeilHours),
        _ => Err("invalid requirement formula parameters"),
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct DefaultConfig {
    code: RequirementCode,
    formula: FormulaName,
    #[serde(deserialize_with = "Deserialize::deserialize")]
    base_quantity: Option<u32>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RuleConfig {
    #[serde(deserialize_with = "Deserialize::deserialize")]
    event_type: Option<EventType>,
    #[serde(deserialize_with = "Deserialize::deserialize")]
    format: Option<EventFormat>,
    code: RequirementCode,
    formula: FormulaName,
    #[serde(deserialize_with = "Deserialize::deserialize")]
    base_quantity: Option<u32>,
    priority: Priority,
    reason_code: String,
    explanation: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct RulesConfig {
    version: u32,
    defaults: Vec<DefaultConfig>,
    rules: Vec<RuleConfig>,
}

struct Rule {
    event_type: Option<EventType>,
    format: Option<EventFormat>,
    code: RequirementCode,
    formula: QuantityFormula,
    priority: Priority,
    reason_code: String,
    explanation: String,
}

/// Validated versioned rules. Deserialize the provided configuration at the application boundary.
#[derive(Deserialize)]
#[serde(try_from = "RulesConfig")]
pub struct Ruleset {
    version: u32,
    fingerprint_config: Value,
    defaults: BTreeMap<RequirementCode, QuantityFormula>,
    rules: Vec<Rule>,
}

impl Ruleset {
    pub fn version(&self) -> u32 {
        self.version
    }

    pub(super) fn fingerprint_config(&self) -> &Value {
        &self.fingerprint_config
    }

    pub(crate) fn with_stored_rules(&self, rows: Vec<RuleConfig>) -> Result<Self, &'static str> {
        Ok(Self {
            version: self.version,
            fingerprint_config: self.fingerprint_config.clone(),
            defaults: self.defaults.clone(),
            rules: parse_rules(rows)?,
        })
    }
}

impl TryFrom<RulesConfig> for Ruleset {
    type Error = &'static str;

    fn try_from(config: RulesConfig) -> Result<Self, Self::Error> {
        if config.version != 1 || config.rules.is_empty() {
            return Err("unsupported or empty requirement ruleset");
        }
        // The fingerprint includes the original array order, independent of rule evaluation.
        let fingerprint_config = serde_json::to_value(&config).map_err(|_| "invalid ruleset")?;
        let mut defaults = BTreeMap::new();
        for entry in config.defaults {
            let formula = parse_formula(entry.formula, entry.base_quantity)?;
            if defaults.insert(entry.code, formula).is_some() {
                return Err("duplicate requirement default");
            }
        }
        if defaults.len() != RequirementCode::ALL.len() {
            return Err("a default is required for every requirement code");
        }

        Ok(Self {
            version: config.version,
            fingerprint_config,
            defaults,
            rules: parse_rules(config.rules)?,
        })
    }
}

fn parse_rules(entries: Vec<RuleConfig>) -> Result<Vec<Rule>, &'static str> {
    let mut scopes = BTreeSet::new();
    let mut rules = Vec::with_capacity(entries.len());
    for entry in entries {
        if let (Some(kind), Some(format)) = (entry.event_type, entry.format)
            && !kind.allowed_formats().contains(&format)
        {
            return Err("rule format is invalid for event type");
        }
        if !scopes.insert((entry.event_type, entry.format, entry.code)) {
            return Err("duplicate requirement rule");
        }
        let reason = entry.reason_code.as_bytes();
        if reason.len() < 2
            || !reason[0].is_ascii_uppercase()
            || !reason[1..]
                .iter()
                .all(|byte| byte.is_ascii_uppercase() || *byte == b'_')
            || entry.explanation.is_empty()
        {
            return Err("invalid requirement rule explanation or reason code");
        }
        rules.push(Rule {
            event_type: entry.event_type,
            format: entry.format,
            code: entry.code,
            formula: parse_formula(entry.formula, entry.base_quantity)?,
            priority: entry.priority,
            reason_code: entry.reason_code,
            explanation: entry.explanation,
        });
    }
    // Global, then event type, format, and finally the event type/format pair.
    // A scope is unique per code, so equal specificity for a code cannot match twice.
    rules.sort_by_key(|rule| {
        u8::from(rule.event_type.is_some()) + 2 * u8::from(rule.format.is_some())
    });
    Ok(rules)
}

pub fn derive_requirements(
    event: &EventSpec,
    ruleset: &Ruleset,
) -> Result<Vec<Requirement>, EvaluationError> {
    let mut requirements = BTreeMap::new();
    for rule in &ruleset.rules {
        if rule.event_type.is_some_and(|kind| kind != event.event_type)
            || rule.format.is_some_and(|format| format != event.format)
        {
            continue;
        }
        let requirement = requirements
            .entry(rule.code)
            .or_insert_with(|| Requirement {
                code: rule.code,
                quantity: 0,
                priority: Priority::Optional,
                reason_codes: Vec::new(),
                explanations: Vec::new(),
            });
        requirement.quantity = requirement.quantity.max(rule.formula.evaluate(event));
        if rule.priority == Priority::Required {
            requirement.priority = Priority::Required;
        }
        record_reason(requirement, &rule.reason_code, &rule.explanation);
    }

    let mut seen = BTreeSet::new();
    for requested in &event.requirements {
        if !seen.insert(requested.code) {
            return Err(EvaluationError::DuplicateRequirement(requested.code));
        }
        use std::collections::btree_map::Entry;
        let requirement = match requirements.entry(requested.code) {
            Entry::Vacant(entry) => entry.insert(Requirement {
                code: requested.code,
                quantity: ruleset.defaults[&requested.code].evaluate(event),
                priority: requested.priority,
                reason_codes: Vec::new(),
                explanations: Vec::new(),
            }),
            Entry::Occupied(entry)
                if requested.priority == Priority::Required
                    && entry.get().priority == Priority::Optional =>
            {
                let requirement = entry.into_mut();
                requirement.priority = Priority::Required;
                requirement
            }
            Entry::Occupied(_) => continue,
        };
        record_reason(requirement, "USER_REQUIREMENT", "Добавлено пользователем");
    }
    Ok(requirements.into_values().collect())
}

fn record_reason(requirement: &mut Requirement, code: &str, explanation: &str) {
    if !requirement
        .reason_codes
        .iter()
        .any(|existing| existing == code)
    {
        requirement.reason_codes.push(code.to_owned());
    }
    if !requirement
        .explanations
        .iter()
        .any(|existing| existing == explanation)
    {
        requirement.explanations.push(explanation.to_owned());
    }
}
