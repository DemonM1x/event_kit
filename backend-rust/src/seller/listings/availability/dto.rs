use chrono::TimeDelta;
use serde::Serialize;
use serde_json::Value;
use uuid::Uuid;

use crate::{
    error::AppError,
    recommendation_engine::availability::{AvailabilityInterval, IntervalStatus},
    validation::{BodyFields, Invalid, parse_timestamp, timestamp},
};

use super::repository::Row;

pub(super) fn parse_interval(body: &Value) -> Result<AvailabilityInterval, AppError> {
    let mut fields = BodyFields::new(body)?;
    let starts_at = fields.read("starts_at", parse_timestamp);
    let ends_at = fields.read("ends_at", parse_timestamp);
    let status = fields.read("status", |value| {
        IntervalStatus::parse(value).ok_or(Invalid::Value)
    });
    let (starts_at, ends_at, status) = fields.finish(
        &["starts_at", "ends_at", "status"],
        starts_at
            .zip(ends_at)
            .zip(status)
            .map(|((start, end), status)| (start, end, status)),
    )?;
    let duration = ends_at - starts_at;
    if duration <= TimeDelta::zero() || duration > TimeDelta::days(366) {
        return Err(AppError::validation(vec![Invalid::Value.detail("body")]));
    }

    Ok(AvailabilityInterval {
        starts_at,
        ends_at,
        status,
    })
}

#[derive(Serialize)]
pub(super) struct Read {
    id: Uuid,
    created_at: String,
    updated_at: String,
    version: i64,
    starts_at: String,
    ends_at: String,
    status: String,
}

impl From<Row> for Read {
    fn from(row: Row) -> Self {
        Self {
            id: row.id,
            created_at: timestamp(row.created_at),
            updated_at: timestamp(row.updated_at),
            version: row.version,
            starts_at: timestamp(row.starts_at),
            ends_at: timestamp(row.ends_at),
            status: row.status,
        }
    }
}
