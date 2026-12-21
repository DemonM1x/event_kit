use std::collections::BTreeSet;

use axum::http::StatusCode;
use chrono::{DateTime, TimeDelta, Utc};
use serde::{
    Serialize,
    de::{DeserializeOwned, value::StrDeserializer},
};
use serde_json::Value;
use uuid::Uuid;

use crate::{
    error::{AppError, ErrorDetail},
    recommendation_engine::types::{EventFormat, EventType, RequirementCode},
    validation::{BodyFields, Invalid, integer, parse_timestamp, text, timestamp},
};

use super::{EventData, Requirement, repository::Row};

const FIELDS: &[&str] = &[
    "title",
    "city_id",
    "event_type",
    "format",
    "starts_at",
    "duration_minutes",
    "guests_count",
    "budget_minor",
    "requirements",
];

pub(super) struct Changes {
    title: Option<String>,
    city_id: Option<Uuid>,
    event_type: Option<String>,
    format: Option<String>,
    starts_at: Option<DateTime<Utc>>,
    duration_minutes: Option<i32>,
    guests_count: Option<i32>,
    budget_minor: Option<i64>,
    requirements: Option<Vec<Requirement>>,
}

impl Changes {
    pub(super) fn write(body: &Value) -> Result<EventData, AppError> {
        let Self {
            title: Some(title),
            city_id: Some(city_id),
            event_type: Some(event_type),
            format: Some(format),
            starts_at: Some(starts_at),
            duration_minutes: Some(duration_minutes),
            guests_count: Some(guests_count),
            budget_minor: Some(budget_minor),
            requirements: Some(requirements),
        } = Self::parse(body, true)?
        else {
            unreachable!("all write fields were validated");
        };
        validate(EventData {
            title,
            city_id,
            event_type,
            format,
            starts_at,
            duration_minutes,
            guests_count,
            budget_minor,
            requirements,
        })
    }

    pub(super) fn patch(body: &Value) -> Result<Self, AppError> {
        if body.as_object().is_some_and(|object| object.is_empty()) {
            return Err(invalid_body());
        }
        Self::parse(body, false)
    }

    pub(super) fn replaces_requirements(&self) -> bool {
        self.requirements.is_some()
    }

    pub(super) fn merge(self, current: EventData) -> Result<EventData, AppError> {
        validate(EventData {
            title: self.title.unwrap_or(current.title),
            city_id: self.city_id.unwrap_or(current.city_id),
            event_type: self.event_type.unwrap_or(current.event_type),
            format: self.format.unwrap_or(current.format),
            starts_at: self.starts_at.unwrap_or(current.starts_at),
            duration_minutes: self.duration_minutes.unwrap_or(current.duration_minutes),
            guests_count: self.guests_count.unwrap_or(current.guests_count),
            budget_minor: self.budget_minor.unwrap_or(current.budget_minor),
            requirements: self.requirements.unwrap_or(current.requirements),
        })
    }

    fn parse(body: &Value, required: bool) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(body)?;
        let title = field(&mut fields, required, "title", |value| {
            normalize_title(string(value)?).map(str::to_owned)
        });
        let city_id = field(&mut fields, required, "city_id", |value| {
            Uuid::parse_str(string(value)?).map_err(|_| Invalid::Value)
        });
        let event_type = field(
            &mut fields,
            required,
            "event_type",
            enum_string::<EventType>,
        );
        let format = field(&mut fields, required, "format", enum_string::<EventFormat>);
        let starts_at = field(&mut fields, required, "starts_at", |value| {
            parse_timestamp(string(value)?)
        });
        let duration_minutes = field(&mut fields, required, "duration_minutes", |value| {
            if value.as_i64().is_some_and(|minutes| minutes % 30 != 0) {
                return Err(Invalid::Value);
            }
            integer(value, 60..=1440).map(|minutes| minutes as i32)
        });
        let guests_count = field(&mut fields, required, "guests_count", |value| {
            integer(value, 1..=1000).map(|count| count as i32)
        });
        let budget_minor = field(&mut fields, required, "budget_minor", |value| {
            integer(value, 1..=100_000_000_000)
        });
        let requirements = requirements(&mut fields, required);
        fields.finish(
            FIELDS,
            Some(Self {
                title,
                city_id,
                event_type,
                format,
                starts_at,
                duration_minutes,
                guests_count,
                budget_minor,
                requirements,
            }),
        )
    }
}

