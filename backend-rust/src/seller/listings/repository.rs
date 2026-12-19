use std::future::Future;

use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use sqlx::{FromRow, PgConnection, Row as _, postgres::PgRow};
use uuid::Uuid;

use crate::error::AppError;

use super::{
    super::service::version_conflict,
    dto::{Filters, Items, Offer, Status, Venue, Write},
};

#[derive(FromRow)]
pub(super) struct Row<T> {
    pub id: Uuid,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
    pub version: i64,
    pub status: String,
    #[sqlx(flatten)]
    pub data: T,
}

#[derive(Clone, Copy)]
pub(super) struct Key {
    pub id: Uuid,
    pub company: Uuid,
}

pub(super) struct Revision {
    pub version: i64,
    pub now: DateTime<Utc>,
}

pub(super) trait Stored:
    Write + for<'r> FromRow<'r, PgRow> + Send + Sync + Unpin + 'static
{
    const TABLE: &'static str;
    const ASSOCIATIONS: &'static str;
    const CALENDAR_TABLE: &'static str;
    const CALENDAR_PARENT: &'static str;

    fn write(
        &self,
        db: &mut PgConnection,
        key: Key,
        revision: Option<Revision>,
    ) -> impl Future<Output = Result<(), AppError>> + Send;
}

pub(super) async fn get<T: Stored>(
    db: &mut PgConnection,
    key: Key,
    lock: bool,
) -> Result<Row<T>, AppError> {
    // Both interpolated fragments are fixed by the repository's two Stored implementations.
    let sql = format!(
        "SELECT l.*, {} FROM {} l WHERE l.company_id = $1 AND l.id = $2{}",
        T::ASSOCIATIONS,
        T::TABLE,
        if lock { " FOR UPDATE OF l" } else { "" },
    );
    sqlx::query_as::<_, Row<T>>(&sql)
        .bind(key.company)
        .bind(key.id)
        .fetch_optional(db)
        .await?
        .ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))
}

pub(super) async fn page<T: Stored>(
    db: &mut PgConnection,
    company: Uuid,
    filters: &Filters,
) -> Result<(Vec<Row<T>>, i64), AppError> {
    const FILTER: &str = "WHERE l.company_id = $1 AND ($2::varchar IS NULL OR l.status = $2)";
    let status = filters.status.map(Status::as_str);
    let count_sql = format!("SELECT count(*) FROM {} l {FILTER}", T::TABLE);
    let total = sqlx::query_scalar(&count_sql)
        .bind(company)
        .bind(status)
        .fetch_one(&mut *db)
        .await?;
    let page_sql = format!(
        "SELECT l.*, {} FROM {} l {FILTER} ORDER BY l.created_at DESC, l.id LIMIT $3 OFFSET $4",
        T::ASSOCIATIONS,
        T::TABLE,
    );
    let rows = sqlx::query_as::<_, Row<T>>(&page_sql)
        .bind(company)
        .bind(status)
        .bind(filters.pagination.limit)
        .bind(filters.pagination.offset)
        .fetch_all(db)
        .await?;
    Ok((rows, total))
}

pub(super) async fn version<T: Stored>(
    db: &mut PgConnection,
    key: Key,
    lock: bool,
) -> Result<i64, AppError> {
    let sql = format!(
        "SELECT version FROM {} WHERE company_id = $1 AND id = $2{}",
        T::TABLE,
        if lock { " FOR UPDATE" } else { "" },
    );
    sqlx::query_scalar(&sql)
        .bind(key.company)
        .bind(key.id)
        .fetch_optional(db)
        .await?
        .ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))
}

pub(super) async fn advance_version<T: Stored>(
    db: &mut PgConnection,
    key: Key,
    revision: Revision,
) -> Result<(), AppError> {
    let sql = format!(
        "UPDATE {} SET updated_at = $1, version = version + 1
         WHERE company_id = $2 AND id = $3 AND version = $4",
        T::TABLE,
    );
    let changed = sqlx::query(&sql)
        .bind(revision.now)
        .bind(key.company)
        .bind(key.id)
        .bind(revision.version)
        .execute(db)
        .await?;
    require_write(changed.rows_affected())
}

pub(super) async fn set_status<T: Stored>(
    db: &mut PgConnection,
    key: Key,
    revision: Revision,
    status: Status,
) -> Result<(), AppError> {
    let sql = format!(
        "UPDATE {} SET status = $1, updated_at = $2, version = version + 1
         WHERE company_id = $3 AND id = $4 AND version = $5",
        T::TABLE
    );
    let changed = sqlx::query(&sql)
        .bind(status.as_str())
        .bind(revision.now)
        .bind(key.company)
        .bind(key.id)
        .bind(revision.version)
        .execute(db)
        .await?;
    require_write(changed.rows_affected())
}

