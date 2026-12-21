use std::{collections::HashSet, ops::RangeInclusive, sync::LazyLock};

use chrono::{DateTime, Datelike, Timelike, Utc};
use serde_json::{Map, Value};
use unicode_normalization::UnicodeNormalization;
use unicode_properties::{GeneralCategoryGroup, UnicodeGeneralCategory};

use crate::error::{AppError, ErrorDetail};
pub(crate) struct BodyFields<'a> {
    object: &'a Map<String, Value>,
    prefix: String,
    errors: Vec<ErrorDetail>,
}

#[derive(Clone, Copy)]
pub(crate) enum Invalid {
    Missing,
    Value,
    Range,
    Extra,
}

impl Invalid {
    pub(crate) fn detail(self, field: &str) -> ErrorDetail {
        let (code, message) = match self {
            Self::Missing => ("REQUIRED", "Обязательное поле"),
            Self::Value => ("INVALID_VALUE", "Недопустимое значение"),
            Self::Range => ("OUT_OF_RANGE", "Значение вне допустимого диапазона"),
            Self::Extra => ("UNKNOWN_FIELD", "Неподдерживаемое поле"),
        };
        ErrorDetail {
            field: field.into(),
            code,
            message: message.into(),
        }
    }
}

impl<'a> BodyFields<'a> {
    pub(crate) fn new(body: &'a Value) -> Result<Self, AppError> {
        Self::at(body, "body".into()).map_err(|detail| AppError::validation(vec![detail]))
    }

    pub(crate) fn at(body: &'a Value, prefix: String) -> Result<Self, ErrorDetail> {
        let object = body
            .as_object()
            .ok_or_else(|| Invalid::Value.detail(&prefix))?;
        Ok(Self {
            object,
            prefix,
            errors: Vec::new(),
        })
    }

    pub(crate) fn read<T>(
        &mut self,
        field: &str,
        check: impl FnOnce(&str) -> Result<T, Invalid>,
    ) -> Option<T> {
        self.required(field, |value| check(value.as_str().ok_or(Invalid::Value)?))
    }

    pub(crate) fn required<T>(
        &mut self,
        field: &str,
        check: impl FnOnce(&'a Value) -> Result<T, Invalid>,
    ) -> Option<T> {
        if self.value(field).is_none() {
            self.error(field, Invalid::Missing);
        }
        self.optional(field, check)
    }

    pub(crate) fn optional<T>(
        &mut self,
        field: &str,
        check: impl FnOnce(&'a Value) -> Result<T, Invalid>,
    ) -> Option<T> {
        match check(self.value(field)?) {
            Ok(value) => Some(value),
            Err(error) => {
                self.error(field, error);
                None
            }
        }
    }

    pub(crate) fn value(&self, field: &str) -> Option<&'a Value> {
        self.object.get(field)
    }

    pub(crate) fn error(&mut self, field: &str, error: Invalid) {
        self.errors
            .push(error.detail(&format!("{}.{field}", self.prefix)));
    }

    pub(crate) fn extend(&mut self, details: Vec<ErrorDetail>) {
        self.errors.extend(details);
    }

    pub(crate) fn details(mut self, fields: &[&str]) -> Vec<ErrorDetail> {
        for key in self.object.keys() {
            if !fields.contains(&key.as_str()) {
                self.errors.push(Invalid::Extra.detail(&self.prefix));
            }
        }
        self.errors
    }

    pub(crate) fn finish<T>(self, fields: &[&str], data: Option<T>) -> Result<T, AppError> {
        let errors = self.details(fields);
        match data {
            Some(data) if errors.is_empty() => Ok(data),
            _ => Err(AppError::validation(errors)),
        }
    }
}

pub(crate) fn integer(value: &Value, range: RangeInclusive<i64>) -> Result<i64, Invalid> {
    let value = value.as_i64().ok_or(if value.is_u64() {
        Invalid::Range
    } else {
        Invalid::Value
    })?;
    range
        .contains(&value)
        .then_some(value)
        .ok_or(Invalid::Range)
}

pub(crate) fn text(value: &str, multiline: bool) -> Result<&str, Invalid> {
    if value
        .chars()
        .any(|c| c.is_control() && !(multiline && matches!(c, '\n' | '\t')))
    {
        return Err(Invalid::Value);
    }
    Ok(value.trim())
}

pub(crate) fn person_name(value: &str) -> Result<String, Invalid> {
    let value = text(value, false)?;
    if !(2..=100).contains(&value.chars().count()) {
        return Err(Invalid::Range);
    }
    Ok(value.into())
}

pub(crate) fn nullable_phone(value: &Value) -> Result<Option<String>, Invalid> {
    if value.is_null() {
        return Ok(None);
    }
    phone(value.as_str().ok_or(Invalid::Value)?).map(Some)
}

pub(crate) fn phone(value: &str) -> Result<String, Invalid> {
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

pub(crate) fn parse_timestamp(value: &str) -> Result<DateTime<Utc>, Invalid> {
    // Match the reference's timestamp grammar before Chrono checks the date and offset.
    let (date_time, suffix) = value.split_at_checked(19).ok_or(Invalid::Value)?;
    for (index, byte) in date_time.bytes().enumerate() {
        let valid = match index {
            4 | 7 => byte == b'-',
            10 => matches!(byte, b'T' | b't'),
            13 | 16 => byte == b':',
            _ => byte.is_ascii_digit(),
        };
        if !valid {
            return Err(Invalid::Value);
        }
    }
    let zone = if let Some(fraction) = suffix.strip_prefix('.') {
        let zone = fraction.trim_start_matches(|character: char| character.is_ascii_digit());
        if zone.len() == fraction.len() {
            return Err(Invalid::Value);
        }
        zone
    } else {
        suffix
    };
    match zone.as_bytes() {
        [b'Z' | b'z'] => {}
        [b'+' | b'-', h1, h2, b':', m1, m2]
            if [h1, h2, m1, m2].into_iter().all(u8::is_ascii_digit) => {}
        _ => return Err(Invalid::Value),
    }
    let parsed = DateTime::parse_from_rfc3339(value).map_err(|_| Invalid::Value)?;
    let utc = parsed.to_utc();
    if parsed.year() == 0 || !(1..=9999).contains(&utc.year()) || utc.nanosecond() >= 1_000_000_000
    {
        return Err(Invalid::Value);
    }
    // Python datetime and PostgreSQL use microseconds.
    DateTime::from_timestamp_micros(utc.timestamp_micros()).ok_or(Invalid::Value)
}

pub(crate) fn timestamp(value: DateTime<Utc>) -> String {
    let precision = if value.timestamp_subsec_micros() == 0 {
        chrono::SecondsFormat::Secs
    } else {
        chrono::SecondsFormat::Micros
    };
    value.to_rfc3339_opts(precision, true)
}

// Use the Python reference's offline allowlist for registration.
static EMAIL_TLDS: LazyLock<HashSet<&'static str>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../backend/app/schemas/email_tlds.json"))
        .expect("valid email TLD reference")
});

pub(crate) fn email(value: &str, registration: bool) -> Result<String, Invalid> {
    let source = text(value, false)?.to_lowercase();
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
