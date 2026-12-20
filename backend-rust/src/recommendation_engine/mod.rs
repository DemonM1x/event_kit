pub mod availability;
pub mod compatibility;
pub mod config;
pub mod eligibility;
mod engine;
mod optimizer;
pub mod pricing;
pub mod requirements;
mod scoring;
pub mod types;

pub use engine::{SearchError, generate};

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum EvaluationError {
    #[error("event duration must be positive")]
    InvalidDuration,
    #[error("event window is outside the supported datetime range")]
    InvalidWindow,
    #[error("offer quantity and billing units must be positive")]
    InvalidQuantity,
    #[error("price must be positive and delivery must be nonnegative")]
    InvalidPrice,
    #[error("calculated amount exceeds PostgreSQL BIGINT")]
    MoneyOverflow,
    #[error("calculated coverage or power exceeds the supported range")]
    QuantityOverflow,
    #[error("duplicate user requirement: {0:?}")]
    DuplicateRequirement(types::RequirementCode),
}
