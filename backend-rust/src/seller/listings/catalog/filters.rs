use serde::{Deserialize, de::value::StrDeserializer};
use uuid::Uuid;

use crate::{
    error::AppError,
    recommendation_engine::types::EventFormat,
    validation::{Invalid, text},
};

use super::super::dto::{OFFER_CATEGORIES, OFFER_KINDS, PRICE, Pagination, QueryFields, decimal};

#[derive(Default)]
pub(super) enum Sort {
    #[default]
    Newest,
    PriceAsc,
    PriceDesc,
}

pub(super) enum Collection {
    Venues {
        guests_count: Option<i64>,
        format: Option<String>,
    },
    Offers {
        category: Option<&'static str>,
        kind: Option<&'static str>,
    },
    Favorites {
        customer: Uuid,
    },
}

pub(super) struct Filters {
    pub pagination: Pagination,
    pub sort: Sort,
    pub city_id: Option<Uuid>,
    pub max_price_minor: Option<i64>,
    pub q: Option<String>,
    pub collection: Collection,
}

impl Filters {
    fn catalog(
        raw: Option<&str>,
        read_collection: impl FnOnce(&mut QueryFields<'_>) -> Collection,
    ) -> Result<Self, AppError> {
        let mut query = QueryFields::new(raw);
        let filters = Self {
            pagination: query.pagination(),
            city_id: query.read("city_id", |value| value.parse().map_err(|_| Invalid::Value)),
            max_price_minor: query.read("max_price_minor", |value| decimal(value, PRICE)),
            q: query.read("q", |value| {
                text(value, false)?;
                (value.chars().count() <= 100)
                    .then(|| value.to_owned())
                    .ok_or(Invalid::Range)
            }),
            sort: query
                .read("sort", |value| match value {
                    "newest" => Ok(Sort::Newest),
                    "price_asc" => Ok(Sort::PriceAsc),
                    "price_desc" => Ok(Sort::PriceDesc),
                    _ => Err(Invalid::Value),
                })
                .unwrap_or_default(),
            collection: read_collection(&mut query),
        };
        query.finish(filters)
    }

    pub(super) fn venues(raw: Option<&str>) -> Result<Self, AppError> {
        Self::catalog(raw, |query| Collection::Venues {
            guests_count: query.read("guests_count", |value| decimal(value, 1..=1000)),
            format: query.read("format", |value| {
                EventFormat::deserialize(StrDeserializer::<serde::de::value::Error>::new(value))
                    .map(|_| value.to_owned())
                    .map_err(|_| Invalid::Value)
            }),
        })
    }

    pub(super) fn offers(raw: Option<&str>) -> Result<Self, AppError> {
        Self::catalog(raw, |query| Collection::Offers {
            category: query.read("category", |value| one_of(value, OFFER_CATEGORIES)),
            kind: query.read("kind", |value| one_of(value, OFFER_KINDS)),
        })
    }

    pub(super) fn favorites(raw: Option<&str>, customer: Uuid) -> Result<Self, AppError> {
        let mut query = QueryFields::new(raw);
        let pagination = query.pagination();
        let sort = query.read("sort", |value| match value {
            "newest" => Ok(Sort::Newest),
            _ => Err(Invalid::Value),
        });
        query.finish(Self {
            pagination,
            sort: sort.unwrap_or_default(),
            city_id: None,
            max_price_minor: None,
            q: None,
            collection: Collection::Favorites { customer },
        })
    }
}

fn one_of(value: &str, choices: &[&'static str]) -> Result<&'static str, Invalid> {
    choices
        .iter()
        .copied()
        .find(|&choice| choice == value)
        .ok_or(Invalid::Value)
}
