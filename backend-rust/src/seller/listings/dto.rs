use std::{collections::BTreeSet, ops::RangeInclusive, str::FromStr};

use axum::http::StatusCode;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Map, Value};
use uuid::Uuid;

use crate::{
    error::AppError,
    recommendation_engine::types::{EventFormat, RequirementCode},
    validation::{BodyFields, Invalid, integer, text, timestamp},
};

use super::super::dto::{PublicCompanyRead, city_ids};
use super::repository::Row;

pub(super) use crate::pagination::{Page, Pagination, QueryFields, decimal};

pub(super) const PRICE: RangeInclusive<i64> = 1..=100_000_000_000;
pub(super) const OFFER_KINDS: &[&str] = &["product", "service"];
pub(super) const OFFER_CATEGORIES: &[&str] = &["av", "furniture", "catering"];
const MONEY: RangeInclusive<i64> = 0..=100_000_000_000;
const QUANTITY: RangeInclusive<i64> = 1..=10_000;
const WATTS: RangeInclusive<i64> = 0..=1_000_000;
const MINUTES: RangeInclusive<i64> = 0..=360;

#[derive(Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub(super) enum Status {
    Draft,
    Published,
    Archived,
}

impl Status {
    pub(super) const fn as_str(self) -> &'static str {
        match self {
            Self::Draft => "draft",
            Self::Published => "published",
            Self::Archived => "archived",
        }
    }

    pub(super) fn allows(self, next: Self) -> bool {
        matches!(
            (self, next),
            (Self::Draft, Self::Published | Self::Archived)
                | (Self::Published, Self::Draft | Self::Archived)
        )
    }
}

impl FromStr for Status {
    type Err = Invalid;

    fn from_str(value: &str) -> Result<Self, Self::Err> {
        match value {
            "draft" => Ok(Self::Draft),
            "published" => Ok(Self::Published),
            "archived" => Ok(Self::Archived),
            _ => Err(Invalid::Value),
        }
    }
}

pub(super) fn parse_status(body: &Value) -> Result<Status, AppError> {
    let mut fields = BodyFields::new(body)?;
    let status = fields.read("status", str::parse);
    fields.finish(&["status"], status)
}

pub(super) struct Filters {
    pub pagination: Pagination,
    pub status: Option<Status>,
}

impl Filters {
    pub(super) fn parse(query: Option<&str>) -> Result<Self, AppError> {
        let mut query = QueryFields::new(query);
        let pagination = query.pagination();
        let status = query.read("status", str::parse);
        query.finish(Self { pagination, status })
    }
}

#[derive(Deserialize, Serialize)]
pub(crate) struct Item {
    pub code: String,
    pub quantity: i32,
}

#[derive(Deserialize, Serialize)]
#[serde(transparent)]
pub(crate) struct Items(pub Vec<Item>);

#[derive(Deserialize, Serialize)]
pub(crate) struct Venue {
    pub title: String,
    pub description: String,
    pub city_id: Uuid,
    pub address: String,
    pub capacity: i32,
    pub price_minor: i64,
    pub price_unit: String,
    pub formats: Vec<String>,
    pub included_items: Items,
    pub power_watts: i32,
    pub external_catering_allowed: bool,
    pub setup_buffer_minutes: i32,
    pub teardown_buffer_minutes: i32,
}

#[derive(Deserialize, Serialize)]
pub(super) struct Offer {
    pub title: String,
    pub description: String,
    pub kind: String,
    pub category: String,
    pub city_ids: Vec<Uuid>,
    pub price_minor: i64,
    pub price_unit: String,
    pub quantity_available: i32,
    pub provides: Items,
    pub power_watts: i32,
    pub delivery_minor: i64,
    pub setup_minutes: i32,
    pub teardown_minutes: i32,
}

#[derive(Serialize)]
pub(crate) struct Read<T> {
    pub id: Uuid,
    created_at: String,
    updated_at: String,
    pub version: i64,
    status: Status,
    company: PublicCompanyRead,
    #[serde(flatten)]
    data: T,
}

impl<T> Read<T> {
    pub(super) fn from_row(row: Row<T>, company: PublicCompanyRead) -> Result<Self, AppError>
    where
        T: Write,
    {
        Ok(Self {
            id: row.id,
            created_at: timestamp(row.created_at),
            updated_at: timestamp(row.updated_at),
            version: row.version,
            status: stored_status(&row.status)?,
            company,
            data: row.data.revalidate().map_err(|_| internal_error())?,
        })
    }
}

