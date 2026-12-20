use std::{collections::BTreeMap, time::Duration};

use num_bigint_dig::BigUint;
use num_traits::Pow;
use serde::{Deserialize, Deserializer, Serialize, de};
use serde_json::value::RawValue;
use sha2::{Digest, Sha256};

use super::{requirements::Ruleset, scoring::Fraction};

struct Weight {
    value: Fraction,
    canonical: String,
}

impl Weight {
    fn parse(text: &str, normalize: bool) -> Option<Self> {
        let (negative, text) = match text.strip_prefix('-') {
            Some(unsigned) => (true, unsigned),
            None => (false, text.strip_prefix('+').unwrap_or(text)),
        };
        let (mantissa, exponent) = match text.split_once(['e', 'E']) {
            Some((mantissa, exponent)) => (mantissa, i32::from(exponent.parse::<i16>().ok()?)),
            None => (text, 0),
        };
        let (whole, fractional) = mantissa.split_once('.').unwrap_or((mantissa, ""));
        let digits = format!("{whole}{fractional}");
        if digits.is_empty() || !digits.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        let mut exponent = exponent.checked_sub(i32::try_from(fractional.len()).ok()?)?;
        let mut significant = digits.trim_start_matches('0');
        let zero = significant.is_empty();
        if zero {
            significant = "0";
            if normalize {
                exponent = 0;
            }
        } else if negative {
            return None;
        } else if normalize {
            let trimmed = significant.trim_end_matches('0');
            exponent += i32::try_from(significant.len() - trimmed.len()).ok()?;
            significant = trimmed;
        }
        let adjusted = exponent.checked_add(i32::try_from(significant.len()).ok()? - 1)?;
        if !zero && adjusted > 0 {
            return None;
        }
        let coefficient = significant.parse::<BigUint>().ok()?;
        let value = if zero || exponent >= 0 {
            Fraction::new(coefficient, 1u32)
        } else {
            Fraction::new(
                coefficient,
                BigUint::from(10u32).pow(exponent.unsigned_abs()),
            )
        };
        if !value.is_unit_weight() {
            return None;
        }
        let sign = if negative && !normalize { "-" } else { "" };
        let canonical = if exponent > 0 || adjusted < -6 {
            let (first, rest) = significant.split_at(1);
            let dot = if rest.is_empty() { "" } else { "." };
            format!("{sign}{first}{dot}{rest}E{adjusted:+}")
        } else if adjusted < 0 {
            let zeros = "0".repeat((-adjusted - 1) as usize);
            format!("{sign}0.{zeros}{significant}")
        } else if exponent < 0 {
            let (whole, rest) = significant.split_at(adjusted as usize + 1);
            format!("{sign}{whole}.{rest}")
        } else {
            format!("{sign}{significant}")
        };
        Some(Self { value, canonical })
    }
}

impl<'de> Deserialize<'de> for Weight {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let raw = Box::<RawValue>::deserialize(deserializer)?;
        let text = raw.get();
        let weight = if text.starts_with('"') {
            let string: String = serde_json::from_str(text).map_err(de::Error::custom)?;
            Self::parse(string.trim(), false)
        } else {
            Self::parse(text, true)
        };
        weight.ok_or_else(|| de::Error::custom("score weight must be a decimal between 0 and 1"))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ScoreWeights {
    budget_efficiency: Weight,
    included_coverage: Weight,
    optional_coverage: Weight,
    supplier_efficiency: Weight,
    availability_factor: Weight,
}

impl ScoreWeights {
    pub(super) fn values(&self) -> [&Fraction; 5] {
        [
            &self.budget_efficiency.value,
            &self.included_coverage.value,
            &self.optional_coverage.value,
            &self.supplier_efficiency.value,
            &self.availability_factor.value,
        ]
    }

