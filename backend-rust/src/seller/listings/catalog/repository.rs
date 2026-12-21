use axum::http::StatusCode;
use sqlx::{FromRow, PgConnection, Postgres, QueryBuilder};
use uuid::Uuid;

use crate::error::AppError;

use super::{
    super::{
        super::dto::PublicCompanyRead,
        repository::{Row, Stored},
    },
    filters::{Collection, Filters, Sort},
};

#[derive(FromRow)]
pub(super) struct PublicRow<T> {
    #[sqlx(flatten)]
    listing: Row<T>,
    company_id: Uuid,
    company_name: String,
    company_description: String,
    company_cities: Vec<Uuid>,
}

impl<T> PublicRow<T> {
    pub(super) fn into_parts(self) -> (Row<T>, PublicCompanyRead) {
        (
            self.listing,
            PublicCompanyRead {
                id: self.company_id,
                name: self.company_name,
                description: self.company_description,
                city_ids: self.company_cities,
            },
        )
    }
}

fn projection<T: Stored>() -> String {
    format!(
        "SELECT l.*, {}, c.name AS company_name, c.description AS company_description,
                ARRAY(SELECT city_id FROM company_cities WHERE company_id = c.id ORDER BY city_id) AS company_cities
         FROM {} l JOIN companies c ON c.id = l.company_id",
        T::ASSOCIATIONS, T::TABLE
    )
}

pub(super) async fn get<T: Stored>(
    db: &mut PgConnection,
    id: Uuid,
) -> Result<PublicRow<T>, AppError> {
    let sql = format!(
        "{} WHERE l.status = 'published' AND l.id = $1",
        projection::<T>()
    );
    sqlx::query_as(&sql)
        .bind(id)
        .fetch_optional(db)
        .await?
        .ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))
}

pub(super) async fn venues_in_city(
    db: &mut PgConnection,
    city_id: Uuid,
) -> Result<Vec<PublicRow<super::super::dto::Venue>>, AppError> {
    let sql = format!(
        "{} WHERE l.status = 'published' AND l.city_id = $1",
        projection::<super::super::dto::Venue>()
    );
    Ok(sqlx::query_as(&sql).bind(city_id).fetch_all(db).await?)
}

pub(super) async fn page<T: Stored>(
    db: &mut PgConnection,
    filters: &Filters,
) -> Result<(Vec<PublicRow<T>>, i64), AppError> {
    let mut count = QueryBuilder::new(format!("SELECT count(*) FROM {} l", T::TABLE));
    apply_filters(&mut count, filters);
    let total = count.build_query_scalar().fetch_one(&mut *db).await?;

    let mut page = QueryBuilder::new(projection::<T>());
    apply_filters(&mut page, filters);
    page.push(" ORDER BY ")
        .push(match (&filters.collection, &filters.sort) {
            (Collection::Favorites { .. }, _) => "f.created_at DESC",
            (_, Sort::Newest) => "l.created_at DESC",
            (_, Sort::PriceAsc) => "l.price_minor ASC",
            (_, Sort::PriceDesc) => "l.price_minor DESC",
        })
        .push(", l.id LIMIT ")
        .push_bind(filters.pagination.limit)
        .push(" OFFSET ")
        .push_bind(filters.pagination.offset);
    let rows = page.build_query_as().fetch_all(db).await?;
    Ok((rows, total))
}

fn apply_filters<'a>(sql: &mut QueryBuilder<'a, Postgres>, filters: &'a Filters) {
    if matches!(filters.collection, Collection::Favorites { .. }) {
        sql.push(" JOIN favorites f ON f.venue_id = l.id");
    }
    sql.push(" WHERE l.status = 'published'");
    match &filters.collection {
        Collection::Venues {
            guests_count,
            format,
        } => {
            if let Some(city) = filters.city_id {
                sql.push(" AND l.city_id = ").push_bind(city);
            }
            if let Some(guests) = guests_count {
                sql.push(" AND l.capacity >= ").push_bind(*guests);
            }
            if let Some(format) = format {
                sql.push(" AND EXISTS (SELECT 1 FROM venue_formats vf WHERE vf.venue_id = l.id AND vf.format = ")
                    .push_bind(format.as_str()).push(")");
            }
        }
        Collection::Offers { category, kind } => {
            if let Some(city) = filters.city_id {
                sql.push(" AND EXISTS (SELECT 1 FROM offer_cities oc WHERE oc.offer_id = l.id AND oc.city_id = ")
                    .push_bind(city).push(")");
            }
            if let Some(category) = category {
                sql.push(" AND l.category = ").push_bind(*category);
            }
            if let Some(kind) = kind {
                sql.push(" AND l.kind = ").push_bind(*kind);
            }
        }
        Collection::Favorites { customer } => {
            sql.push(" AND f.user_id = ").push_bind(*customer);
        }
    }
    if let Some(price) = filters.max_price_minor {
        sql.push(" AND l.price_minor <= ").push_bind(price);
    }
    if let Some(q) = &filters.q {
        let escaped = q.replace('/', "//").replace('%', "/%").replace('_', "/_");
        sql.push(" AND lower(l.title) LIKE '%' || lower(")
            .push_bind(escaped)
            .push(") || '%' ESCAPE '/'");
    }
}

pub(super) async fn add_favorite(
    db: &mut PgConnection,
    customer: Uuid,
    venue: Uuid,
) -> Result<(), AppError> {
    // Keep publication stable through commit while allowing concurrent PUTs.
    sqlx::query_scalar::<_, Uuid>(
        "SELECT id FROM venues WHERE id = $1 AND status = 'published' FOR SHARE",
    )
    .bind(venue)
    .fetch_optional(&mut *db)
    .await?
    .ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))?;
    sqlx::query(
        "INSERT INTO favorites (user_id, venue_id) VALUES ($1, $2)
         ON CONFLICT (user_id, venue_id) DO NOTHING",
    )
    .bind(customer)
    .bind(venue)
    .execute(db)
    .await?;
    Ok(())
}

pub(super) async fn remove_favorite(
    db: &mut PgConnection,
    customer: Uuid,
    venue: Uuid,
) -> Result<(), AppError> {
    sqlx::query("DELETE FROM favorites WHERE user_id = $1 AND venue_id = $2")
        .bind(customer)
        .bind(venue)
        .execute(db)
        .await?;
    Ok(())
}
