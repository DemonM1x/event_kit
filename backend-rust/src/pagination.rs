use std::{borrow::Cow, collections::BTreeMap, ops::RangeInclusive};

use serde::Serialize;

use crate::{
    error::{AppError, ErrorDetail},
    validation::Invalid,
};

pub(crate) struct Pagination {
    pub limit: i64,
    pub offset: i64,
}

impl Pagination {
    pub(crate) fn parse(query: Option<&str>) -> Result<Self, AppError> {
        let mut query = QueryFields::new(query);
        let pagination = query.pagination();
        query.finish(pagination)
    }
}

pub(crate) struct QueryFields<'a> {
    pairs: BTreeMap<Cow<'a, str>, Cow<'a, str>>,
    errors: Vec<ErrorDetail>,
}

impl<'a> QueryFields<'a> {
    pub(crate) fn new(query: Option<&'a str>) -> Self {
        Self {
            pairs: url::form_urlencoded::parse(query.unwrap_or_default().as_bytes()).collect(),
            errors: Vec::new(),
        }
    }

    pub(crate) fn read<T>(
        &mut self,
        field: &str,
        parse: impl FnOnce(&str) -> Result<T, Invalid>,
    ) -> Option<T> {
        match parse(&self.pairs.remove(field)?) {
            Ok(value) => Some(value),
            Err(error) => {
                self.errors.push(error.detail(&format!("query.{field}")));
                None
            }
        }
    }

    pub(crate) fn pagination(&mut self) -> Pagination {
        Pagination {
            limit: self.read("limit", |v| decimal(v, 1..=100)).unwrap_or(20),
            offset: self
                .read("offset", |v| decimal(v, 0..=10_000))
                .unwrap_or_default(),
        }
    }

    pub(crate) fn finish<T>(mut self, value: T) -> Result<T, AppError> {
        self.errors
            .extend(self.pairs.keys().map(|_| Invalid::Extra.detail("query")));
        if self.errors.is_empty() {
            Ok(value)
        } else {
            Err(AppError::validation(self.errors))
        }
    }
}

pub(crate) fn decimal(value: &str, range: RangeInclusive<i64>) -> Result<i64, Invalid> {
    if value.is_empty() || !value.bytes().all(|byte| byte.is_ascii_digit()) {
        return Err(Invalid::Value);
    }
    let digits = value.trim_start_matches('0');
    let value = if digits.is_empty() {
        0
    } else {
        digits.parse().map_err(|_| Invalid::Range)?
    };
    range
        .contains(&value)
        .then_some(value)
        .ok_or(Invalid::Range)
}

#[derive(Serialize)]
pub(crate) struct Page<T> {
    pub items: Vec<T>,
    pub total: i64,
    pub limit: i64,
    pub offset: i64,
}

impl<T> Page<T> {
    pub(crate) fn new(items: Vec<T>, total: i64, pagination: Pagination) -> Self {
        Self {
            items,
            total,
            limit: pagination.limit,
            offset: pagination.offset,
        }
    }
}
