use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use sqlx::{FromRow, PgConnection};
use uuid::Uuid;

use crate::{error::AppError, recommendation_engine::availability::AvailabilityInterval};

use super::super::{dto::Pagination, repository::Stored};

#[derive(FromRow)]
pub(super) struct Row {
    pub id: Uuid,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
    pub version: i64,
    pub starts_at: DateTime<Utc>,
    pub ends_at: DateTime<Utc>,
    pub status: String,
}

const COLUMNS: &str = "id, created_at, updated_at, version, starts_at, ends_at, status";

pub(super) async fn page<T: Stored>(
    db: &mut PgConnection,
    parent: Uuid,
    pagination: &Pagination,
) -> Result<(Vec<Row>, i64), AppError> {
    // Both identifiers are constants on the Venue and Offer implementations.
    let filter = format!(
        "FROM {} WHERE {} = $1",
        T::CALENDAR_TABLE,
        T::CALENDAR_PARENT
    );
    let total = sqlx::query_scalar(&format!("SELECT count(*) {filter}"))
        .bind(parent)
        .fetch_one(&mut *db)
        .await?;
    let rows = sqlx::query_as(&format!(
        "SELECT {COLUMNS} {filter} ORDER BY starts_at, id LIMIT $2 OFFSET $3"
    ))
    .bind(parent)
    .bind(pagination.limit)
    .bind(pagination.offset)
    .fetch_all(db)
    .await?;
    Ok((rows, total))
}

pub(super) async fn insert<T: Stored>(
    db: &mut PgConnection,
    parent: Uuid,
    interval: AvailabilityInterval,
) -> Result<Row, AppError> {
    let sql = format!(
        "INSERT INTO {} (id, {}, starts_at, ends_at, status)
         VALUES ($1, $2, $3, $4, $5) RETURNING {COLUMNS}",
        T::CALENDAR_TABLE,
        T::CALENDAR_PARENT,
    );
    Ok(sqlx::query_as(&sql)
        .bind(Uuid::new_v4())
        .bind(parent)
        .bind(interval.starts_at)
        .bind(interval.ends_at)
        .bind(interval.status.as_str())
        .fetch_one(db)
        .await?)
}

pub(super) async fn version<T: Stored>(
    db: &mut PgConnection,
    parent: Uuid,
    id: Uuid,
) -> Result<i64, AppError> {
    let sql = format!(
        "SELECT version FROM {} WHERE {} = $1 AND id = $2",
        T::CALENDAR_TABLE,
        T::CALENDAR_PARENT,
    );
    sqlx::query_scalar(&sql)
        .bind(parent)
        .bind(id)
        .fetch_optional(db)
        .await?
        .ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))
}

pub(super) async fn delete<T: Stored>(
    db: &mut PgConnection,
    parent: Uuid,
    id: Uuid,
) -> Result<(), AppError> {
    let sql = format!(
        "DELETE FROM {} WHERE {} = $1 AND id = $2",
        T::CALENDAR_TABLE,
        T::CALENDAR_PARENT,
    );
    let deleted = sqlx::query(&sql).bind(parent).bind(id).execute(db).await?;
    if deleted.rows_affected() != 1 {
        return Err(AppError::new(StatusCode::NOT_FOUND));
    }
    Ok(())
}
