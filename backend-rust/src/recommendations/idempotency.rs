use std::{sync::Arc, time::Duration};

use axum::http::StatusCode;
use chrono::{DateTime, TimeDelta, Utc};
use serde::Serialize;
use sha2::{Digest, Sha256};
use sqlx::{FromRow, PgConnection, types::Json};
use uuid::Uuid;

use crate::{
    db::{self, DbPool},
    error::AppError,
    events::{EventKey, service::now},
    rate::Clock,
};

use super::dto::{GenerateRequest, RunRead};

const OPERATION: &str = "generateRecommendations";
const RESPONSE_TTL: TimeDelta = TimeDelta::hours(24);
const LEASE_GRACE_SECONDS: u64 = 10;

struct Identity {
    user_id: Uuid,
    key: Uuid,
    fingerprint: String,
}

impl Identity {
    fn new(event: EventKey, key: Uuid, body: GenerateRequest) -> Self {
        #[derive(Serialize)]
        struct Scope {
            event_id: Uuid,
        }
        // The reference hashes sorted, compact JSON with the validated defaults included.
        #[derive(Serialize)]
        struct Canonical {
            operation_id: &'static str,
            payload: GenerateRequest,
            scope: Scope,
            user_id: Uuid,
        }
        let canonical = serde_json::to_vec(&Canonical {
            operation_id: OPERATION,
            payload: body,
            scope: Scope {
                event_id: event.event_id,
            },
            user_id: event.customer_id,
        })
        .expect("canonical request contains only JSON primitives");
        Self {
            user_id: event.customer_id,
            key,
            fingerprint: hex::encode(Sha256::digest(canonical)),
        }
    }

    fn advisory_lock(&self) -> i64 {
        let digest = Sha256::digest(format!("{OPERATION}:{}", self.user_id));
        i64::from_be_bytes(digest[..8].try_into().expect("SHA-256 has 32 bytes"))
    }
}

pub(super) enum Reservation {
    Claimed(Lease),
    Replay(StatusCode, RunRead),
}

#[derive(FromRow)]
struct Stored {
    fingerprint: String,
    response_status: Option<i32>,
    response_snapshot: Option<Json<RunRead>>,
}

pub(super) async fn reserve(
    pool: DbPool,
    clock: Arc<dyn Clock>,
    event: EventKey,
    key: Uuid,
    body: GenerateRequest,
    timeout: Duration,
) -> Result<Reservation, AppError> {
    // Let this short transaction resolve even if the request times out during commit.
    // An undelivered lease is dropped by the task and releases its own reservation.
    tokio::spawn(async move {
        let identity = Identity::new(event, key, body);
        let created_at = now(clock.as_ref());
        db::unit_of_work(&pool, async |db| {
            if !sqlx::query_scalar::<_, bool>("SELECT pg_try_advisory_xact_lock($1)")
                .bind(identity.advisory_lock())
                .fetch_one(&mut *db)
                .await?
            {
                return Err(AppError::rate_limited(1));
            }
            sqlx::query(
                "DELETE FROM idempotency_keys
                 WHERE user_id = $1 AND operation_id = $2 AND expires_at <= $3",
            )
            .bind(identity.user_id)
            .bind(OPERATION)
            .bind(created_at)
            .execute(&mut *db)
            .await?;
            let existing = sqlx::query_as::<_, Stored>(
                "SELECT fingerprint, response_status, response_snapshot FROM idempotency_keys
                 WHERE user_id = $1 AND operation_id = $2 AND key = $3",
            )
            .bind(identity.user_id)
            .bind(OPERATION)
            .bind(key)
            .fetch_optional(&mut *db)
            .await?;
            if let Some(existing) = existing {
                if existing.fingerprint != identity.fingerprint {
                    return Err(
                        AppError::new(StatusCode::CONFLICT).with_code("IDEMPOTENCY_CONFLICT")
                    );
                }
                let (Some(status), Some(Json(run))) =
                    (existing.response_status, existing.response_snapshot)
                else {
                    return Err(in_progress());
                };
                let status = StatusCode::from_u16(status as u16)
                    .map_err(|_| AppError::new(StatusCode::INTERNAL_SERVER_ERROR))?;
                return Ok(Reservation::Replay(status, run));
            }
            let in_flight = sqlx::query_scalar::<_, bool>(
                "SELECT EXISTS (SELECT 1 FROM idempotency_keys
                 WHERE user_id = $1 AND operation_id = $2
                   AND response_status IS NULL AND expires_at > $3)",
            )
            .bind(identity.user_id)
            .bind(OPERATION)
            .bind(created_at)
            .fetch_one(&mut *db)
            .await?;
            if in_flight {
                return Err(AppError::rate_limited(1));
            }
            let expires_at =
                created_at + TimeDelta::seconds((timeout.as_secs() + LEASE_GRACE_SECONDS) as i64);
            sqlx::query(
                "INSERT INTO idempotency_keys
                 (user_id, operation_id, key, fingerprint, created_at, expires_at)
                 VALUES ($1, $2, $3, $4, $5, $6)",
            )
            .bind(identity.user_id)
            .bind(OPERATION)
            .bind(key)
            .bind(&identity.fingerprint)
            .bind(created_at)
            .bind(expires_at)
            .execute(db)
            .await?;
            Ok(Reservation::Claimed(Lease {
                pool: pool.clone(),
                claim: Some(Claim {
                    identity,
                    created_at,
                }),
            }))
        })
        .await
    })
    .await
    .map_err(|_| AppError::unavailable())?
}