    fn canonical(&self) -> BTreeMap<&str, &str> {
        BTreeMap::from([
            (
                "availability_factor",
                self.availability_factor.canonical.as_str(),
            ),
            (
                "budget_efficiency",
                self.budget_efficiency.canonical.as_str(),
            ),
            (
                "included_coverage",
                self.included_coverage.canonical.as_str(),
            ),
            (
                "optional_coverage",
                self.optional_coverage.canonical.as_str(),
            ),
            (
                "supplier_efficiency",
                self.supplier_efficiency.canonical.as_str(),
            ),
        ])
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RawConfig {
    schema_version: u32,
    rules_version: u32,
    beam_width: usize,
    max_expansions: usize,
    timeout_seconds: f64,
    max_parallel_jobs: usize,
    score_weights: ScoreWeights,
}

/// Validated configuration passed to the pure engine by its caller.
#[derive(Deserialize)]
#[serde(try_from = "RawConfig")]
pub struct EngineConfig {
    pub(super) beam_width: usize,
    pub(super) max_expansions: usize,
    pub(super) score_weights: ScoreWeights,
    timeout: Duration,
    max_parallel_jobs: usize,
    rules_version: u32,
    algorithm_version: String,
    fingerprint_config: String,
}

impl TryFrom<RawConfig> for EngineConfig {
    type Error = &'static str;

    fn try_from(raw: RawConfig) -> Result<Self, Self::Error> {
        if raw.schema_version != 1 || raw.rules_version != 1 {
            return Err("unsupported recommendation configuration version");
        }
        let valid_limits = (1..=1000).contains(&raw.beam_width)
            && (1..=1_000_000).contains(&raw.max_expansions)
            && (1..=32).contains(&raw.max_parallel_jobs)
            && raw.timeout_seconds > 0.0
            && raw.timeout_seconds <= 10.0;
        if !valid_limits {
            return Err("recommendation configuration limits out of range");
        }
        let sum = raw
            .score_weights
            .values()
            .into_iter()
            .fold(Fraction::new(0u32, 1u32), Fraction::add);
        if !sum.is_one() {
            return Err("score weights must sum to 1");
        }
        Ok(Self {
            algorithm_version: format!("rules-{}/engine-{}", raw.rules_version, raw.schema_version),
            timeout: Duration::from_secs_f64(raw.timeout_seconds).max(Duration::from_nanos(1)),
            fingerprint_config: raw.fingerprint_json()?,
            beam_width: raw.beam_width,
            max_expansions: raw.max_expansions,
            max_parallel_jobs: raw.max_parallel_jobs,
            rules_version: raw.rules_version,
            score_weights: raw.score_weights,
        })
    }
}

impl RawConfig {
    fn fingerprint_json(&self) -> Result<String, &'static str> {
        // Field order and number representation match the canonical Python config serialization.
        #[derive(Serialize)]
        struct Canonical<'a> {
            beam_width: usize,
            max_expansions: usize,
            max_parallel_jobs: usize,
            rules_version: u32,
            schema_version: u32,
            score_weights: BTreeMap<&'a str, &'a str>,
            timeout_seconds: &'a RawValue,
        }
        let seconds = format!("{:?}", self.timeout_seconds);
        let seconds = match seconds.split_once('e') {
            Some((mantissa, exponent)) => {
                let exponent: i32 = exponent.parse().map_err(|_| "invalid timeout exponent")?;
                format!("{mantissa}e{exponent:+03}")
            }
            None => seconds,
        };
        let timeout = RawValue::from_string(seconds).map_err(|_| "invalid timeout")?;
        serde_json::to_string(&Canonical {
            beam_width: self.beam_width,
            max_expansions: self.max_expansions,
            max_parallel_jobs: self.max_parallel_jobs,
            rules_version: self.rules_version,
            schema_version: self.schema_version,
            score_weights: self.score_weights.canonical(),
            timeout_seconds: &timeout,
        })
        .map_err(|_| "invalid recommendation config")
    }
}

impl EngineConfig {
    pub fn rules_version(&self) -> u32 {
        self.rules_version
    }

    pub fn timeout(&self) -> Duration {
        self.timeout
    }

    pub fn max_parallel_jobs(&self) -> usize {
        self.max_parallel_jobs
    }

    pub fn algorithm_version(&self) -> &str {
        &self.algorithm_version
    }

    pub fn fingerprint(&self, rules: Option<&Ruleset>) -> String {
        let mut hash = Sha256::new();
        hash.update(b"{\"engine\":");
        hash.update(self.fingerprint_config.as_bytes());
        if let Some(rules) = rules {
            hash.update(b",\"rules\":");
            hash.update(rules.fingerprint_config().to_string().as_bytes());
        }
        hash.update(b"}");
        hex::encode(hash.finalize())
    }
}
