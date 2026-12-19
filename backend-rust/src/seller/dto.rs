use std::collections::HashSet;

use serde::Serialize;
use serde_json::{Map, Value};
use uuid::Uuid;

use crate::{
    error::AppError,
    validation::{BodyFields, Invalid, email, text, timestamp},
};

use super::{Company, CompanyChanges, CompanyData};

const COMPANY_FIELDS: &[&str] = &[
    "name",
    "description",
    "contact_email",
    "contact_phone",
    "city_ids",
];

#[derive(Clone, Serialize)]
pub(super) struct PublicCompanyRead {
    pub(super) id: Uuid,
    pub(super) name: String,
    pub(super) description: String,
    pub(super) city_ids: Vec<Uuid>,
}

impl From<Company> for PublicCompanyRead {
    fn from(company: Company) -> Self {
        Self {
            id: company.id,
            name: company.data.name,
            description: company.data.description,
            city_ids: company.data.city_ids,
        }
    }
}

#[derive(Serialize)]
pub(super) struct CompanyRead {
    #[serde(flatten)]
    company: PublicCompanyRead,
    created_at: String,
    updated_at: String,
    version: i64,
    contact_email: String,
    contact_phone: Option<String>,
}

impl From<Company> for CompanyRead {
    fn from(company: Company) -> Self {
        Self {
            company: PublicCompanyRead {
                id: company.id,
                name: company.data.name,
                description: company.data.description,
                city_ids: company.data.city_ids,
            },
            created_at: timestamp(company.created_at),
            updated_at: timestamp(company.updated_at),
            version: company.version,
            contact_email: company.data.contact_email,
            contact_phone: company.data.contact_phone,
        }
    }
}

pub(super) fn parse_company(body: &Value) -> Result<CompanyData, AppError> {
    let mut fields = BodyFields::new(body)?;
    let name = fields.read("name", name);
    let description = fields.read("description", description);
    let contact_email = fields.read("contact_email", contact_email);
    let contact_phone = fields.optional("contact_phone", nullable_phone).flatten();
    let city_ids = city_ids(&mut fields, true);
    fields.finish(
        COMPANY_FIELDS,
        name.zip(description).zip(contact_email.zip(city_ids)).map(
            |((name, description), (contact_email, city_ids))| CompanyData {
                name,
                description,
                contact_email,
                contact_phone,
                city_ids,
            },
        ),
    )
}

pub(super) fn parse_patch(body: &Value) -> Result<CompanyChanges, AppError> {
    let mut fields = BodyFields::new(body)?;
    if body.as_object().is_some_and(Map::is_empty) {
        return Err(AppError::validation(vec![Invalid::Value.detail("body")]));
    }
    let name = fields.optional("name", |value| name(string(value)?));
    let description = fields.optional("description", |value| description(string(value)?));
    let contact_email = fields.optional("contact_email", |value| contact_email(string(value)?));
    let contact_phone = fields.optional("contact_phone", nullable_phone);
    let city_ids = city_ids(&mut fields, false);
    fields.finish(
        COMPANY_FIELDS,
        Some(CompanyChanges {
            name,
            description,
            contact_email,
            contact_phone,
            city_ids,
        }),
    )
}

pub(super) fn normalize_company(mut data: CompanyData) -> Result<CompanyData, AppError> {
    let mut details = Vec::new();
    for (field, value, check) in [
        ("body.name", &mut data.name, name as fn(&str) -> _),
        ("body.description", &mut data.description, description),
        ("body.contact_email", &mut data.contact_email, contact_email),
    ] {
        match check(value) {
            Ok(normalized) => *value = normalized,
            Err(error) => details.push(error.detail(field)),
        }
    }
    if let Some(value) = &mut data.contact_phone {
        match phone(value) {
            Ok(normalized) => *value = normalized,
            Err(error) => details.push(error.detail("body.contact_phone")),
        }
    }
    if let Err(error) = unique_city_ids(&data.city_ids) {
        details.push(error.detail("body.city_ids"));
    }
    if !details.is_empty() {
        return Err(AppError::validation(details));
    }
    data.city_ids.sort_unstable();
    Ok(data)
}

fn string(value: &Value) -> Result<&str, Invalid> {
    value.as_str().ok_or(Invalid::Value)
}

fn name(value: &str) -> Result<String, Invalid> {
    let value = text(value, false)?;
    if !(2..=160).contains(&value.chars().count()) {
        return Err(Invalid::Range);
    }
    Ok(value.into())
}

fn description(value: &str) -> Result<String, Invalid> {
    let value = text(value, true)?;
    if value.chars().count() > 3000 {
        return Err(Invalid::Range);
    }
    Ok(value.into())
}

fn contact_email(value: &str) -> Result<String, Invalid> {
    email(value, false)
}

fn nullable_phone(value: &Value) -> Result<Option<String>, Invalid> {
    if value.is_null() {
        return Ok(None);
    }
    phone(string(value)?).map(Some)
}

fn phone(value: &str) -> Result<String, Invalid> {
    let value = text(value, false)?;
    if value.chars().count() > 32 {
        return Err(Invalid::Range);
    }
    match value.as_bytes() {
        [b'+', b'1'..=b'9', digits @ ..]
            if (1..=14).contains(&digits.len()) && digits.iter().all(u8::is_ascii_digit) =>
        {
            Ok(value.into())
        }
        _ => Err(Invalid::Value),
    }
}

pub(super) fn city_ids(fields: &mut BodyFields<'_>, required: bool) -> Option<Vec<Uuid>> {
    let Some(value) = fields.value("city_ids") else {
        if required {
            fields.error("city_ids", Invalid::Missing);
        }
        return None;
    };
    let Some(values) = value.as_array() else {
        fields.error("city_ids", Invalid::Value);
        return None;
    };
    if !(1..=20).contains(&values.len()) {
        fields.error("city_ids", Invalid::Range);
        return None;
    }
    let mut ids = Vec::with_capacity(values.len());
    for (index, value) in values.iter().enumerate() {
        match value.as_str().and_then(|value| Uuid::parse_str(value).ok()) {
            Some(id) => ids.push(id),
            None => fields.error(&format!("city_ids.{index}"), Invalid::Value),
        }
    }
    if ids.len() != values.len() {
        return None;
    }
    if let Err(error) = unique_city_ids(&ids) {
        fields.error("city_ids", error);
        return None;
    }
    ids.sort_unstable();
    Some(ids)
}

fn unique_city_ids(ids: &[Uuid]) -> Result<(), Invalid> {
    if !(1..=20).contains(&ids.len()) {
        return Err(Invalid::Range);
    }
    if ids.iter().collect::<HashSet<_>>().len() != ids.len() {
        return Err(Invalid::Value);
    }
    Ok(())
}
