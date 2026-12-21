pub(crate) mod dto;
pub(crate) mod http;
pub(crate) mod repository;
pub(crate) mod service;

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use sqlx::FromRow;
use uuid::Uuid;

#[derive(Deserialize, Serialize)]
struct Requirement {
    code: String,
    priority: Priority,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum Priority {
    Required,
    Optional,
}

impl Priority {
    fn as_str(self) -> &'static str {
        match self {
            Self::Required => "required",
            Self::Optional => "optional",
        }
    }
}

#[derive(FromRow)]
struct EventData {
    title: String,
    city_id: Uuid,
    event_type: String,
    format: String,
    starts_at: DateTime<Utc>,
    duration_minutes: i32,
    guests_count: i32,
    budget_minor: i64,
    #[sqlx(json)]
    requirements: Vec<Requirement>,
}

#[derive(Clone, Copy)]
pub(crate) struct EventKey {
    pub(crate) customer_id: Uuid,
    pub(crate) event_id: Uuid,
}
