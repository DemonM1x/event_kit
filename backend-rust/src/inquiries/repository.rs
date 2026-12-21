use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sqlx::{FromRow, PgConnection, types::Json};
use uuid::Uuid;

use crate::{
    error::AppError,
    events::{EventKey, dto::Read as EventRead},
    idempotency::{RESPONSE_TTL, fingerprint, in_progress},
    recommendation_engine::types::CostLine,
};

use super::dto::{Create, Currency, Decision, Filters, ItemStatus, Read, Status};

const OPERATION: &str = "createInquiry";
pub(super) const SNAPSHOT_VERSION: i32 = 1;

#[derive(FromRow)]
pub(super) struct Source {
    pub event_version: i64,
    pub expires_at: DateTime<Utc>,
    pub status: String,
    pub config_fingerprint: String,
    pub venue_id: Uuid,
    pub total_minor: i64,
    pub snapshot_schema_version: i32,
    pub snapshot: Json<Value>,
    pub source_versions: Json<Value>,
}

pub(super) async fn source(
    db: &mut PgConnection,
    event: EventKey,
    body: &Create,
) -> Result<Source, AppError> {
    sqlx::query_as(
        "SELECT r.event_version, r.expires_at, r.status, r.config_fingerprint,
                b.venue_id, b.total_minor, b.snapshot_schema_version, b.snapshot, b.source_versions
         FROM recommendation_runs r
         JOIN recommendation_bundles b ON b.run_id = r.id
         WHERE r.event_id = $1 AND r.id = $2 AND b.id = $3",
    )
    .bind(event.event_id)
    .bind(body.run_id)
    .bind(body.bundle_id)
    .fetch_optional(db)
    .await?
    .ok_or_else(not_found)
}

pub(super) async fn has_active(
    db: &mut PgConnection,
    customer_id: Uuid,
    bundle_id: Uuid,
) -> Result<bool, AppError> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (
            SELECT 1 FROM inquiries i WHERE i.customer_id = $1 AND i.bundle_id = $2
            AND (i.status IN ('pending', 'partial', 'accepted') OR EXISTS (
                SELECT 1 FROM inquiry_items p WHERE p.inquiry_id = i.id
                AND p.status IN ('pending', 'accepted')
            ))
        )",
    )
    .bind(customer_id)
    .bind(bundle_id)
    .fetch_one(db)
    .await?)
}

pub(super) async fn insert(
    db: &mut PgConnection,
    event: EventKey,
    body: &Create,
    event_snapshot: &EventRead,
    inquiry: &Read,
    now: DateTime<Utc>,
) -> Result<(), AppError> {
    #[derive(Serialize)]
    struct EventSnapshot<'a> {
        schema_version: i32,
        #[serde(flatten)]
        event: &'a EventRead,
    }

    sqlx::query(
        "INSERT INTO inquiries
         (id, customer_id, event_id, run_id, bundle_id, status, contact_name,
          contact_email, contact_phone, message, total_minor, currency, event_snapshot,
          created_at, updated_at)
         VALUES ($1, $2, $3, $4, $5, 'pending', $6, $7, $8, NULLIF($9, ''),
                 $10, 'RUB', $11, $12, $12)",
    )
    .bind(inquiry.id)
    .bind(event.customer_id)
    .bind(event.event_id)
    .bind(body.run_id)
    .bind(body.bundle_id)
    .bind(&body.contact_name)
    .bind(&body.contact_email)
    .bind(body.contact_phone.as_deref())
    .bind(&body.message)
    .bind(inquiry.total_minor)
    .bind(Json(EventSnapshot {
        schema_version: SNAPSHOT_VERSION,
        event: event_snapshot,
    }))
    .bind(now)
    .execute(&mut *db)
    .await?;

    #[derive(Serialize)]
    struct LinesSnapshot<'a> {
        schema_version: i32,
        lines: &'a [CostLine],
    }

    for item in &inquiry.items {
        sqlx::query(
            "INSERT INTO inquiry_items
             (id, inquiry_id, company_id, status, lines_snapshot, created_at, updated_at)
             VALUES ($1, $2, $3, 'pending', $4, $5, $5)",
        )
        .bind(item.id)
        .bind(inquiry.id)
        .bind(item.company_id)
        .bind(Json(LinesSnapshot {
            schema_version: SNAPSHOT_VERSION,
            lines: &item.lines,
        }))
        .bind(now)
        .execute(&mut *db)
        .await?;
    }
    Ok(())
}

#[derive(Deserialize)]
pub(super) struct Row {
    pub id: Uuid,
    pub event_id: Uuid,
    pub bundle_id: Uuid,
    pub status: Status,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
    pub version: i64,
    pub total_minor: i64,
    pub currency: Currency,
    pub items: Vec<ItemRow>,
}

