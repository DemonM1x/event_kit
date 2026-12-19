use std::{collections::HashSet, fmt};

use axum::{
    extract::{FromRequest, FromRequestParts, Request},
    http::{HeaderMap, HeaderValue, StatusCode, header, request::Parts},
};
use percent_encoding::percent_decode;
use serde::{
    Deserialize, Deserializer,
    de::{self, DeserializeOwned, MapAccess, SeqAccess, Visitor},
};
use serde_json::{Map, Value};
use serde_path_to_error::{Path, Segment};
use uuid::Uuid;

use crate::error::{AppError, ErrorDetail};

struct StrictValue(Value);

impl<'de> Deserialize<'de> for StrictValue {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserializer.deserialize_any(StrictVisitor)
    }
}

struct StrictVisitor;

impl<'de> Visitor<'de> for StrictVisitor {
    type Value = StrictValue;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("valid JSON without duplicate keys")
    }

    fn visit_map<A: MapAccess<'de>>(self, mut entries: A) -> Result<Self::Value, A::Error> {
        let mut map = Map::new();
        while let Some(key) = entries.next_key::<String>()? {
            if map.contains_key(&key) {
                return Err(de::Error::custom("duplicate JSON key"));
            }
            map.insert(key, entries.next_value::<StrictValue>()?.0);
        }
        Ok(StrictValue(Value::Object(map)))
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut entries: A) -> Result<Self::Value, A::Error> {
        let mut values = Vec::new();
        while let Some(entry) = entries.next_element::<StrictValue>()? {
            values.push(entry.0);
        }
        Ok(StrictValue(values.into()))
    }

    fn visit_bool<E: de::Error>(self, value: bool) -> Result<Self::Value, E> {
        Ok(StrictValue(value.into()))
    }

    fn visit_i64<E: de::Error>(self, value: i64) -> Result<Self::Value, E> {
        Ok(StrictValue(value.into()))
    }

    fn visit_u64<E: de::Error>(self, value: u64) -> Result<Self::Value, E> {
        Ok(StrictValue(value.into()))
    }

    fn visit_f64<E: de::Error>(self, value: f64) -> Result<Self::Value, E> {
        serde_json::Number::from_f64(value)
            .map(|value| StrictValue(value.into()))
            .ok_or_else(|| de::Error::custom("invalid JSON number"))
    }

    fn visit_str<E: de::Error>(self, value: &str) -> Result<Self::Value, E> {
        Ok(StrictValue(value.into()))
    }

    fn visit_unit<E: de::Error>(self) -> Result<Self::Value, E> {
        Ok(StrictValue(Value::Null))
    }
}

pub fn strict_json(bytes: &[u8]) -> serde_json::Result<Value> {
    serde_json::from_slice::<StrictValue>(bytes).map(|value| value.0)
}

pub(crate) fn guard_query(raw: &str, limit: usize) -> Result<(), AppError> {
    if raw.len() > limit {
        return Err(AppError::new(StatusCode::PAYLOAD_TOO_LARGE));
    }
    if !raw.is_ascii() {
        return Err(AppError::bad_request());
    }
    let mut keys = HashSet::new();
    for pair in raw.split('&').filter(|pair| !pair.is_empty()) {
        let (key, value) = pair.split_once('=').unwrap_or((pair, ""));
        let key = decode_query(key)?;
        decode_query(value)?;
        if !keys.insert(key) {
            return Err(AppError::bad_request());
        }
    }
    Ok(())
}

fn decode_query(value: &str) -> Result<String, AppError> {
    let bytes = value.as_bytes();
    for (index, byte) in bytes.iter().enumerate() {
        if *byte == b'%'
            && !bytes
                .get(index + 1..index + 3)
                .is_some_and(|hex| hex.iter().all(u8::is_ascii_hexdigit))
        {
            return Err(AppError::bad_request());
        }
    }
    percent_decode(value.replace('+', " ").as_bytes())
        .decode_utf8()
        .map(|value| value.into_owned())
        .map_err(|_| AppError::bad_request())
}

#[derive(Clone)]
pub(crate) struct ParsedJson(pub Value);

pub struct StrictJson<T>(pub T);

impl<S: Send + Sync, T: DeserializeOwned> FromRequest<S> for StrictJson<T> {
    type Rejection = AppError;

    async fn from_request(mut request: Request, _: &S) -> Result<Self, Self::Rejection> {
        let value = request
            .extensions_mut()
            .remove::<ParsedJson>()
            .map(|body| body.0);
        let Some(value) = value.filter(|value| !value.is_null()) else {
            return Err(AppError::validation(vec![ErrorDetail {
                field: "body".into(),
                code: "REQUIRED",
                message: "Обязательное поле".into(),
            }]));
        };
        serde_path_to_error::deserialize(value)
            .map(Self)
            .map_err(|error| decode_error("body", error.path(), &error.inner().to_string()))
    }
}

pub struct StrictQuery<T>(pub T);

impl<S: Send + Sync, T: DeserializeOwned> FromRequestParts<S> for StrictQuery<T> {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, _: &S) -> Result<Self, Self::Rejection> {
        let form = url::form_urlencoded::parse(parts.uri.query().unwrap_or_default().as_bytes());
        serde_path_to_error::deserialize(serde_urlencoded::Deserializer::new(form))
            .map(Self)
            .map_err(|error| decode_error("query", error.path(), &error.inner().to_string()))
    }
}

