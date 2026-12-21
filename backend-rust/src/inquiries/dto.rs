use serde::{Deserialize, Serialize};
use serde_json::Value;
use uuid::Uuid;

use crate::{
    error::AppError,
    pagination::{Pagination, QueryFields},
    recommendation_engine::types::CostLine,
    validation::{BodyFields, Invalid, email, nullable_phone, person_name, text},
};

#[derive(Serialize)]
pub(super) struct Create {
    // Canonical key order for cross-backend idempotency.
    pub bundle_id: Uuid,
    pub contact_email: String,
    pub contact_name: String,
    pub contact_phone: Option<String>,
    pub message: String,
    pub run_id: Uuid,
}

impl Create {
    pub fn parse(body: &Value) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(body)?;
        let run_id = fields.read("run_id", uuid);
        let bundle_id = fields.read("bundle_id", uuid);
        let contact_name = fields.read("contact_name", person_name);
        let contact_email = fields.read("contact_email", |value| email(value, false));
        let contact_phone = fields.optional("contact_phone", nullable_phone).flatten();
        let message = fields.optional("message", message).unwrap_or_default();
        let data = (|| {
            Some(Self {
                bundle_id: bundle_id?,
                contact_email: contact_email?,
                contact_name: contact_name?,
                contact_phone,
                message,
                run_id: run_id?,
            })
        })();
        fields.finish(
            &[
                "run_id",
                "bundle_id",
                "contact_name",
                "contact_email",
                "contact_phone",
                "message",
            ],
            data,
        )
    }
}

fn uuid(value: &str) -> Result<Uuid, Invalid> {
    Uuid::parse_str(value).map_err(|_| Invalid::Value)
}

fn message(value: &Value) -> Result<String, Invalid> {
    let value = text(value.as_str().ok_or(Invalid::Value)?, true)?;
    if value.chars().count() > 1000 {
        return Err(Invalid::Range);
    }
    Ok(value.into())
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(super) enum Status {
    Pending,
    Partial,
    Accepted,
    Rejected,
    Cancelled,
}

impl Status {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Pending => "pending",
            Self::Partial => "partial",
            Self::Accepted => "accepted",
            Self::Rejected => "rejected",
            Self::Cancelled => "cancelled",
        }
    }

    fn parse(value: &str) -> Result<Self, Invalid> {
        match value {
            "pending" => Ok(Self::Pending),
            "partial" => Ok(Self::Partial),
            "accepted" => Ok(Self::Accepted),
            "rejected" => Ok(Self::Rejected),
            "cancelled" => Ok(Self::Cancelled),
            _ => Err(Invalid::Value),
        }
    }
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(super) enum ItemStatus {
    Pending,
    Accepted,
    Rejected,
    Cancelled,
}

#[derive(Deserialize, Serialize)]
pub(super) enum Currency {
    #[serde(rename = "RUB")]
    Rub,
}

pub(super) struct Filters {
    pub pagination: Pagination,
    pub status: Option<Status>,
}

impl Filters {
    pub fn parse(query: Option<&str>) -> Result<Self, AppError> {
        let mut query = QueryFields::new(query);
        let pagination = query.pagination();
        let status = query.read("status", Status::parse);
        query.finish(Self { pagination, status })
    }
}

#[derive(Deserialize, Serialize)]
pub(super) struct Read {
    pub id: Uuid,
    pub event_id: Uuid,
    pub bundle_id: Uuid,
    pub status: Status,
    pub created_at: String,
    pub updated_at: String,
    pub version: i64,
    pub total_minor: i64,
    pub currency: Currency,
    pub items: Vec<ItemRead>,
}

#[derive(Deserialize, Serialize)]
pub(super) struct ItemRead {
    pub id: Uuid,
    pub company_id: Uuid,
    pub status: ItemStatus,
    pub lines: Vec<CostLine>,
    pub response_message: Option<String>,
    pub version: i64,
    pub updated_at: String,
}
