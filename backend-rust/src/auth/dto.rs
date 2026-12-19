use std::{collections::HashSet, sync::LazyLock};

use chrono::SecondsFormat;
use serde::Serialize;
use serde_json::{Map, Value};
use unicode_normalization::UnicodeNormalization;
use unicode_properties::{GeneralCategoryGroup, UnicodeGeneralCategory};
use uuid::Uuid;

use crate::error::{AppError, ErrorDetail};

use super::{Role, repository::User};

pub(super) struct Registration {
    pub(super) name: String,
    pub(super) email: String,
    pub(super) password: String,
    pub(super) role: Role,
}

pub(super) struct Login {
    pub(super) email: String,
    pub(super) password: String,
}

pub(super) struct ProfilePatch {
    pub(super) name: String,
}

#[derive(Serialize)]
pub(super) struct UserRead {
    id: Uuid,
    name: String,
    email: String,
    role: Role,
    created_at: String,
}

impl From<User> for UserRead {
    fn from(user: User) -> Self {
        let precision = if user.created_at.timestamp_subsec_micros() == 0 {
            SecondsFormat::Secs
        } else {
            SecondsFormat::Micros
        };
        Self {
            id: user.id,
            name: user.name,
            email: user.email,
            role: user.role,
            created_at: user.created_at.to_rfc3339_opts(precision, true),
        }
    }
}

#[derive(Serialize)]
pub(super) struct AuthResponse {
    pub(super) access_token: String,
    pub(super) token_type: &'static str,
    pub(super) expires_in: u32,
    pub(super) user: UserRead,
}

struct BodyFields<'a> {
    object: &'a Map<String, Value>,
    errors: Vec<ErrorDetail>,
}

#[derive(Clone, Copy)]
enum Invalid {
    Missing,
    Value,
    Range,
    Extra,
}

impl Invalid {
    fn detail(self, field: &str) -> ErrorDetail {
        let (code, message) = match self {
            Self::Missing => ("REQUIRED", "Обязательное поле"),
            Self::Value => ("INVALID_VALUE", "Недопустимое значение"),
            Self::Range => ("OUT_OF_RANGE", "Значение вне допустимого диапазона"),
            Self::Extra => ("UNKNOWN_FIELD", "Неподдерживаемое поле"),
        };
        ErrorDetail {
            field: field.into(),
            code,
            message,
        }
    }
}

impl<'a> BodyFields<'a> {
    fn new(body: &'a Value) -> Result<Self, AppError> {
        let object = body
            .as_object()
            .ok_or_else(|| AppError::validation(vec![Invalid::Value.detail("body")]))?;
        Ok(Self {
            object,
            errors: Vec::new(),
        })
    }

    fn read<T>(
        &mut self,
        field: &str,
        check: impl FnOnce(&str) -> Result<T, Invalid>,
    ) -> Option<T> {
        let parsed = self
            .object
            .get(field)
            .ok_or(Invalid::Missing)
            .and_then(|value| value.as_str().ok_or(Invalid::Value))
            .and_then(check);
        match parsed {
            Ok(value) => Some(value),
            Err(error) => {
                self.errors.push(error.detail(&format!("body.{field}")));
                None
            }
        }
    }

    fn finish<T>(mut self, fields: &[&str], data: Option<T>) -> Result<T, AppError> {
        for key in self.object.keys() {
            if !fields.contains(&key.as_str()) {
                self.errors.push(Invalid::Extra.detail("body"));
            }
        }
        match data {
            Some(data) if self.errors.is_empty() => Ok(data),
            _ => Err(AppError::validation(self.errors)),
        }
    }
}

impl Registration {
    pub(super) fn parse(body: Value) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(&body)?;
        let name = fields.read("name", name);
        let email = fields.read("email", |value| email(value, true));
        let password = fields.read("password", |value| password(value, 8));
        let role = fields.read("role", |value| Role::parse(value).ok_or(Invalid::Value));
        fields.finish(
            &["name", "email", "password", "role"],
            name.zip(email)
                .zip(password.zip(role))
                .map(|((name, email), (password, role))| Self {
                    name,
                    email,
                    password,
                    role,
                }),
        )
    }
}