fn decode_error(prefix: &str, path: &Path, description: &str) -> AppError {
    let mut field = String::from(prefix);
    let unknown_field = description.starts_with("unknown field ");
    let mut segments = path.into_iter().peekable();
    while let Some(segment) = segments.next() {
        // The rejected key is client data. Only report its enclosing field.
        if unknown_field && segments.peek().is_none() {
            break;
        }
        match segment {
            Segment::Seq { index } => append_field(&mut field, &index.to_string()),
            Segment::Map { key } => append_field(&mut field, key),
            Segment::Enum { .. } => {}
            Segment::Unknown => append_field(&mut field, "_"),
        }
    }
    let (code, message) = if let Some(missing) = description.strip_prefix("missing field `") {
        if let Some((name, _)) = missing.split_once('`') {
            append_field(&mut field, name);
        }
        ("REQUIRED", "Обязательное поле")
    } else if unknown_field {
        ("UNKNOWN_FIELD", "Неподдерживаемое поле")
    } else {
        ("INVALID_VALUE", "Недопустимое значение")
    };
    AppError::validation(vec![ErrorDetail {
        field,
        code,
        message: message.into(),
    }])
}

fn append_field(field: &mut String, segment: &str) {
    field.push('.');
    field.push_str(
        if (1..=64).contains(&segment.len())
            && segment
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'_')
        {
            segment
        } else {
            "_"
        },
    );
}

// Use #[serde(default)] on PATCH fields of this type. Explicit null and omission remain distinct.
#[derive(Debug, Default, PartialEq, Eq)]
pub enum PatchField<T> {
    #[default]
    Omitted,
    Null,
    Value(T),
}

impl<'de, T: Deserialize<'de>> Deserialize<'de> for PatchField<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Ok(Option::<T>::deserialize(deserializer)?.map_or(Self::Null, Self::Value))
    }
}

pub(crate) fn uuid_header(value: &HeaderValue) -> Option<Uuid> {
    let value = value.to_str().ok()?;
    (value.len() == 36
        && [8, 13, 18, 23]
            .into_iter()
            .all(|index| value.as_bytes()[index] == b'-'))
    .then(|| Uuid::parse_str(value).ok())
    .flatten()
}

pub(crate) fn single_header<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a HeaderValue> {
    let mut values = headers.get_all(name).iter();
    let value = values.next()?;
    values.next().is_none().then_some(value)
}

pub struct Version(pub i64);

impl<S: Send + Sync> FromRequestParts<S> for Version {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, _: &S) -> Result<Self, Self::Rejection> {
        if !parts.headers.contains_key(header::IF_MATCH) {
            return Err(AppError::new(StatusCode::PRECONDITION_REQUIRED));
        }
        let version = single_header(&parts.headers, "if-match")
            .and_then(|value| value.to_str().ok())
            .and_then(|value| value.strip_prefix('"')?.strip_suffix('"'))
            .filter(|value| !value.starts_with('0') && value.bytes().all(|c| c.is_ascii_digit()))
            .and_then(|value| value.parse::<i64>().ok())
            .ok_or_else(AppError::bad_request)?;
        Ok(Self(version))
    }
}

pub struct IdempotencyKey(pub Uuid);

impl<S: Send + Sync> FromRequestParts<S> for IdempotencyKey {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, _: &S) -> Result<Self, Self::Rejection> {
        single_header(&parts.headers, "idempotency-key")
            .and_then(uuid_header)
            .map(Self)
            .ok_or_else(AppError::bad_request)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn strict_json_rejects_nonfinite_duplicate_and_invalid_values() {
        for raw in [
            br#"{"x":[{"key":1,"\u006bey":2}]}"#.as_slice(),
            br#"{"x":1e999}"#.as_slice(),
            br#"{"x":NaN}"#.as_slice(),
            b"null true".as_slice(),
            b"\"\xff\"".as_slice(),
        ] {
            assert!(strict_json(raw).is_err());
        }
        assert_eq!(
            strict_json(br#"{"x":[{},null,true,-1,1.25]}"#).unwrap(),
            json!({"x": [{}, null, true, -1, 1.25]})
        );
    }

    #[test]
    fn query_validates_decoded_names_and_utf8() {
        assert!(guard_query("topic=%D0%9C&q=hello+there", 100).is_ok());
        for raw in ["q=foo&%71=bar", "a+b=1&a%20b=2", "q=%ff", "q=%8", "q=%xy"] {
            assert_eq!(
                guard_query(raw, 100).unwrap_err().status,
                StatusCode::BAD_REQUEST
            );
        }
        assert_eq!(
            guard_query("x=ab", 3).unwrap_err().status,
            StatusCode::PAYLOAD_TOO_LARGE
        );
    }

    #[test]
    fn patch_retains_null_and_omission() {
        #[derive(Deserialize)]
        struct Patch {
            #[serde(default)]
            title: PatchField<String>,
        }
        for (raw, expected) in [
            ("{}", PatchField::Omitted),
            (r#"{"title":null}"#, PatchField::Null),
            (r#"{"title":"Event"}"#, PatchField::Value("Event".into())),
        ] {
            let patch: Patch = serde_json::from_str(raw).unwrap();
            assert_eq!(patch.title, expected);
        }
    }
}