#[derive(Deserialize, FromRow)]
pub(super) struct ItemRow {
    pub id: Uuid,
    pub company_id: Uuid,
    pub status: ItemStatus,
    #[sqlx(json)]
    pub lines_snapshot: StoredLines,
    pub response_message: Option<String>,
    pub version: i64,
    pub updated_at: DateTime<Utc>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct StoredLines {
    #[serde(default = "snapshot_version")]
    pub schema_version: i32,
    pub lines: Vec<CostLine>,
}

fn snapshot_version() -> i32 {
    SNAPSHOT_VERSION
}

const PROJECTION: &str = "SELECT jsonb_build_object(
    'id', i.id, 'event_id', i.event_id, 'bundle_id', i.bundle_id, 'status', i.status,
    'created_at', i.created_at, 'updated_at', i.updated_at, 'version', i.version,
    'total_minor', i.total_minor, 'currency', i.currency, 'items', COALESCE((
        SELECT jsonb_agg(jsonb_build_object(
            'id', p.id, 'company_id', p.company_id, 'status', p.status,
            'lines_snapshot', p.lines_snapshot, 'response_message', p.response_message,
            'version', p.version, 'updated_at', p.updated_at) ORDER BY p.company_id)
        FROM inquiry_items p WHERE p.inquiry_id = i.id
    ), '[]'::jsonb))
    FROM inquiries i WHERE i.customer_id = $1";

pub(super) async fn list(
    db: &mut PgConnection,
    customer_id: Uuid,
    filters: &Filters<Status>,
) -> Result<(Vec<Row>, i64), AppError> {
    let status = filters.status.map(Status::as_str);
    let total = sqlx::query_scalar(
        "SELECT count(*) FROM inquiries WHERE customer_id = $1
         AND ($2::text IS NULL OR status = $2)",
    )
    .bind(customer_id)
    .bind(status)
    .fetch_one(&mut *db)
    .await?;
    let rows = sqlx::query_scalar::<_, Json<Row>>(&format!(
        "{PROJECTION} AND ($2::text IS NULL OR i.status = $2)
         ORDER BY i.created_at DESC, i.id LIMIT $3 OFFSET $4",
    ))
    .bind(customer_id)
    .bind(status)
    .bind(filters.pagination.limit)
    .bind(filters.pagination.offset)
    .fetch_all(db)
    .await?;
    Ok((rows.into_iter().map(|Json(row)| row).collect(), total))
}

pub(super) async fn get(
    db: &mut PgConnection,
    customer_id: Uuid,
    inquiry_id: Uuid,
) -> Result<Row, AppError> {
    sqlx::query_scalar::<_, Json<Row>>(&format!("{PROJECTION} AND i.id = $2"))
        .bind(customer_id)
        .bind(inquiry_id)
        .fetch_optional(db)
        .await?
        .map(|Json(row)| row)
        .ok_or_else(not_found)
}

#[derive(FromRow)]
pub(super) struct SellerRow {
    #[sqlx(flatten)]
    pub item: ItemRow,
    pub inquiry_id: Uuid,
    #[sqlx(json)]
    pub event_snapshot: StoredEventSummary,
    pub contact_name: String,
    pub contact_email: String,
    pub contact_phone: Option<String>,
    pub message: Option<String>,
}

#[derive(Deserialize)]
pub(super) struct StoredEventSummary {
    #[serde(default = "snapshot_version")]
    pub schema_version: i32,
    pub title: String,
    pub city_id: Uuid,
    pub starts_at: DateTime<Utc>,
    pub ends_at: DateTime<Utc>,
    pub guests_count: i32,
}

const SELLER_PROJECTION: &str = "SELECT p.id, p.company_id, p.status::text AS status,
    p.lines_snapshot, p.response_message, p.version, p.updated_at, p.inquiry_id,
    i.event_snapshot, i.contact_name, i.contact_email, i.contact_phone, i.message
    FROM inquiry_items p JOIN inquiries i ON i.id = p.inquiry_id
    WHERE p.company_id = $1";

