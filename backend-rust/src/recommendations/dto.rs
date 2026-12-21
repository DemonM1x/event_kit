use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use uuid::Uuid;

use crate::{
    error::AppError,
    recommendation_engine::{
        availability::Availability,
        types::{
            BundleStrategy, CostLine, ItemQuantity, Priority, RecommendationBundle,
            RecommendationDiagnostics, RecommendationStatus, RequirementCode,
            VenueRequirementBreakdown,
        },
    },
    seller::PublicVenue,
    validation::{BodyFields, Invalid, integer, timestamp},
};

#[derive(Clone, Copy, Serialize)]
pub(super) struct GenerateRequest {
    // Field order is part of the canonical idempotency JSON.
    pub max_bundles: usize,
    pub venue_id: Option<Uuid>,
}

impl GenerateRequest {
    pub fn parse(value: &Value) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(value)?;
        let venue_id = fields
            .optional("venue_id", |value| {
                if value.is_null() {
                    return Ok(None);
                }
                value
                    .as_str()
                    .and_then(|value| Uuid::parse_str(value).ok())
                    .map(Some)
                    .ok_or(Invalid::Value)
            })
            .flatten();
        let max_bundles = fields
            .optional("max_bundles", |value| integer(value, 1..=3))
            .unwrap_or(3) as usize;
        fields.finish(
            &["venue_id", "max_bundles"],
            Some(Self {
                max_bundles,
                venue_id,
            }),
        )
    }
}

#[derive(Deserialize, Serialize)]
pub(super) struct RequirementResult {
    code: RequirementCode,
    quantity_required: u64,
    priority: Priority,
    quantity_included: u64,
    quantity_missing: u64,
    reason_code: String,
    explanation: String,
}

impl From<VenueRequirementBreakdown> for RequirementResult {
    fn from(item: VenueRequirementBreakdown) -> Self {
        Self {
            code: item.code,
            quantity_required: item.quantity_required,
            priority: item.priority,
            quantity_included: item.quantity_included,
            quantity_missing: item.quantity_missing,
            reason_code: item.reason_codes.into_iter().next().unwrap_or_default(),
            explanation: item.explanations.join("; "),
        }
    }
}

#[derive(Serialize)]
pub(super) struct VenueCandidate {
    pub venue: PublicVenue,
    pub availability: Availability,
    pub estimated_venue_cost_minor: i64,
    pub missing_requirements: Vec<RequirementResult>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct BundleRead {
    pub id: Uuid,
    pub venue_id: Uuid,
    pub strategy: BundleStrategy,
    pub score: u8,
    requirements: Vec<RequirementResult>,
    pub lines: Vec<CostLine>,
    unfulfilled_optional: Vec<ItemQuantity>,
    pub total_minor: i64,
    pub budget_reserve_minor: i64,
    pub supplier_count: usize,
    availability: Availability,
    explanations: Vec<String>,
}

impl From<RecommendationBundle> for BundleRead {
    fn from(bundle: RecommendationBundle) -> Self {
        Self {
            id: Uuid::new_v4(),
            venue_id: bundle.venue_id,
            strategy: bundle.strategy,
            score: bundle.score,
            requirements: bundle.requirements.into_iter().map(Into::into).collect(),
            lines: bundle.lines,
            unfulfilled_optional: bundle.unfulfilled_optional,
            total_minor: bundle.total_minor,
            budget_reserve_minor: bundle.budget_reserve_minor,
            supplier_count: bundle.supplier_count,
            availability: bundle.availability,
            explanations: bundle.explanations,
        }
    }
}

#[derive(Deserialize, Serialize)]
pub(super) struct Diagnostics {
    eligible_venues: usize,
    reason_codes: Vec<String>,
}

impl From<RecommendationDiagnostics> for Diagnostics {
    fn from(diagnostics: RecommendationDiagnostics) -> Self {
        Self {
            eligible_venues: diagnostics.eligible_venues,
            reason_codes: diagnostics
                .reason_codes
                .into_iter()
                .map(|code| code.as_str().to_owned())
                .collect(),
        }
    }
}

#[derive(Deserialize, Serialize)]
pub(super) struct RunRead {
    pub id: Uuid,
    pub event_id: Uuid,
    pub event_version: i64,
    pub algorithm_version: String,
    #[serde(serialize_with = "serialize_timestamp")]
    pub created_at: DateTime<Utc>,
    #[serde(serialize_with = "serialize_timestamp")]
    pub expires_at: DateTime<Utc>,
    pub status: RecommendationStatus,
    pub bundles: Vec<BundleRead>,
    pub diagnostics: Diagnostics,
}

fn serialize_timestamp<S: serde::Serializer>(
    value: &DateTime<Utc>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    serializer.serialize_str(&timestamp(*value))
}
