use std::collections::BTreeMap;

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use super::{
    EvaluationError,
    availability::{Availability, AvailabilityInterval},
};

macro_rules! reference_enum {
    ($name:ident { $($variant:ident),+ $(,)? }) => {
        #[derive(Clone, Copy, Debug, Deserialize, Eq, Ord, PartialEq, PartialOrd, Serialize)]
        #[serde(rename_all = "snake_case")]
        pub enum $name {
            $($variant),+
        }

        impl $name {
            pub const ALL: &'static [Self] = &[$(Self::$variant),+];
        }
    };
}

reference_enum!(EventType {
    Conference,
    Birthday,
    Corporate
});
reference_enum!(EventFormat {
    Talks,
    Banquet,
    Party,
    Workshop,
    Networking
});
reference_enum!(Category {
    Venue,
    Av,
    Furniture,
    Catering
});
reference_enum!(RequirementCode {
    Chairs,
    Tables,
    Projector,
    Screen,
    Microphone,
    SoundSystem,
    Wifi,
    Catering,
    VideoRecording,
    Lighting,
});

impl EventType {
    pub fn allowed_formats(self) -> &'static [EventFormat] {
        match self {
            Self::Conference => &[
                EventFormat::Talks,
                EventFormat::Workshop,
                EventFormat::Networking,
            ],
            Self::Birthday => &[EventFormat::Banquet, EventFormat::Party],
            Self::Corporate => EventFormat::ALL,
        }
    }
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Priority {
    Required,
    Optional,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ListingStatus {
    Draft,
    Published,
    Archived,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum OfferKind {
    Product,
    Service,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum VenuePriceUnit {
    Hour,
    Day,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum PriceUnit {
    Item,
    Hour,
    Day,
    Person,
    Flat,
}

impl From<VenuePriceUnit> for PriceUnit {
    fn from(unit: VenuePriceUnit) -> Self {
        match unit {
            VenuePriceUnit::Hour => Self::Hour,
            VenuePriceUnit::Day => Self::Day,
        }
    }
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ItemQuantity {
    pub code: RequirementCode,
    pub quantity: u64,
}

pub(super) type Quantities = BTreeMap<RequirementCode, u64>;

pub(super) fn add_quantity(
    quantities: &mut Quantities,
    code: RequirementCode,
    quantity: u64,
) -> Result<(), EvaluationError> {
    let total = quantities.entry(code).or_default();
    *total = total
        .checked_add(quantity)
        .ok_or(EvaluationError::QuantityOverflow)?;
    Ok(())
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct EventRequirementInput {
    pub code: RequirementCode,
    pub priority: Priority,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EventSpec {
    pub id: Uuid,
    pub city_id: Uuid,
    pub event_type: EventType,
    pub format: EventFormat,
    pub starts_at: DateTime<Utc>,
    pub duration_minutes: u32,
    pub guests_count: u32,
    pub budget_minor: i64,
    pub requirements: Vec<EventRequirementInput>,
    pub version: i64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VenueSpec {
    pub id: Uuid,
    pub company_id: Uuid,
    pub city_id: Uuid,
    pub title: String,
    pub capacity: u32,
    pub price_minor: i64,
    pub price_unit: VenuePriceUnit,
    pub formats: Vec<EventFormat>,
    pub included_items: Vec<ItemQuantity>,
    pub power_watts: u64,
    pub external_catering_allowed: bool,
    pub setup_buffer_minutes: u32,
    pub teardown_buffer_minutes: u32,
    pub status: ListingStatus,
    pub availability_intervals: Vec<AvailabilityInterval>,
    pub version: i64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OfferSpec {
    pub id: Uuid,
    pub company_id: Uuid,
    pub title: String,
    pub kind: OfferKind,
    pub category: Category,
    pub city_ids: Vec<Uuid>,
    pub price_minor: i64,
    pub price_unit: PriceUnit,
    pub quantity_available: u64,
    pub provides: Vec<ItemQuantity>,
    pub power_watts: u64,
    pub delivery_minor: i64,
    pub setup_minutes: u32,
    pub teardown_minutes: u32,
    pub status: ListingStatus,
    pub availability_intervals: Vec<AvailabilityInterval>,
    pub version: i64,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct Requirement {
    pub code: RequirementCode,
    pub quantity: u64,
    pub priority: Priority,
    pub reason_codes: Vec<String>,
    pub explanations: Vec<String>,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct VenueRequirementBreakdown {
    pub code: RequirementCode,
    pub quantity_required: u64,
    pub priority: Priority,
    pub quantity_included: u64,
    pub quantity_missing: u64,
    pub reason_codes: Vec<String>,
    pub explanations: Vec<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RejectionReason {
    VenueNotPublished,
    CityMismatch,
    CapacityExceeded,
    FormatNotSupported,
    VenueUnavailable,
    BudgetExceeded,
    WifiRequiredMissing,
    OfferNotPublished,
    OfferCityMismatch,
    WifiOfferNotAllowed,
    ExternalCateringForbidden,
    InsufficientVenueBuffers,
    OfferUnavailable,
    DuplicateOffer,
    InvalidQuantity,
    OfferNotFound,
    OfferMismatch,
    InsufficientStock,
    PowerLimitExceeded,
    UnnecessaryOffer,
    ExcessOfferQuantity,
    RequiredDeficitUnfulfilled,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct VenueEvaluation {
    pub eligible: bool,
    pub reason_codes: Vec<RejectionReason>,
    pub requirements: Vec<VenueRequirementBreakdown>,
    pub availability: Availability,
    pub venue_cost_minor: i64,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct OfferEligibility {
    pub eligible: bool,
    pub reason_codes: Vec<RejectionReason>,
    pub availability: Availability,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct OfferSelection {
    pub offer_id: Uuid,
    pub quantity: i64,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ListingType {
    Venue,
    Offer,
}

#[derive(Debug, Deserialize, PartialEq, Eq, Serialize)]
pub struct CostLine {
    pub listing_type: ListingType,
    pub listing_id: Uuid,
    pub company_id: Uuid,
    pub title: String,
    pub quantity: u64,
    pub price_unit: PriceUnit,
    pub unit_price_minor: i64,
    pub billing_units: u32,
    pub delivery_minor: i64,
    pub total_minor: i64,
    pub coverage: Vec<ItemQuantity>,
    pub availability: Availability,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct BundleEvaluation {
    pub eligible: bool,
    pub reason_codes: Vec<RejectionReason>,
    pub coverage: Vec<ItemQuantity>,
    pub unfulfilled_optional: Vec<ItemQuantity>,
    pub total_minor: i64,
    pub supplier_count: usize,
    pub availability: Availability,
    pub lines: Vec<CostLine>,
    pub budget_reserve_minor: i64,
    pub requirements: Vec<VenueRequirementBreakdown>,
    pub explanations: Vec<String>,
}

pub struct RecommendationInput<'a> {
    pub event: &'a EventSpec,
    pub venues: &'a [VenueSpec],
    pub offers: &'a [OfferSpec],
    pub selected_venue_id: Option<Uuid>,
    pub max_bundles: usize,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum BundleStrategy {
    Cheapest,
    Balanced,
    FewerSuppliers,
}

impl BundleStrategy {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::Cheapest => "cheapest",
            Self::Balanced => "balanced",
            Self::FewerSuppliers => "fewer_suppliers",
        }
    }
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct RecommendationBundle {
    pub venue_id: Uuid,
    pub strategy: BundleStrategy,
    pub score: u8,
    pub requirements: Vec<VenueRequirementBreakdown>,
    pub lines: Vec<CostLine>,
    pub unfulfilled_optional: Vec<ItemQuantity>,
    pub total_minor: i64,
    pub budget_reserve_minor: i64,
    pub supplier_count: usize,
    pub availability: Availability,
    pub explanations: Vec<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum DiagnosticReason {
    NoVenue,
    NoCompatibleOffers,
    BudgetExceeded,
    AvailabilityUnknown,
    SearchLimit,
}

impl DiagnosticReason {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::NoVenue => "NO_VENUE",
            Self::NoCompatibleOffers => "NO_COMPATIBLE_OFFERS",
            Self::BudgetExceeded => "BUDGET_EXCEEDED",
            Self::AvailabilityUnknown => "AVAILABILITY_UNKNOWN",
            Self::SearchLimit => "SEARCH_LIMIT",
        }
    }
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct RecommendationDiagnostics {
    pub eligible_venues: usize,
    pub reason_codes: Vec<DiagnosticReason>,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum RecommendationStatus {
    Ok,
    NoMatch,
}

impl RecommendationStatus {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::Ok => "ok",
            Self::NoMatch => "no_match",
        }
    }
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct RecommendationResult {
    pub algorithm_version: String,
    pub config_fingerprint: String,
    pub status: RecommendationStatus,
    pub bundles: Vec<RecommendationBundle>,
    pub diagnostics: RecommendationDiagnostics,
}