fn require_write(rows: u64) -> Result<(), AppError> {
    if rows == 1 {
        Ok(())
    } else {
        Err(version_conflict())
    }
}

impl FromRow<'_, PgRow> for Venue {
    fn from_row(row: &PgRow) -> Result<Self, sqlx::Error> {
        Ok(Self {
            title: row.try_get("title")?,
            description: row.try_get("description")?,
            city_id: row.try_get("city_id")?,
            address: row.try_get("address")?,
            capacity: row.try_get("capacity")?,
            price_minor: row.try_get("price_minor")?,
            price_unit: row.try_get("price_unit")?,
            formats: row.try_get("formats")?,
            included_items: decode_items(row, "included_items")?,
            power_watts: row.try_get("power_watts")?,
            external_catering_allowed: row.try_get("external_catering_allowed")?,
            setup_buffer_minutes: row.try_get("setup_buffer_minutes")?,
            teardown_buffer_minutes: row.try_get("teardown_buffer_minutes")?,
        })
    }
}

impl FromRow<'_, PgRow> for Offer {
    fn from_row(row: &PgRow) -> Result<Self, sqlx::Error> {
        Ok(Self {
            title: row.try_get("title")?,
            description: row.try_get("description")?,
            kind: row.try_get("kind")?,
            category: row.try_get("category")?,
            city_ids: row.try_get("city_ids")?,
            price_minor: row.try_get("price_minor")?,
            price_unit: row.try_get("price_unit")?,
            quantity_available: row.try_get("quantity_available")?,
            provides: decode_items(row, "provides")?,
            power_watts: row.try_get("power_watts")?,
            delivery_minor: row.try_get("delivery_minor")?,
            setup_minutes: row.try_get("setup_minutes")?,
            teardown_minutes: row.try_get("teardown_minutes")?,
        })
    }
}

fn decode_items(row: &PgRow, column: &str) -> Result<Items, sqlx::Error> {
    serde_json::from_str(row.try_get(column)?).map_err(|error| sqlx::Error::ColumnDecode {
        index: column.into(),
        source: Box::new(error),
    })
}

impl Stored for Venue {
    const TABLE: &'static str = "venues";
    const CALENDAR_TABLE: &'static str = "venue_availability";
    const CALENDAR_PARENT: &'static str = "venue_id";
    const ASSOCIATIONS: &'static str =
        "ARRAY(SELECT format FROM venue_formats WHERE venue_id = l.id ORDER BY format) AS formats,
         COALESCE((SELECT json_agg(json_build_object('code', code, 'quantity', quantity) ORDER BY code)
                   FROM venue_included_items WHERE venue_id = l.id), '[]'::json)::text AS included_items";

    async fn write(
        &self,
        db: &mut PgConnection,
        key: Key,
        revision: Option<Revision>,
    ) -> Result<(), AppError> {
        let statement = if revision.is_some() {
            "UPDATE venues SET title = $3, description = $4, city_id = $5, address = $6,
             capacity = $7, price_minor = $8, price_unit = $9, power_watts = $10,
             external_catering_allowed = $11, setup_buffer_minutes = $12, teardown_buffer_minutes = $13,
             updated_at = $14, version = version + 1
             WHERE id = $1 AND company_id = $2 AND version = $15"
        } else {
            "INSERT INTO venues (id, company_id, title, description, city_id, address, capacity,
             price_minor, price_unit, power_watts, external_catering_allowed, setup_buffer_minutes,
             teardown_buffer_minutes) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)"
        };
        let mut query = sqlx::query(statement)
            .bind(key.id)
            .bind(key.company)
            .bind(&self.title)
            .bind(&self.description)
            .bind(self.city_id)
            .bind(&self.address)
            .bind(self.capacity)
            .bind(self.price_minor)
            .bind(&self.price_unit)
            .bind(self.power_watts)
            .bind(self.external_catering_allowed)
            .bind(self.setup_buffer_minutes)
            .bind(self.teardown_buffer_minutes);
        if let Some(revision) = revision {
            query = query.bind(revision.now).bind(revision.version);
        }
        require_write(query.execute(&mut *db).await?.rows_affected())?;
        sqlx::query("DELETE FROM venue_formats WHERE venue_id = $1 AND NOT (format = ANY($2))")
            .bind(key.id)
            .bind(&self.formats)
            .execute(&mut *db)
            .await?;
        sqlx::query(
            "INSERT INTO venue_formats (venue_id, format)
             SELECT $1, format FROM unnest($2::varchar[]) AS selected(format)
             ON CONFLICT (venue_id, format) DO NOTHING",
        )
        .bind(key.id)
        .bind(&self.formats)
        .execute(&mut *db)
        .await?;
        sync_items(db, ItemRelation::Venue, key.id, &self.included_items).await?;
        Ok(())
    }
}