pub(super) fn stored_status(status: &str) -> Result<Status, AppError> {
    status.parse().map_err(|_| internal_error())
}

pub(super) trait Write: DeserializeOwned + Serialize {
    const CITY_FIELD: &'static str;
    const ID_FIELD: &'static str;

    fn check_fields(body: &Value, required: bool) -> Result<(), AppError>;
    fn cities(&self) -> &[Uuid];
    fn normalize(&mut self);

    fn check_rules(&self) -> Result<(), AppError> {
        Ok(())
    }

    fn parse(body: Value) -> Result<Self, AppError> {
        Self::check_fields(&body, true)?;
        let mut data: Self = serde_json::from_value(body).map_err(|_| internal_error())?;
        data.normalize();
        data.check_rules()?;
        Ok(data)
    }

    fn revalidate(self) -> Result<Self, AppError> {
        Self::parse(serde_json::to_value(self).map_err(|_| internal_error())?)
    }
}

pub(super) struct Patch(Map<String, Value>);

impl Patch {
    pub(super) fn parse<T: Write>(body: Value) -> Result<Self, AppError> {
        if body.as_object().is_none_or(Map::is_empty) {
            return Err(invalid_body());
        }
        T::check_fields(&body, false)?;
        let Value::Object(fields) = body else {
            unreachable!()
        };
        Ok(Self(fields))
    }

    pub(super) fn merge<T: Write>(self, existing: T) -> Result<T, AppError> {
        let Value::Object(mut fields) =
            serde_json::to_value(existing).map_err(|_| internal_error())?
        else {
            return Err(internal_error());
        };
        fields.extend(self.0);
        T::parse(Value::Object(fields))
    }
}

fn internal_error() -> AppError {
    AppError::new(StatusCode::INTERNAL_SERVER_ERROR)
}

fn invalid_body() -> AppError {
    AppError::validation(vec![Invalid::Value.detail("body")])
}

impl Write for Venue {
    const CITY_FIELD: &'static str = "body.city_id";
    const ID_FIELD: &'static str = "path.venue_id";

    fn check_fields(body: &Value, required: bool) -> Result<(), AppError> {
        let mut fields = Checks::new(body, required)?;
        fields.text("title", false, 2..=160);
        fields.text("description", true, 0..=3000);
        fields.field("city_id", |value| {
            value
                .as_str()
                .and_then(|value| Uuid::parse_str(value).ok())
                .map(|_| ())
                .ok_or(Invalid::Value)
        });
        fields.text("address", false, 3..=250);
        fields.integer("capacity", QUANTITY);
        fields.integer("price_minor", PRICE);
        fields.one_of("price_unit", &["hour", "day"]);
        fields.unique_list("formats", 1..=5, |value, field| {
            serde_json::from_value::<EventFormat>(value.clone())
                .map_err(|_| vec![Invalid::Value.detail(&field)])
        });
        fields.items("included_items", 0..=30);
        fields.integer("power_watts", WATTS);
        fields.field("external_catering_allowed", |value| {
            value.as_bool().map(|_| ()).ok_or(Invalid::Value)
        });
        fields.integer("setup_buffer_minutes", MINUTES);
        fields.integer("teardown_buffer_minutes", MINUTES);
        fields.finish()
    }

    fn cities(&self) -> &[Uuid] {
        std::slice::from_ref(&self.city_id)
    }

    fn normalize(&mut self) {
        self.title = self.title.trim().into();
        self.description = self.description.trim().into();
        self.address = self.address.trim().into();
        self.formats.sort_unstable();
        self.included_items
            .0
            .sort_unstable_by(|a, b| a.code.cmp(&b.code));
    }
}

impl Write for Offer {
    const CITY_FIELD: &'static str = "body.city_ids";
    const ID_FIELD: &'static str = "path.offer_id";

    fn check_fields(body: &Value, required: bool) -> Result<(), AppError> {
        let mut fields = Checks::new(body, required)?;
        fields.text("title", false, 2..=160);
        fields.text("description", true, 0..=3000);
        fields.one_of("kind", OFFER_KINDS);
        fields.one_of("category", OFFER_CATEGORIES);
        fields.names.push("city_ids");
        city_ids(&mut fields.body, required);
        fields.integer("price_minor", PRICE);
        fields.one_of("price_unit", &["item", "hour", "day", "person", "flat"]);
        fields.integer("quantity_available", QUANTITY);
        fields.items("provides", 1..=10);
        fields.integer("power_watts", WATTS);
        fields.integer("delivery_minor", MONEY);
        fields.integer("setup_minutes", MINUTES);
        fields.integer("teardown_minutes", MINUTES);
        fields.finish()
    }

