mod dto;
pub(crate) mod http;
mod listings;
pub(crate) mod reference;
mod repository;
mod service;

pub(crate) use listings::catalog::{PublicVenue, recommendation_venues};
pub(crate) use service::require_company_id;

use chrono::{DateTime, Utc};
use uuid::Uuid;

struct CompanyData {
    name: String,
    description: String,
    contact_email: String,
    contact_phone: Option<String>,
    city_ids: Vec<Uuid>,
}

struct CompanyChanges {
    name: Option<String>,
    description: Option<String>,
    contact_email: Option<String>,
    contact_phone: Option<Option<String>>,
    city_ids: Option<Vec<Uuid>>,
}

struct Company {
    id: Uuid,
    created_at: DateTime<Utc>,
    updated_at: DateTime<Utc>,
    version: i64,
    data: CompanyData,
}

struct City {
    id: Uuid,
    name: String,
    timezone: String,
}