pub(super) async fn list_seller(
    db: &mut PgConnection,
    company_id: Uuid,
    filters: &Filters<ItemStatus>,
) -> Result<(Vec<SellerRow>, i64), AppError> {
    let status = filters.status.map(ItemStatus::as_str);
    let total = sqlx::query_scalar(
        "SELECT count(*) FROM inquiry_items WHERE company_id = $1
         AND ($2::text IS NULL OR status = $2)",
    )
    .bind(company_id)
    .bind(status)
    .fetch_one(&mut *db)
    .await?;
    let rows = sqlx::query_as(&format!(
        "{SELLER_PROJECTION} AND ($2::text IS NULL OR p.status = $2)
         ORDER BY p.created_at DESC, p.id LIMIT $3 OFFSET $4",
    ))
    .bind(company_id)
    .bind(status)
    .bind(filters.pagination.limit)
    .bind(filters.pagination.offset)
    .fetch_all(db)
    .await?;
    Ok((rows, total))
}

pub(super) async fn get_seller(
    db: &mut PgConnection,
    company_id: Uuid,
    item_id: Uuid,
) -> Result<SellerRow, AppError> {
    sqlx::query_as(&format!("{SELLER_PROJECTION} AND p.id = $2"))
        .bind(company_id)
        .bind(item_id)
        .fetch_optional(db)
        .await?
        .ok_or_else(not_found)
}

pub(super) enum Scope {
    Customer {
        customer_id: Uuid,
        inquiry_id: Uuid,
    },
    Seller {
        company_id: Uuid,
        item_id: Uuid,
    },
}

#[derive(FromRow)]
pub(super) struct LockedInquiry {
    pub id: Uuid,
    pub version: i64,
}

pub(super) async fn lock_parent(
    db: &mut PgConnection,
    scope: Scope,
) -> Result<LockedInquiry, AppError> {
    let (predicate, owner, id) = match scope {
        Scope::Customer {
            customer_id,
            inquiry_id,
        } => ("i.customer_id = $1 AND i.id = $2", customer_id, inquiry_id),
        Scope::Seller {
            company_id,
            item_id,
        } => (
            "EXISTS (SELECT 1 FROM inquiry_items p
             WHERE p.inquiry_id = i.id AND p.company_id = $1 AND p.id = $2)",
            company_id,
            item_id,
        ),
    };
    // Take the event lock even for history, which remains addressable after soft deletion.
    sqlx::query_scalar::<_, Uuid>(&format!(
        "SELECT e.id FROM events e
         WHERE e.id = (SELECT i.event_id FROM inquiries i WHERE {predicate}) FOR UPDATE",
    ))
    .bind(owner)
    .bind(id)
    .fetch_optional(&mut *db)
    .await?
    .ok_or_else(not_found)?;
    sqlx::query_as(&format!(
        "SELECT i.id, i.version FROM inquiries i WHERE {predicate} FOR UPDATE",
    ))
    .bind(owner)
    .bind(id)
    .fetch_optional(db)
    .await?
    .ok_or_else(not_found)
}

#[derive(FromRow)]
pub(super) struct LockedItem {
    pub id: Uuid,
    pub company_id: Uuid,
    pub status: ItemStatus,
    pub version: i64,
}

pub(super) async fn lock_items(
    db: &mut PgConnection,
    inquiry_id: Uuid,
) -> Result<Vec<LockedItem>, AppError> {
    Ok(sqlx::query_as(
        "SELECT id, company_id, status::text AS status, version FROM inquiry_items
         WHERE inquiry_id = $1 ORDER BY company_id FOR UPDATE",
    )
    .bind(inquiry_id)
    .fetch_all(db)
    .await?)
}

pub(super) async fn decide(
    db: &mut PgConnection,
    item: &LockedItem,
    body: &Decision,
    now: DateTime<Utc>,
) -> Result<(), AppError> {
    let writes = sqlx::query(
        "UPDATE inquiry_items
         SET status = $4, response_message = $5, updated_at = $6, version = version + 1,
             accepted_at = CASE WHEN $4 = 'accepted' THEN $6 ELSE NULL END
         WHERE id = $1 AND company_id = $2 AND version = $3 AND status = 'pending'",
    )
    .bind(item.id)
    .bind(item.company_id)
    .bind(item.version)
    .bind(body.status.as_str())
    .bind(body.response_message.as_deref())
    .bind(now)
    .execute(db)
    .await?;
    check_write(writes.rows_affected(), 1)
}

pub(super) async fn cancel_pending(
    db: &mut PgConnection,
    inquiry_id: Uuid,
    pending_count: usize,
    now: DateTime<Utc>,
) -> Result<(), AppError> {
    let writes = sqlx::query(
        "UPDATE inquiry_items SET status = 'cancelled', updated_at = $2, version = version + 1
         WHERE inquiry_id = $1 AND status = 'pending'",
    )
    .bind(inquiry_id)
    .bind(now)
    .execute(db)
    .await?;
    check_write(writes.rows_affected(), pending_count as u64)
}