    fn cities(&self) -> &[Uuid] {
        &self.city_ids
    }

    fn normalize(&mut self) {
        self.title = self.title.trim().into();
        self.description = self.description.trim().into();
        self.city_ids.sort_unstable();
        self.provides.0.sort_unstable_by(|a, b| a.code.cmp(&b.code));
    }

    fn check_rules(&self) -> Result<(), AppError> {
        let permitted: &[&str] = match self.category.as_str() {
            "av" => &[
                "projector",
                "screen",
                "microphone",
                "sound_system",
                "video_recording",
                "lighting",
            ],
            "furniture" => &["chairs", "tables"],
            "catering" => &["catering"],
            _ => return Err(invalid_body()),
        };
        let items = &self.provides.0;
        for item in items {
            if !permitted.contains(&item.code.as_str()) {
                return Err(invalid_body());
            }
            let unit = match item.code.as_str() {
                "catering" => "person",
                "video_recording" => "hour",
                _ => continue,
            };
            if items.len() != 1
                || item.quantity != 1
                || self.price_unit != unit
                || self.kind != "service"
            {
                return Err(invalid_body());
            }
        }
        if self.price_unit == "person" && self.category != "catering" {
            return Err(invalid_body());
        }
        Ok(())
    }
}

struct Checks<'a> {
    body: BodyFields<'a>,
    required: bool,
    names: Vec<&'static str>,
}

impl<'a> Checks<'a> {
    fn new(body: &'a Value, required: bool) -> Result<Self, AppError> {
        Ok(Self {
            body: BodyFields::new(body)?,
            required,
            names: Vec::new(),
        })
    }

    fn finish(self) -> Result<(), AppError> {
        self.body.finish(&self.names, Some(()))
    }

    fn field(&mut self, name: &'static str, check: impl FnOnce(&Value) -> Result<(), Invalid>) {
        self.names.push(name);
        if self.required {
            self.body.required(name, check);
        } else {
            self.body.optional(name, check);
        }
    }

    fn text(&mut self, name: &'static str, multiline: bool, range: RangeInclusive<usize>) {
        self.field(name, |value| {
            let value = text(value.as_str().ok_or(Invalid::Value)?, multiline)?;
            range
                .contains(&value.chars().count())
                .then_some(())
                .ok_or(Invalid::Range)
        });
    }

    fn one_of(&mut self, name: &'static str, choices: &[&str]) {
        self.field(name, |value| {
            choices
                .contains(&value.as_str().ok_or(Invalid::Value)?)
                .then_some(())
                .ok_or(Invalid::Value)
        });
    }

    fn integer(&mut self, name: &'static str, range: RangeInclusive<i64>) {
        self.field(name, |value| integer(value, range).map(|_| ()));
    }

    fn unique_list<K: Ord>(
        &mut self,
        name: &'static str,
        range: RangeInclusive<usize>,
        key: impl Fn(&Value, String) -> Result<K, Vec<crate::error::ErrorDetail>>,
    ) {
        self.names.push(name);
        let Some(value) = self.body.value(name) else {
            if self.required {
                self.body.error(name, Invalid::Missing);
            }
            return;
        };
        let Some(values) = value.as_array() else {
            self.body.error(name, Invalid::Value);
            return;
        };
        if !range.contains(&values.len()) {
            self.body.error(name, Invalid::Range);
            return;
        }
        let mut seen = BTreeSet::new();
        let mut errors = Vec::new();
        for (index, value) in values.iter().enumerate() {
            match key(value, format!("body.{name}.{index}")) {
                Ok(key) => {
                    seen.insert(key);
                }
                Err(details) => errors.extend(details),
            }
        }
        if errors.is_empty() && seen.len() != values.len() {
            self.body.error(name, Invalid::Value);
        }
        self.body.extend(errors);
    }

    fn items(&mut self, name: &'static str, range: RangeInclusive<usize>) {
        self.unique_list(name, range, |value, field| {
            let mut item = BodyFields::at(value, field).map_err(|detail| vec![detail])?;
            let code = item.required("code", |code| {
                serde_json::from_value::<RequirementCode>(code.clone()).map_err(|_| Invalid::Value)
            });
            item.required("quantity", |value| integer(value, QUANTITY));
            let details = item.details(&["code", "quantity"]);
            if details.is_empty() {
                Ok(code.expect("validated item code"))
            } else {
                Err(details)
            }
        });
    }
}
