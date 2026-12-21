use axum::http::StatusCode;
use chrono::{DateTime, TimeDelta, Utc};
use sqlx::PgConnection;
use uuid::Uuid;

use crate::{
    config::EventConfig,
    db::{self, DbPool},
    error::{AppError, ErrorDetail},
    inquiries::has_active_event_items,
    pagination::{Page, Pagination},
    rate::Clock,
};

use super::{
    EventData, EventKey,
    dto::{Changes, Read},
    repository,
};

pub(super) async fn create(
    pool: &DbPool,
    config: EventConfig,
    clock: &dyn Clock,
    customer_id: Uuid,
    data: EventData,
) -> Result<Read, AppError> {
    db::unit_of_work(pool, async |db| {
        let now = now(clock);
        require_future_start(data.starts_at, now, config)?;
        require_city(db, data.city_id).await?;
        let key = EventKey {
            customer_id,
            event_id: Uuid::new_v4(),
        };
        repository::insert(db, key, &data, now).await?;
        repository::get(db, key).await?.try_into()
    })
    .await
}

pub(super) async fn list(
    pool: &DbPool,
    customer_id: Uuid,
    pagination: Pagination,
) -> Result<Page<Read>, AppError> {
    db::unit_of_work(pool, async |db| {
        let (rows, total) = repository::page(db, customer_id, &pagination).await?;
        let items = rows
            .into_iter()
            .map(Read::try_from)
            .collect::<Result<_, _>>()?;
        Ok(Page::new(items, total, pagination))
    })
    .await
}

pub(super) async fn get(pool: &DbPool, key: EventKey) -> Result<Read, AppError> {
    db::unit_of_work(pool, async |db| repository::get(db, key).await?.try_into()).await
}

pub(super) async fn update(
    pool: &DbPool,
    config: EventConfig,
    clock: &dyn Clock,
    key: EventKey,
    version: i64,
    patch: Changes,
) -> Result<Read, AppError> {
    db::unit_of_work(pool, async |db| {
        if repository::lock_version(db, key).await? != version {
            return Err(AppError::new(StatusCode::CONFLICT).with_code("VERSION_CONFLICT"));
        }
        // After the lock, a fresh statement sees the requirements committed by the last writer.
        let current = repository::get(db, key).await?.data;
        let (starts_at, duration_minutes) = (current.starts_at, current.duration_minutes);
        let replace_requirements = patch.replaces_requirements();
        let data = patch.merge(current)?;
        let now = now(clock);
        if (starts_at, duration_minutes) != (data.starts_at, data.duration_minutes) {
            require_future_start(data.starts_at, now, config)?;
        }
        require_city(db, data.city_id).await?;

        repository::update(db, key, &data, now).await?;
        if replace_requirements {
            repository::replace_requirements(db, key.event_id, &data.requirements).await?;
        }
        repository::get(db, key).await?.try_into()
    })
    .await
}

async fn require_city(db: &mut PgConnection, city_id: Uuid) -> Result<(), AppError> {
    if repository::active_city(db, city_id).await? {
        return Ok(());
    }
    Err(AppError::validation(vec![ErrorDetail {
        field: "body.city_id".into(),
        code: "INVALID_VALUE",
        message: "Выберите доступный город".into(),
    }]))
}

pub(super) async fn delete(pool: &DbPool, clock: &dyn Clock, key: EventKey) -> Result<(), AppError> {
    db::unit_of_work(pool, async |db| {
        repository::lock_version(db, key).await?;
        if has_active_event_items(db, key.event_id).await? {
            return Err(AppError::new(StatusCode::CONFLICT));
        }
        repository::soft_delete(db, key, now(clock)).await
    })
    .await
}

pub(crate) fn now(clock: &dyn Clock) -> DateTime<Utc> {
    DateTime::from_timestamp_micros(clock.unix_micros()).expect("clock within UTC range")
}

pub(crate) fn require_future_start(
    start: DateTime<Utc>,
    now: DateTime<Utc>,
    config: EventConfig,
) -> Result<(), AppError> {
    if start > now && start - now <= TimeDelta::days(i64::from(config.max_start_days)) {
        return Ok(());
    }
    Err(AppError::validation(vec![ErrorDetail {
        field: "body.starts_at".into(),
        code: "OUT_OF_RANGE",
        message: format!(
            "Укажите дату в будущем в пределах {} дней",
            config.max_start_days
        )
        .into(),
    }]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn event_start_window_uses_microseconds_and_the_configured_horizon() {
        let now = DateTime::from_timestamp_micros(1_805_007_600_123_456).unwrap();
        let config = EventConfig { max_start_days: 30 };
        let edge = TimeDelta::days(30);
        let tick = TimeDelta::microseconds(1);
        for (delta, allowed) in [
            (-tick, false),
            (TimeDelta::zero(), false),
            (tick, true),
            (edge, true),
            (edge + tick, false),
        ] {
            assert_eq!(
                require_future_start(now + delta, now, config).is_ok(),
                allowed
            );
        }
    }
}
