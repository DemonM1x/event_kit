use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use sqlx::{FromRow, PgConnection, types::Json};
use uuid::Uuid;

use crate::{error::AppError, pagination::Pagination, recommendation_engine::types::EventSpec};

use super::{EventData, EventKey, Requirement};

#[derive(FromRow)]
pub(crate) struct Row {
    pub id: Uuid,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
    pub version: i64,
    #[sqlx(flatten)]
    pub(super) data: EventData,
}

// Each read takes the parent version and ordered requirements from one statement snapshot.
const REQUIREMENTS: &str = "COALESCE(
    (SELECT json_agg(json_build_object('code', r.code, 'priority', r.priority) ORDER BY r.code)
     FROM event_requirements r WHERE r.event_id = e.id), '[]'::json)";
const OWNED: &str = "e.id = $1 AND e.customer_id = $2 AND e.deleted_at IS NULL";

pub(super) async fn active_city(db: &mut PgConnection, city_id: Uuid) -> Result<bool, AppError> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM cities c WHERE c.id = $1 AND c.is_active
         AND EXISTS (SELECT 1 FROM pg_catalog.pg_timezone_names t WHERE t.name = c.timezone))",
    )
    .bind(city_id)
    .fetch_one(db)
    .await?)
}

pub(crate) async fn get(db: &mut PgConnection, key: EventKey) -> Result<Row, AppError> {
    sqlx::query_as(&format!(
        "SELECT e.*, {REQUIREMENTS} AS requirements FROM events e
         WHERE {OWNED}",
    ))
    .bind(key.event_id)
    .bind(key.customer_id)
    .fetch_optional(db)
    .await?
    .ok_or_else(not_found)
}

pub(crate) async fn recommendation_event(
    db: &mut PgConnection,
    key: EventKey,
) -> Result<EventSpec, AppError> {
    sqlx::query_scalar::<_, Json<EventSpec>>(&format!(
        "SELECT json_build_object(
            'id', e.id, 'city_id', e.city_id, 'event_type', e.event_type, 'format', e.format,
            'starts_at', e.starts_at, 'duration_minutes', e.duration_minutes,
            'guests_count', e.guests_count, 'budget_minor', e.budget_minor,
            'version', e.version, 'requirements', {REQUIREMENTS})
         FROM events e WHERE {OWNED}",
    ))
    .bind(key.event_id)
    .bind(key.customer_id)
    .fetch_optional(db)
    .await?
    .map(|Json(event)| event)
    .ok_or_else(not_found)
}

pub(super) async fn page(
    db: &mut PgConnection,
    customer_id: Uuid,
    pagination: &Pagination,
) -> Result<(Vec<Row>, i64), AppError> {
    let total = sqlx::query_scalar(
        "SELECT count(*) FROM events WHERE customer_id = $1 AND deleted_at IS NULL",
    )
    .bind(customer_id)
    .fetch_one(&mut *db)
    .await?;
    let rows = sqlx::query_as(&format!(
        "SELECT e.*, {REQUIREMENTS} AS requirements
         FROM (
             SELECT * FROM events WHERE customer_id = $1 AND deleted_at IS NULL
             ORDER BY created_at DESC, id LIMIT $2 OFFSET $3
         ) e ORDER BY e.created_at DESC, e.id",
    ))
    .bind(customer_id)
    .bind(pagination.limit)
    .bind(pagination.offset)
    .fetch_all(db)
    .await?;
    Ok((rows, total))
}

pub(crate) async fn lock_version(db: &mut PgConnection, key: EventKey) -> Result<i64, AppError> {
    sqlx::query_scalar(
        "SELECT version FROM events
         WHERE id = $1 AND customer_id = $2 AND deleted_at IS NULL FOR UPDATE",
    )
    .bind(key.event_id)
    .bind(key.customer_id)
    .fetch_optional(db)
    .await?
    .ok_or_else(not_found)
}

pub(super) async fn insert(
    db: &mut PgConnection,
    key: EventKey,
    data: &EventData,
    now: DateTime<Utc>,
) -> Result<(), AppError> {
    sqlx::query(
        "INSERT INTO events (
             id, customer_id, title, city_id, event_type, format, starts_at, duration_minutes,
             guests_count, budget_minor, created_at, updated_at
         ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $11)",
    )
    .bind(key.event_id)
    .bind(key.customer_id)
    .bind(&data.title)
    .bind(data.city_id)
    .bind(&data.event_type)
    .bind(&data.format)
    .bind(data.starts_at)
    .bind(data.duration_minutes)
    .bind(data.guests_count)
    .bind(data.budget_minor)
    .bind(now)
    .execute(&mut *db)
    .await?;
    upsert_requirements(db, key.event_id, &data.requirements).await
}

pub(super) async fn update(
    db: &mut PgConnection,
    key: EventKey,
    data: &EventData,
    now: DateTime<Utc>,
) -> Result<(), AppError> {
    sqlx::query(
        "UPDATE events SET title = $3, city_id = $4, event_type = $5, format = $6,
             starts_at = $7, duration_minutes = $8, guests_count = $9, budget_minor = $10,
             updated_at = $11, version = version + 1
         WHERE id = $1 AND customer_id = $2 AND deleted_at IS NULL",
    )
    .bind(key.event_id)
    .bind(key.customer_id)
    .bind(&data.title)
    .bind(data.city_id)
    .bind(&data.event_type)
    .bind(&data.format)
    .bind(data.starts_at)
    .bind(data.duration_minutes)
    .bind(data.guests_count)
    .bind(data.budget_minor)
    .bind(now)
    .execute(db)
    .await?;
    Ok(())
}

pub(super) async fn replace_requirements(
    db: &mut PgConnection,
    id: Uuid,
    items: &[Requirement],
) -> Result<(), AppError> {
    let codes: Vec<_> = items.iter().map(|item| item.code.as_str()).collect();
    sqlx::query("DELETE FROM event_requirements WHERE event_id = $1 AND NOT (code = ANY($2))")
        .bind(id)
        .bind(&codes)
        .execute(&mut *db)
        .await?;
    upsert_requirements(db, id, items).await
}

pub(super) async fn soft_delete(
    db: &mut PgConnection,
    key: EventKey,
    now: DateTime<Utc>,
) -> Result<(), AppError> {
    let updated = sqlx::query(
        "UPDATE events SET deleted_at = $3, updated_at = $3, version = version + 1
         WHERE id = $1 AND customer_id = $2 AND deleted_at IS NULL",
    )
    .bind(key.event_id)
    .bind(key.customer_id)
    .bind(now)
    .execute(db)
    .await?;
    if updated.rows_affected() != 1 {
        return Err(not_found());
    }
    Ok(())
}

async fn upsert_requirements(
    db: &mut PgConnection,
    id: Uuid,
    items: &[Requirement],
) -> Result<(), AppError> {
    if items.is_empty() {
        return Ok(());
    }
    let (codes, priorities): (Vec<_>, Vec<_>) = items
        .iter()
        .map(|item| (item.code.as_str(), item.priority.as_str()))
        .unzip();
    sqlx::query(
        "INSERT INTO event_requirements (event_id, code, priority)
         SELECT $1, code, priority FROM unnest($2::text[], $3::text[]) AS item(code, priority)
         ON CONFLICT (event_id, code) DO UPDATE SET priority = excluded.priority
         WHERE event_requirements.priority IS DISTINCT FROM excluded.priority",
    )
    .bind(id)
    .bind(&codes)
    .bind(&priorities)
    .execute(db)
    .await?;
    Ok(())
}

fn not_found() -> AppError {
    AppError::new(StatusCode::NOT_FOUND)
}