pub(super) struct Lease {
    pool: DbPool,
    claim: Option<Claim>,
}

struct Claim {
    identity: Identity,
    created_at: DateTime<Utc>,
}

impl Lease {
    pub async fn finalize(
        &self,
        db: &mut PgConnection,
        now: DateTime<Utc>,
        run: &RunRead,
    ) -> Result<(), AppError> {
        let claim = self.claim.as_ref().expect("live idempotency lease");
        let updated = sqlx::query(
            "UPDATE idempotency_keys SET response_status = $6, response_snapshot = $7, expires_at = $8
             WHERE user_id = $1 AND operation_id = $2 AND key = $3
               AND fingerprint = $4 AND created_at = $5 AND response_status IS NULL",
        )
        .bind(claim.identity.user_id)
        .bind(OPERATION)
        .bind(claim.identity.key)
        .bind(&claim.identity.fingerprint)
        .bind(claim.created_at)
        .bind(i32::from(StatusCode::CREATED.as_u16()))
        .bind(Json(run))
        .bind(now + RESPONSE_TTL)
        .execute(db)
        .await?;
        if updated.rows_affected() != 1 {
            return Err(in_progress());
        }
        Ok(())
    }

    pub fn committed(mut self) {
        self.claim.take();
    }

    pub async fn release(mut self) {
        let claim = self.claim.as_ref().expect("live idempotency lease");
        if release(&self.pool, claim).await.is_ok() {
            self.claim.take();
        }
    }
}

impl Drop for Lease {
    fn drop(&mut self) {
        if let (Some(claim), Ok(runtime)) =
            (self.claim.take(), tokio::runtime::Handle::try_current())
        {
            let pool = self.pool.clone();
            runtime.spawn(async move {
                if release(&pool, &claim).await.is_err() {
                    tracing::warn!(event = "recommendation_lease_cleanup_failed");
                }
            });
        }
    }
}

async fn release(pool: &DbPool, claim: &Claim) -> Result<(), AppError> {
    db::unit_of_work(pool, async |db| {
        // A recalculation may have reclaimed an expired key. Leave its lease untouched.
        sqlx::query(
            "DELETE FROM idempotency_keys WHERE user_id = $1 AND operation_id = $2 AND key = $3
             AND fingerprint = $4 AND created_at = $5 AND response_status IS NULL",
        )
        .bind(claim.identity.user_id)
        .bind(OPERATION)
        .bind(claim.identity.key)
        .bind(&claim.identity.fingerprint)
        .bind(claim.created_at)
        .execute(db)
        .await?;
        Ok(())
    })
    .await
}

fn in_progress() -> AppError {
    AppError::new(StatusCode::CONFLICT).with_code("REQUEST_IN_PROGRESS")
}
