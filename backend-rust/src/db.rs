use std::time::Duration;

use axum::http::StatusCode;
use deadpool::{
    Runtime,
    managed::{Manager, Object, Pool, PoolError, RecycleError, RecycleResult, Timeouts},
};
use sqlx::{ConnectOptions, Connection, PgConnection, postgres::PgConnectOptions};
use uuid::Uuid;

use crate::{config::PoolConfig, error::AppError};

pub const MIGRATION_HEAD: &str = "0012_inquiry_lifecycle";

pub struct Postgres(PgConnectOptions);

impl Manager for Postgres {
    type Type = PgConnection;
    type Error = sqlx::Error;

    async fn create(&self) -> Result<Self::Type, Self::Error> {
        self.0.connect().await
    }

    async fn recycle(
        &self,
        connection: &mut Self::Type,
        _: &deadpool::managed::Metrics,
    ) -> RecycleResult<Self::Error> {
        connection.ping().await.map_err(RecycleError::Backend)
    }
}

pub type DbPool = Pool<Postgres>;

pub fn pool(
    options: PgConnectOptions,
    cfg: &PoolConfig,
) -> Result<DbPool, deadpool::managed::BuildError> {
    let options = options
        .options([("statement_timeout", cfg.statement_timeout_ms.to_string())])
        .disable_statement_logging();
    DbPool::builder(Postgres(options))
        .max_size(cfg.size + cfg.max_overflow)
        .timeouts(Timeouts {
            wait: Some(Duration::from_secs_f64(cfg.acquire_timeout_seconds)),
            create: Some(Duration::from_secs_f64(cfg.connect_timeout_seconds)),
            recycle: Some(Duration::from_secs_f64(cfg.connect_timeout_seconds)),
        })
        .runtime(Runtime::Tokio1)
        .build()
}

pub async fn acquire(pool: &DbPool) -> Result<Object<Postgres>, AppError> {
    pool.get().await.map_err(|error| {
        if matches!(error, PoolError::NoRuntimeSpecified) {
            return AppError::new(StatusCode::INTERNAL_SERVER_ERROR);
        }
        AppError::unavailable()
    })
}

pub async fn ready(pool: &DbPool, timeout: Duration) -> bool {
    let check = async {
        let mut connection = acquire(pool).await?;
        // Two rows suffice to distinguish the expected singleton from a branched schema.
        let revisions =
            sqlx::query_scalar::<_, String>("SELECT version_num FROM alembic_version LIMIT 2")
                .fetch_all(&mut *connection)
                .await?;
        Ok::<_, AppError>(revisions == [MIGRATION_HEAD])
    };
    matches!(tokio::time::timeout(timeout, check).await, Ok(Ok(true)))
}

pub async fn unit_of_work<T>(
    pool: &DbPool,
    work: impl AsyncFnOnce(&mut PgConnection) -> Result<T, AppError>,
) -> Result<T, AppError> {
    let mut lease = TransactionConnection(Some(acquire(pool).await?));
    let mut transaction = lease
        .0
        .as_mut()
        .expect("connection acquired")
        .begin()
        .await?;
    let result = match work(&mut transaction).await {
        Ok(result) => {
            transaction.commit().await?;
            Ok(result)
        }
        Err(error) => {
            transaction.rollback().await?;
            Err(error)
        }
    };
    drop(lease.0.take());
    result
}

struct TransactionConnection(Option<Object<Postgres>>);

impl Drop for TransactionConnection {
    fn drop(&mut self) {
        if let Some(connection) = self.0.take() {
            // SQLx queues rollback when its transaction is dropped. A discarded connection
            // closes the socket so PostgreSQL releases locks without waiting for pool reuse.
            drop(Object::take(connection));
        }
    }
}

#[derive(Clone, Copy)]
pub struct OwnedVersion {
    pub resource_id: Uuid,
    pub owner_id: Uuid,
    pub expected_version: i64,
}

impl OwnedVersion {
    // Supply repository-owned SQL with owner predicates on both statements.
    // The UPDATE must increment the version and RETURNING the selected value atomically.
    pub async fn compare_and_set<T>(
        self,
        connection: &mut PgConnection,
        update: impl AsyncFnOnce(&mut PgConnection, Self) -> Result<Option<T>, sqlx::Error>,
        owned_exists: impl AsyncFnOnce(&mut PgConnection, Self) -> Result<bool, sqlx::Error>,
    ) -> Result<T, AppError> {
        if let Some(updated) = update(connection, self).await? {
            return Ok(updated);
        }
        if owned_exists(connection, self).await? {
            return Err(AppError::new(StatusCode::CONFLICT).with_code("VERSION_CONFLICT"));
        }
        Err(AppError::new(StatusCode::NOT_FOUND))
    }
}