pub(super) async fn update_status(
    db: &mut PgConnection,
    inquiry: LockedInquiry,
    status: Status,
    now: DateTime<Utc>,
) -> Result<(), AppError> {
    let writes = sqlx::query(
        "UPDATE inquiries SET status = $3, updated_at = $4, version = version + 1
         WHERE id = $1 AND version = $2",
    )
    .bind(inquiry.id)
    .bind(inquiry.version)
    .bind(status.as_str())
    .bind(now)
    .execute(db)
    .await?;
    check_write(writes.rows_affected(), 1)
}

pub(crate) async fn has_active_event_items(
    db: &mut PgConnection,
    event_id: Uuid,
) -> Result<bool, AppError> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM inquiries i JOIN inquiry_items p ON p.inquiry_id = i.id
         WHERE i.event_id = $1 AND p.status IN ('pending', 'accepted'))",
    )
    .bind(event_id)
    .fetch_one(db)
    .await?)
}

fn check_write(actual: u64, expected: u64) -> Result<(), AppError> {
    if actual != expected {
        return Err(AppError::new(StatusCode::CONFLICT).with_code("VERSION_CONFLICT"));
    }
    Ok(())
}

pub(super) struct Idempotency {
    customer_id: Uuid,
    key: Uuid,
    fingerprint: String,
}

#[derive(FromRow)]
struct StoredResponse {
    fingerprint: String,
    response_status: Option<i32>,
    response_snapshot: Option<Json<Value>>,
}

impl Idempotency {
    pub fn new(event: EventKey, key: Uuid, body: &Create) -> Self {
        Self {
            customer_id: event.customer_id,
            key,
            fingerprint: fingerprint(OPERATION, event, body),
        }
    }

    pub async fn reserve(
        &self,
        db: &mut PgConnection,
        now: DateTime<Utc>,
    ) -> Result<Option<Read>, AppError> {
        sqlx::query(
            "DELETE FROM idempotency_keys
             WHERE user_id = $1 AND operation_id = $2 AND key = $3 AND expires_at <= $4",
        )
        .bind(self.customer_id)
        .bind(OPERATION)
        .bind(self.key)
        .bind(now)
        .execute(&mut *db)
        .await?;
        let claimed = sqlx::query(
            "INSERT INTO idempotency_keys (user_id, operation_id, key, fingerprint, created_at, expires_at)
             VALUES ($1, $2, $3, $4, $5, $6)
             ON CONFLICT (user_id, operation_id, key) DO NOTHING",
        )
        .bind(self.customer_id)
        .bind(OPERATION)
        .bind(self.key)
        .bind(&self.fingerprint)
        .bind(now)
        .bind(now + RESPONSE_TTL)
        .execute(&mut *db)
        .await?;
        if claimed.rows_affected() == 1 {
            return Ok(None);
        }

        // READ COMMITTED observes the successful reply of a competing insert.
        let stored = sqlx::query_as::<_, StoredResponse>(
            "SELECT fingerprint, response_status, response_snapshot FROM idempotency_keys
             WHERE user_id = $1 AND operation_id = $2 AND key = $3",
        )
        .bind(self.customer_id)
        .bind(OPERATION)
        .bind(self.key)
        .fetch_optional(db)
        .await?
        .ok_or_else(in_progress)?;
        if stored.fingerprint != self.fingerprint {
            return Err(AppError::new(StatusCode::CONFLICT).with_code("IDEMPOTENCY_CONFLICT"));
        }
        let (Some(_), Some(Json(snapshot))) = (stored.response_status, stored.response_snapshot)
        else {
            return Err(in_progress());
        };
        serde_json::from_value(snapshot)
            .map(Some)
            .map_err(|_| AppError::new(StatusCode::INTERNAL_SERVER_ERROR))
    }

    pub async fn finalize(
        &self,
        db: &mut PgConnection,
        now: DateTime<Utc>,
        inquiry: &Read,
    ) -> Result<(), AppError> {
        let updated = sqlx::query(
            "UPDATE idempotency_keys SET response_status = $5, response_snapshot = $6, expires_at = $7
             WHERE user_id = $1 AND operation_id = $2 AND key = $3
               AND fingerprint = $4 AND response_status IS NULL",
        )
        .bind(self.customer_id)
        .bind(OPERATION)
        .bind(self.key)
        .bind(&self.fingerprint)
        .bind(i32::from(StatusCode::CREATED.as_u16()))
        .bind(Json(inquiry))
        .bind(now + RESPONSE_TTL)
        .execute(db)
        .await?;
        if updated.rows_affected() != 1 {
            return Err(in_progress());
        }
        Ok(())
    }
}

fn not_found() -> AppError {
    AppError::new(StatusCode::NOT_FOUND)
}
