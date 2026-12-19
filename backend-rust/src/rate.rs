use std::{
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

use hmac::{Hmac, Mac};
use sha2::Sha256;

use crate::{
    config::RateConfig,
    db::{self, DbPool},
    error::AppError,
};

pub trait Clock: Send + Sync {
    fn unix_seconds(&self) -> i64;

    fn unix_micros(&self) -> i64 {
        self.unix_seconds() * 1_000_000
    }
}

pub struct SystemClock;

impl Clock for SystemClock {
    fn unix_seconds(&self) -> i64 {
        self.unix_micros().div_euclid(1_000_000)
    }

    fn unix_micros(&self) -> i64 {
        match SystemTime::now().duration_since(UNIX_EPOCH) {
            Ok(elapsed) => elapsed.as_micros() as i64,
            Err(error) => -(error.duration().as_micros() as i64) - 1,
        }
    }
}

#[derive(Clone, Copy)]
pub enum Scope {
    ApiIp,
    ApiUser,
    LoginIp,
    LoginAccount,
    RegisterIp,
    RefreshIp,
    RefreshSession,
    RecommendationsUser,
    TelemetryVisitor,
}

impl Scope {
    fn policy(self, cfg: RateConfig) -> (&'static str, i32) {
        match self {
            Self::ApiIp => ("api_ip", cfg.api_ip),
            Self::ApiUser => ("api_user", cfg.api_user),
            Self::LoginIp => ("login_ip", cfg.login_ip),
            Self::LoginAccount => ("login_account", cfg.login_account),
            Self::RegisterIp => ("register_ip", cfg.register_ip),
            Self::RefreshIp => ("refresh_ip", cfg.refresh_ip),
            Self::RefreshSession => ("refresh_session", cfg.refresh_session),
            Self::RecommendationsUser => ("recommendations_user", cfg.recommendations_user),
            Self::TelemetryVisitor => ("telemetry_visitor", cfg.telemetry_visitor),
        }
    }
}

#[derive(Clone)]
pub struct RateLimiter {
    pool: DbPool,
    config: RateConfig,
    mac: Hmac<Sha256>,
    clock: Arc<dyn Clock>,
}

impl RateLimiter {
    pub fn new(
        pool: DbPool,
        config: RateConfig,
        secret: &[u8],
        clock: Arc<dyn Clock>,
    ) -> Result<Self, hmac::digest::InvalidLength> {
        Ok(Self {
            pool,
            config,
            mac: Hmac::new_from_slice(secret)?,
            clock,
        })
    }

    fn window(&self) -> (i64, u64) {
        let now = self.clock.unix_seconds();
        let size = i64::from(self.config.window_seconds);
        let elapsed = now.rem_euclid(size);
        (now - elapsed, (size - elapsed) as u64)
    }

    pub async fn enforce(&self, scope: Scope, subject: &str) -> Result<(), AppError> {
        let (start, retry_after) = self.window();
        let (name, limit) = scope.policy(self.config);
        let mut mac = self.mac.clone();
        mac.update(name.as_bytes());
        mac.update(b"\0");
        mac.update(subject.as_bytes());
        let key = mac.finalize().into_bytes();
        // This autocommitted statement charges the attempt independently of the handler.
        let mut connection = db::acquire(&self.pool).await?;
        let accepted = sqlx::query_scalar::<_, i32>(
            "INSERT INTO rate_limit_buckets (bucket_key, window_start, count)
             VALUES ($1, to_timestamp($2::bigint::double precision), 1)
             ON CONFLICT (bucket_key, window_start) DO UPDATE SET count = rate_limit_buckets.count + 1
             WHERE rate_limit_buckets.count < $3 RETURNING count",
        )
        .bind(key.as_slice())
        .bind(start)
        .bind(limit)
        .fetch_optional(&mut *connection)
        .await
        .map_err(|_| AppError::unavailable())?;
        if accepted.is_none() {
            return Err(AppError::rate_limited(retry_after));
        }
        Ok(())
    }

    pub async fn cleanup(&self) -> Result<u64, AppError> {
        let (start, _) = self.window();
        let mut connection = db::acquire(&self.pool).await?;
        let result = sqlx::query(
            "DELETE FROM rate_limit_buckets WHERE window_start < to_timestamp($1::bigint::double precision)",
        )
        .bind(start)
        .execute(&mut *connection)
        .await?;
        Ok(result.rows_affected())
    }
}
