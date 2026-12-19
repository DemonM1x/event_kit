mod dto;
pub(crate) mod http;
mod repository;
mod service;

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
struct EventKey {
    customer_id: Uuid,
    event_id: Uuid,
}