impl Login {
    pub(super) fn parse(body: Value) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(&body)?;
        let email = fields.read("email", |value| email(value, false));
        let password = fields.read("password", |value| password(value, 1));
        fields.finish(
            &["email", "password"],
            email
                .zip(password)
                .map(|(email, password)| Self { email, password }),
        )
    }
}

impl ProfilePatch {
    pub(super) fn parse(body: Value) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(&body)?;
        let name = fields.read("name", name);
        fields.finish(&["name"], name.map(|name| Self { name }))
    }
}

fn text(value: &str) -> Result<&str, Invalid> {
    if value.chars().any(char::is_control) {
        return Err(Invalid::Value);
    }
    Ok(value.trim())
}

fn name(value: &str) -> Result<String, Invalid> {
    let value = text(value)?;
    if !(2..=100).contains(&value.chars().count()) {
        return Err(Invalid::Range);
    }
    Ok(value.into())
}

fn password(value: &str, min: usize) -> Result<String, Invalid> {
    if !(min..=128).contains(&value.chars().count()) {
        return Err(Invalid::Range);
    }
    if value.len() > 512 || value.chars().any(char::is_control) {
        return Err(Invalid::Value);
    }
    Ok(value.into())
}

// Use the Python reference's offline allowlist for registration.
static EMAIL_TLDS: LazyLock<HashSet<&'static str>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../backend/app/schemas/email_tlds.json"))
        .expect("valid email TLD reference")
});

fn email(value: &str, registration: bool) -> Result<String, Invalid> {
    let source = text(value)?.to_lowercase();
    let (local, domain) = source.split_once('@').ok_or(Invalid::Value)?;
    let local: String = local.nfc().collect();
    if source.len() > 254
        || !valid_local_part(&local)
        || !domain
            .chars()
            .enumerate()
            .all(|(index, ch)| safe_email_character(index, ch))
    {
        return Err(Invalid::Value);
    }
    let ascii = idna::domain_to_ascii_strict(domain).map_err(|_| Invalid::Value)?;
    let (base, tld) = ascii.rsplit_once('.').ok_or(Invalid::Value)?;
    if base.is_empty()
        || !tld.as_bytes().last().is_some_and(u8::is_ascii_alphabetic)
        || ascii
            .split('.')
            .any(|label| label.is_empty() || label.starts_with('-') || label.ends_with('-'))
        || ["arpa", "invalid", "local", "localhost", "onion", "test"].contains(&tld)
        || (registration && !EMAIL_TLDS.contains(tld))
        || local.len() + 1 + ascii.len() > 254
    {
        return Err(Invalid::Value);
    }
    let (domain, status) = idna::domain_to_unicode(&ascii);
    status.map_err(|_| Invalid::Value)?;
    let normalized = format!("{local}@{domain}");
    if normalized.len() > 254 {
        return Err(Invalid::Value);
    }
    Ok(normalized)
}

fn valid_local_part(local: &str) -> bool {
    !local.is_empty()
        && !local.starts_with('.')
        && !local.ends_with('.')
        && !local.contains("..")
        && local.chars().enumerate().all(|(index, ch)| {
            if ch.is_ascii() {
                ch.is_ascii_alphanumeric() || "!#$%&'*+-/=?^_`{|}~.".contains(ch)
            } else {
                safe_email_character(index, ch)
            }
        })
}

fn safe_email_character(index: usize, ch: char) -> bool {
    match ch.general_category_group() {
        GeneralCategoryGroup::Other | GeneralCategoryGroup::Separator => false,
        GeneralCategoryGroup::Mark => index != 0,
        _ => true,
    }
}