fn field<'a, T>(
    fields: &mut BodyFields<'a>,
    required: bool,
    name: &str,
    check: impl FnOnce(&'a Value) -> Result<T, Invalid>,
) -> Option<T> {
    if required {
        fields.required(name, check)
    } else {
        fields.optional(name, check)
    }
}

fn normalize_title(title: &str) -> Result<&str, Invalid> {
    let title = text(title, false)?;
    (2..=120)
        .contains(&title.chars().count())
        .then_some(title)
        .ok_or(Invalid::Range)
}

fn string(value: &Value) -> Result<&str, Invalid> {
    value.as_str().ok_or(Invalid::Value)
}

fn parse_enum<T: DeserializeOwned>(value: &str) -> Result<T, Invalid> {
    T::deserialize(StrDeserializer::<serde::de::value::Error>::new(value))
        .map_err(|_| Invalid::Value)
}

fn enum_string<T: DeserializeOwned>(value: &Value) -> Result<String, Invalid> {
    let value = string(value)?;
    parse_enum::<T>(value)?;
    Ok(value.into())
}

fn requirements(fields: &mut BodyFields<'_>, required: bool) -> Option<Vec<Requirement>> {
    let array = field(fields, required, "requirements", |value| {
        let array = value.as_array().ok_or(Invalid::Value)?;
        (array.len() <= 20).then_some(array).ok_or(Invalid::Range)
    })?;
    let mut items = Vec::with_capacity(array.len());
    for (index, value) in array.iter().enumerate() {
        match requirement(value, format!("body.requirements.{index}")) {
            Ok(item) => items.push(item),
            Err(errors) => fields.extend(errors),
        }
    }
    Some(items)
}

fn requirement(value: &Value, prefix: String) -> Result<Requirement, Vec<ErrorDetail>> {
    let mut fields = BodyFields::at(value, prefix).map_err(|detail| vec![detail])?;
    let code = fields.required("code", enum_string::<RequirementCode>);
    let priority = fields.read("priority", parse_enum);
    let errors = fields.details(&["code", "priority"]);
    match (code, priority) {
        (Some(code), Some(priority)) if errors.is_empty() => Ok(Requirement { code, priority }),
        _ => Err(errors),
    }
}

fn validate(mut data: EventData) -> Result<EventData, AppError> {
    let title = normalize_title(&data.title)
        .map_err(|invalid| AppError::validation(vec![invalid.detail("body.title")]))?;
    if title.len() != data.title.len() {
        data.title = title.into();
    }
    let kind: EventType = parse_enum(&data.event_type).map_err(|_| invalid_body())?;
    let format: EventFormat = parse_enum(&data.format).map_err(|_| invalid_body())?;
    let mut codes = BTreeSet::new();
    if !kind.allowed_formats().contains(&format)
        || data
            .requirements
            .iter()
            .any(|item| !codes.insert(&item.code))
    {
        return Err(invalid_body());
    }
    Ok(data)
}

fn invalid_body() -> AppError {
    AppError::validation(vec![Invalid::Value.detail("body")])
}

#[derive(Serialize)]
pub(crate) struct Read {
    id: Uuid,
    created_at: String,
    updated_at: String,
    pub version: i64,
    title: String,
    city_id: Uuid,
    event_type: String,
    format: String,
    starts_at: String,
    ends_at: String,
    duration_minutes: i32,
    guests_count: i32,
    budget_minor: i64,
    requirements: Vec<Requirement>,
}

impl TryFrom<Row> for Read {
    type Error = AppError;

    fn try_from(row: Row) -> Result<Self, AppError> {
        let EventData {
            title,
            city_id,
            event_type,
            format,
            starts_at,
            duration_minutes,
            guests_count,
            budget_minor,
            requirements,
        } = row.data;
        let title = normalize_title(&title)
            .map_err(|_| AppError::new(StatusCode::INTERNAL_SERVER_ERROR))?;
        let ends_at = starts_at + TimeDelta::minutes(i64::from(duration_minutes));
        Ok(Self {
            id: row.id,
            created_at: timestamp(row.created_at),
            updated_at: timestamp(row.updated_at),
            version: row.version,
            title: title.into(),
            city_id,
            event_type,
            format,
            starts_at: timestamp(starts_at),
            ends_at: timestamp(ends_at),
            duration_minutes,
            guests_count,
            budget_minor,
            requirements,
        })
    }
}