impl Stored for Offer {
    const TABLE: &'static str = "offers";
    const CALENDAR_TABLE: &'static str = "offer_availability";
    const CALENDAR_PARENT: &'static str = "offer_id";
    const ASSOCIATIONS: &'static str =
        "ARRAY(SELECT city_id FROM offer_cities WHERE offer_id = l.id ORDER BY city_id) AS city_ids,
         COALESCE((SELECT json_agg(json_build_object('code', code, 'quantity', quantity) ORDER BY code)
                   FROM offer_provides WHERE offer_id = l.id), '[]'::json)::text AS provides";

    async fn write(
        &self,
        db: &mut PgConnection,
        key: Key,
        revision: Option<Revision>,
    ) -> Result<(), AppError> {
        let statement = if revision.is_some() {
            "UPDATE offers SET title = $3, description = $4, kind = $5, category = $6,
             price_minor = $7, price_unit = $8, quantity_available = $9, power_watts = $10,
             delivery_minor = $11, setup_minutes = $12, teardown_minutes = $13,
             updated_at = $14, version = version + 1
             WHERE id = $1 AND company_id = $2 AND version = $15"
        } else {
            "INSERT INTO offers (id, company_id, title, description, kind, category, price_minor,
             price_unit, quantity_available, power_watts, delivery_minor, setup_minutes, teardown_minutes)
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)"
        };
        let mut query = sqlx::query(statement)
            .bind(key.id)
            .bind(key.company)
            .bind(&self.title)
            .bind(&self.description)
            .bind(&self.kind)
            .bind(&self.category)
            .bind(self.price_minor)
            .bind(&self.price_unit)
            .bind(self.quantity_available)
            .bind(self.power_watts)
            .bind(self.delivery_minor)
            .bind(self.setup_minutes)
            .bind(self.teardown_minutes);
        if let Some(revision) = revision {
            query = query.bind(revision.now).bind(revision.version);
        }
        require_write(query.execute(&mut *db).await?.rows_affected())?;
        sqlx::query("DELETE FROM offer_cities WHERE offer_id = $1 AND NOT (city_id = ANY($2))")
            .bind(key.id)
            .bind(&self.city_ids)
            .execute(&mut *db)
            .await?;
        sqlx::query(
            "INSERT INTO offer_cities (offer_id, city_id)
             SELECT $1, city_id FROM unnest($2::uuid[]) AS selected(city_id)
             ON CONFLICT (offer_id, city_id) DO NOTHING",
        )
        .bind(key.id)
        .bind(&self.city_ids)
        .execute(&mut *db)
        .await?;
        sync_items(db, ItemRelation::Offer, key.id, &self.provides).await?;
        Ok(())
    }
}

enum ItemRelation {
    Venue,
    Offer,
}

async fn sync_items(
    db: &mut PgConnection,
    relation: ItemRelation,
    id: Uuid,
    items: &Items,
) -> Result<(), sqlx::Error> {
    let (table, parent) = match relation {
        ItemRelation::Venue => ("venue_included_items", "venue_id"),
        ItemRelation::Offer => ("offer_provides", "offer_id"),
    };
    let (codes, quantities): (Vec<_>, Vec<_>) = items
        .0
        .iter()
        .map(|item| (item.code.as_str(), item.quantity))
        .unzip();
    sqlx::query(&format!(
        "DELETE FROM {table} WHERE {parent} = $1 AND NOT (code = ANY($2))"
    ))
    .bind(id)
    .bind(&codes)
    .execute(&mut *db)
    .await?;
    sqlx::query(&format!(
        "INSERT INTO {table} ({parent}, code, quantity)
         SELECT $1, code, quantity FROM unnest($2::varchar[], $3::int[]) AS selected(code, quantity)
         ON CONFLICT ({parent}, code) DO UPDATE SET quantity = EXCLUDED.quantity
         WHERE {table}.quantity <> EXCLUDED.quantity",
    ))
    .bind(id)
    .bind(&codes)
    .bind(&quantities)
    .execute(db)
    .await?;
    Ok(())
}
